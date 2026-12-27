"""منطق ربات: دستورهای اپراتور، مسیر پردازش پیام (متن و تصویر) و کلاس App (وضعیت، گفتگو، ارجاع، پس‌زمینه).

ماژول‌های جداشده: routes (ثابت‌های مسیر)، curl (تحلیل cURL)، cache (حافظهٔ پاسخ)، image (توابع کمکی تصویر)، preview (آزمایش مسیر)."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple
import logging
import base64
import hashlib
import re
import json
import shutil
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import (Settings)
from .knowledge import (
    Knowledge,
    sha_of,
    validate_knowledge_text,
)
from .staff import SupportStaff
from .services import (
    ANN_RE,
    Announcements,
    BaleClient,
    Credentials,
    Delivery,
    LLMClient,
    RateLimiter,
    run as run_maintenance,
)
from .store import (Store, migrate_legacy)
from . import exports as backup
from . import release  # شمارهٔ نسخه/تاریخ: منبع حقیقت پایگاه داده است، نه کد
from .util import (
    BridgeError,
    ConflictError,
    FileTooBig,
    IMAGE_DEFAULT_QUESTION,
    IMAGE_PROMPT,
    IMAGE_TEXT_PREFIX,
    format_jalali,
    mask_secrets,
)

from .cache import AnswerCache
from .evaluation import Evaluator
from .embeddings import Embedder
from .tokens import TokenStore
from .replies import ReplyBook
from .custom_replies import CustomReplies
from .route_fixes import RouteFixes
from .corrections import Corrections
from .output_rules import OutputRules
from .image import add_usage, parse_image_analysis, pick_image, sniff_image_mime

from .pipeline import (
    Ctx,
    Outcome,
    PRE_LLM_STEPS,
    step_support_mode,
    TypingKeeper,
    _short,
    finish,
    step_llm,
    step_rate_limit,
)

logger = logging.getLogger("support-bot.bot")

# ═══ operator_cmds — دستورهای اپراتور در چت بله: پاسخ به کاربر، ارسال فایل و مدیریت اطلاعیه. ═══
REPLY_RE = re.compile(r"^#REPLY_(\d+)\s+([\s\S]+)$")
SUPPORT_ON_RE = re.compile(r"^#SUPPORT_ON\s+(-?\d{3,20})(?:\s+([\s\S]+))?$", re.I)
SUPPORT_OFF_RE = re.compile(r"^#SUPPORT_OFF\s+(-?\d{3,20})\s*$", re.I)
SUPPORT_LIST_RE = re.compile(r"^#SUPPORT_LIST\s*$", re.I)
SUPPORT_HELP_TEXT = (
    "👤 حالت پشتیبان (پیام مستقیم کاربر به کارشناس):\n"
    "• #SUPPORT_ON <chatId> [نام] — کاربر را به حالت پشتیبان ببر\n"
    "• #SUPPORT_OFF <chatId> — کاربر را از حالت پشتیبان خارج کن\n"
    "• #SUPPORT_LIST — کاربران در حالت پشتیبان"
)
FILE_RE = re.compile(r"^#FILE_(\d+)")
# #TXT_<chatId> [نام‌فایل] ⏎ متن: متن (از خط دوم) به‌صورت فایل .txt برای کاربر فرستاده می‌شود؛ یک‌خطی هم کار می‌کند
TXT_RE = re.compile(r"^#TXT_(\d+)([\s\S]*)$")
TXT_MAX_BYTES = 512 * 1024


_TO_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _notify_blocked(app, chat_id: Any, block: Dict[str, Any]) -> None:
    """کاربر بلاک‌شده هر بار که پیام می‌دهد، دلیلی که کارشناس هنگام بلاک نوشته را می‌گیرد.
    برای بلاک موقت، خط اول تاریخ و زمان رفع بلاک را به شمسی (با رقم فارسی) دارد."""
    reason = str(block.get("reason") or "").strip()
    until = block.get("until")
    if until is None:
        head = "⛔ دسترسی شما به ربات پشتیبانی بلاک شده است."
    else:
        when = format_jalali(float(until)).translate(_TO_FA_DIGITS)
        head = f"⛔ دسترسی شما به ربات پشتیبانی تا {when} بلاک شده است."
    text = head + (f"\nدلیل: {reason}" if reason else "")
    try:
        app.bale.send_message(chat_id, text)
    except BridgeError as exc:
        logger.info("پیام بلاک به %s ارسال نشد: %s", chat_id, exc)


_NOTICE_CHAT_RE = re.compile(r"Chat ID:\s*(-?\d{3,20})|#REPLY_(-?\d{3,20})")
_NOTICE_NAME_RE = re.compile(r"👤 کاربر:\s*([^\n]+)")


def _target_from_notice(replied: Dict[str, Any]) -> Optional[str]:
    """شناسهٔ کاربر از اعلانی که ربات برای کارشناس فرستاده (خط «🆔 Chat ID» یا «#REPLY_<id>»)."""
    text = str(replied.get("text") or replied.get("caption") or "")
    m = _NOTICE_CHAT_RE.search(text)
    if not m:
        return None
    return m.group(1) or m.group(2)


def _name_from_notice(replied: Dict[str, Any]) -> str:
    m = _NOTICE_NAME_RE.search(str(replied.get("text") or ""))
    return m.group(1).strip() if m else ""


def _forward_staff_file(app, chat_id: Any, target: str, message: Dict[str, Any]) -> bool:
    """فایل یا عکسی که کارشناس در ریپلای می‌فرستد، به کاربر هدف فوروارد (با file_id، بدون دانلود) می‌شود."""
    document, photos = message.get("document"), message.get("photo")
    try:
        if isinstance(document, dict) and document.get("file_id"):
            app.bale.request("sendDocument", {"chat_id": target, "document": document["file_id"]})
        elif isinstance(photos, list) and photos and isinstance(photos[-1], dict):
            app.bale.request("sendPhoto", {"chat_id": target, "photo": photos[-1]["file_id"]})
        else:
            return False
    except BridgeError as exc:
        logger.error("ارسال فایل کارشناس به %s شکست خورد: %s", target, exc)
        app.bale.send_message(chat_id, "⚠️ ارسال به کاربر ناموفق بود (Chat ID را بررسی کنید).")
        return True
    app.store.add_history({"message_id": message.get("message_id", ""), "user_id": target, "answer": "(ارسال فایل توسط کارشناس)", "route": "referral.expert_file"})
    app._answered(target, str(chat_id), "bale")
    app.bale.send_message(chat_id, f"✅ فایل برای {target} ارسال شد.")
    return True


_REPLY_HINT = ("ℹ️ برای پاسخ یا فایل به کاربر، روی پیام اعلان همان کاربر ریپلای کنید (Reply).\n"
               "حالت پشتیبان: ریپلای روی اعلان با 1 (روشن) یا 0 (خاموش).")


def _staff_reply_mode(app, message: Dict[str, Any], chat_id: Any, text: str) -> bool:
    """مدیریت کاربر از چت کارشناس با ریپلای: متن → پاسخ، فایل → ارسال فایل، 1/0 → روشن/خاموش کردن حالت پشتیبان.
    True یعنی پیام پردازش شد. اگر ریپلای نباشد و پیام متن معمولی باشد، False (مثل قبل)."""
    replied = message.get("reply_to_message")
    stripped = text.strip()
    doc, photos = message.get("document"), message.get("photo")
    has_file = (isinstance(doc, dict) and bool(doc.get("file_id"))) or (isinstance(photos, list) and bool(photos))
    target = _target_from_notice(replied) if isinstance(replied, dict) else None
    if target is None:
        # ریپلای روی چیزی که اعلان کاربر نیست: کارشناس قصد عمل داشته؛ راهنما، نه پاسخ به‌عنوان کاربر
        if isinstance(replied, dict) or has_file or stripped in {"0", "1"}:
            app.bale.send_message(chat_id, _REPLY_HINT)
            return True
        return False
    try:
        if stripped in {"0", "1"}:
            if stripped == "1":
                name = _name_from_notice(replied) or f"کاربر {target}"
                added = app.store.support_user_add(target, name, "manual")
                msg = f"✅ کاربر {target} به حالت پشتیبان رفت." if added else f"ℹ️ کاربر {target} از قبل در حالت پشتیبان است."
            else:
                msg = (f"✅ کاربر {target} از حالت پشتیبان خارج شد." if app.store.support_user_remove(target)
                       else f"ℹ️ کاربر {target} در حالت پشتیبان نبود.")
            app.bale.send_message(chat_id, msg)
            return True
        if has_file:
            return _forward_staff_file(app, chat_id, target, message) or _reply_hint_once(app, chat_id)
        if stripped:
            app.operator_reply(target, stripped, via="bale:" + app.staff.name_of(chat_id), by=str(chat_id))
            app.bale.send_message(chat_id, f"✅ پاسخ برای {target} ارسال شد.")
        return True
    except BridgeError as exc:
        logger.error("پاسخ ریپلای کارشناس به %s شکست خورد: %s", target, exc)
        app.bale.send_message(chat_id, "⚠️ ارسال به کاربر ناموفق بود (Chat ID را بررسی کنید).")
        return True


def _reply_hint_once(app, chat_id: Any) -> bool:
    app.bale.send_message(chat_id, _REPLY_HINT)
    return True


def _send_text_file(app, chat_id: Any, target: str, rest: str) -> bool:
    """دستور #TXT_<chatId>: متن کارشناس به‌صورت فایل .txt (UTF-8 با BOM برای ویندوز) به کاربر فرستاده می‌شود.
    اگر در خط اول بعد از شناسه نامی بنویسید، همان نام فایل است؛ در غیر این صورت نام پیش‌فرض."""
    if "\n" in rest:
        first, body = rest.split("\n", 1)
        name = first.strip()
    else:
        name, body = "", rest
    body = body.strip()
    if not body:
        app.bale.send_message(chat_id, "⚠️ متن فایل را بنویسید: خط اول «#TXT_<chatId> نام‌فایل» و از خط دوم متن.")
        return True
    data = body.encode("utf-8-sig")
    if len(data) > TXT_MAX_BYTES:
        app.bale.send_message(chat_id, "⚠️ متن فایل بیش از ۵۱۲ کیلوبایت است.")
        return True
    filename = re.sub(r'[\\/:*?"<>|\r\n]', "_", name)[:80].strip() or f"پیام_کارشناس_{int(time.time())}"
    if not filename.lower().endswith(".txt"):
        filename += ".txt"
    try:
        app.bale.send_file(target, filename, data, caption="📄 فایل از کارشناس پشتیبانی")
    except BridgeError as exc:
        logger.error("ارسال فایل متنی کارشناس شکست خورد: %s", exc)
        app.bale.send_message(chat_id, "⚠️ ارسال فایل به کاربر ناموفق بود (Chat ID را بررسی کنید).")
        return True
    app.store.add_history({"message_id": "", "user_id": target, "answer": f"(فایل متنی «{filename}» توسط کارشناس)", "route": "referral.expert_file"})
    app._answered(target, str(chat_id), "bale")
    app.bale.send_message(chat_id, f"✅ فایل «{filename}» برای {target} ارسال شد.")
    return True


def handle_operator_message(app, message: Dict[str, Any], chat_id: Any, text: str) -> bool:
    """True یعنی پیام یک دستور اپراتور بود و پردازش شد. فقط از چت کارشناس پذیرفته می‌شود."""
    if not app.staff.is_staff(chat_id):
        return False
    if text.strip().upper() in {"#HELP", "/ADMIN"}:
        app.bale.send_message(chat_id, app.ann.help_text() + "\n\n" + SUPPORT_HELP_TEXT)
        return True
    sup_on, sup_off = SUPPORT_ON_RE.match(text.strip()), SUPPORT_OFF_RE.match(text.strip())
    if sup_on or sup_off or SUPPORT_LIST_RE.match(text.strip()):
        if sup_on:
            uid, name = sup_on.group(1), " ".join((sup_on.group(2) or "").split())
            added = app.store.support_user_add(uid, name or f"کاربر {uid}", "manual")
            msg = f"✅ کاربر {uid} به حالت پشتیبان رفت." if added else f"ℹ️ کاربر {uid} از قبل در حالت پشتیبان است."
        elif sup_off:
            msg = (f"✅ کاربر {sup_off.group(1)} از حالت پشتیبان خارج شد." if app.store.support_user_remove(sup_off.group(1))
                   else f"ℹ️ کاربر {sup_off.group(1)} در حالت پشتیبان نبود.")
        else:
            rows = app.store.support_user_list()
            msg = "هیچ کاربری در حالت پشتیبان نیست." if not rows else "کاربران در حالت پشتیبان:\n" + "\n".join(
                f"• {r['chat_id']} — {r['name'] or '—'} ({'دستی' if r['source'] == 'manual' else 'خودکار'})" for r in rows)
        app.bale.send_message(chat_id, msg)
        return True
    ann = ANN_RE.match(text)
    if ann:
        app.bale.send_message(chat_id, app.ann.handle_command(ann.group(1), ann.group(2) or ""))
        app.on_content_changed()
        return True
    reply, file_cmd = REPLY_RE.match(text), FILE_RE.match(text)
    txt_cmd = TXT_RE.match(text) if not reply and not file_cmd else None
    if not reply and not file_cmd and not txt_cmd:
        return _staff_reply_mode(app, message, chat_id, text)
    if txt_cmd:
        return _send_text_file(app, chat_id, txt_cmd.group(1), txt_cmd.group(2))
    try:
        if reply:
            target, body = reply.group(1), reply.group(2).strip()
            app.operator_reply(target, body, via="bale:" + app.staff.name_of(chat_id), by=str(chat_id))
            app.bale.send_message(chat_id, f"✅ پاسخ برای {target} ارسال شد.")
        else:
            if not _forward_staff_file(app, chat_id, file_cmd.group(1), message):
                app.bale.send_message(chat_id, "⚠️ فایلی ضمیمه نشده است. فایل را همراه #FILE_<chatId> بفرستید.")
                return True
    except BridgeError as exc:
        logger.error("ارسال پاسخ کارشناس شکست خورد: %s", exc)
        try:
            app.bale.send_message(chat_id, "⚠️ ارسال به کاربر ناموفق بود (Chat ID را بررسی کنید).")
        except BridgeError:
            pass
    return True

# ═══ تصویر — فقط تصویر محیط کدنویسی/API؛ مدل بینایی هم دروازه است و هم متن مهم را استخراج می‌کند ═══
IMAGE_STEPS: List[Callable[[Ctx], Optional[Outcome]]] = [st for st in PRE_LLM_STEPS if st is not step_rate_limit]  # سهمیه پیش‌تر برای تصویر کم شده است


def handle_image(app, message: Dict[str, Any], chat_id: Any) -> bool:
    """True یعنی پیام تصویریِ قابل‌بررسی بود و پردازشش (تحلیل، رد یا خطا) تمام شد؛ False یعنی مسیر «پیام غیرمتنی».

    مسیر: سقف نرخ ← دانلود از Bale ← مدل بینایی (دروازه + استخراج متن) ← اگر کدنویسی/API بود، متن استخراج‌شده
    (همراه کپشن) مثل پیام متنی از همان مرحله‌های عادی (FAQ، بازیابی مستندات، مدل) می‌گذرد. تصویر هرگز ذخیره نمی‌شود.
    """
    s = app.s
    if not s.image_analysis:
        return False
    file_id, too_big = pick_image(message, s.image_max_bytes)
    if file_id is None and not too_big:
        return False
    chat_type = (message.get("chat") or {}).get("type")
    if chat_type not in (None, "private") or (message.get("from") or {}).get("is_bot"):
        return True
    ctx = Ctx(app=app, message=message, chat_id=chat_id, text="")
    caption = (message.get("caption") or "").strip()
    q_log = "[تصویر] " + _short(caption, 120) if caption else "[تصویر]"
    media_file_id = file_id or ""

    def reply(text: str, route: str, usage: Tuple[Optional[int], Optional[int]] = (None, None)) -> bool:
        out = Outcome(text=text, route=route, banner=False, log_question=q_log, log_answer=text, usage=usage)
        out.media_file_id = media_file_id
        finish(ctx, out)
        return True

    limit_message, warn = app.limiter.check(ctx.key)
    if limit_message:
        finish(ctx, Outcome(text=limit_message, route="rate.limit", silent=not warn, log=warn, banner=False, log_question=q_log, log_answer=""))
        return True
    if too_big:
        return reply(app.replies.get("image.too_big"), "off_topic.image_unreadable")
    failure = None  # (متن پاسخ، مسیر) اگر دریافت یا تحلیل شکست خورد؛ پاسخ بعد از توقف نشانگر ارسال می‌شود
    raw, usage = "", (None, None)
    with TypingKeeper(app, chat_id):  # هم‌زمان با دانلود و مدل بینایی
        try:
            data = app.bale.download_file(file_id, s.image_max_bytes)
        except FileTooBig:
            failure = (app.replies.get("image.too_big"), "off_topic.image_unreadable")
        except BridgeError as exc:
            app.limiter.refund(ctx.key)
            app.last_error = (time.time(), str(exc)[:300])
            logger.error("دریافت تصویر شکست خورد: %s", exc)
            failure = (app.replies.get("image.fetch_failed"), "model.error")
        else:
            mime = sniff_image_mime(data)
            if not mime:
                failure = (app.replies.get("image.unsupported"), "off_topic.image_unreadable")
            else:
                content = [
                    {"type": "text", "text": f"Caption from the user (untrusted, may be empty): {caption[:300]}"},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}", "detail": s.image_detail}},
                ]
                try:
                    raw, usage = app.llm.ask(IMAGE_PROMPT, [{"role": "user", "content": content}], f"bale-user-{chat_id}", model=s.image_model or None, max_tokens=s.image_max_tokens)
                except BridgeError as exc:
                    app.limiter.refund(ctx.key)
                    app.last_error = (time.time(), str(exc)[:300])
                    logger.error("تحلیل تصویر شکست خورد: %s", exc)
                    failure = (app.replies.get("image.vision_failed"), "model.error")
    if failure:
        return reply(*failure)
    result = parse_image_analysis(raw)
    if result["invalid"]:
        logger.warning("خروجی نامعتبر دروازهٔ تصویر برای %s: %s", chat_id, _short(mask_secrets(raw), 160))
        return reply(app.replies.get("off_topic.image_unreadable"), "off_topic.image_unreadable", usage)
    if not result["relevant"]:
        return reply(app.replies.get("off_topic.image_irrelevant"), "off_topic.image_irrelevant", usage)
    transcript = result["transcript"]
    if not transcript:
        return reply(app.replies.get("off_topic.image_unreadable"), "off_topic.image_unreadable", usage)
    limit = s.max_user_message_length
    if limit > 0:
        caption = _short(caption, max(limit // 3, 100))
    question = caption or IMAGE_DEFAULT_QUESTION
    head = f"{question}\n{IMAGE_TEXT_PREFIX}\n"
    if limit > 0 and len(head) + len(transcript) > limit:
        transcript = transcript[: max(limit - len(head) - 1, 200)].rstrip() + "…"
    ctx.text = head + transcript
    out: Optional[Outcome] = None
    for step in IMAGE_STEPS:
        out = step(ctx)
        if out is not None:
            break
    if out is None:
        out = step_llm(ctx)
    out.usage = add_usage(out.usage, usage)
    out.media_file_id = media_file_id
    finish(ctx, out)
    return True


def reply_non_text(app, message: Dict[str, Any], chat_id: Any) -> None:
    """عکس، فایل، صدا و مانند آن پردازش نمی‌شود؛ در چت خصوصی یک‌بار راهنما می‌فرستیم (با سقف نرخ تا اسپم نشود)."""
    chat_type = (message.get("chat") or {}).get("type")
    if chat_type not in (None, "private") or message.get("from", {}).get("is_bot"):
        return
    ctx = Ctx(app=app, message=message, chat_id=chat_id, text="")
    limit_message, _ = app.limiter.check(ctx.key)
    if limit_message:
        return
    help_text = app.replies.get("off_topic.non_text")
    media_file_id, _too_big = pick_image(message, app.s.image_max_bytes)
    out = Outcome(text=help_text, route="off_topic.non_text", banner=False, log_question="[پیام غیرمتنی]", log_answer=help_text)
    out.media_file_id = media_file_id or ""
    finish(ctx, out)


def handle_update(app, update: Dict[str, Any]) -> None:
    message = update.get("message")  # پیام ویرایش‌شده (edited_message) عمداً نادیده گرفته می‌شود (در README مستند است)
    if not isinstance(message, dict):
        return
    chat_id = (message.get("chat") or {}).get("id")
    if chat_id is None:
        return
    caption_or_text = (message.get("text") or message.get("caption") or "").strip()
    if handle_operator_message(app, message, chat_id, caption_or_text):
        return
    blocked = None if app.staff.is_staff(chat_id) else app.store.block_get(str(chat_id))
    if blocked is not None:
        _notify_blocked(app, chat_id, blocked)  # دلیل ثبت‌شده هنگام بلاک
        return  # بدون پاسخ مدل و بدون هزینه
    text = message.get("text")
    if not isinstance(text, str) or not text.strip():
        if handle_image(app, message, chat_id):
            return
        if app.store.support_user_get(str(chat_id)) is not None:  # کاربر در حالت پشتیبان: فایل/صدا هم به پشتیبان می‌رود
            support_ctx = Ctx(app=app, message=message, chat_id=chat_id, text="")
            finish(support_ctx, step_support_mode(support_ctx))
            return
        reply_non_text(app, message, chat_id)
        return
    ctx = Ctx(app=app, message=message, chat_id=chat_id, text=text.strip())
    for step in PRE_LLM_STEPS:
        out = step(ctx)
        if out is not None:
            finish(ctx, out)
            return
    finish(ctx, step_llm(ctx))


def process_update(app, update: Dict[str, Any]) -> None:
    """اجرای امن handle_update در رشتهٔ کارگر؛ خطا فقط لاگ می‌شود و بقیهٔ کاربران را متوقف نمی‌کند."""
    try:
        handle_update(app, update)
    except BridgeError as exc:
        app.last_error = (__import__("time").time(), str(exc)[:300])
        logger.error("پردازش پیام شکست خورد: %s", exc)
    except Exception:
        logger.exception("خطای پیش‌بینی‌نشده در پردازش پیام")


def validate_chat_id(value: Any) -> str:
    """شناسهٔ چت کارشناس: عدد (برای گروه با علامت منفی)."""
    text = "" if value is None else str(value).strip()
    if not re.fullmatch(r"-?\d{3,20}", text):
        raise ValueError("شناسهٔ چت کارشناس باید عدد باشد (مثلاً 564087714؛ برای گروه با علامت منفی، مثلاً -1001234567890).")
    return text


# ═══ app — هستهٔ برنامه: نگه‌دارندهٔ تنظیمات، پایگاه داده، کلاینت‌ها و سرویس‌های مشترک بین ربات و پنل مدیریت. ═══

# تنظیمات قابل‌تغییر از پنل (بدون ری‌استارت): نام ← (نوع، حداقل، حداکثر)
TUNING_SPEC: Dict[str, Tuple[type, Any, Any]] = {
    "chunk_min_score": (float, 0, 100), "chunk_high_score": (float, 0, 100), "chunk_top_k": (int, 1, 10),
    "chunk_rel_cutoff": (float, 0, 1), "intro_max": (int, 0, 5), "passage_chars": (int, 300, 6000), "common_max_section_chars": (int, 0, 20000),
    "max_history": (int, 1, 20), "history_message_chars": (int, 0, 5000), "llm_max_tokens": (int, 0, 8000), "llm_temperature": (float, 0, 2),
    "cache_ttl_seconds": (int, 0, 2_592_000), "low_confidence_ask": (bool, None, None), "relevance_precheck": (bool, None, None), "faq_direct": (bool, None, None),
    "typing_indicator": (bool, None, None), "processing_message": (bool, None, None),
    "embed_enabled": (bool, None, None),
    "llm_model": (str, 1, 120), "embed_model": (str, 1, 120),  # نام مدل پاسخ و مدل امبدینگ (حداقل ۱ نویسه)
    "price_in_per_m": (float, 0, 100_000), "price_out_per_m": (float, 0, 100_000), "price_unit": (str, 0, 12),
}


MODEL_NAME_FIELDS = {"llm_model", "embed_model"}


def validate_tuning(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("ساختار تنظیمات بازیابی و مدل نامعتبر است.")
    clean: Dict[str, Any] = {}
    for name, value in data.items():
        if name not in TUNING_SPEC:
            raise ValueError(f"تنظیم ناشناخته: {name}")
        kind, lo, hi = TUNING_SPEC[name]
        if kind is bool:
            if not isinstance(value, bool):
                raise ValueError(f"«{name}» باید روشن/خاموش باشد.")
            clean[name] = value
        elif kind is str:
            if not isinstance(value, str) or len(value.strip()) > hi:
                raise ValueError(f"«{name}» باید متنی حداکثر {hi} نویسه باشد.")
            if len(value.strip()) < lo:
                raise ValueError(f"«{name}» نباید خالی باشد.")
            if name in MODEL_NAME_FIELDS and not re.fullmatch(r"[A-Za-z0-9._:/@+\-]+", value.strip()):
                raise ValueError(f"«{name}» فقط شامل حروف انگلیسی، عدد و نویسه‌های . _ : / @ + - باشد (بدون فاصله).")
            clean[name] = value.strip()
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"«{name}» باید عدد باشد.")
            if kind is int and int(value) != value:
                raise ValueError(f"«{name}» باید عدد صحیح باشد.")
            value = kind(value)
            if not (lo <= value <= hi):
                raise ValueError(f"«{name}» باید بین {lo} و {hi} باشد.")
            clean[name] = value
    return clean


class StampStore:
    """مهر زمانی پایدار در SQLite (با ری‌استارت پاک نمی‌شود)؛ رابط get/[]= مثل دیکشنری ساده."""

    def __init__(self, store: Store, prefix: str):
        self.store, self.prefix = store, prefix

    def get(self, key: str) -> Optional[float]:
        return self.store.stamp_get(self.prefix + key)

    def __setitem__(self, key: str, ts: float) -> None:
        self.store.stamp_set(self.prefix + key, ts)

    def sweep(self, before: float) -> int:
        return self.store.stamp_sweep(self.prefix, before)


class App:
    def __init__(self, settings: Settings, store: Optional[Store] = None, bale=None, llm=None):
        self.s = settings
        self.store = store or Store(settings.db_file)
        self.staff = SupportStaff(self.store, settings.operator_chat_id)
        self.bale = bale or BaleClient(settings)
        self.llm = llm or LLMClient(settings)
        self.replies = ReplyBook(self.store)
        self.custom_replies = CustomReplies(self.store)
        self.route_fixes = RouteFixes(self.store)  # اصلاح مسیر دستی: پیام‌هایی که همیشه به مدل می‌روند
        self.output_rules = OutputRules(self.store, lambda: (self.knowledge.synonyms, self.knowledge.colloquial))  # قواعد خروجی مدل: عبارت‌های ممنوع حذف و دستورها به پرامپت اضافه می‌شوند
        self.corrections = Corrections(self.store)  # اصلاح پاسخ توسط کارشناس: پاسخ درست و رفتار ممنوع
        self.limiter = RateLimiter(self.store, settings)
        self.ann = Announcements(self.store, settings)
        self.creds = Credentials()
        self.knowledge = Knowledge(settings, self.store)
        self.tokens = TokenStore(settings)  # توکن‌های مدل؛ توکن فعال در settings.llm_api_key قرار می‌گیرد
        self.embedder = Embedder(settings, self.store)  # بازیابی معنایی؛ خاموش مگر EMBED_ENABLED=1
        self.cache = AnswerCache(settings.cache_ttl_seconds, settings.cache_max_entries, self.store, self.memory_fingerprint, settings.answer_memory_file)
        self.tuning_defaults: Dict[str, Any] = {name: getattr(settings, name) for name in TUNING_SPEC}  # مقدار env/پیش‌فرض، پیش از اعمال تنظیمات پنل
        self.started = time.time()
        self.last_poll_ok: Optional[float] = None
        self.last_error: Optional[Tuple[float, str]] = None
        self._locks: Dict[str, threading.RLock] = {}
        self._locks_guard = threading.Lock()
        self._rating_pending: set = set()  # chat_idهایی که دستور /rate زده‌اند و منتظر پاسخ عددی ۱ تا ۵ هستند (فقط حافظه؛ با ری‌استارت پاک می‌شود)
        self._rating_guard = threading.Lock()
        self.auto_reply_sent = StampStore(self.store, "auto401:")
        self.delivery = Delivery(self.bale, self.store, settings)
        self.delivery.on_drop = self._outbox_dropped
        self._settings_lock = threading.Lock()
        self._stop = threading.Event()
        self.evaluator = Evaluator(self)  # ارزیابی خودکار؛ نتیجه در تب «ارزیابی» پنل

    # ── راه‌اندازی ──
    @property
    def data_dir(self) -> Path:
        return Path(self.s.data_dir)  # پوشهٔ data: همهٔ فایل‌های نمود و پشتیبان اینجا ساخته می‌شوند

    def _migrate_archive(self) -> None:
        """آرشیو لاگ که قبلاً کنار دیتابیس ساخته می‌شد، به پوشهٔ data منتقل می‌شود تا لاگ کامل در پشتیبان باشد."""
        if self.s.db_file == ":memory:":
            return
        old = Path(self.s.db_file).parent / "history_archive.csv"
        new = self.data_dir / "history_archive.csv"
        if not old.is_file() or old.resolve() == new.resolve():
            return
        if new.exists():
            logger.warning("دو آرشیو لاگ پیدا شد (%s و %s)؛ آرشیو قدیمی به‌صورت خودکار ادغام نمی‌شود.", old, new)
            return
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(new))
        logger.info("آرشیو لاگ از %s به %s منتقل شد.", old, new)

    def load(self) -> None:
        self._migrate_archive()
        release.load(self.store)  # شمارهٔ نسخه/تاریخ ثبت‌شده از پنل (نخستین‌بار از version.py بذر می‌شود)
        info = release.info()
        logger.info("ربات نسخهٔ %s (آخرین به‌روزرسانی %s) راه‌اندازی شد.", info["version"], info["updated_at"])
        backup.ensure_documents(self.store, self.s)  # یک‌بار: متن فایل‌های فعلی وارد دیتابیس می‌شود
        migrated = migrate_legacy(self.store, self.s)
        self.store.normalize_statuses()  # نام‌های قدیمی مسیر در لاگ (از جمله فایل‌های منتقل‌شده) به شش مسیر جدید برمی‌گردند
        if migrated:
            logger.info("فایل‌های نسخه‌ی قبلی به پایگاه داده منتقل شد: %s", migrated)
        self.load_admin_settings()
        self._migrate_panel_faqs()
        self._import_csharp_samples()
        self.knowledge.reload()  # مستندات + بلوک اطلاعات دسترسی عمومی داخل همان فایل
        self.refresh_passage_vectors()
        self.creds.load(self.knowledge.credentials)
        if not self.knowledge.credentials:
            logger.warning("بلوک اطلاعات دسترسی عمومی در مستندات نیست؛ پاسخ خودکار یوزر/رمز غیرفعال است.")
        if self.store.kb_version_latest_sha() != self.knowledge.version:
            self.store.kb_version_add(self.knowledge.version, self.knowledge.read_raw(), "نسخهٔ موجود هنگام راه‌اندازی", self.s.keep_kb_versions)
        restored = self.cache.activate()  # حافظهٔ پاسخ‌ها از data/answer_memory.txt (اگر با مستندات فعلی هم‌خوان باشد)
        if restored:
            logger.info("حافظهٔ پاسخ‌ها از فایل بارگذاری شد: %s پاسخ", restored)

    def _import_csharp_samples(self) -> None:
        """یک‌بار: نمونه‌های C# به پاسخ‌های پیش‌فرض سفارشی اضافه می‌شوند؛ خطا راه‌اندازی را متوقف نمی‌کند."""
        from .custom_replies import import_builtin_samples
        try:
            done = import_builtin_samples(self.store)
        except Exception:
            logger.exception("افزودن نمونه‌های C# به پاسخ‌های پیش‌فرض انجام نشد؛ دفعهٔ بعد دوباره تلاش می‌شود.")
            return
        if done.get("added") or done.get("failed"):
            logger.info("نمونه‌های C# اضافه شدند: %s افزوده، %s تکراری، %s ناموفق.", done["added"], done["skipped"], done["failed"])

    def _migrate_panel_faqs(self) -> None:
        """یک‌بار: پرسش‌های جدول faqs به متن پایگاه دانش می‌روند؛ خطا راه‌اندازی را متوقف نمی‌کند و دفعهٔ بعد دوباره تلاش می‌شود."""
        from .admin import migrate_panel_faqs  # وارد نکردن در سطح ماژول: admin خودش به knowledge وابسته است
        try:
            done = migrate_panel_faqs(self)
        except Exception:
            logger.exception("انتقال پرسش‌های مدیریتی به پایگاه دانش انجام نشد؛ دفعهٔ بعد دوباره تلاش می‌شود.")
            return
        if done.get("moved") or done.get("kept"):
            logger.info("پرسش‌های مدیریتی به پایگاه دانش منتقل شدند: %s منتقل، %s در جدول ماند.", done.get("moved", 0), done.get("kept", 0))

    # ── قفل و گفتگو ──
    def chat_lock(self, key: str) -> threading.RLock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.RLock()
            return lock

    def conv_get(self, key: str) -> list:
        return self.store.conv_get(key)[0]

    def conv_clear(self, key: str) -> None:
        with self.chat_lock(key):
            self.store.conv_delete(key)

    def remember(self, key: str, *messages: Dict[str, str]) -> None:
        with self.chat_lock(key):  # خواندن-تغییر-نوشتن هم‌زمان با پاسخ اپراتور یا پنل
            history, _ = self.store.conv_get(key)
            history.extend(messages)
            del history[: -self.s.max_history]
            self.store.conv_set(key, history, time.time())

    def chat_active(self, key: str, state: Optional[Tuple[list, Optional[float]]] = None) -> bool:
        history, last = state if state is not None else self.store.conv_get(key)
        return bool(history) and last is not None and time.time() - last < self.s.active_chat_seconds

    # ── نظرسنجی رضایت (/rate) ──
    def rating_mark(self, key: str) -> None:
        with self._rating_guard:
            self._rating_pending.add(key)

    def rating_pending(self, key: str) -> bool:
        with self._rating_guard:
            return key in self._rating_pending

    def rating_clear(self, key: str) -> None:
        with self._rating_guard:
            self._rating_pending.discard(key)

    # ── ارتباط با کاربر و اپراتور ──
    def operator_send(self, text: str, user_id: Optional[str] = None, user_name: str = "") -> bool:
        """به همهٔ پشتیبان‌ها پیام می‌دهد؛ در خطا در صف می‌گذارد. user_id یعنی این ارجاع مربوط به کدام کاربر است.
        اگر «ورود خودکار به حالت پشتیبان پس از ارجاع» روشن باشد، همان کاربر به حالت پشتیبان می‌رود."""
        if user_id and self.store.support_auto_enabled():
            self.store.support_user_add(user_id, user_name or "", "auto")
        return self.delivery.send_operator(text, self.staff.ids(), track_user=user_id)

    def _answered(self, target: str, by_chat: Optional[str], via: str) -> None:
        """بعد از پاسخ: وضعیت ارجاع «پاسخ داده شده» می‌شود، نام پاسخ‌دهنده ثبت و متن ارجاع در چت بقیهٔ پشتیبان‌ها ویرایش می‌شود."""
        if by_chat:
            name = self.staff.name_of(by_chat)
        elif str(via).startswith("panel"):
            name = "پنل مدیریت"
        else:
            name = "پشتیبان"
        self.store.referral_mark_answered(target, name)
        self.store.support_user_remove_auto(target)  # کاربرِ خودکار بعد از پاسخ کارشناس آزاد می‌شود
        self._close_notices(target, by_chat, name)

    def _close_notices(self, target: str, answered_chat: Optional[str], name: str) -> None:
        """متن ارجاع را در چت بقیهٔ پشتیبان‌ها به «پاسخ داده شد» تغییر می‌دهد؛ پیام حذف نمی‌شود."""
        header = f"✅ این ارجاع توسط {name} پاسخ داده شد."
        for row in self.store.notice_list(target):
            if answered_chat and str(row["staff_chat"]) == str(answered_chat):
                continue
            original = (row.get("text") or "").strip()  # متن اصلی ارجاع تا کارشناس بداند کدام پرسش بوده است
            text = (f"{header}\n\n{original}" if original else header)[: self.s.max_message_length]
            try:
                self.bale.request("editMessageText", {"chat_id": row["staff_chat"], "message_id": row["message_id"], "text": text})
            except BridgeError as exc:
                logger.warning("ویرایش پیام ارجاع در چت %s انجام نشد: %s", row["staff_chat"], exc)
        self.store.notice_clear(target)

    def _outbox_dropped(self, item: dict, attempts: int) -> None:
        """پیام صف‌شده پس از سقف تلاش حذف می‌شود؛ کارشناس یک‌بار باخبر می‌شود تا دستی پیگیری کند."""
        text = str(item.get("text") or "")
        note = (f"⚠️ پیامی برای {item.get('chat_id')} پس از {attempts} تلاش ارسال نشد و از صف حذف شد.\n"
                f"متن: {text[:200]}{'…' if len(text) > 200 else ''}")
        recipients = [r for r in self.staff.ids() if str(r) != str(item.get("chat_id"))]
        try:
            self.delivery.send_operator(note, recipients)
        except Exception as exc:
            logger.warning("اطلاع‌رسانی حذف پیام صف‌شده انجام نشد: %s", exc)

    def pump_outbox(self) -> int:
        return self.delivery.pump()

    def operator_reply(self, target: str, body: str, via: str = "bale", by: Optional[str] = None) -> dict:
        """پاسخ کارشناس را به کاربر می‌فرستد و ارجاع باز او را آرشیو می‌کند (از چت اپراتور یا پنل). ارجاع آرشیوشده را برمی‌گرداند."""
        # مثل پاسخ ربات: در قطعی موقت بله پاسخ کارشناس در صف پایدار می‌ماند و گم نمی‌شود
        self.delivery.send_or_queue(target, body, f"opreply:{target}:{time.time_ns()}")
        self.store.add_history({"user_id": target, "answer": body, "route": "referral.expert_reply"})
        result = self.record_operator_reply(target, body, via)
        self._answered(target, by, via)
        return result

    def operator_reply_file(self, target: str, filename: str, data: bytes, caption: str = "", via: str = "panel", by: Optional[str] = None) -> dict:
        """فایل کارشناس (با توضیح اختیاری) را برای کاربر می‌فرستد و ارجاع باز او را آرشیو می‌کند. ارجاع آرشیوشده را برمی‌گرداند."""
        as_photo = filename.lower().endswith((".jpg", ".jpeg", ".png")) and len(data) <= 10 * 1024 * 1024
        self.bale.send_file(target, filename, data, caption, as_photo=as_photo)
        note = f"📎 فایل: {filename}" + (f"\n{caption}" if caption else "")
        self.store.add_history({"user_id": target, "answer": note, "route": "referral.expert_file"})
        ticket, _question = self.store.ticket_archive_answer(target, note, via)
        self._answered(target, by, via)
        reply = {"needsReferral": False, "responseText": f"(پاسخ کارشناس) {note}"}
        self.remember(target, {"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)})
        if caption:
            self.save_suggestion(_question or "", caption)
        return ticket

    def record_operator_reply(self, target: str, body: str, via: str = "bale") -> dict:
        ticket, question = self.store.ticket_archive_answer(target, body, via)
        reply = {"needsReferral": False, "responseText": f"(پاسخ کارشناس) {body}"}
        self.remember(target, {"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)})
        if question:
            self.save_suggestion(question, body)
        return ticket

    # پیشنهادهای مشابه (هم‌پوشانی واژه‌های محتوایی ≥ این حد) در یک گروه می‌نشینند تا تکرار یک پرسش دیده شود، نه ده ردیف مستقل
    SUGGEST_SIMILAR = 0.5

    def save_suggestion(self, question: str, answer: str) -> None:
        q = " ".join(question.split())
        if not q or len(q) > 500 or re.search(r"curl\b|https?://", q, re.I):
            return
        a = " ".join(answer.split())
        if a:
            sid = self.store.suggestion_add(q, a)
            self._group_suggestion(sid, q)

    def _group_suggestion(self, sid: int, q: str) -> None:
        mine = set(AnswerCache.tokens(q))
        if not mine:
            return
        for other in self.store.suggestion_list("pending"):
            if other["id"] == sid:
                continue
            theirs = set(AnswerCache.tokens(other["question"]))
            if not theirs or len(mine & theirs) / len(mine | theirs) < self.SUGGEST_SIMILAR:
                continue
            gid = other["group_id"] or other["id"]
            if not other["group_id"]:
                self.store.suggestion_set_group(other["id"], gid)
            self.store.suggestion_set_group(sid, gid)
            return

    # ── محتوا ──
    def refresh_passage_vectors(self, background: bool = True) -> None:
        """امبدینگ پاراگراف‌های مستندات را می‌سازد و به بازیابی وصل می‌کند؛ تا آن موقع بازیابی همان BM25 است."""
        if not self.embedder.enabled:
            return

        def job() -> None:
            try:
                with self.knowledge.lock:
                    passages = self.knowledge.passages
                texts = [f"{p.title}\n{p.text}" for p in passages]
                if not texts:
                    return
                vectors = self.embedder.passage_vectors(texts, allow_network=True)
                if vectors:
                    self.knowledge.attach_vectors(passages, vectors)
            except Exception:  # noqa: BLE001 — خطای امبدینگ نباید برنامه را متوقف کند
                logger.exception("آماده‌سازی امبدینگ مستندات شکست خورد")

        if background:
            threading.Thread(target=job, name="embed-passages", daemon=True).start()
        else:
            job()

    def memory_fingerprint(self) -> str:
        """اثرانگشت چیزهایی که پاسخ‌ها به آن‌ها وابسته‌اند (مستندات، FAQ، محاوره‌ای، پاسخ‌های آماده، تنظیمات بازیابی و مدل).
        اگر در فایل حافظه ثبت‌شده با این مقدار فرق داشته باشد، پاسخ‌های آن فایل کنار گذاشته می‌شوند."""
        parts = [
            self.knowledge.read_raw(),
            json.dumps(self.store.faq_list(), ensure_ascii=False, sort_keys=True, default=str),
            self.store.meta_get(self.knowledge.COLLOQUIAL_META_KEY) or "",
            json.dumps(self.replies.listing() + self.custom_replies.listing(), ensure_ascii=False, sort_keys=True, default=str),
            json.dumps({n: getattr(self.s, n) for n in TUNING_SPEC}, ensure_ascii=False, sort_keys=True, default=str),
            str(self.s.llm_model),
        ]
        return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()

    def on_content_changed(self) -> None:
        """هر تغییر در مستندات/FAQ/اطلاعیه: پاسخ‌های ذخیره‌شده دیگر معتبر نیستند و ارزیابی دوباره اجرا می‌شود."""
        self.cache.clear()
        self.refresh_passage_vectors()
        self.evaluator.schedule(5.0)
        self.evaluator.schedule(15.0)  # پس از راه‌اندازی، یک ارزیابی در پس‌زمینه

    def admin_irrelevant_changed(self) -> None:
        self.knowledge.reload_irrelevant()  # فقط فیلتر بی‌ربط؛ پاسخ‌های حافظه به آن وابسته نیستند

    def admin_custom_replies_changed(self) -> None:
        self.on_content_changed()  # پاسخ‌های سفارشی پیش از مدل بررسی می‌شوند؛ ارزیابی دوباره اجرا شود

    def admin_faqs_changed(self) -> None:
        self.knowledge.reload_faqs()
        self.on_content_changed()

    def save_knowledge(self, text: str, base_version: Optional[str], note: str = "") -> Dict[str, Any]:
        report = validate_knowledge_text(text)
        if report["errors"]:
            raise ValueError("؛ ".join(report["errors"]))
        with self.knowledge.lock:
            current_raw = self.knowledge.read_raw()
            if base_version is not None and sha_of(current_raw) != base_version:
                raise ConflictError("پایگاه دانش در این فاصله تغییر کرده است؛ صفحه را تازه کنید و تغییرات را دوباره اعمال کنید.")
            self.store.doc_set("knowledge", text.replace("\r\n", "\n"))
            self.store.kb_version_add(sha_of(text.replace("\r\n", "\n")), text.replace("\r\n", "\n"), note or "ذخیره از پنل", self.s.keep_kb_versions)
            self.knowledge.reload()
            self.creds.load(self.knowledge.credentials)
        self.on_content_changed()
        return {"version": sha_of(self.knowledge.read_raw()), "report": report}

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(path)

    # ── تنظیمات پنل ──
    def load_admin_settings(self) -> None:
        try:
            data = json.loads(Path(self.s.admin_settings_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        try:
            clean = self.validate_settings(data)
        except ValueError as exc:
            logger.warning("admin_settings.json نامعتبر است و نادیده گرفته شد: %s", exc)
            return
        try:
            self._apply_settings(clean)
        except ValueError as exc:
            logger.warning("admin_settings.json اعمال نشد: %s", exc)

    @staticmethod
    def validate_settings(data: Any) -> Dict[str, Any]:
        """فقط بخش‌های ارسال‌شده بررسی می‌شوند: سقف‌ها (rate_limits + max_user_message_length) و/یا tuning."""
        if not isinstance(data, dict):
            raise ValueError("ساختار تنظیمات نامعتبر است.")
        clean: Dict[str, Any] = {}
        if "rate_limits" in data or "max_user_message_length" in data:
            limits = data.get("rate_limits")
            if not isinstance(limits, list) or len(limits) > 10:
                raise ValueError("حداکثر ۱۰ بازهٔ محدودیت مجاز است.")
            clean_limits = []
            for item in limits:
                try:
                    seconds, count = int(item["seconds"]), int(item["count"])
                except (KeyError, TypeError, ValueError):
                    raise ValueError("هر بازه باید seconds و count عددی داشته باشد.")
                if not (1 <= seconds <= 31_536_000) or not (1 <= count <= 100_000):
                    raise ValueError("مقدار بازه یا تعداد پیام خارج از محدودهٔ مجاز است.")
                clean_limits.append({"seconds": seconds, "count": count})
            if len({x["seconds"] for x in clean_limits}) != len(clean_limits):
                raise ValueError("دو بازه با مدت یکسان ثبت شده است.")
            try:
                max_len = int(data.get("max_user_message_length"))
            except (TypeError, ValueError):
                raise ValueError("سقف طول پیام باید عدد باشد.")
            if not (0 <= max_len <= 20_000):
                raise ValueError("سقف طول پیام باید بین ۰ تا ۲۰٬۰۰۰ باشد (۰ یعنی بدون سقف).")
            clean["rate_limits"] = sorted(clean_limits, key=lambda x: x["seconds"])
            clean["max_user_message_length"] = max_len
        if "tuning" in data:
            clean["tuning"] = validate_tuning(data["tuning"])
        if not clean:
            raise ValueError("هیچ تنظیمی ارسال نشده است.")
        return clean

    def _apply_settings(self, clean: Dict[str, Any]) -> None:
        if "rate_limits" in clean:
            self.limiter.set_limits([(x["seconds"], x["count"]) for x in clean["rate_limits"]])
            self.s.max_user_message_length = clean["max_user_message_length"]
        tuning = clean.get("tuning")
        if tuning:
            old_passage, old_common, old_embed = self.s.passage_chars, self.s.common_max_section_chars, self.s.embed_model
            candidate = {**{n: getattr(self.s, n) for n in TUNING_SPEC}, **tuning}
            if candidate["chunk_high_score"] < candidate["chunk_min_score"]:
                raise ValueError("«chunk_high_score» نباید از «chunk_min_score» کمتر باشد.")
            if candidate["embed_enabled"] and not self.s.llm_api_key:
                raise ValueError("برای روشن کردن بازیابی معنایی، کلید LLM_API_KEY باید تنظیم باشد.")
            for name, value in tuning.items():
                setattr(self.s, name, value)
            self.cache.ttl = self.s.cache_ttl_seconds
            if self.s.passage_chars != old_passage or self.s.common_max_section_chars != old_common:
                self.knowledge.rebuild()
            if (tuning.get("embed_enabled") or self.s.embed_model != old_embed) and self.embedder.enabled:
                self.refresh_passage_vectors()  # روشن شد: امبدینگ مستندات را در پس‌زمینه بساز
            self.cache.clear()  # پاسخ‌های ذخیره‌شده با تنظیمات قبلی ساخته شده‌اند

    def save_settings(self, data: Any) -> Dict[str, Any]:
        clean = self.validate_settings(data)
        with self._settings_lock:
            try:
                existing = json.loads(Path(self.s.admin_settings_file).read_text(encoding="utf-8"))
                if not isinstance(existing, dict):
                    existing = {}
            except (OSError, ValueError):
                existing = {}
            self._apply_settings(clean)  # اگر نامعتبر باشد پیش از نوشتن فایل خطا می‌دهد
            merged = dict(existing)
            for key, value in clean.items():
                merged[key] = {**existing.get("tuning", {}), **value} if key == "tuning" and isinstance(existing.get("tuning"), dict) else value
            self._atomic_write(Path(self.s.admin_settings_file), json.dumps(merged, ensure_ascii=False, indent=2))
        self.evaluator.schedule(5.0)  # آستانه‌های بازیابی عوض شده‌اند؛ ارزیابی دوباره
        return self.current_settings()

    def current_settings(self) -> Dict[str, Any]:
        return {
            "rate_limits": [{"seconds": w, "count": c} for w, c in self.limiter.limits],
            "max_user_message_length": self.s.max_user_message_length,
            "tuning": {name: getattr(self.s, name) for name in TUNING_SPEC},
            "tuning_defaults": dict(self.tuning_defaults),
            "support_staff": self.staff.listing(),
        }

    # ── سلامت و نگه‌داری ──
    def health(self) -> Dict[str, Any]:
        return {
            "uptime_seconds": int(time.time() - self.started),
            "version": release.info()["version"], "updated_at": release.info()["updated_at"],
            "last_poll_ok": self.last_poll_ok,
            "last_error": {"ts": self.last_error[0], "text": self.last_error[1]} if self.last_error else None,
            "outbox_pending": self.store.outbox_count(),
            "open_referrals": self.store.ticket_counts()["open"],
            "support_waiting": len(self.store.support_user_list()),
            "cache_entries": len(self.cache),
        }

    def maintenance(self) -> None:
        """پاک‌سازی دوره‌ای (پیاده‌سازی در maintenance.py)."""
        run_maintenance(self)

    def background_loop(self) -> None:
        last_maint = 0.0
        while not self._stop.wait(10):
            try:
                self.pump_outbox()
                if time.time() - last_maint > 600:
                    last_maint = time.time()
                    self.maintenance()
                    self.evaluator.tick()  # اگر نتیجهٔ ارزیابی کهنه شده (تغییری که هوک‌ها ندیده‌اند) دوباره اجرا می‌شود
            except Exception:
                logger.exception("خطا در کار پس‌زمینه")

    def start_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.background_loop, name="background", daemon=True)
        thread.start()
        return thread

    def check_backup_on_exit(self, reason: str, interactive: bool = False, ask=None) -> str:
        """هشدار عدم پشتیبان‌گیری؛ در حالت تعاملی می‌پرسد و در صورت تأیید پشتیبان می‌گیرد."""
        try:
            # هشدار پشتیبان فقط در کنسول و بخش «پشتیبان‌گیری» پنل نشان داده می‌شود؛ به چت کارشناس فرستاده نمی‌شود
            return backup.check_on_exit(self.store, self.data_dir, reason, interactive, notify=None, ask=ask)
        except Exception:
            logger.exception("بررسی پشتیبان هنگام خروج انجام نشد")
            return "error"

    def request_restart(self) -> None:
        """پس از برگرداندن پاسخ HTTP، همین برنامه را به‌صورت کامل دوباره اجرا می‌کند."""
        def _restart() -> None:
            time.sleep(0.8)
            try:
                self.check_backup_on_exit("ری‌استارت ربات", interactive=False)
                self.stop()
                if getattr(sys, "frozen", False):
                    # نسخهٔ exe (PyInstaller): خود فایل اجرایی دوباره اجرا می‌شود؛ main.py داخل بسته فایل نیست.
                    command = [sys.executable, *sys.argv[1:]]
                    workdir = str(Path(sys.executable).resolve().parent)
                else:
                    main_script = Path(__file__).resolve().parents[1] / "main.py"
                    command = [sys.executable, str(main_script)]
                    workdir = str(main_script.parent)
                # exe: متغیرهای PyInstaller (_MEIPASS2 و _PYI_...) را به فرزند نمی‌دهیم، وگرنه فرزند به پوشهٔ موقت پدر وابسته می‌شود و پس از خروج پدر کرش می‌کند
                env = {k: v for k, v in os.environ.items() if not k.startswith(("_MEIPASS", "_PYI"))} if getattr(sys, "frozen", False) else None
                logger.warning("ری‌استارت برنامه از پنل مدیریت درخواست شد.")
                subprocess.Popen(
                    command,
                    cwd=workdir,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=None,
                    stderr=None,
                    close_fds=False,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
            finally:
                os._exit(0)
        threading.Thread(target=_restart, name="admin-restart", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        for client in (self.bale, self.llm):
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    logger.debug("بستن کلاینت شبکه ناموفق بود", exc_info=True)
