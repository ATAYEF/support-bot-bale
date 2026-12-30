"""پنل مدیریت محلی: API و سرور HTTP."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple
import base64
import binascii
import csv
import difflib
import io
import zipfile
import xml.etree.ElementTree as ET
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hmac
import json
import logging
import hashlib
import secrets
import ssl
import threading
import os
from html import escape as html_escape
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, quote, urlsplit

from .cache import AnswerCache
from .access import AdminAccess
from .config import is_loopback_host, resolve_path
from .preview import preview_route
from .evaluation import ACCEPTED_LIMIT, accepted_add, accepted_delete, accepted_list
from .route_fixes import FIXES_LIMIT
from .util import normalize, validate_colloquial
from .util import QUESTION_WORDS, content_tokens
from collections import Counter
from .replies import REPLIES
from .staff import STAFF_LIMIT
from . import release
from . import updater
from .util import is_valid_jalali, jalali_to_gregorian
from .routes import GROUP_OF_CATEGORY, ROUTES, SIX_STATUSES, STATUS_FAQ, STATUS_MODEL, codes_for_category, label, tone_of
from .syslog import LIMIT as SYSLOG_LIMIT, RING as SYSLOG
from .knowledge import (SUPPLEMENT_TITLE, alias_owner as _alias_owner, alias_rows as _alias_rows, estimate_tokens, index_table_bounds, indexed_service_names, same_service, sha_of, validate_knowledge_text)
from .image import sniff_image_mime
from .store import (HISTORY_COLUMNS)
from .util import (
    BridgeError,
    ConflictError,
    HELP_TEXT,
    IRRELEVANT_DEFAULT_PHRASES,
    IRRELEVANT_REPLY_KEY,
    IRRELEVANT_REPLY_MAX,
    IRRELEVANT_SEPARATORS,
    format_jalali,
    is_valid_jalali,
    jalali_to_gregorian,
    mask_secrets,
    phrase_compact,
    phrase_key,
    split_text,
)

logger = logging.getLogger("support-bot.admin")


# ═══ admin_api — منطق APIهای پنل مدیریت (بدون وابستگی به HTTP)؛ جدول مسیرها در انتها ساخته می‌شود. ═══
class HTTPError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class RawResponse:
    body: bytes
    content_type: str
    filename: str = ""


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _text(data: Any, field: str, maxlen: int, required: bool = True) -> str:
    value = data.get(field) if isinstance(data, dict) else None
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"«{field}» باید متن باشد.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"«{field}» نباید خالی باشد.")
    if len(value) > maxlen:
        raise ValueError(f"«{field}» بیشتر از {maxlen} کاراکتر است.")
    return value


def _str_list(data: Any, field: str, max_items: int, max_len: int) -> List[str]:
    raw = data.get(field) if isinstance(data, dict) else None
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > max_items:
        raise ValueError(f"«{field}» باید فهرستی حداکثر با {max_items} مورد باشد.")
    out = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"موارد «{field}» باید متن باشند.")
        item = item.strip()
        if item:
            if len(item) > max_len:
                raise ValueError(f"هر مورد «{field}» حداکثر {max_len} کاراکتر است.")
            out.append(item)
    return list(dict.fromkeys(out))


def _status_group(status: str) -> str:
    base = status.split(" | ")[0]
    if base in GROUP_OF_CATEGORY:  # دستهٔ فعلی (از کد مسیر یا پیشوند وضعیت)
        return GROUP_OF_CATEGORY[base]
    for prefix, group in (
        # شش مسیر اصلی (نام‌های فعلی) + نام‌های قدیمیِ ردیف‌های لاگ پیش از تغییر
        ("پاسخ از FAQ", "faq"), ("پاسخ مستقیم", "faq"),
        ("پاسخ از حافظه", "cache"),
        ("پاسخ از مدل", "model"), ("پاسخ داده شد", "model"),
        ("ارجاع به کارشناس", "referral"), ("در انتظار کارشناس", "referral"),
        ("بی‌ربط", "filtered"),
        ("محدودیت نرخ", "rate"),
    ):
        if base.startswith(prefix):
            return group
    return "other"


def _kb_faq_blocks(lines: List[str]) -> List[Tuple[int, int, str, str]]:
    """بلوک‌های «پرسش متداول: … / پاسخ: … / - …» در متن پایگاه دانش؛ همان قالبی که KnowledgeBase.reload_faqs می‌خواند.
    خروجی: (خط شروع، خط پایان [غیرشامل]، پرسش، پاسخ)."""
    blocks: List[Tuple[int, int, str, str]] = []
    i = 0
    while i < len(lines):
        m = re.match(r"^پرسش متداول:\s*(.+)$", lines[i])
        if not (m and i + 1 < len(lines) and lines[i + 1].startswith("پاسخ:")):
            i += 1
            continue
        answer = [lines[i + 1][len("پاسخ:"):].strip()]
        j = i + 2
        while j < len(lines) and lines[j].lstrip().startswith("- "):
            answer.append(lines[j].strip())
            j += 1
        blocks.append((i, j, m.group(1).strip(), "\n".join(a for a in answer if a)))
        i = j
    return blocks


def _kb_faq_lines(question: str, answer: str) -> List[str]:
    """خط اول پاسخ بعد از «پاسخ:» می‌آید و بقیه با «- » شروع می‌شوند، وگرنه قالب برای پایگاه دانش شناخته نمی‌شود."""
    parts = [ln.strip() for ln in answer.splitlines() if ln.strip()]
    if not parts:
        raise ValueError("«answer» نباید خالی باشد.")
    return [f"پرسش متداول: {question}", f"پاسخ: {parts[0]}"] + [ln if ln.startswith("- ") else "- " + ln for ln in parts[1:]]


_ALIAS_SUGGEST_SYSTEM = (
    "تو دستیار پشتیبانی یک سامانه‌ی تجارت الکترونیک هستی. برای پرسشی که به تو داده می‌شود، شش جمله‌ی کوتاه و متفاوت "
    "به فارسی بنویس که کاربران واقعی ممکن است به‌جای آن بپرسند. ترکیبی از لحن رسمی و محاوره‌ای باشد، با واژه‌های متفاوت "
    "ولی همان معنا، و هیچ جمله‌ای تکراری یا بلند نباشد. فقط یک شیء JSON به شکل {\"aliases\": [\"...\"]} بده و هیچ متن دیگری ننویس."
)


_SERVICE_PREFIX = "# سرویس "


def _kb_service_title(line: str) -> Optional[str]:
    return line[len(_SERVICE_PREFIX):].strip() if line.startswith(_SERVICE_PREFIX) else None


def _kb_body_lines(text: str) -> List[str]:
    """متن آزاد مطلب جدید؛ تیترهای سطح یک، مارکر اطلاعات دسترسی و خط‌های «پرسش متداول:» را نمی‌پذیرد تا ساختار نشکند."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    for ln in lines:
        if ln.startswith("# ") or ln.strip() == "#":
            raise ValueError("متن مطلب نباید تیتر سطح یک («# …») داشته باشد؛ برای سرویس جدید از نوع «سرویس جدید» استفاده کنید.")
        if ln.startswith("پرسش متداول:"):
            raise ValueError("برای پرسش متداول از نوع «پرسش متداول» استفاده کنید، نه داخل متن.")
        if "PUBLIC_CREDENTIALS" in ln:
            raise ValueError("مارکر اطلاعات دسترسی عمومی نباید در متن مطلب باشد.")
    return lines


def _is_one_line_comment(ln: str) -> bool:
    s = ln.strip()
    return s.startswith("<!--") and s.endswith("-->")


def _kb_note_start(lines: List[str], cred: int) -> int:
    """اولین خطِ یادداشت‌های بالای بلوک اطلاعات دسترسی (خط‌های خالی و توضیح‌های یک‌خطی <!-- … --> درست پیش از مارکر شروع).

    مطلب جدید باید قبل از این یادداشت‌ها بنشیند؛ وگرنه بین یادداشت و بلوک قرار می‌گیرد و «بعد از بلوک» دیده می‌شود.
    """
    i = cred
    while i > 0 and (not lines[i - 1].strip() or _is_one_line_comment(lines[i - 1])):
        i -= 1
    return i


# ── ورود از متن خام: ماسک مقدارهای حساس و پیشنهاد جای قرارگیری ──
_PERSONAL_KEYS = r"nationalcode|nationalid|personnationalcode|mobile|cellphone"
_SECRET_KEYS = r"password|passwordotpcode|srvpass|pass|pwd|token|secret"
_SECRET_PATTERNS = [
    (re.compile(r"(?i)(Authorization:\s*(?:Basic|Bearer)\s+)(\S+)"), "Authorization"),
    (re.compile(r"(<[^>\n]*(?i:" + _SECRET_KEYS + "|" + _PERSONAL_KEYS + r")[^>\n]*>)([^<\n]+)(<)"), "XML"),
    (re.compile(r"(?i)(\"(?:" + _SECRET_KEYS + "|" + _PERSONAL_KEYS + r")\"\s*:\s*\")([^\"\n]*)(\")"), "JSON"),
    (re.compile(r"(?i)(\"(?:" + _PERSONAL_KEYS + r")\"\s*:\s*)(\d+)"), "JSON"),
    (re.compile(r"(?i)((?<![\w])(?:" + _SECRET_KEYS + r")\s*[:=]\s*)(\S+)"), "متن"),
    (re.compile(r"(?<!\d)(09\d{9})(?!\d)"), "موبایل"),
]
_MASK = "••••"


def _mask_secrets(text: str) -> Tuple[str, List[str]]:
    """مقدار حساس (رمز، توکن، Authorization) را ماسک می‌کند و نام نوع‌ها را برای نمایش به کارشناس برمی‌گرداند."""
    found: List[str] = []
    out = text
    for pat, kind in _SECRET_PATTERNS:
        def repl(m, kind=kind):
            found.append(kind)
            if m.re.groups == 1 and kind == "موبایل":
                return _MASK
            if m.lastindex == 3:
                return m.group(1) + _MASK + m.group(3)
            return m.group(1) + _MASK
        out = pat.sub(repl, out)
    return out, found


def _kb_service_block_end(lines: List[str], title: str) -> Optional[int]:
    """اندیس خطی که بعد از آخرین خط بلوک سرویس است (قبل از تیتر سرویس بعدی یا مارکر اطلاعات عمومی)."""
    idx = next((i for i, ln in enumerate(lines) if _kb_service_title(ln) == title), None)
    if idx is None:
        return None
    end = idx + 1
    while end < len(lines) and not lines[end].startswith("# ") and "PUBLIC_CREDENTIALS_START" not in lines[end]:
        end += 1
    return end


def _kb_draft_body(masked: str) -> str:
    """پیش‌نویس قطعی: متن ماسک‌شده داخل بلوک کد؛ تیترهای سطح یک داخل بلوک کد نمی‌آیند تا ساختار نشکند."""
    body_lines = []
    for ln in masked.replace("\r\n", "\n").split("\n"):
        body_lines.append("  " + ln if ln.lstrip().startswith("#") else ln)
    return "```text\n" + "\n".join(body_lines).strip("\n") + "\n```"


def _kb_title_from(filename: str, masked: str) -> str:
    stem = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", (filename or "").strip())
    stem = re.sub(r"[_\-]+", " ", stem).strip()
    if not stem:
        stem = next((ln.strip() for ln in masked.split("\n") if ln.strip()), "مطلب جدید")
    stem = stem.lstrip("#").strip()[:80]
    return stem or "مطلب جدید"


def _docx_to_text(data: bytes) -> str:
    """Extract paragraph and table text from a Word document."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise ValueError("فایل Word معتبر نیست یا محتوای سند پیدا نشد.") from exc
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("ساختار فایل Word قابل خواندن نیست.") from exc
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: List[str] = []
    for paragraph in root.findall(".//w:p", ns):
        parts: List[str] = []
        for node in paragraph.iter():
            if node.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t":
                parts.append(node.text or "")
            elif node.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tab":
                parts.append("\t")
            elif node.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br":
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n\n".join(paragraphs).strip()


def _kb_place(lines: List[str], kind: str, target: Optional[str]) -> int:
    """اندیس خطی که بلوک جدید قبل از آن درج می‌شود (همیشه بیرون از بلوک اطلاعات دسترسی و یادداشت بالای آن)."""
    cred = next((i for i, ln in enumerate(lines) if "PUBLIC_CREDENTIALS_START" in ln), None)
    services = [i for i, ln in enumerate(lines) if _kb_service_title(ln) is not None]
    if kind == "service":
        return _kb_note_start(lines, cred) if cred is not None else len(lines)
    if kind == "section" and target:
        end = _kb_service_block_end(lines, target)
        if end is None:
            raise ValueError("سرویس مقصد پیدا نشد؛ فهرست را تازه کنید.")
        return end
    if kind == "faq" and target and target != "general":
        idx = next((i for i in services if _kb_service_title(lines[i]) == target), None)
        if idx is None:
            raise ValueError("سرویس مقصد پیدا نشد؛ فهرست را تازه کنید.")
        later = [x for x in services if x > idx]
        candidates = [x for x in later[:1]] + ([_kb_note_start(lines, cred)] if cred is not None and cred > idx else [])
        return min(candidates) if candidates else len(lines)
    # بخش عمومی: قبل از اولین سرویس؛ اگر سرویسی نیست، قبل از یادداشت/اطلاعات دسترسی یا انتهای متن
    if services:
        return services[0]
    return _kb_note_start(lines, cred) if cred is not None else len(lines)


def _kb_service_facts(block: List[str]) -> Tuple[str, str]:
    """آدرس و نام متد از متن سرویس (مقدار «آدرس سرویس:» و خط بعد از «متد»)؛ هرچه پیدا نشود خالی است."""
    def value_after(i: int) -> str:
        return next((x.strip() for x in block[i + 1:] if x.strip()), "")
    addr = method = ""
    for i, ln in enumerate(block):
        s = ln.strip()
        if not addr and s.startswith("آدرس سرویس"):
            inline = s.split(":", 1)[1].strip() if ":" in s else ""
            addr = inline or value_after(i)
        elif not method and s in ("متد", "متد:"):
            method = value_after(i)
    return addr, method


def _kb_service_type(title: str, block: List[str], addr: str) -> str:
    text = title + " " + " ".join(block)
    if re.search(r"\bSOAP\b", text, re.I) or "wsdl" in addr.lower():
        return "SOAP"
    if re.search(r"\bREST\b", text, re.I):
        return "REST (POST)" if re.search(r"\bPOST\b", text, re.I) else "REST"
    return "—"


def _kb_index_row(lines: List[str], title: str, block: List[str]) -> List[str]:
    """ردیف سرویس تازه را به جدول «## فهرست وب‌سرویس‌ها» اضافه می‌کند تا پرسش «همه‌ی سرویس‌ها» آن را هم ببیند.

    اگر جدولی نباشد یا این سرویس از قبل در آن باشد، متن دست‌نخورده برمی‌گردد.
    """
    bounds = index_table_bounds(lines)
    if bounds is None or any(same_service(n, title) for n in indexed_service_names(lines)):
        return lines
    addr, method = _kb_service_facts(block)
    cells = [title.replace("|", "/"), _kb_service_type(title, block, addr), addr or "—", method or "—"]
    _head, last = bounds
    return lines[:last + 1] + ["| " + " | ".join(cells) + " |"] + lines[last + 1:]


def _kb_insert(lines: List[str], pos: int, block: List[str]) -> List[str]:
    before = [""] if pos > 0 and lines[pos - 1].strip() else []
    after = [""] if pos < len(lines) and lines[pos].strip() else []
    return lines[:pos] + before + block + after + lines[pos:]


_SUPPLEMENT_LINE = "# سرویس " + SUPPLEMENT_TITLE  # بخشی که پرسش‌های متداول تازه در آن نوشته می‌شوند
_FAQ_MIGRATION_FLAG = "faqs_moved_to_kb"


def _kb_add_faq_text(lines: List[str], question: str, answer: str) -> List[str]:
    """بلوک پرسش متداول را به آخر بخش «پرسش‌های تکمیلی» متن می‌برد؛ اگر بخش نبود، آن را می‌سازد.

    بخش پیش از یادداشت و بلوک اطلاعات دسترسی می‌نشیند (مثل سرویس تازه)، تا بعد از آن‌ها قرار نگیرد.
    """
    block = _kb_faq_lines(question, answer)
    cred = next((i for i, ln in enumerate(lines) if "PUBLIC_CREDENTIALS_START" in ln), None)
    head = next((i for i, ln in enumerate(lines) if ln.strip() == _SUPPLEMENT_LINE), None)
    if head is None:
        pos = _kb_note_start(lines, cred) if cred is not None else len(lines)
        return _kb_insert(lines, pos, [_SUPPLEMENT_LINE] + block)
    end = next((j for j in range(head + 1, len(lines)) if lines[j].startswith("# ")), len(lines))
    if cred is not None and head < cred < end:
        end = _kb_note_start(lines, cred)
    last = max((j for j in range(head, end) if lines[j].strip()), default=head)
    return _kb_insert(lines, last + 1, block)


def migrate_panel_faqs(app) -> Dict[str, int]:
    """یک‌بار هنگام راه‌اندازی: پرسش‌های جدول faqs به متن پایگاه دانش (بخش «پرسش‌های تکمیلی») منتقل می‌شوند.

    عبارت‌های مشابهِ هر پرسش به faq_aliases می‌روند و ردیف جدول پاک می‌شود. پرسشی که با متن فعلی هم‌نام است
    یا عبارتی با «|» دارد، در جدول می‌ماند تا چیزی گم نشود (ربات از جدول هم می‌خواند).
    """
    if app.store.meta_get(_FAQ_MIGRATION_FLAG):
        return {}
    rows = app.store.faq_list()
    if not rows:
        app.store.meta_set(_FAQ_MIGRATION_FLAG, "1")
        return {}
    raw = app.knowledge.read_raw()
    lines = raw.replace("\r\n", "\n").split("\n")
    taken = {b[2] for b in _kb_faq_blocks(lines)}
    moved, kept = [], []
    for row in rows:
        q, a = row["question"], row["answer"]
        if q in taken or "\n" in q or "\r" in q or ("|" in q and row["aliases"]):
            kept.append(q)
            continue
        lines = _kb_add_faq_text(lines, q, a)
        taken.add(q)
        moved.append(row)
    if moved:
        app.save_knowledge("\n".join(lines), sha_of(raw), "انتقال پرسش‌های مدیریتی به پایگاه دانش")
        api = AdminAPI(app)
        for row in moved:
            if row["aliases"]:
                api._set_kb_aliases(row["question"], row["aliases"])
            app.store.faq_delete(row["id"])
        app.admin_faqs_changed()
    app.store.meta_set(_FAQ_MIGRATION_FLAG, "1")
    return {"moved": len(moved), "kept": len(kept)}


_REPLY_IMPROVE_SYSTEM = (
    "تو ویراستار پاسخ‌های پشتیبانی فنی هستی. متن پاسخ کارشناس را به فارسی روان، مؤدبانه و کوتاه بازنویسی کن. "
    "هیچ عدد، نام سرویس، مسیر، اطلاعات یا دستوری را که در متن نیست اضافه یا حذف نکن و معنی را عوض نکن. "
    "اگر متن کد، آدرس یا پارامتر دارد، آن‌ها را دقیقاً نگه دار. فقط متن بهبودیافته را برگردان؛ بدون توضیح و بدون بک‌تیک."
)


_USER_DRAFT_SYSTEM = (
    "تو دستیار پشتیبانی سامانه جامع تجارت هستی. از روی گفتگوی داده‌شده، یک پیش‌نویس کوتاه و مؤدبانهٔ فارسی برای ارسال به کاربر بنویس. "
    "اگر اطلاعات کافی نیست، بنویس که کارشناس بررسی می‌کند. هیچ عدد، نام سرویس، مسیر یا دستوری را اختراع نکن. فقط متن پیام را برگردان؛ بدون توضیح و بک‌تیک."
)


def _exclusive_flag(body: Any) -> bool:
    return isinstance(body, dict) and body.get("exclusive") is True


BULK_CORRECT_LIMIT = 200  # حداکثر تعداد پرسش در یک اصلاح دسته‌ای مسیر


class AdminAPI:
    def __init__(self, app):
        self.app = app

    # ── نمای کلی ──
    def state(self, **_: Any) -> Dict[str, Any]:
        app, k = self.app, self.app.knowledge
        report = validate_knowledge_text(k.text)
        return {
            **app.current_settings(),
            "announcements": len(app.ann.active()),
            "faq_count": len(app.knowledge.kb_faqs) + len(app.store.faq_list()),
            "knowledge": {"chars": len(k.text), "version": k.version, "services": report["services"], "faqs": report["faqs"], "passages": len(k.passages)},
            "health": app.health(),
        }

    def satisfaction(self, query: Dict[str, str], **_: Any) -> Dict[str, Any]:
        """امتیازهای رضایت کاربران (/rate) در بازهٔ انتخابی داشبورد، به‌علاوهٔ مجموع از ابتدا."""
        days = max(1, min(365, int(query.get("days") or 7)))
        data = self.app.store.satisfaction_stats(time.time() - days * 86400)
        everything = self.app.store.satisfaction_stats(0)
        data["all_time"] = {"total": everything["total"], "average": everything["average"]}
        return data

    def stats(self, query: Dict[str, str], **_: Any) -> Dict[str, Any]:
        days = max(1, min(365, int(query.get("days") or 7)))
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        raw = self.app.store.stats(since)
        # پاسخ‌ها و فایل‌های کارشناس (expert_rows) فعالیت ربات نیستند: از جمع پیام‌های کاربران و میله‌ها بیرون می‌مانند
        staff_rows = raw.get("expert_rows", 0) or 0
        groups: Dict[str, int] = {}
        for status, n in raw["by_status"].items():
            g = _status_group(status)
            groups[g] = groups.get(g, 0) + n
        groups["referral"] = groups.get("referral", 0) - staff_rows
        total = max(0, (raw["total"] or 0) - staff_rows)
        # خطای سرویس در گروه «مدل» ثبت می‌شود؛ در نرخ ارجاع و میله‌ها شمرده نمی‌شود
        referral_n = groups["referral"]
        model_ok = groups.get("model", 0) - raw.get("error_rows", 0)
        answered_free = groups.get("faq", 0) + groups.get("cache", 0)
        model_total = model_ok + referral_n
        # «ربات پاسخ نداد»: ارجاعی که خود ربات باعث آن شده (مدل ارجاع داد، خروجی نامعتبر، یا تکرار خطای ۴۰۱)
        # درخواست صریح کاربر و حالت پشتیبان عمداً کنار گذاشته می‌شوند
        by_route = raw["by_route"] or {}
        no_answer_n = sum(by_route.get(c, 0) for c in ("referral.model", "referral.invalid_output", "referral.auth_401_repeat"))
        return {
            "days": days, "total": total, "staff_rows": staff_rows, "groups": groups, "routes": by_route,
            "llm_calls": raw["llm_calls"], "avg_in": raw["avg_in"], "avg_out": raw["avg_out"],
            "full_kb_pct": round(100 * raw["full_kb"] / raw["llm_calls"]) if raw["llm_calls"] else 0,
            "referral_pct": round(100 * referral_n / model_total) if model_total else 0,
            "bot_no_answer_pct": round(100 * no_answer_n / total) if total else 0,
            "free_pct": round(100 * answered_free / total) if total else 0,
        }

    # ── هزینه و مصرف ──
    def cost(self, query: Dict[str, str], **_: Any) -> Dict[str, Any]:
        days = max(1, min(365, int(query.get("days") or 7)))
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        app, st = self.app, self.app.store
        p_in, p_out = app.s.price_in_per_m, app.s.price_out_per_m
        priced = p_in > 0 or p_out > 0

        def money(tok_in: float, tok_out: float) -> Optional[float]:
            return round((tok_in * p_in + tok_out * p_out) / 1_000_000, 6) if priced else None

        by_day: Dict[str, Dict[str, Any]] = {}
        by_route: Dict[str, Dict[str, Any]] = {}
        for r in st.usage_by_day(since):
            for bucket, key in ((by_day, r["day"]), (by_route, _status_group(r["status"]))):
                b = bucket.setdefault(key, {"key": key, "messages": 0, "calls": 0, "tok_in": 0, "tok_out": 0})
                b["messages"] += r["n"]; b["calls"] += r["calls"]; b["tok_in"] += r["tok_in"]; b["tok_out"] += r["tok_out"]
        for b in list(by_day.values()) + list(by_route.values()):
            b["cost"] = money(b["tok_in"], b["tok_out"])
        levels = []
        for r in st.usage_by_level(since):
            levels.append({**r, "avg_in": round(r["tok_in"] / r["calls"]) if r["calls"] else 0, "cost": money(r["tok_in"], r["tok_out"])})
        calls = sum(b["calls"] for b in by_day.values())
        tok_in = sum(b["tok_in"] for b in by_day.values())
        tok_out = sum(b["tok_out"] for b in by_day.values())
        avg_in, avg_out = (tok_in / calls, tok_out / calls) if calls else (0.0, 0.0)
        full_tokens = estimate_tokens(len(app.knowledge.full_prompt()))
        free_calls = by_route.get("faq", {}).get("messages", 0) + by_route.get("cache", {}).get("messages", 0)
        context_tokens = max(0.0, full_tokens - avg_in) * calls
        return {
            "days": days, "priced": priced, "unit": app.s.price_unit,
            "totals": {"calls": calls, "tok_in": tok_in, "tok_out": tok_out, "cost": money(tok_in, tok_out), "cost_per_call": money(avg_in, avg_out)},
            "by_day": sorted(by_day.values(), key=lambda x: x["key"]),
            "by_route": sorted(by_route.values(), key=lambda x: -x["messages"]),
            "by_level": levels,
            "savings": {
                "full_prompt_tokens": full_tokens, "avg_prompt_tokens": round(avg_in),
                "free_answers": free_calls, "free_cost": money(free_calls * avg_in, free_calls * avg_out),
                "context_tokens": round(context_tokens), "context_cost": money(context_tokens, 0),
            },
        }

    # ── اعتبار AvalAI ──
    _credit_cache: Tuple[float, Dict[str, Any]] = (0.0, {})

    def credit(self, **_: Any) -> Dict[str, Any]:
        """باقیماندهٔ اعتبار؛ برای رعایت سقف درخواست‌های AvalAI نتیجه ۶۰ ثانیه نگه داشته می‌شود."""
        at, cached = self._credit_cache
        if cached and time.time() - at < 60:
            return cached
        try:
            raw = self.app.llm.credit()
        except BridgeError as exc:
            raise HTTPError(502, str(exc))
        packages = raw.get("packages")
        result = {
            "remaining_irt": raw.get("remaining_irt"),
            "remaining_unit": raw.get("remaining_unit"),
            "total_unit": raw.get("total_unit"),
            "exchange_rate": raw.get("exchange_rate"),
            "packages": [
                {
                    "name": p.get("package_name") or p.get("name") or "",
                    "remaining_irt": p.get("remaining_irt"),
                    "end_date": p.get("end_date") or p.get("expires_at") or "",
                }
                for p in (packages if isinstance(packages, list) else []) if isinstance(p, dict)
            ],
        }
        self._credit_cache = (time.time(), result)
        return result

    # ── توکن‌ها و مدل‌های سرویس ──
    _models_cache: Tuple[float, str, List[str]] = (0.0, "", [])

    def _tokens_changed(self) -> None:
        """پس از هر تغییر توکن: اعتبار و فهرست مدل‌های ذخیره‌شده کنار گذاشته می‌شود و امبدینگ (در صورت روشن‌بودن) دوباره آماده می‌شود."""
        self._credit_cache = (0.0, {})
        self._models_cache = (0.0, "", [])
        self.app.refresh_passage_vectors()

    def tokens_list(self, **_: Any) -> Dict[str, Any]:
        return {"items": self.app.tokens.listing(), "base_url": self.app.s.llm_base_url}

    def token_add(self, body: Any, **_: Any) -> Dict[str, Any]:
        label = body.get("label") if isinstance(body, dict) else None
        token = body.get("token") if isinstance(body, dict) else None
        activate = bool(body.get("activate")) if isinstance(body, dict) else False
        self.app.tokens.add(label, token, activate)
        self._tokens_changed()
        return self.tokens_list()

    def token_update(self, params: Dict[str, str], body: Any, **_: Any) -> Dict[str, Any]:
        data = body if isinstance(body, dict) else {}
        try:
            self.app.tokens.update(params["id"], data.get("label"), data.get("token"))
        except LookupError as exc:
            raise HTTPError(404, str(exc))
        self._tokens_changed()
        return self.tokens_list()

    def token_delete(self, params: Dict[str, str], **_: Any) -> Dict[str, Any]:
        try:
            self.app.tokens.delete(params["id"])
        except LookupError as exc:
            raise HTTPError(404, str(exc))
        self._tokens_changed()
        return self.tokens_list()

    def token_activate(self, params: Dict[str, str], **_: Any) -> Dict[str, Any]:
        try:
            self.app.tokens.activate(params["id"])
        except LookupError as exc:
            raise HTTPError(404, str(exc))
        self._tokens_changed()
        return self.tokens_list()

    def token_test(self, params: Dict[str, str], **_: Any) -> Dict[str, Any]:
        """اعتبار توکن را با درخواست فهرست مدل‌ها می‌آزماید (خود توکن در پاسخ نمی‌آید)."""
        value = self.app.tokens.value(params["id"])
        if not value:
            raise HTTPError(404, "توکن پیدا نشد.")
        try:
            models = self.app.llm.models(value)
        except BridgeError as exc:
            raise HTTPError(502, str(exc))
        return {"ok": True, "models": len(models)}

    @staticmethod
    def _model_kind(name: str) -> str:
        """برچسب حدسی از روی نام مدل؛ کاربر می‌تواند هر نامی را در فیلد بنویسد."""
        low = name.lower()
        if "vision" in low:
            return "تصویری"
        if "embed" in low:
            return "امبدینگ"
        return "پاسخ"

    def models_list(self, **_: Any) -> Dict[str, Any]:
        """همهٔ مدل‌های در دسترس توکن فعال، با برچسب حدسی (امبدینگ / تصویری / پاسخ)؛ ۵ دقیقه نگه‌داری می‌شود."""
        at, key, cached = self._models_cache
        active = self.app.s.llm_api_key
        stamp = hashlib.sha1(f"{self.app.s.llm_base_url}\x1f{active}".encode("utf-8")).hexdigest()
        if cached and key == stamp and time.time() - at < 300:
            models = cached
        else:
            try:
                models = self.app.llm.models()
            except BridgeError as exc:
                raise HTTPError(502, str(exc))
            self._models_cache = (time.time(), stamp, models)
        return {"items": [{"id": m, "kind": self._model_kind(m)} for m in models], "total": len(models)}

    # ── تنظیمات ──
    def save_settings(self, body: Any, **_: Any) -> Dict[str, Any]:
        return self.app.save_settings(body)

    # ── راه‌اندازی مجدد ربات ──
    def restart_bot(self, **_: Any) -> Dict[str, Any]:
        # پاسخ API ابتدا به مرورگر برمی‌گردد؛ سپس خود برنامه با همان تنظیمات مجدداً اجرا می‌شود.
        self.app.request_restart()
        return {"ok": True, "message": "ربات در حال ری‌استارت است."}

    def exit_app(self, **_: Any) -> Dict[str, Any]:
        def _stop() -> None:
            time.sleep(0.15)
            self.app.stop()
            os._exit(0)
        threading.Thread(target=_stop, name="admin-exit", daemon=True).start()
        return {"ok": True, "message": "برنامه در حال بسته‌شدن است."}

    # ── پشتیبان‌گیری و نمود فایل‌ها ──
    def backup_get(self, **_: Any) -> Dict[str, Any]:
        from . import exports
        return exports.status(self.app.store, self.app.data_dir)

    def backup_export(self, **_: Any) -> Dict[str, Any]:
        from . import exports
        result = exports.export_all(self.app.store, self.app.data_dir)
        return {**exports.status(self.app.store, self.app.data_dir), "written": result["files"]}

    def backup_import(self, body: Any = None, **_: Any) -> Dict[str, Any]:
        from . import exports
        names = _str_list(body or {}, "names", 10, 40)
        if not names:
            raise ValueError("حداقل یک مورد برای بازیابی انتخاب کنید.")
        counts = exports.import_documents(self.app.store, self.app.data_dir, names)
        self.app.knowledge.reload()
        self.app.creds.load(self.app.knowledge.credentials)
        self.app.on_content_changed()
        return {**exports.status(self.app.store, self.app.data_dir), "imported": counts}

    # ── دسترسی ادمین (آدرس، پورت و رمز پنل) ──
    access: Optional[AdminAccess] = None  # در start_admin_server تنظیم می‌شود

    def access_get(self, **_: Any) -> Dict[str, Any]:
        if self.access is None:
            raise HTTPError(503, "تنظیمات دسترسی در دسترس نیست.")
        return self.access.status()

    def access_save(self, body: Any = None, **_: Any) -> Dict[str, Any]:
        if self.access is None:
            raise HTTPError(503, "تنظیمات دسترسی در دسترس نیست.")
        return self.access.update(body)

    # ── اطلاعیه‌ها ──
    def _ann_payload(self, body: Any) -> Tuple[str, List[str], Optional[float]]:
        text = _text(body, "text", 1000)
        keywords = _str_list(body, "keywords", 10, 50)
        hours = body.get("hours") if isinstance(body, dict) else None
        if hours is not None:
            if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not (0 < hours <= 24 * 365):
                raise ValueError("مدت اطلاعیه باید بین صفر تا یک سال (بر حسب ساعت) باشد.")
        return text, keywords, hours

    def ann_list(self, **_: Any) -> List[dict]:
        now = time.time()
        return [{**a, "hours_left": round((a["expires"] - now) / 3600, 2) if a["expires"] else None} for a in self.app.ann.active()]

    def ann_create(self, body: Any, **_: Any) -> dict:
        text, keywords, hours = self._ann_payload(body)
        return self.app.ann.add(text, keywords, hours, _exclusive_flag(body))

    def ann_update(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        text, keywords, hours = self._ann_payload(body)
        item = self.app.ann.update(int(params["id"]), text, keywords, hours, _exclusive_flag(body))
        if not item:
            raise HTTPError(404, "اطلاعیه پیدا نشد.")
        return item

    def ann_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.ann.delete(int(params["id"])):
            raise HTTPError(404, "اطلاعیه پیدا نشد.")
        return {"ok": True}

    # ── FAQ مدیریتی ──
    def _faq_payload(self, body: Any) -> Tuple[str, str, List[str]]:
        return _text(body, "question", 500), _text(body, "answer", 4000), _str_list(body, "aliases", 20, 200)

    def faq_list(self, **_: Any) -> List[dict]:
        return self.app.store.faq_list()

    def _kb_faq_create(self, question: str, answer: str, aliases: List[str], note: str) -> dict:
        """پرسش متداول تازه را در متن پایگاه دانش می‌نویسد (همان‌جا که پرسش‌های متداول دیگرند)؛ عبارت‌هایش به faq_aliases."""
        if "\n" in question or "\r" in question:
            raise ValueError("«question» باید یک خط باشد.")
        if "|" in question and aliases:
            raise ValueError("پرسشی که عبارت مشابه دارد نباید «|» داشته باشد.")
        raw = self.app.knowledge.read_raw()
        lines = raw.replace("\r\n", "\n").split("\n")
        taken = {b[2] for b in _kb_faq_blocks(lines)} | {f["question"] for f in self.app.store.faq_list()}
        if question in taken:
            raise ConflictError("این پرسش متداول از قبل وجود دارد؛ همان را ویرایش کنید.")
        result = self.app.save_knowledge("\n".join(_kb_add_faq_text(lines, question, answer)), sha_of(raw), note)
        if aliases:
            self._set_kb_aliases(question, aliases)
        self.app.admin_faqs_changed()
        return {"question": question, "answer": answer, "aliases": aliases, "version": result.get("version")}

    def faq_create(self, body: Any, **_: Any) -> dict:
        q, a, aliases = self._faq_payload(body)
        return self._kb_faq_create(q, a, aliases, "افزودن پرسش متداول از پنل")

    def faq_kb_delete(self, body: Any, **_: Any) -> dict:
        """حذف یک پرسش متداول از متن پایگاه دانش (نسخه‌بندی می‌شود)؛ عبارت‌های مشابهش هم از faq_aliases برداشته می‌شوند."""
        question = _text(body, "question", 500)
        answer = _text(body, "answer", 4000)
        raw = self.app.knowledge.read_raw()
        lines = raw.replace("\r\n", "\n").split("\n")
        hit = next((b for b in _kb_faq_blocks(lines) if b[2] == question and b[3] == answer), None)
        if hit is None:
            raise ConflictError("این پرسش در پایگاه دانش تغییر کرده یا پیدا نشد؛ صفحه را تازه کنید.")
        old_aliases = self._aliases_raw()
        self._set_kb_aliases(question, [])  # هنوز که پرسش در متن هست، ردیف عبارت‌هایش پیدا می‌شود
        try:
            del lines[hit[0]:hit[1]]
            self.app.save_knowledge("\n".join(lines), sha_of(raw), "حذف پرسش متداول از پنل")
        except Exception:
            self.app.store.doc_set("faq_aliases", old_aliases)
            raise
        self.app.admin_faqs_changed()
        return {"ok": True}

    def faq_update(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        q, a, aliases = self._faq_payload(body)
        item = self.app.store.faq_update(int(params["id"]), q, a, aliases)
        if not item:
            raise HTTPError(404, "پرسش پیدا نشد.")
        self.app.admin_faqs_changed()
        return item

    def faq_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.store.faq_delete(int(params["id"])):
            raise HTTPError(404, "پرسش پیدا نشد.")
        self.app.admin_faqs_changed()
        return {"ok": True}

    # ── سوالات نامرتبط ──
    IRRELEVANT_LIMIT = 500

    def _irrelevant_payload(self, body: Any) -> Tuple[str, str]:
        phrase = " ".join(_text(body, "phrase", 80).split()).strip(IRRELEVANT_SEPARATORS + " ")
        norm = phrase_compact(phrase)
        if len(re.sub(r"[\W_]", "", norm)) < 2:
            raise ValueError("عبارت باید دست‌کم دو حرف داشته باشد.")
        return phrase, norm

    def _irrelevant_warning(self, phrase: str) -> str:
        if self.app.knowledge.has_domain_signal(phrase):
            return "این عبارت واژه‌ای از حوزهٔ سرویس‌ها دارد؛ پیامی که فقط همین را بگوید بی‌ربط حساب می‌شود. اگر نمی‌خواهید، حذفش کنید."
        return ""

    def irrelevant_list(self, **_: Any) -> Dict[str, Any]:
        defaults = {phrase_compact(p) for p in IRRELEVANT_DEFAULT_PHRASES}
        items = self.app.store.irrelevant_list()
        present = {i["norm"] for i in items}
        return {
            "items": [{"id": i["id"], "phrase": i["phrase"], "default": i["norm"] in defaults} for i in items],
            "missing_defaults": len(defaults - present),
            "limit": self.IRRELEVANT_LIMIT,
        }

    def irrelevant_create(self, body: Any, **_: Any) -> dict:
        phrase, norm = self._irrelevant_payload(body)
        items = self.app.store.irrelevant_list()
        if any(i["norm"] == norm for i in items):
            raise ConflictError("این عبارت قبلاً ثبت شده است.")
        if len(items) >= self.IRRELEVANT_LIMIT:
            raise ValueError(f"حداکثر {self.IRRELEVANT_LIMIT} عبارت مجاز است.")
        item = self.app.store.irrelevant_add(phrase, norm)
        self.app.admin_irrelevant_changed()
        return {"id": item["id"], "phrase": phrase, "warning": self._irrelevant_warning(phrase)}

    def irrelevant_update(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        phrase, norm = self._irrelevant_payload(body)
        item_id = int(params["id"])
        if any(i["norm"] == norm and i["id"] != item_id for i in self.app.store.irrelevant_list()):
            raise ConflictError("این عبارت قبلاً ثبت شده است.")
        if not self.app.store.irrelevant_update(item_id, phrase, norm):
            raise HTTPError(404, "عبارت پیدا نشد.")
        self.app.admin_irrelevant_changed()
        return {"id": item_id, "phrase": phrase, "warning": self._irrelevant_warning(phrase)}

    def irrelevant_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.store.irrelevant_delete(int(params["id"])):
            raise HTTPError(404, "عبارت پیدا نشد.")
        self.app.admin_irrelevant_changed()
        return {"ok": True}

    def irrelevant_restore(self, **_: Any) -> dict:
        added = self.app.store.irrelevant_add_missing([(p, phrase_compact(p)) for p in IRRELEVANT_DEFAULT_PHRASES])
        self.app.admin_irrelevant_changed()
        return {"added": added}

    def irrelevant_reply_get(self, **_: Any) -> dict:
        saved = self.app.store.meta_get(IRRELEVANT_REPLY_KEY)
        return {"text": saved or HELP_TEXT, "default": HELP_TEXT, "custom": bool(saved), "max": IRRELEVANT_REPLY_MAX}

    def irrelevant_reply_save(self, body: Any, **_: Any) -> dict:
        text = _text(body, "text", IRRELEVANT_REPLY_MAX)
        self.app.store.meta_set(IRRELEVANT_REPLY_KEY, text)
        return {"text": text, "custom": text != HELP_TEXT}

    def irrelevant_reply_reset(self, **_: Any) -> dict:
        self.app.store.meta_set(IRRELEVANT_REPLY_KEY, "")
        return {"text": HELP_TEXT, "custom": False}

    # ── ارزیابی خودکار ──
    def eval_status(self, **_: Any) -> dict:
        ev = self.app.evaluator
        status = ev.status()
        if (status["report"] is None or status["stale"]) and status["autorun"] and not status["running"]:
            ev.schedule(0.5)  # باز کردن تب کافی است؛ دستور دستی لازم نیست
            status["pending"] = True
        return {**status, "cases": self.app.store.eval_case_list(), "accepted": accepted_list(self.app.store)}

    def eval_run(self, **_: Any) -> dict:
        self.app.evaluator.schedule(0.2, force=True)
        return {**self.app.evaluator.status(), "pending": True, "cases": self.app.store.eval_case_list(), "accepted": accepted_list(self.app.store)}

    def eval_accepted_add(self, body: Any, **_: Any) -> dict:
        q = _text(body, "q", 1000)
        routes = body.get("routes") if isinstance(body, dict) else None
        if not isinstance(routes, list) or len(routes) != 1 or not isinstance(routes[0], str) or routes[0] not in ROUTES:
            raise ValueError("یک مسیر معتبر برای پذیرفتن انتخاب کنید.")
        item = accepted_add(self.app.store, q, routes)
        self.app.evaluator.schedule(2.0)
        return item

    def eval_accepted_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not accepted_delete(self.app.store, int(params["id"])):
            raise HTTPError(404, "مورد پیدا نشد.")
        self.app.evaluator.schedule(2.0)
        return {"ok": True}

    def eval_autorun(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
            raise ValueError("enabled باید true یا false باشد.")
        self.app.evaluator.set_autorun(body["enabled"])
        return {"autorun": self.app.evaluator.autorun()}

    def _eval_payload(self, body: Any) -> Tuple[str, list, list, str, str, str]:
        q = _text(body, "q", 1000)
        routes = body.get("routes") if isinstance(body, dict) else None
        if not isinstance(routes, list) or not routes or len(routes) > 8 or not all(isinstance(r, str) and r in ROUTES for r in routes):
            raise ValueError("دست‌کم یک مسیر معتبر برای نتیجهٔ مورد انتظار انتخاب کنید.")
        not_routes = body.get("not") or []
        if not isinstance(not_routes, list) or not all(isinstance(r, str) and r in ROUTES for r in not_routes):
            raise ValueError("مسیرهای «نباید» نامعتبرند.")
        return q, list(dict.fromkeys(routes)), list(dict.fromkeys(not_routes)), _text(body, "must", 300, required=False), \
            _text(body, "faq", 500, required=False), _text(body, "note", 200, required=False)

    def eval_case_create(self, body: Any, **_: Any) -> dict:
        item = self.app.store.eval_case_add(*self._eval_payload(body))
        self.app.evaluator.schedule(2.0)
        return item

    def eval_case_update(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("active"), bool):
            raise ValueError("active باید true یا false باشد.")
        item = self.app.store.eval_case_set_active(int(params["id"]), body["active"])
        if not item:
            raise HTTPError(404, "مورد پیدا نشد.")
        self.app.evaluator.schedule(2.0)
        return item

    def eval_case_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.store.eval_case_delete(int(params["id"])):
            raise HTTPError(404, "مورد پیدا نشد.")
        self.app.evaluator.schedule(2.0)
        return {"ok": True}

    # ── نگاشت فعل‌های محاوره‌ای برای تطبیق FAQ ──
    def colloquial_get(self, **_: Any) -> dict:
        return self.app.knowledge.colloquial_info()

    def colloquial_save(self, body: Any, **_: Any) -> dict:
        pairs = validate_colloquial(body.get("pairs") if isinstance(body, dict) else None)
        self.app.store.meta_set(self.app.knowledge.COLLOQUIAL_META_KEY, json.dumps(pairs, ensure_ascii=False))
        self.app.admin_faqs_changed()  # توکن‌های FAQ دوباره ساخته می‌شوند؛ حافظهٔ پاسخ پاک و ارزیابی دوباره اجرا می‌شود
        return self.app.knowledge.colloquial_info()

    def colloquial_suggest(self, body: Any, **_: Any) -> dict:
        """واژهٔ مستندات مناسب برای یک فعل محاوره‌ای؛ مدل فقط از واژه‌های خودِ مستندات انتخاب می‌کند و چیزی ذخیره نمی‌شود."""
        src = normalize(_text(body, "src", 40))
        if not src:
            raise ValueError("فعل محاوره‌ای خالی است.")
        norm = normalize(self.app.knowledge.text)
        allowed = content_tokens(norm)
        freq = Counter(re.findall(r"[\u0600-\u06FF]{3,}", norm))
        vocab = [w for w, _n in freq.most_common() if w in allowed and w not in QUESTION_WORDS and w != src][:400]
        vocab_set = set(vocab)
        system = ("تو کمک‌کنندهٔ مستندات یک سامانه‌ی تجارت هستی. کاربر یک فعل محاوره‌ای فارسی می‌دهد. "
                  "از فهرست واژه‌های مستندات، واژه‌ای را انتخاب کن که همان عمل را در مستندات توصیف می‌کند. "
                  "فقط از همان فهرست انتخاب کن، حداکثر سه واژه، از مناسب‌ترین به کم‌تناسب‌ترین. "
                  "فقط یک شیء JSON به شکل {\"words\": [\"...\"]} بده و هیچ متن دیگری ننویس.")
        user = f"فعل محاوره‌ای: {src}\nفهرست واژه‌های مستندات: " + "، ".join(vocab)
        try:
            raw, _usage = self.app.llm.ask(system, [{"role": "user", "content": user}], "admin-colloquial", max_tokens=150)
        except BridgeError as exc:
            raise HTTPError(502, "پیشنهاد واژه از مدل ممکن نشد: " + str(exc)[:200])
        text = re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip()
        try:
            data = json.loads(text)
        except ValueError:
            raise HTTPError(502, "پاسخ مدل قابل‌خواندن نبود؛ دوباره تلاش کنید.")
        items = data.get("words") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise HTTPError(502, "پاسخ مدل قالب درستی نداشت؛ دوباره تلاش کنید.")
        out: List[str] = []
        for it in items:
            w = normalize(it) if isinstance(it, str) else ""
            if w in vocab_set and w not in out:
                out.append(w)
        return {"words": out[:3]}

    def colloquial_reset(self, **_: Any) -> dict:
        self.app.store.meta_set(self.app.knowledge.COLLOQUIAL_META_KEY, "")
        self.app.admin_faqs_changed()
        return self.app.knowledge.colloquial_info()

    # ── پاسخ‌نامه (متن‌های آمادهٔ ثابت؛ پیش‌فرض در کد، بازنویسی در meta) ──
    def replies_list(self, **_: Any) -> dict:
        return {"items": self.app.replies.listing() + self.app.custom_replies.listing()}

    def _reply_item(self, key: str) -> dict:
        return next(i for i in (self.app.replies.listing() + self.app.custom_replies.listing()) if i["key"] == key)

    def reply_save(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        key = params["key"]
        if key not in REPLIES:
            raise HTTPError(404, "این پاسخ تعریف نشده است.")
        self.app.replies.set(key, body.get("text") if isinstance(body, dict) else None)  # ValueError → خطای ۴۰۰ با پیام فارسی
        return self._reply_item(key)

    def reply_reset(self, params: Dict[str, str], **_: Any) -> dict:
        key = params["key"]
        if key not in REPLIES:
            raise HTTPError(404, "این پاسخ تعریف نشده است.")
        self.app.replies.reset(key)
        return self._reply_item(key)

    def reply_delete(self, params: Dict[str, str], **_: Any) -> dict:
        """حذف یک پاسخ داخلی: ربات دیگر آن را نمی‌فرستد؛ «بازگشت به پیش‌فرض» برمی‌گرداند."""
        key = params["key"]
        if key not in REPLIES:
            raise HTTPError(404, "این پاسخ تعریف نشده است.")
        self.app.replies.delete(key)
        return self._reply_item(key)

    def custom_reply_create(self, body: Any, **_: Any) -> dict:
        item = self.app.custom_replies.create(body)  # ValueError → خطای ۴۰۰ با پیام فارسی
        self.app.admin_custom_replies_changed()
        return self._reply_item(f"custom:{item['id']}")

    def custom_reply_update(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        item = self.app.custom_replies.update(int(params["id"]), body)
        if item is None:
            raise HTTPError(404, "این پاسخ پیدا نشد.")
        self.app.admin_custom_replies_changed()
        return self._reply_item(f"custom:{item['id']}")

    def custom_reply_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.custom_replies.delete(int(params["id"])):
            raise HTTPError(404, "این پاسخ پیدا نشد.")
        self.app.admin_custom_replies_changed()
        return {"ok": True}

    def irrelevant_test(self, body: Any, **_: Any) -> dict:
        text = _text(body, "text", 1000)
        k = self.app.knowledge
        reason = k.irrelevant_reason(text)
        off_topic = k.is_off_topic(text, False)
        if not reason and off_topic:
            reason = "هیچ واژه‌ای از حوزهٔ سرویس‌ها ندارد (و گفتگوی فعالی در کار نیست)"
        return {"off_topic": off_topic, "reason": reason}

    def faq_kb_update(self, body: Any, **_: Any) -> dict:
        """ویرایش یک پرسش متداول داخل خودِ پایگاه دانش؛ مثل ذخیرهٔ معمول پایگاه دانش نسخه می‌سازد و بلافاصله اعمال می‌شود."""
        orig_q = _text(body, "original_question", 500)
        orig_a = _text(body, "original_answer", 4000)
        question = _text(body, "question", 500)
        answer = _text(body, "answer", 4000)
        if "\n" in question or "\r" in question:
            raise ValueError("«question» باید یک خط باشد.")
        aliases = _str_list(body, "aliases", 20, 200) if "aliases" in body else None
        if aliases and "|" in question:
            raise ValueError("پرسشی که عبارت مشابه دارد نباید «|» داشته باشد.")
        raw = self.app.knowledge.read_raw()
        lines = raw.replace("\r\n", "\n").split("\n")
        hit = next((b for b in _kb_faq_blocks(lines) if b[2] == orig_q and b[3] == orig_a), None)
        if hit is None:
            raise ConflictError("این پرسش در پایگاه دانش تغییر کرده یا پیدا نشد؛ صفحه را تازه کنید.")
        start, end = hit[0], hit[1]
        lines[start:end] = _kb_faq_lines(question, answer)
        result = self.app.save_knowledge("\n".join(lines), sha_of(raw), "ویرایش پرسش متداول از پنل")
        if aliases is not None:  # فقط وقتی فرم عبارت‌ها را فرستاده باشد
            self._set_kb_aliases(question, aliases, old_question=orig_q)
            self.app.admin_faqs_changed()
        return result

    # ── عبارت‌های مشابه پرسش‌های پایگاه دانش (در faq_aliases.txt) ──
    def _aliases_raw(self) -> str:
        doc = self.app.store.doc_get("faq_aliases")  # مرجع: دیتابیس
        if doc is not None:
            return doc
        try:
            return Path(self.app.s.faq_aliases_file).read_text(encoding="utf-8")
        except OSError:
            return ""

    def _all_questions(self) -> List[str]:
        return sorted({f[0] for f in self.app.knowledge.faqs})

    def _set_kb_aliases(self, question: str, aliases: List[str], old_question: Optional[str] = None) -> None:
        """ردیف عبارت‌های یک پرسش پایگاه دانش را به‌روز می‌کند؛ اگر پرسش عوض شده باشد، ردیف قبلی را با کلید تازه نگه می‌دارد."""
        raw = self._aliases_raw()
        lines = raw.splitlines()
        questions = self._all_questions()
        rows = _alias_rows(raw)
        target = next(((i, key) for i, key, _ in rows if _alias_owner(key, questions) == question), None)
        if target is None and old_question:  # کلید قبلی دیگر در پرسش تازه نیست؛ همان ردیف را پیدا کن
            target = next(((i, key) for i, key, _ in rows if normalize(key) and normalize(key) in normalize(old_question)
                           and _alias_owner(key, questions) is None), None)
        if target is not None:
            i, key = target
            new_key = key if normalize(key) in normalize(question) else question
            if aliases:
                lines[i] = " | ".join([new_key] + aliases)
            else:
                del lines[i]
        elif aliases:
            lines.append(" | ".join([question] + aliases))
        self.app.store.doc_set("faq_aliases", "\n".join(lines) + "\n")

    def faq_from_kb(self, **_: Any) -> List[dict]:
        questions = self._all_questions()
        owned: Dict[str, List[str]] = {}
        for _i, key, phrases in _alias_rows(self._aliases_raw()):
            owner = _alias_owner(key, questions)
            if owner is not None:
                owned.setdefault(owner, []).extend(phrases)
        return [{"question": f["question"], "answer": f["answer"], "aliases": list(dict.fromkeys(owned.get(f["question"], []))), "hits": self.app.store.faq_hit_counts().get(f["question"], {"direct": 0, "model": 0})}
                for f in self.app.knowledge.kb_faqs]

    def user_message_draft(self, params: Dict[str, str], **_: Any) -> dict:
        """پیش‌نویس پیام به کاربر از روی گفتگوی اخیر او؛ چیزی ارسال نمی‌شود."""
        rows = self.app.store.history_for_chat(params["chat"]) or []
        turns = []
        for r in rows[-6:]:
            if r.get("question"): turns.append("کاربر: " + str(r["question"])[:400])
            if r.get("answer"): turns.append("پاسخ: " + str(r["answer"])[:300])
        if not turns:
            raise HTTPError(409, "گفتگوی قابل استفاده‌ای برای این کاربر پیدا نشد.")
        user = "گفتگوی اخیر:\n" + "\n".join(turns) + "\n\nپیش‌نویس پیام کوتاه برای کاربر بنویس."
        try:
            raw, _usage = self.app.llm.ask(_USER_DRAFT_SYSTEM, [{"role": "user", "content": user}], "admin-draft", max_tokens=600)
        except BridgeError as exc:
            raise HTTPError(502, "پیش‌نویس با مدل ممکن نشد: " + str(exc)[:200])
        text = re.sub(r"^```[a-z]*\s*|\s*```$", "", (raw or "").strip()).strip()
        if not text:
            raise HTTPError(502, "مدل متنی برنگرداند؛ دوباره امتحان کنید.")
        return {"text": text[:3500]}

    def user_message_send(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        """پیام دستی پشتیبان به کاربر؛ در گفتگو ثبت می‌شود تا در لاگ و نمایش گفتگو دیده شود."""
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        text = str(body.get("text") or "").strip()
        if not text:
            raise ValueError("متن پیام را وارد کنید.")
        if len(text) > 3500:
            raise ValueError("متن پیام بیش از ۳۵۰۰ نویسه است.")
        was_in_support = self.app.store.support_user_get(params["chat"]) is not None
        has_open_ticket = self.app.store.ticket_open_for_chat(params["chat"]) is not None
        try:
            if has_open_ticket:
                # کاربر منتظر پاسخ است: همان مسیر پاسخ ارجاع؛ ارجاعش بسته می‌شود و از «منتظر کارشناس» داشبورد حذف می‌شود
                self.app.operator_reply(params["chat"], text, via="panel")
            else:
                self.app.bale.send_message(params["chat"], text)
                self.app.store.add_history({"user_id": params["chat"], "answer": text, "route": "referral.expert_reply"})
        except BridgeError as exc:
            raise HTTPError(502, "ارسال پیام به کاربر ناموفق بود: " + str(exc)[:200])
        # پس از پاسخ کارشناس در صفحهٔ گفتگوها، کاربرِ در حالت پشتیبان (دستی یا خودکار) به پاسخ خودکار ربات برمی‌گردد
        self.app.store.support_user_remove(params["chat"])
        return {"ok": True, "released": was_in_support, "ticket_closed": has_open_ticket}

    def user_file_send(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        """فایل کارشناس برای کاربر از صفحه گفتگوها (JSON با فایل base64). متن اختیاری به‌عنوان توضیح فایل می‌رود."""
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        name = re.sub(r"[\\/\x00-\x1f]", "_", _text(body, "filename", 200)).strip(" .") or "file"
        caption = str(body.get("text") or "").strip()[:1000]
        try:
            data = base64.b64decode(str(body.get("data") or ""), validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("فایل نامعتبر است.")
        if not data:
            raise ValueError("فایل خالی است.")
        if len(data) > MAX_REPLY_FILE:
            raise HTTPError(413, f"حجم فایل بیش از {MAX_REPLY_FILE // (1024 * 1024)} مگابایت است.")
        was_in_support = self.app.store.support_user_get(params["chat"]) is not None
        try:
            self.app.operator_reply_file(params["chat"], name, data, caption, via="panel")
        except BridgeError as exc:
            raise HTTPError(502, "ارسال فایل به کاربر ناموفق بود: " + str(exc)[:200])
        self.app.store.support_user_remove(params["chat"])  # کاربر دستی هم برمی‌گردد (پاسخ از مسیر ارجاع فقط کاربر خودکار را آزاد می‌کرد)
        return {"ok": True, "released": was_in_support}

    def reply_improve(self, body: Any, **_: Any) -> dict:
        """بهبود متن پیش‌نویس کارشناس با مدل؛ چیزی ارسال یا ذخیره نمی‌شود و متن در فرم می‌آید تا کارشناس بازبینی کند."""
        text = _text(body, "text", 4000)
        question = _text(body, "question", 500) if body.get("question") else ""
        user = (f"پرسش کاربر: {question}\n" if question else "") + f"متن پیش‌نویس کارشناس:\n{text}"
        try:
            raw, _usage = self.app.llm.ask(_REPLY_IMPROVE_SYSTEM, [{"role": "user", "content": user}], "admin-improve", max_tokens=1200)
        except BridgeError as exc:
            raise HTTPError(502, "بهبود متن با مدل ممکن نشد: " + str(exc)[:200])
        improved = re.sub(r"^```[a-z]*\s*|\s*```$", "", (raw or "").strip()).strip()
        if not improved:
            raise HTTPError(502, "مدل متنی برنگرداند؛ دوباره امتحان کنید.")
        return {"text": improved[:4000]}

    def faq_suggest_aliases(self, body: Any, **_: Any) -> dict:
        """پیشنهاد عبارت‌های مشابه با مدل؛ چیزی ذخیره نمی‌شود و پیشنهادها در فرم می‌آیند تا کارشناس بازبینی کند."""
        question = _text(body, "question", 500)
        existing = _str_list(body, "aliases", 20, 200)
        user = f"پرسش: {question}"
        if existing:
            user += "\nعبارت‌های موجود (تکراری پیشنهاد نده): " + "؛ ".join(existing)
        try:
            raw, _usage = self.app.llm.ask(_ALIAS_SUGGEST_SYSTEM, [{"role": "user", "content": user}], "admin-aliases", max_tokens=400)
        except BridgeError as exc:
            raise HTTPError(502, "پیشنهاد عبارت از مدل ممکن نشد: " + str(exc)[:200])
        text = re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip()
        try:
            data = json.loads(text)
        except ValueError:
            raise HTTPError(502, "پاسخ مدل قابل‌خواندن نبود؛ دوباره تلاش کنید.")
        items = data.get("aliases") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise HTTPError(502, "پاسخ مدل قالب درستی نداشت؛ دوباره تلاش کنید.")
        seen = {normalize(question)} | {normalize(x) for x in existing}
        out: List[str] = []
        for it in items:
            if not isinstance(it, str):
                continue
            s = " ".join(it.split())
            k = normalize(s)
            if s and len(s) <= 150 and k not in seen and "|" not in s:
                seen.add(k)
                out.append(s)
        return {"aliases": out[:8]}

    def kb_targets(self, **_: Any) -> dict:
        lines = self.app.knowledge.read_raw().replace("\r\n", "\n").split("\n")
        return {"services": [t for t in (_kb_service_title(ln) for ln in lines) if t]}

    def kb_import_suggest(self, body: Any, **_: Any) -> dict:
        """از متن خام (فایل یا چسباندن): عنوان و پیش‌نویس می‌سازد، جای قرارگیری را پیشنهاد می‌دهد و مقادیر حساس را ماسک می‌کند. چیزی ذخیره نمی‌شود."""
        filename = _text(body, "filename", 200, required=False)
        raw = _text(body, "text", 200_000, required=False)
        encoded = body.get("data") if isinstance(body, dict) else None
        if encoded:
            if not isinstance(encoded, str):
                raise ValueError("دادهٔ فایل نامعتبر است.")
            if not filename.lower().endswith(".docx"):
                raise ValueError("برای فایل Word فقط قالب .docx پشتیبانی می‌شود.")
            try:
                file_data = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("دادهٔ فایل Word قابل خواندن نیست.") from exc
            if len(file_data) > 6_000_000:
                raise ValueError("حجم فایل Word بیش از حد مجاز است.")
            raw = _docx_to_text(file_data)
            if len(raw) > 200_000:
                raise ValueError("متن استخراج‌شده از فایل Word بیش از ۲۰۰ هزار کاراکتر است.")
        if not raw.strip():
            raise ValueError("فایل یا متن خام خالی است.")
        masked, findings = _mask_secrets(raw.replace("\r\n", "\n"))
        title = _kb_title_from(filename, masked)
        target = {"kind": "new", "title": ""}
        level = ""
        try:
            sel = self.app.knowledge.select(masked)
            level = sel.level or ""
            if sel.ranked and level in ("high", "medium"):
                top = sel.ranked[0][1]
                if top.service is not None and top.service >= 0:
                    lines = self.app.knowledge.read_raw().replace("\r\n", "\n").split("\n")
                    svc = next((_kb_service_title(ln) for ln in lines if _kb_service_title(ln) and (_kb_service_title(ln) in top.title or top.title in _kb_service_title(ln))), None)
                    if svc:
                        target = {"kind": "service", "title": svc}
        except Exception:
            logger.exception("پیشنهاد جای قرارگیری ممکن نشد؛ مطلب به‌عنوان بخش جدید پیشنهاد می‌شود")
        return {"title": title, "target": target, "level": level, "draft": _kb_draft_body(masked),
                "findings": sorted(set(findings)), "masked_count": len(findings)}

    def kb_add(self, body: Any, **_: Any) -> dict:
        """افزودن یک مطلب ساختاریافته به پایگاه دانش؛ با preview فقط بررسی می‌شود و چیزی ذخیره نمی‌شود."""
        kind = _text(body, "type", 20)
        if kind not in ("service", "section", "faq"):
            raise ValueError("نوع مطلب نامعتبر است.")
        preview = bool(body.get("preview"))
        raw = self.app.knowledge.read_raw()
        lines = raw.replace("\r\n", "\n").split("\n")
        aliases: List[str] = []
        if kind == "service":
            title = _text(body, "title", 120)
            if any(_kb_service_title(ln) == title for ln in lines):
                raise ValueError(f"سرویسی با عنوان «{title}» از قبل وجود دارد.")
            block = [_SERVICE_PREFIX + title] + _kb_body_lines(_text(body, "body", 200_000, required=False))
            pos = _kb_place(lines, "service", None)
        elif kind == "section":
            title = _text(body, "title", 120)
            if title.startswith("#"):
                raise ValueError("عنوان بخش نباید با «#» شروع شود؛ خود سیستم تیتر را می‌گذارد.")
            if any(ln.strip() == "## " + title for ln in lines):
                raise ValueError(f"بخشی با عنوان «{title}» از قبل وجود دارد.")
            block = ["## " + title] + _kb_body_lines(_text(body, "body", 200_000, required=False))
            target_service = _text(body, "target_service", 120, required=False) or None
            pos = _kb_place(lines, "section", target_service)
        else:
            question = _text(body, "question", 500)
            answer = _text(body, "answer", 4000)
            target = _text(body, "target", 200, required=False) or "general"
            aliases = _str_list(body, "aliases", 20, 200)
            if "|" in question and aliases:
                raise ValueError("پرسشی که عبارت مشابه دارد نباید «|» داشته باشد.")
            if question in {f[0] for f in self.app.knowledge.faqs}:
                raise ValueError("این پرسش متداول از قبل وجود دارد؛ همان را ویرایش کنید.")
            block = _kb_faq_lines(question, answer)
            pos = _kb_place(lines, "faq", target)
        new_lines = _kb_insert(lines, pos, block)
        if kind == "service":
            new_lines = _kb_index_row(new_lines, title, block)
        new_text = "\n".join(new_lines)
        report = validate_knowledge_text(new_text)
        if report["errors"]:
            raise ValueError("؛ ".join(report["errors"]))
        snippet = "\n".join(block)
        if preview:
            return {"preview": True, "report": report, "snippet": snippet}
        result = self.app.save_knowledge(new_text, sha_of(raw), f"افزودن {kind} از فرم")
        if kind == "faq" and aliases:
            self._set_kb_aliases(question, aliases)
            self.app.admin_faqs_changed()
        return {"preview": False, "report": result.get("report"), "version": result.get("version"), "snippet": snippet}

    # ── پایگاه دانش ──
    def kb_get(self, **_: Any) -> dict:
        raw = self.app.knowledge.read_raw()
        return {"text": raw, "version": sha_of(raw), "chars": len(raw), "report": validate_knowledge_text(raw)}

    def kb_validate(self, body: Any, **_: Any) -> dict:
        return validate_knowledge_text(_text(body, "text", 2_000_000, required=False))

    def kb_save(self, body: Any, **_: Any) -> dict:
        text = _text(body, "text", 2_000_000)
        base = body.get("base_version")
        if base is not None and not isinstance(base, str):
            raise ValueError("base_version نامعتبر است.")
        return self.app.save_knowledge(text, base, _text(body, "note", 200, required=False))

    def kb_versions(self, **_: Any) -> List[dict]:
        return self.app.store.kb_versions()

    def kb_version(self, params: Dict[str, str], **_: Any) -> dict:
        v = self.app.store.kb_version_get(int(params["id"]))
        if not v:
            raise HTTPError(404, "نسخه پیدا نشد.")
        return v

    def kb_diff(self, params: Dict[str, str], **_: Any) -> dict:
        v = self.app.store.kb_version_get(int(params["id"]))
        if not v:
            raise HTTPError(404, "نسخه پیدا نشد.")
        current = self.app.knowledge.read_raw().splitlines()
        lines = list(difflib.unified_diff(v["text"].splitlines(), current, "نسخهٔ انتخاب‌شده", "نسخهٔ فعلی", lineterm="", n=2))
        return {"diff": lines[:3000], "truncated": len(lines) > 3000}

    # ── حافظهٔ پاسخ‌ها (data/answer_memory.txt) ──
    def memory_list(self, query: Dict[str, str], **_: Any) -> dict:
        from .pipeline import parse_llm_answer  # وارد نکردن در سطح ماژول: جلوگیری از وابستگی چرخشی
        scope = query.get("scope", "all")
        if scope not in {"all", "global", "user"}:
            scope = "all"
        limit = min(max(int(query.get("limit") or 30), 1), 200)
        offset = max(int(query.get("offset") or 0), 0)
        items, total = self.app.cache.list_entries(scope, query.get("q", ""), offset, limit)
        for it in items:
            raw = it.pop("raw")
            try:
                it["answer"] = parse_llm_answer(raw, self.app.s.llm_max_response_chars).get("responseText", "")
            except Exception:
                it["answer"] = raw[:1000]
        return {"items": items, "total": total, "limit": limit, "offset": offset, "stats": self.app.cache.stats()}

    def memory_delete(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.cache.delete_ids([params["id"]]):
            raise HTTPError(404, "این پاسخ در حافظه پیدا نشد؛ شاید منقضی یا پاک شده باشد.")
        return {"deleted": 1, "stats": self.app.cache.stats()}

    # ── شماره نسخه و تاریخ دستی (فقط از همین رایانه) ──
    _PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

    def _version_view(self) -> dict:
        info, code = release.info(), release.seed_info()
        return {"version": info["version"], "updated_at": info["updated_at"], "updated_at_iso": info["updated_at_iso"],
                "code_version": code["version"], "code_updated_at": code["updated_at"]}

    def version_get(self, **_: Any) -> dict:
        return self._version_view()

    def version_put(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        raw_version = ""
        raw_date = str(body.get("updated_at") or "").strip().translate(self._PERSIAN_DIGITS)
        new_version = None
        if raw_version:
            if len(raw_version) > 20 or not re.fullmatch(r"\d+(\.\d+){1,3}", raw_version):
                raise ValueError("شماره نسخه باید مثل 8.5.2 باشد (حداکثر ۲۰ نویسه).")
            new_version = raw_version
        new_date = None
        if raw_date:
            m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", raw_date)
            if not m or not is_valid_jalali(*map(int, m.groups())):
                raise ValueError("تاریخ باید شمسی و به شکل 1405/07/26 باشد.")
            new_date = date(*jalali_to_gregorian(*map(int, m.groups())))
        if new_version is None and new_date is None:
            raise ValueError("حداقل یکی از «شماره نسخه» یا «تاریخ» را وارد کنید (فیلد خالی بدون تغییر می‌ماند).")
        release.update(self.app.store, new_version, new_date)
        return self._version_view()

    def version_reset(self, **_: Any) -> dict:
        """همگام‌سازی صریح با مقدار فایل version.py؛ به‌طور خودکار هیچ‌وقت اتفاق نمی‌افتد."""
        release.reset_to_code(self.app.store)
        return self._version_view()

    def update_check(self, **_: Any) -> dict:
        try:
            return updater.check_update()
        except Exception as exc:
            logger.warning("بررسی بروزرسانی ناموفق بود: %s", exc)
            return {
                "supported": False,
                "update_available": False,
                "current_version": release.info()["version"],
                "message": f"بررسی بروزرسانی ناموفق بود: {exc}",
            }

    def update_install(self, **_: Any) -> dict:
        result = updater.schedule_update()
        if result.get("restarting"):
            def _stop_for_update() -> None:
                time.sleep(0.8)
                self.app.stop()
                os._exit(0)
            threading.Thread(target=_stop_for_update, name="update-restart", daemon=True).start()
        return result

    # ── حالت پشتیبان: پیام این کاربران فقط به پشتیبان‌ها می‌رود ──
    def users_list(self, **_: Any) -> dict:
        return {"items": self.app.store.support_user_list(), "auto_after_referral": self.app.store.support_auto_enabled()}

    def users_add(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        chat = str(body.get("chat_id") or "").strip().translate(self._PERSIAN_DIGITS)
        if not re.fullmatch(r"-?\d{3,20}", chat):
            raise ValueError("شناسهٔ چت باید عدد باشد (مثلاً 123456789).")
        name = " ".join(str(body.get("name") or "").split())[:40]
        if not self.app.store.support_user_add(chat, name or f"کاربر {chat}", "manual"):
            raise ConflictError("این کاربر از قبل در حالت پشتیبان است.")
        return self.app.store.support_user_get(chat)

    def users_remove(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.store.support_user_remove(params["id"]):
            raise HTTPError(404, "کاربر در حالت پشتیبان پیدا نشد.")
        return {"ok": True}

    def users_auto_set(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
            raise ValueError("مقدار «enabled» باید درست یا نادرست باشد.")
        self.app.store.support_auto_set(body["enabled"])
        return self.users_list()

    def support_list(self, **_: Any) -> dict:
        return {"items": self.app.staff.listing(), "limit": STAFF_LIMIT}

    def support_add(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        return self.app.staff.add(body.get("chat_id"), body.get("name"))

    def support_remove(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.staff.remove(params["id"]):
            raise HTTPError(404, "پشتیبان پیدا نشد.")
        return {"ok": True}

    def support_test(self, **_: Any) -> dict:
        """پیام آزمایشی به همهٔ پشتیبان‌ها؛ خطای یک نفر مانع ارسال به بقیه نمی‌شود."""
        sent, failed = [], []
        for chat in self.app.staff.ids():
            try:
                self.app.bale.send_message(chat, "✅ پیام آزمایشی از پنل مدیریت: این چت به‌عنوان پشتیبان ربات ثبت شده است.")
                sent.append(chat)
            except BridgeError as exc:
                failed.append({"chat_id": chat, "error": str(exc)})
        if not sent:
            raise HTTPError(502, "ارسال به هیچ‌کدام از پشتیبان‌ها انجام نشد.")
        return {"sent": sent, "failed": failed}

    def memory_clear(self, **_: Any) -> dict:
        n = self.app.cache.clear()
        return {"cleared": n, "stats": self.app.cache.stats()}

    def memory_export(self, **_: Any) -> dict:
        if not self.app.cache.write_mirror():
            raise HTTPError(500, "نوشتن فایل نمود انجام نشد؛ جزئیات در لاگ برنامه است.")
        return {"written": True, "stats": self.app.cache.stats()}

    # ── لاگ و گفتگو ──
    @staticmethod
    def _gregorian_date(value: str) -> str:
        """فیلتر تاریخ را به YYYY-MM-DD میلادی برمی‌گرداند؛ ورودی شمسی (۱۴۰۵/۰۷/۱۳) هم پذیرفته می‌شود."""
        value = value.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        if not value:
            return ""
        m = re.fullmatch(r"(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})", value)
        if not m:
            raise ValueError("تاریخ باید به شکل ۱۴۰۵/۰۷/۱۳ باشد.")
        y, mo, d = (int(x) for x in m.groups())
        if y < 1700:  # شمسی
            if not is_valid_jalali(y, mo, d):
                raise ValueError("تاریخ شمسی نامعتبر است.")
            y, mo, d = jalali_to_gregorian(y, mo, d)
        return f"{y:04d}-{mo:02d}-{d:02d}"

    def _filters(self, query: Dict[str, str]) -> Dict[str, str]:
        out = {k: query.get(k, "") for k in ("q", "chat_id", "status")}
        out["date_from"] = self._gregorian_date(query.get("date_from", ""))
        out["date_to"] = self._gregorian_date(query.get("date_to", ""))
        return out

    def logs(self, query: Dict[str, str], **_: Any) -> dict:
        limit = max(1, min(200, int(query.get("limit") or 50)))
        offset = max(0, int(query.get("offset") or 0))
        items, total = self.app.store.query_history(self._filters(query), limit, offset)
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    # ── کاربران و ارسال پیام ──
    _DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

    def syslog_list(self, query: Dict[str, str], **_: Any) -> dict:
        """رویدادهای سیستم (همان خط‌های کنسول)، جدیدترین اول؛ فیلتر سطح حداقل و جست‌وجو."""
        limit = max(1, min(1000, int(query.get("limit") or 300)))
        return {"items": SYSLOG.items(query.get("level", ""), query.get("q", ""), limit), "capacity": SYSLOG_LIMIT}

    def users(self, query: Dict[str, str], **_: Any) -> dict:
        limit = max(1, min(100, int(query.get("limit") or 30)))
        offset = max(0, int(query.get("offset") or 0))
        support_only = str(query.get("support_only", "")).lower() in ("1", "true", "yes")
        # گفتگوهای کارشناسان هم در فهرست دیده می‌شوند (پیام‌های آن‌ها به‌عنوان کاربر ثبت شده)؛ با is_staff مشخص می‌شوند
        items, total, total_messages = self.app.store.users_query(self._filters(query), [], limit, offset, support_only)
        staff = set(self.app.staff.ids())
        for it in items:
            it["is_staff"] = str(it["chat_id"]) in staff
        in_support = {str(x["chat_id"]) for x in self.app.store.support_user_list()}
        for it in items:
            it["in_support"] = str(it["chat_id"]) in in_support
        return {"items": items, "total": total, "total_messages": total_messages, "limit": limit, "offset": offset}

    def user_note_get(self, params: Dict[str, str], **_: Any) -> dict:
        """یادداشت داخلی پشتیبان دربارهٔ یک کاربر؛ فقط در پنل نمایش داده می‌شود و به کاربر فرستاده نمی‌شود."""
        row = self.app.store.note_get(params["chat"])
        if not row:
            return {"note": "", "updated": None}
        return {"note": row["note"], "updated": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(row["updated"]))}

    def user_note_set(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        text = _text(body, "text", 2000, required=False)
        self.app.store.note_set(params["chat"], text)
        updated = time.strftime("%Y-%m-%dT%H:%M:%S") if text else None
        return {"ok": True, "note": text, "updated": updated}

    def user_stats(self, params: Dict[str, str], **_: Any) -> dict:
        """آمار پاسخ‌های یک کاربر به تفکیک دسته (مدل، FAQ، حافظه، ارجاع، پاسخ کارشناس و ...)؛ برای پنل پروفایل گفتگوها."""
        by_category = self.app.store.user_route_stats(params["chat"])
        given = self.app.store.satisfaction_get(params["chat"])  # امتیاز /rate همین کاربر (یک‌بار)؛ None = هنوز نداده
        return {"by_category": by_category, "satisfaction": {"rating": given["rating"], "ts": given["ts"]} if given else None}

    def send_private(self, body: Any, **_: Any) -> dict:
        chat_id = _text(body, "chat_id", 30).translate(self._DIGITS)
        text = _text(body, "text", 4000)
        if not re.fullmatch(r"\d{1,20}", chat_id):
            raise ValueError("چت آی‌دی باید فقط عدد باشد.")
        parts = split_text(text, self.app.s.max_message_length)
        sent = 0
        try:
            for part in parts:
                self.app.bale.send_message(chat_id, part)
                sent += 1
        except BridgeError as exc:
            raise HTTPError(502, f"ارسال ناموفق بود ({sent} از {len(parts)} بخش ارسال شد): {exc}")
        return {"ok": True, "parts": len(parts)}

    def blocks_list(self, **_: Any) -> dict:
        """کاربران بلاک‌شده (دائم یا موقت) برای نمایش در فهرست کاربران."""
        items = []
        for r in self.app.store.block_list():
            items.append({
                "chat_id": r["chat_id"], "permanent": r["until"] is None,
                "until": None if r["until"] is None else time.strftime("%Y-%m-%d %H:%M", time.localtime(r["until"])),
                "reason": r["reason"],
            })
        return {"items": items}

    def user_block(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        """بلاک دائم یا موقت یک کاربر. پشتیبان‌ها قابل بلاک نیستند."""
        chat = params["chat"]
        if self.app.staff.is_staff(chat):
            raise HTTPError(409, "پشتیبان را نمی‌توان بلاک کرد.")
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        reason = " ".join(str(body.get("reason") or "").split())[:200]
        mode = body.get("mode")
        if mode == "perm":
            minutes = None
        elif mode == "temp":
            try:
                minutes = int(body.get("minutes"))
            except (TypeError, ValueError):
                raise ValueError("مدت بلاک موقت نامعتبر است.")
            if not 1 <= minutes <= 525600:
                raise ValueError("مدت بلاک موقت باید بین ۱ دقیقه تا ۳۶۵ روز باشد.")
        else:
            raise ValueError("نوع بلاک باید «موقت» یا «دائم» باشد.")
        self.app.store.block_set(chat, minutes, reason)
        return {"ok": True}

    def user_unblock(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.store.block_remove(params["chat"]):
            raise HTTPError(404, "این کاربر بلاک نیست.")
        return {"ok": True}

    def broadcast(self, body: Any, **_: Any) -> dict:
        """ارسال همگانی دو مرحله‌ای: مرحلهٔ اول تعداد گیرندگان و یک توکن کوتاه‌مدت می‌دهد؛ مرحلهٔ دوم فقط با همان توکن، همان متن و همان تعداد ارسال می‌کند."""
        text = _text(body, "text", 4000)
        store = self.app.store
        ids = store.user_ids(self.app.staff.ids())
        if not ids:
            raise HTTPError(409, "هنوز کاربری با ربات گفتگو نکرده است.")
        now = time.time()
        pending = getattr(self, "_bc_tokens", {})
        pending = {t: v for t, v in pending.items() if v["exp"] > now}
        self._bc_tokens = pending
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        token = str(body.get("confirm_token") or "") if isinstance(body, dict) else ""
        if not token:
            tok = secrets.token_urlsafe(16)
            pending[tok] = {"digest": digest, "n": len(ids), "exp": now + 300}
            return {"needs_confirm": True, "recipients": len(ids), "token": tok}
        entry = pending.pop(token, None)
        if entry is None or entry["digest"] != digest or entry["n"] != len(ids):
            raise HTTPError(409, "تأیید منقضی یا نامعتبر است، یا تعداد گیرندگان تغییر کرده است. دوباره بفرستید.")
        parts = split_text(text, self.app.s.max_message_length)
        batch = int(time.time() * 1000)
        queued = 0
        # همهٔ درج‌ها در یک تراکنش: به‌جای یک fsync برای هر گیرنده/بخش، یک کامیت؛ و اگر وسطش خطایی بود، صف نیمه‌کاره نمی‌ماند
        with store.transaction():
            for cid in ids:
                for j, part in enumerate(parts):
                    if store.outbox_add(cid, part, f"bc:{batch}:{cid}:{j}"):
                        queued += 1
        return {"recipients": len(ids), "queued": queued}

    def log_statuses(self, **_: Any) -> List[str]:
        return self.app.store.history_statuses()

    def route_registry(self, **_: Any) -> List[Dict[str, Any]]:
        """رجیستری مسیرهای پاسخ برای پنل: کد پایدار، دسته، گروه، برچسب نمایشی و رنگ."""
        return [
            {"code": r.code, "category": r.category, "group": GROUP_OF_CATEGORY[r.category], "title": r.title_fa,
             "label": label(r.code), "tone": tone_of(r.code), "uses_model": r.uses_model}
            for r in ROUTES.values()
        ]

    def logs_csv(self, query: Dict[str, str], **_: Any) -> RawResponse:
        support_only = str(query.get("support_only", "")).lower() in ("1", "true", "yes")
        rows = self.app.store.export_history(self._filters(query), support_only=support_only)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(HISTORY_COLUMNS)
        for r in rows:
            writer.writerow([_csv_safe(x) for x in (
                r["message_id"], format_jalali(r["ts"]), r["user_id"], r["user_name"], r["username"], r["question"], r["answer"],
                "بله" if r["referral"] else "خیر", r["status"], r["tok_in"], r["tok_out"],
            )])
        return RawResponse(("\ufeff" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", "chat_history.csv")

    def conversation(self, params: Dict[str, str], **_: Any) -> List[dict]:
        return self.app.store.history_for_chat(params["chat_id"])

    def conversation_image(self, params: Dict[str, str], **_: Any) -> RawResponse:
        media = self.app.store.history_media(params["chat_id"], int(params["history_id"]))
        if not media:
            raise HTTPError(404, "تصویر پیدا نشد.")
        try:
            data = self.app.bale.download_file(media["media_file_id"], self.app.s.image_max_bytes)
        except Exception as exc:
            raise HTTPError(404, "دریافت تصویر ممکن نشد.") from exc
        mime = sniff_image_mime(data)
        if not mime:
            raise HTTPError(415, "قالب تصویر پشتیبانی نمی‌شود.")
        return RawResponse(data, mime)

    # ── ارجاع‌ها (صندوق باز + آرشیو) ──
    def tickets(self, query: Dict[str, str], **_: Any) -> dict:
        status = query.get("status") or "open"
        if status not in {"open", "answered", "dismissed", "all"}:
            raise ValueError("وضعیت نامعتبر است.")
        limit = max(1, min(100, int(query.get("limit") or 20)))
        offset = max(0, int(query.get("offset") or 0))
        items, total = self.app.store.ticket_query(status, query.get("q", ""), limit, offset)
        return {"items": items, "total": total, "limit": limit, "offset": offset, "counts": self.app.store.ticket_counts(), "now": time.time()}

    def ticket_reply(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        text = _text(body, "text", 4000)
        ticket = self.app.store.ticket_get(int(params["id"]))
        if not ticket:
            raise HTTPError(404, "ارجاع پیدا نشد.")
        if ticket["status"] != "open":
            raise HTTPError(409, "این ارجاع قبلاً بسته شده است (شاید از چت بله پاسخ داده شده).")
        try:
            return self.app.operator_reply(ticket["chat_id"], text, via="panel")
        except BridgeError as exc:
            raise HTTPError(502, f"ارسال به کاربر ناموفق بود؛ ارجاع همچنان باز است: {exc}")

    def ticket_reply_file(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        """پاسخ کارشناس همراه با فایل (بدنهٔ JSON با فایل base64). متن به‌عنوان توضیح فایل می‌رود و اختیاری است."""
        name = re.sub(r"[\\/\x00-\x1f]", "_", _text(body, "filename", 200)).strip(" .") or "file"
        caption = str(body.get("text") or "").strip()[:1000]
        try:
            data = base64.b64decode(str(body.get("data") or ""), validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("فایل نامعتبر است.")
        if not data:
            raise ValueError("فایل خالی است.")
        if len(data) > MAX_REPLY_FILE:
            raise HTTPError(413, f"حجم فایل بیش از {MAX_REPLY_FILE // (1024 * 1024)} مگابایت است.")
        ticket = self.app.store.ticket_get(int(params["id"]))
        if not ticket:
            raise HTTPError(404, "ارجاع پیدا نشد.")
        if ticket["status"] != "open":
            raise HTTPError(409, "این ارجاع قبلاً بسته شده است (شاید از چت بله پاسخ داده شده).")
        try:
            return self.app.operator_reply_file(ticket["chat_id"], name, data, caption, via="panel")
        except BridgeError as exc:
            raise HTTPError(502, f"ارسال فایل به کاربر ناموفق بود؛ ارجاع همچنان باز است: {exc}")

    def ticket_dismiss(self, params: Dict[str, str], **_: Any) -> dict:
        ticket = self.app.store.ticket_resolve(int(params["id"]), "dismissed", via="panel")
        if not ticket:
            raise HTTPError(409, "ارجاع پیدا نشد یا قبلاً بسته شده است.")
        return ticket

    def ticket_reopen(self, params: Dict[str, str], **_: Any) -> dict:
        ticket = self.app.store.ticket_reopen(int(params["id"]))
        if not ticket:
            raise HTTPError(404, "ارجاع بسته‌شده‌ای با این شناسه پیدا نشد.")
        return ticket

    def tickets_csv(self, query: Dict[str, str], **_: Any) -> RawResponse:
        status = query.get("status") or "all"
        items, _total = self.app.store.ticket_query(status, query.get("q", ""), 100000, 0)
        names = {"open": "باز", "answered": "پاسخ‌داده‌شده", "dismissed": "بسته‌شده بدون پاسخ"}
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["شماره", "وضعیت", "تاریخ ایجاد", "تاریخ بسته‌شدن", "Chat ID", "نام کاربر", "نام لاتین بله", "پرسش‌های کاربر", "پاسخ کارشناس", "روش پاسخ"])
        for t in items:
            users = "\n---\n".join(m["text"] for m in t["thread"] if m.get("who") == "user")
            experts = "\n---\n".join(m["text"] for m in t["thread"] if m.get("who") == "expert")
            writer.writerow([_csv_safe(x) for x in (
                t["id"], names.get(t["status"], t["status"]), format_jalali(t["created"]), format_jalali(t["closed_at"]),
                t["chat_id"], t["user_name"], t["username"], users, experts, {"panel": "پنل", "bale": "چت بله"}.get(t["closed_via"] or "", ""),
            )])
        return RawResponse(("\ufeff" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", "tickets.csv")

    SUGGEST_READY = 3  # از این تعداد پرسش مشابه، گروه «آمادهٔ بازبینی» است و بالای صف می‌آید

    def suggestions(self, **_: Any) -> List[dict]:
        items = self.app.store.suggestion_list("pending")
        sizes: Dict[Any, int] = {}
        for it in items:  # تعداد پرسش‌های مشابه در صف: تکرار یک پرسش برای کارشناس قابل‌دیدن باشد
            if it.get("group_id"):
                sizes[it["group_id"]] = sizes.get(it["group_id"], 0) + 1
        for it in items:
            it["group_count"] = sizes.get(it.get("group_id"), 1) if it.get("group_id") else 1
            it["ready"] = it["group_count"] >= self.SUGGEST_READY
        # گروه‌های آماده بالاتر؛ داخل هر بخش جدیدترین اول (ترتیب پایدار)
        items.sort(key=lambda it: (not it["ready"], -it["group_count"]))
        return items

    def suggestion_accept(self, params: Dict[str, str], body: Any, **_: Any) -> dict:
        sid = int(params["id"])
        sug = self.app.store.suggestion_get(sid)
        if not sug or sug["status"] != "pending":
            raise HTTPError(404, "پیشنهاد پیدا نشد.")
        q, a, aliases = self._faq_payload(body)
        item = self._kb_faq_create(q, a, aliases, "پذیرش پیشنهاد به پرسش متداول")
        self.app.store.suggestion_set_status(sid, "accepted")
        return item

    def suggestion_reject(self, params: Dict[str, str], **_: Any) -> dict:
        if not self.app.store.suggestion_set_status(int(params["id"]), "rejected"):
            raise HTTPError(404, "پیشنهاد پیدا نشد.")
        return {"ok": True}

    # ── پرسش‌های بی‌پاسخ ──
    _DONE_KEY = "unanswered_done"
    _SUPPLEMENT_HEADING = _SUPPLEMENT_LINE

    def _unanswered_done(self) -> List[str]:
        try:
            data = json.loads(self.app.store.meta_get(self._DONE_KEY) or "[]")
        except ValueError:
            return []
        return [x for x in data if isinstance(x, str)] if isinstance(data, list) else []

    def _unanswered_mark(self, key: str) -> None:
        done = [x for x in self._unanswered_done() if x != key] + [key]
        self.app.store.meta_set(self._DONE_KEY, json.dumps(done[-3000:], ensure_ascii=False))

    @staticmethod
    def _unanswered_kind(route: str) -> str:
        if route == "faq.low_confidence":
            return "low_confidence"
        return "referral" if route in ROUTES and ROUTES[route].category.startswith("ارجاع") else "model_low"

    def _unanswered_rows(self, days: int, referrals: bool) -> List[dict]:
        """ردیف‌های بی‌پاسخ؛ ارجاع‌ها فقط وقتی referrals=True باشد (به‌طور پیش‌فرض در «ارجاع‌های باز» رسیدگی می‌شوند)."""
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.app.store.unanswered_rows(since)
        return rows if referrals else [r for r in rows if self._unanswered_kind(r.get("route") or "") != "referral"]

    def unanswered(self, query: Dict[str, str], **_: Any) -> Dict[str, Any]:
        days = max(1, min(180, int(query.get("days") or 30)))
        done = set(self._unanswered_done())
        groups: Dict[str, Dict[str, Any]] = {}
        for r in self._unanswered_rows(days, query.get("referrals") == "1"):
            question = r["question"] or ""
            if re.search(r"curl\b|https?://", question, re.I):
                continue
            key = AnswerCache.key(question)
            if not key or key in done:
                continue
            kind = self._unanswered_kind(r.get("route") or "")
            g = groups.setdefault(key, {"key": key, "question": mask_secrets(question)[:400], "count": 0, "users": set(), "last": r["ts"], "kinds": {}})
            g["count"] += 1
            g["users"].add(r["user_id"])
            g["kinds"][kind] = g["kinds"].get(kind, 0) + 1
        items = sorted(sorted(groups.values(), key=lambda g: g["last"], reverse=True), key=lambda g: -g["count"])[:100]
        for g in items:
            g["users"] = len(g["users"])
        return {"days": days, "items": items, "total": len(groups)}

    def unanswered_faq(self, body: Any, **_: Any) -> dict:
        """«تبدیل به FAQ»: پرسش و پاسخ بی‌پاسخ به متن پایگاه دانش (بخش پرسش‌های تکمیلی) می‌رود."""
        key = _text(body, "key", 500)
        q, a, aliases = self._faq_payload(body)
        item = self._kb_faq_create(q, a, aliases, "افزودن پرسش بی‌پاسخ به پرسش‌های متداول")
        self._unanswered_mark(key)
        return item

    def unanswered_kb(self, body: Any, **_: Any) -> dict:
        """سازگاری با پنل‌های قبلی: همان مسیر پرسش متداول در متن پایگاه دانش، بدون عبارت مشابه."""
        key = _text(body, "key", 500)
        result = self._kb_faq_create(_text(body, "question", 500), _text(body, "answer", 4000), [], "افزودن پرسش بی‌پاسخ به پایگاه دانش")
        self._unanswered_mark(key)
        return result

    def unanswered_send(self, body: Any, **_: Any) -> dict:
        """پاسخ را برای همهٔ کاربرانی که این پرسش (یا مشابهش) را پرسیده‌اند می‌فرستد؛ ارجاع باز آن‌ها آرشیو می‌شود."""
        key = _text(body, "key", 500)
        text = _text(body, "text", 4000)
        days = max(1, min(180, int(body.get("days") or 30)))
        users = list(dict.fromkeys(
            r["user_id"] for r in self._unanswered_rows(days, bool(body.get("referrals")))
            if r["user_id"] and AnswerCache.key(r["question"] or "") == key
        ))[:50]
        if not users:
            raise HTTPError(404, "کاربری برای این پرسش پیدا نشد.")
        sent, failed = 0, 0
        for chat_id in users:
            try:
                self.app.operator_reply(str(chat_id), text, via="panel")
                sent += 1
            except BridgeError as exc:
                failed += 1
                logger.warning("ارسال پاسخ پرسش بی‌پاسخ به %s ناموفق بود: %s", chat_id, exc)
        if not sent:
            raise HTTPError(502, "ارسال به هیچ کاربری انجام نشد.")
        return {"sent": sent, "failed": failed}

    def unanswered_dismiss(self, body: Any, **_: Any) -> dict:
        self._unanswered_mark(_text(body, "key", 500))
        return {"ok": True}

    # ── آزمایش پیام ──
    def dryrun(self, body: Any, **_: Any) -> dict:
        text = _text(body, "text", 20000)
        return preview_route(self.app, text, bool(body.get("chat_active")))

    def dryrun_correct(self, body: Any, **_: Any) -> dict:
        """اصلاح مسیر توسط پشتیبان: دستهٔ درست به‌عنوان نتیجهٔ مورد انتظار در ارزیابی ثبت می‌شود.
        «پاسخ از مدل» علاوه بر آن، همین پیام را از این به بعد در زمان اجرا مستقیم به مدل می‌فرستد؛ دستهٔ دیگر اصلاح قبلی را برمی‌دارد."""
        text = _text(body, "text", 1000)
        category = body.get("category") if isinstance(body, dict) else None
        if category not in SIX_STATUSES:
            raise ValueError("دستهٔ مسیر نامعتبر است.")
        faq_id = None
        faq_question = None
        if category == STATUS_FAQ:  # «پاسخ از FAQ»: باید پرسش متداول پاسخ‌دهنده انتخاب شود
            raw_question = body.get("faq_question")
            if isinstance(raw_question, str) and raw_question.strip():  # پرسش متداول پایگاه دانش
                faq_question = raw_question.strip()
                if not any(f["question"].strip() == faq_question for f in self.app.knowledge.kb_faqs):
                    raise ValueError("پرسش متداول پایگاه دانش انتخاب‌شده پیدا نشد.")
            else:  # پرسش متداول مدیریتی (پنل)
                try:
                    faq_id = int(body.get("faq_id"))
                except (TypeError, ValueError):
                    raise ValueError("برای «پاسخ از FAQ» یک پرسش متداول انتخاب کنید.")
                if not any(f["id"] == faq_id for f in self.app.store.faq_list()):
                    raise ValueError("پرسش متداول انتخاب‌شده پیدا نشد.")
        codes = codes_for_category(category)
        item = self.app.store.eval_case_add(*self._eval_payload({"q": text, "routes": codes}))
        if category == STATUS_MODEL:
            self.app.route_fixes.set_model(text)
        elif faq_question is not None:
            self.app.route_fixes.set_faq_question(text, faq_question)
        elif faq_id is not None:
            self.app.route_fixes.set_faq(text, faq_id)
        else:
            self.app.route_fixes.remove(text)
        self.app.evaluator.schedule(2.0)
        kind = "model" if category == STATUS_MODEL else ("faq" if (faq_id is not None or faq_question is not None) else None)
        return {"ok": True, "case": item, "category": category, "routes": codes, "route_fix": kind is not None, "route_fix_kind": kind}

    def route_bulk_correct(self, body: Any, **_: Any) -> dict:
        """اصلاح دسته‌ای مسیر از «آزمون ربات»: همهٔ پرسش‌های انتخاب‌شده به یک دسته (و در «پاسخ از FAQ»، به یک پرسش متداول) می‌روند.
        نتیجهٔ مورد انتظار با «پذیرفتن» ثبت می‌شود، پس هم موردهای ساختگی و هم موردهای ادمین درست حساب می‌شوند.
        «پاسخ از مدل» و «پاسخ از FAQ» رفتار زمان اجرا را هم برای همان متن‌ها تغییر می‌دهند. اگر یکی از شرط‌ها نادرست باشد، هیچ‌چیز نوشته نمی‌شود."""
        if not isinstance(body, dict):
            raise ValueError("ورودی نامعتبر است.")
        raw = body.get("texts")
        if not isinstance(raw, list) or not raw:
            raise ValueError("هیچ پرسشی انتخاب نشده است.")
        if len(raw) > BULK_CORRECT_LIMIT:
            raise ValueError(f"در هر بار حداکثر {BULK_CORRECT_LIMIT} پرسش را می‌توان اصلاح کرد.")
        texts: List[str] = []
        for t in raw:
            if not isinstance(t, str) or not t.strip():
                raise ValueError("متن یکی از پرسش‌ها نامعتبر است.")
            if len(t.strip()) > 1000:
                raise ValueError("متن یکی از پرسش‌ها بیشتر از ۱۰۰۰ نویسه است.")
            if t.strip() not in texts:
                texts.append(t.strip())
        category = body.get("category")
        if category not in SIX_STATUSES:
            raise ValueError("دستهٔ مسیر نامعتبر است.")
        faq_id = None
        faq_question = None
        if category == STATUS_FAQ:
            raw_question = body.get("faq_question")
            if isinstance(raw_question, str) and raw_question.strip():
                faq_question = raw_question.strip()
                if not any(f["question"].strip() == faq_question for f in self.app.knowledge.kb_faqs):
                    raise ValueError("پرسش متداول پایگاه دانش انتخاب‌شده پیدا نشد.")
            else:
                try:
                    faq_id = int(body.get("faq_id"))
                except (TypeError, ValueError):
                    raise ValueError("برای «پاسخ از FAQ» یک پرسش متداول انتخاب کنید.")
                if not any(f["id"] == faq_id for f in self.app.store.faq_list()):
                    raise ValueError("پرسش متداول انتخاب‌شده پیدا نشد.")
        # بررسی سقف‌ها پیش از هر نوشتن، تا اصلاح نیمه‌کاره نماند
        store, fixes = self.app.store, self.app.route_fixes
        accepted_now = {d["q"] for d in accepted_list(store)}
        new_accepted = len([t for t in texts if t not in accepted_now])
        if len(accepted_now) + new_accepted > ACCEPTED_LIMIT:
            raise ValueError(f"حداکثر {ACCEPTED_LIMIT} مسیر پذیرفته‌شده مجاز است؛ تعدادی را برگردانید.")
        if category in (STATUS_MODEL, STATUS_FAQ) and fixes.count() + len(texts) > FIXES_LIMIT:
            raise ValueError(f"حداکثر {FIXES_LIMIT} اصلاح مسیر مجاز است؛ تعدادی را حذف کنید.")
        codes = codes_for_category(category)
        for text in texts:
            accepted_add(store, text, codes)
            if category == STATUS_MODEL:
                fixes.set_model(text)
            elif faq_question is not None:
                fixes.set_faq_question(text, faq_question)
            elif faq_id is not None:
                fixes.set_faq(text, faq_id)
            else:
                fixes.remove(text)
        self.app.evaluator.schedule(2.0)
        kind = "model" if category == STATUS_MODEL else ("faq" if (faq_id is not None or faq_question is not None) else None)
        return {"ok": True, "count": len(texts), "category": category, "routes": codes, "route_fix_kind": kind}

    def output_rules_list(self, **_: Any) -> dict:
        return {"items": self.app.output_rules.list()}

    def output_rule_add(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        rule = self.app.output_rules.add(body.get("text", ""), body.get("forbid", ""), body.get("when", ""), body.get("answer", ""))
        return {"ok": True, "item": rule}

    def output_rule_remove(self, body: Any, **_: Any) -> dict:
        try:
            rid = int(body.get("id"))
        except (AttributeError, TypeError, ValueError):
            raise ValueError("شناسهٔ قاعده نامعتبر است.")
        if not self.app.output_rules.remove(rid):
            raise HTTPError(404, "این قاعده پیدا نشد.")
        return {"ok": True}

    def corrections_list(self, **_: Any) -> dict:
        return {"items": self.app.corrections.list()}

    def correction_add(self, body: Any, **_: Any) -> dict:
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        rule = self.app.corrections.add(body.get("question", ""), body.get("answer", ""), body.get("forbid", ""))
        return {"ok": True, "item": rule}

    def correction_remove(self, body: Any, **_: Any) -> dict:
        try:
            rid = int(body.get("id"))
        except (AttributeError, TypeError, ValueError):
            raise ValueError("شناسهٔ اصلاح نامعتبر است.")
        if not self.app.corrections.remove(rid):
            raise HTTPError(404, "این اصلاح پیدا نشد.")
        return {"ok": True}

    def route_fix_remove(self, body: Any, **_: Any) -> dict:
        text = _text(body, "text", 1000)
        if not self.app.route_fixes.remove(text):
            raise HTTPError(404, "برای این پیام اصلاح مسیر دستی ثبت نشده است.")
        return {"ok": True}

    # ── جدول مسیرها ──
    def routes(self) -> List[Tuple[str, "re.Pattern[str]", Callable[..., Any]]]:
        def R(method: str, pattern: str, fn: Callable[..., Any]):
            return method, re.compile("^" + pattern + "$"), fn

        return [
            R("GET", "/api/state", self.state), R("GET", "/api/stats", self.stats), R("GET", "/api/satisfaction", self.satisfaction), R("GET", "/api/credit", self.credit), R("GET", "/api/cost", self.cost),
            R("PUT", "/api/settings", self.save_settings),
            R("GET", "/api/tokens", self.tokens_list), R("POST", "/api/tokens", self.token_add), R("GET", "/api/models", self.models_list),
            R("PUT", r"/api/tokens/(?P<id>[0-9a-z]{3,16})", self.token_update), R("DELETE", r"/api/tokens/(?P<id>[0-9a-z]{3,16})", self.token_delete),
            R("POST", r"/api/tokens/(?P<id>[0-9a-z]{3,16})/activate", self.token_activate), R("POST", r"/api/tokens/(?P<id>[0-9a-z]{3,16})/test", self.token_test),
            R("POST", "/api/restart", self.restart_bot), R("POST", "/api/exit", self.exit_app),
            R("GET", "/api/backup", self.backup_get), R("POST", "/api/backup/export", self.backup_export),
            R("POST", "/api/backup/import", self.backup_import),
            R("GET", "/api/access", self.access_get), R("POST", "/api/access", self.access_save),
            R("GET", "/api/announcements", self.ann_list), R("POST", "/api/announcements", self.ann_create),
            R("PUT", r"/api/announcements/(?P<id>\d+)", self.ann_update), R("DELETE", r"/api/announcements/(?P<id>\d+)", self.ann_delete),
            R("GET", "/api/faqs", self.faq_list), R("GET", "/api/faqs/kb", self.faq_from_kb), R("PUT", "/api/faqs/kb", self.faq_kb_update), R("POST", "/api/faqs/kb/delete", self.faq_kb_delete), R("POST", "/api/faqs", self.faq_create), R("POST", "/api/faqs/suggest-aliases", self.faq_suggest_aliases), R("POST", "/api/reply/improve", self.reply_improve), R("POST", r"/api/users/(?P<chat>-?\d+)/draft", self.user_message_draft), R("POST", r"/api/users/(?P<chat>-?\d+)/message", self.user_message_send), R("POST", r"/api/users/(?P<chat>-?\d+)/file", self.user_file_send),
            R("PUT", r"/api/faqs/(?P<id>\d+)", self.faq_update), R("DELETE", r"/api/faqs/(?P<id>\d+)", self.faq_delete),
            R("GET", "/api/irrelevant", self.irrelevant_list), R("POST", "/api/irrelevant", self.irrelevant_create),
            R("GET", "/api/irrelevant/reply", self.irrelevant_reply_get), R("PUT", "/api/irrelevant/reply", self.irrelevant_reply_save),
            R("POST", "/api/irrelevant/reply/reset", self.irrelevant_reply_reset),
            R("POST", "/api/irrelevant/restore", self.irrelevant_restore), R("POST", "/api/irrelevant/test", self.irrelevant_test),
            R("PUT", r"/api/irrelevant/(?P<id>\d+)", self.irrelevant_update), R("DELETE", r"/api/irrelevant/(?P<id>\d+)", self.irrelevant_delete),
            R("GET", "/api/knowledge", self.kb_get), R("PUT", "/api/knowledge", self.kb_save),
            R("POST", "/api/knowledge/validate", self.kb_validate), R("POST", "/api/knowledge/add", self.kb_add), R("POST", "/api/knowledge/import/suggest", self.kb_import_suggest), R("GET", "/api/knowledge/targets", self.kb_targets), R("GET", "/api/knowledge/versions", self.kb_versions),
            R("GET", r"/api/knowledge/versions/(?P<id>\d+)", self.kb_version),
            R("GET", r"/api/knowledge/versions/(?P<id>\d+)/diff", self.kb_diff),
            R("GET", "/api/answer-memory", self.memory_list), R("POST", "/api/answer-memory/clear", self.memory_clear), R("POST", "/api/answer-memory/export", self.memory_export), R("GET", "/api/support/staff", self.support_list), R("GET", "/api/support/users", self.users_list), R("POST", "/api/support/users", self.users_add), R("DELETE", r"/api/support/users/(?P<id>-?\d+)", self.users_remove), R("PUT", "/api/support/auto", self.users_auto_set), R("POST", "/api/support/staff", self.support_add), R("DELETE", r"/api/support/staff/(?P<id>-?\d+)", self.support_remove), R("POST", "/api/support/test", self.support_test),
            R("DELETE", r"/api/answer-memory/(?P<id>[0-9a-f]{16})", self.memory_delete),
            R("GET", "/api/logs", self.logs), R("GET", "/api/logs/statuses", self.log_statuses), R("GET", "/api/routes", self.route_registry),
            R("GET", "/api/eval", self.eval_status), R("POST", "/api/eval/run", self.eval_run), R("PUT", "/api/eval/autorun", self.eval_autorun),
            R("POST", "/api/eval/cases", self.eval_case_create),
            R("POST", "/api/eval/accepted", self.eval_accepted_add), R("DELETE", r"/api/eval/accepted/(?P<id>\d+)", self.eval_accepted_delete), R("PUT", r"/api/eval/cases/(?P<id>\d+)", self.eval_case_update),
            R("DELETE", r"/api/eval/cases/(?P<id>\d+)", self.eval_case_delete),
            R("GET", "/api/colloquial", self.colloquial_get), R("PUT", "/api/colloquial", self.colloquial_save),
            R("POST", "/api/colloquial/reset", self.colloquial_reset), R("POST", "/api/colloquial/suggest", self.colloquial_suggest),
            R("GET", "/api/replies", self.replies_list), R("PUT", r"/api/replies/(?P<key>[a-z_0-9.]+)", self.reply_save), R("DELETE", r"/api/replies/(?P<key>[a-z_0-9.]+)", self.reply_delete),
            R("POST", r"/api/replies/(?P<key>[a-z_0-9.]+)/reset", self.reply_reset),
            R("POST", "/api/replies/custom", self.custom_reply_create),
            R("PUT", r"/api/replies/custom:(?P<id>\d+)", self.custom_reply_update), R("DELETE", r"/api/replies/custom:(?P<id>\d+)", self.custom_reply_delete),
            R("GET", "/api/logs.csv", self.logs_csv),
            R("GET", "/api/users", self.users), R("GET", "/api/syslog", self.syslog_list),
            R("POST", "/api/send/private", self.send_private), R("POST", "/api/send/broadcast", self.broadcast), R("GET", "/api/users/blocks", self.blocks_list), R("POST", r"/api/users/(?P<chat>-?\d+)/block", self.user_block), R("DELETE", r"/api/users/(?P<chat>-?\d+)/block", self.user_unblock), R("GET", r"/api/users/(?P<chat>-?\d+)/stats", self.user_stats), R("GET", r"/api/users/(?P<chat>-?\d+)/note", self.user_note_get), R("PUT", r"/api/users/(?P<chat>-?\d+)/note", self.user_note_set),
            R("GET", r"/api/conversation/(?P<chat_id>\d+)", self.conversation), R("GET", r"/api/conversation/(?P<chat_id>\d+)/image/(?P<history_id>\d+)", self.conversation_image),
            R("GET", "/api/tickets", self.tickets), R("GET", "/api/tickets.csv", self.tickets_csv),
            R("POST", r"/api/tickets/(?P<id>\d+)/reply", self.ticket_reply),
            R("POST", r"/api/tickets/(?P<id>\d+)/reply-file", self.ticket_reply_file),
            R("POST", r"/api/tickets/(?P<id>\d+)/dismiss", self.ticket_dismiss),
            R("POST", r"/api/tickets/(?P<id>\d+)/reopen", self.ticket_reopen),
            R("GET", "/api/suggestions", self.suggestions),
            R("POST", r"/api/suggestions/(?P<id>\d+)/accept", self.suggestion_accept),
            R("POST", r"/api/suggestions/(?P<id>\d+)/reject", self.suggestion_reject),
            R("GET", "/api/unanswered", self.unanswered), R("POST", "/api/unanswered/faq", self.unanswered_faq),
            R("POST", "/api/unanswered/kb", self.unanswered_kb), R("POST", "/api/unanswered/send", self.unanswered_send), R("POST", "/api/unanswered/dismiss", self.unanswered_dismiss),
            R("POST", "/api/dryrun", self.dryrun), R("POST", "/api/dryrun/correct", self.dryrun_correct), R("POST", "/api/eval/bulk-correct", self.route_bulk_correct), R("POST", "/api/route-fixes/remove", self.route_fix_remove), R("GET", "/api/output-rules", self.output_rules_list), R("POST", "/api/output-rules", self.output_rule_add), R("POST", "/api/output-rules/remove", self.output_rule_remove), R("GET", "/api/corrections", self.corrections_list), R("POST", "/api/corrections", self.correction_add), R("POST", "/api/corrections/remove", self.correction_remove), R("GET", "/api/version", self.version_get), R("PUT", "/api/version", self.version_put), R("POST", "/api/version/reset", self.version_reset), R("GET", "/api/update/check", self.update_check), R("POST", "/api/update/install", self.update_install),
        ]

# ═══ admin_server — سرور HTTP پنل مدیریت: فایل‌های ایستا + APIهای JSON. پیش‌فرض فقط روی همین رایانه؛ با ADMIN_HOST و ADMIN_PASSWORD از سیستم دیگر هم با رمز در دسترس است. ═══
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml",
    ".woff2": "font/woff2", ".png": "image/png", ".ico": "image/x-icon",
}
SESSION_COOKIE = "sb_admin_session"
SESSION_TTL = 12 * 3600                 # مدت اعتبار نشست ورود (ثانیه)
LOGIN_MAX_FAILS, LOGIN_WINDOW, LOGIN_LOCK = 5, 600, 300  # ۵ رمز اشتباه در ۱۰ دقیقه ← قفل ۵ دقیقه‌ای همان IP
LOGIN_BODY_MAX = 4096
PUBLIC_STATIC = {"admin.css", "login.js", "Vazirmatn-Variable.woff2", "favicon.png", "favicon.ico", "apple-touch-icon.png"}  # برای صفحهٔ ورود، بدون نشست
ACCESS_NOTE_LOCAL = ""
ACCESS_NOTE_AUTH = '<form method="post" action="/logout"><button type="submit" class="ghost small">خروج از پنل</button></form>'
LOGIN_PAGE = """<!DOCTYPE html>
<html lang="fa" dir="rtl" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ورود به پنل مدیریت</title>
<link rel="stylesheet" href="/static/admin.css">
<link rel="icon" href="/static/favicon.ico" sizes="any">
<script src="/static/login.js"></script>
</head>
<body class="login-page">
<main class="login-card card">
  <h1>پنل مدیریت ربات پشتیبانی بله</h1>
  <p class="muted">برای ادامه، رمز عبور پنل را وارد کنید.</p>
  {error}
  <form method="post" action="/login">
    <label for="password">رمز عبور</label>
    <input id="password" type="password" name="password" autocomplete="current-password" autofocus required>
    <button type="submit" class="primary login-submit">ورود</button>
  </form>
</main>
</body>
</html>
"""
MAX_BODY = 4 * 1024 * 1024
MAX_REPLY_FILE = 15 * 1024 * 1024                    # سقف فایل پاسخ کارشناس (بایت)
MAX_FILE_BODY = MAX_REPLY_FILE * 4 // 3 + 64 * 1024  # بدنهٔ JSON با base64 بزرگ‌تر از خود فایل است
FILE_ROUTE = re.compile(r"^/api/(?:tickets/\d+/reply-file|users/-?\d+/file|knowledge/import/suggest)$")


def start_admin_server(app, admin_dir: Path, host: Optional[str] = None, port: Optional[int] = None) -> Tuple[ThreadingHTTPServer, str]:
    host = host or app.s.admin_host
    port = app.s.admin_port if port is None else port
    cert, key = getattr(app.s, "admin_tls_cert", ""), getattr(app.s, "admin_tls_key", "")
    use_tls = bool(isinstance(cert, str) and isinstance(key, str) and cert and key)
    note = getattr(app, "admin_startup_note", "")
    access = AdminAccess.from_settings(app.s, note=note if isinstance(note, str) else "")  # آدرس/پورت/رمز؛ از پنل هم تغییر می‌کند
    access.tls = use_tls
    remote = not is_loopback_host(host)
    if remote and not access.has_password():
        raise OSError("دسترسی پنل از شبکه بدون رمز عبور مجاز نیست.")
    token = secrets.token_urlsafe(32)
    sessions: Dict[str, float] = {}           # شناسهٔ نشست ← زمان انقضا (فقط در حافظه؛ با ری‌استارت دوباره ورود لازم است)
    login_fails: Dict[str, List[float]] = {}  # IP ← [تعداد شکست، شروع پنجره، زمان پایان قفل]
    auth_lock = threading.Lock()

    def revoke_all_sessions() -> None:
        with auth_lock:
            sessions.clear()

    access.revoke_sessions = revoke_all_sessions  # بعد از تغییر رمز از پنل، همهٔ نشست‌های قبلی بسته می‌شوند
    api = AdminAPI(app)
    api.access = access
    routes = api.routes()
    index_html = (admin_dir / "index.html").read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        server_version = "SupportBotAdmin"

        def log_message(self, fmt: str, *args: Any) -> None:  # لاگ پیش‌فرض دسترسی خاموش است
            logger.debug(fmt, *args)

        # ── ابزارها ──
        def _headers(self, status: int, content_type: str, length: int, extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")  # با no-referrer مرورگر در فرم ورود Origin: null می‌فرستد و _same_origin درخواست را رد می‌کرد
            if use_tls:
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "").split(":")[0] in {host, "localhost", "127.0.0.1"}

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            return origin is None or urlsplit(origin).hostname in {host, "localhost", "127.0.0.1"}

        def _same_origin(self) -> bool:
            """حالت راه دور: هر درخواستی که Origin دارد باید از همین آدرس صفحه باشد (جلوگیری از درخواست‌های بین‌سایتی)."""
            origin = self.headers.get("Origin")
            return origin is None or urlsplit(origin).netloc.lower() == (self.headers.get("Host") or "").lower()

        # ── ورود و نشست ──
        def _client_ip(self) -> str:
            return str(self.client_address[0])

        def _session_id(self) -> str:
            try:
                morsel = SimpleCookie(self.headers.get("Cookie") or "").get(SESSION_COOKIE)
            except CookieError:
                return ""
            return morsel.value if morsel else ""

        def _session_valid(self) -> bool:
            sid, now = self._session_id(), time.time()
            with auth_lock:
                for dead in [k for k, exp in sessions.items() if exp < now]:
                    del sessions[dead]
                return bool(sid) and sid in sessions

        def _cookie(self, value: str, max_age: int) -> str:
            return f"{SESSION_COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}" + ("; Secure" if use_tls else "")

        def _login_page(self, status: int = 200, error: str = "", extra: Optional[Dict[str, str]] = None) -> None:
            body = LOGIN_PAGE.replace("{error}", f'<p class="login-error" role="alert">{html_escape(error)}</p>' if error else "").encode("utf-8")
            self._headers(status, "text/html; charset=utf-8", len(body), extra)
            self.wfile.write(body)

        def _redirect(self, location: str, cookie: Optional[str] = None) -> None:
            extra = {"Location": location}
            if cookie:
                extra["Set-Cookie"] = cookie
            self._headers(303, "text/plain; charset=utf-8", 0, extra)

        def _lock_remaining(self, ip: str) -> int:
            with auth_lock:
                rec = login_fails.get(ip)
                return max(0, int(rec[2] - time.time())) if rec else 0

        def _note_failure(self, ip: str) -> None:
            now = time.time()
            with auth_lock:
                if len(login_fails) > 1000:  # حافظه محدود بماند
                    for k in [k for k, r in login_fails.items() if r[2] < now and now - r[1] > LOGIN_WINDOW]:
                        del login_fails[k]
                rec = login_fails.get(ip)
                if not rec or now - rec[1] > LOGIN_WINDOW:
                    rec = [0.0, now, 0.0]
                rec[0] += 1
                if rec[0] >= LOGIN_MAX_FAILS:
                    rec[0], rec[1], rec[2] = 0.0, now, now + LOGIN_LOCK
                login_fails[ip] = rec

        def _do_login(self) -> None:
            ip = self._client_ip()
            wait = self._lock_remaining(ip)
            if wait:
                logger.warning("ورود به پنل از %s به‌دلیل تلاش‌های ناموفق قفل است (%s ثانیه).", ip, wait)
                return self._login_page(429, f"تلاش‌های ناموفق زیاد بود؛ {max(1, wait // 60 + 1)} دقیقهٔ دیگر دوباره امتحان کنید.", {"Retry-After": str(wait)})
            length = min(int(self.headers.get("Content-Length") or 0), LOGIN_BODY_MAX)
            form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            candidate = (form.get("password") or [""])[0]
            if access.check_password(candidate):
                sid = secrets.token_urlsafe(32)
                with auth_lock:
                    sessions[sid] = time.time() + SESSION_TTL
                    login_fails.pop(ip, None)
                logger.info("ورود موفق به پنل مدیریت از %s", ip)
                return self._redirect("/", self._cookie(sid, SESSION_TTL))
            self._note_failure(ip)
            logger.warning("رمز اشتباه برای ورود به پنل مدیریت از %s", ip)
            time.sleep(0.8)  # کند کردن حدس زدن رمز
            self._login_page(401, "رمز عبور نادرست است.")

        def _do_logout(self) -> None:
            sid = self._session_id()
            with auth_lock:
                sessions.pop(sid, None)
            self._redirect("/", self._cookie("", 0))

        # ── درخواست‌ها ──
        def _serve_static(self, path: str, auth_on: bool) -> None:
            if path == "/":
                note = ACCESS_NOTE_AUTH if auth_on else ACCESS_NOTE_LOCAL
                body = index_html.replace("{{TOKEN}}", token).replace("{{ACCESS_NOTE}}", note).replace("{{ASSET_VERSION}}", release.info().get("version", "0")).encode("utf-8")
                return self._headers(200, "text/html; charset=utf-8", len(body)) or self.wfile.write(body)
            name = path[len("/static/"):] if path.startswith("/static/") else ""
            file = admin_dir / name
            if not name or "/" in name or "\\" in name or name.startswith(".") or file.suffix not in STATIC_TYPES or not file.is_file():
                return self._json(404, {"error": "پیدا نشد."})
            body = file.read_bytes()
            self._headers(200, STATIC_TYPES[file.suffix], len(body))
            self.wfile.write(body)

        def _dispatch(self, method: str) -> None:
            # صفحهٔ ورود فقط وقتی پنل روی شبکه باز است فعال می‌شود؛ روی همین رایانه بدون ورود باز می‌شود.
            # رمز پنل فعلاً برای ورود محلی استفاده نمی‌شود (برای ورود، بعداً فرم جداگانه‌ای اضافه می‌شود).
            auth_on = access.has_password() and remote
            if remote and not auth_on:
                return self._json(503, {"error": "پنل روی شبکه باز است ولی رمز عبور ندارد؛ برای امنیت بسته شد. ربات را ری‌استارت کنید."})
            if auth_on or remote:
                if not self._same_origin():
                    return self._json(403, {"error": "دسترسی مجاز نیست."})
            elif not self._host_ok() or not self._origin_ok():
                return self._json(403, {"error": "دسترسی مجاز نیست."})
            parts = urlsplit(self.path)
            path, query = parts.path, dict(parse_qsl(parts.query))
            if auth_on:
                if method == "POST" and path == "/login":
                    return self._do_login()
                if method == "POST" and path == "/logout":
                    return self._do_logout()
                public = method == "GET" and path.startswith("/static/") and path[len("/static/"):] in PUBLIC_STATIC
                if not public and not self._session_valid():
                    if path.startswith("/api/"):
                        return self._json(401, {"error": "نشست پایان یافته؛ دوباره وارد شوید.", "login": True})
                    return self._login_page() if method == "GET" else self._json(401, {"error": "ابتدا وارد شوید."})
            if method == "GET" and not path.startswith("/api/"):
                return self._serve_static(path, auth_on)
            if not hmac.compare_digest(self.headers.get("X-Admin-Token", ""), token):
                return self._json(401, {"error": "توکن نامعتبر است؛ صفحه را دوباره باز کنید.", "login": auth_on})
            body: Any = None
            if method in {"POST", "PUT"}:
                length = int(self.headers.get("Content-Length") or 0)
                if length > (MAX_FILE_BODY if FILE_ROUTE.match(path) else MAX_BODY):
                    return self._json(413, {"error": "حجم درخواست زیاد است."})
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._json(400, {"error": "JSON نامعتبر است."})
            for m, pattern, fn in routes:
                match = pattern.match(path)
                if m == method and match:
                    try:
                        result = fn(params=match.groupdict(), query=query, body=body)
                    except HTTPError as exc:
                        return self._json(exc.status, {"error": exc.message})
                    except ConflictError as exc:
                        return self._json(409, {"error": str(exc)})
                    except (ValueError, KeyError, TypeError) as exc:
                        return self._json(400, {"error": str(exc) or "ورودی نامعتبر است."})
                    except Exception:
                        logger.exception("خطای پیش‌بینی‌نشده در API پنل")
                        return self._json(500, {"error": "خطای داخلی؛ جزئیات در لاگ برنامه است."})
                    if isinstance(result, RawResponse):
                        extra = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(result.filename)}"} if result.filename else {}
                        self._headers(200, result.content_type, len(result.body), extra)
                        return self.wfile.write(result.body) and None
                    return self._json(200, result)
            self._json(404, {"error": "مسیر پیدا نشد."})

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    access.mark_running(host, server.server_address[1])
    if use_tls:
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(str(resolve_path(cert)), str(resolve_path(key)))
            # دست‌دادن TLS در رشتهٔ همان درخواست انجام شود تا یک کلاینت کند حلقهٔ پذیرش را نبندد
            server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        except Exception:
            server.server_close()
            raise
    threading.Thread(target=server.serve_forever, name="admin-http", daemon=True).start()
    return server, token
