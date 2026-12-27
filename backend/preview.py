"""آزمایش مسیر پیام بدون اثر جانبی (برای پنل مدیریت و ابزار ارزیابی): پیام در کدام مرحله پاسخ داده می‌شود.

منطق مسیریابی اینجا تکرار نشده است: همان مرحله‌های واقعی (pipeline.PIPELINE) با ctx.dry_run=True اجرا می‌شوند؛
پس هر مرحلهٔ تازه یا تغییر در یک مرحله خودبه‌خود در پیش‌نمایش هم اعمال می‌شود.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .knowledge import estimate_tokens
from .pipeline import PIPELINE, Ctx
from .routes import SIX_STATUSES, STATUS_MODEL, category_of, label

COMMAND_LABEL = "دستور ربات (در لاگ ثبت نمی‌شود)"


def _detail(fn_name: str, ctx: Ctx, hit: bool, chat_active: bool) -> str:
    """توضیح کوتاه هر مرحله برای پنل (فقط نمایشی؛ تصمیم‌گیری با خود مرحله است)."""
    app = ctx.app
    if fn_name == "step_length" and hit:
        return f"{len(ctx.text)} از {app.s.max_user_message_length}"
    if fn_name == "step_route_fix_faq" and (ctx.app.route_fixes.info(ctx.text) or {}).get("kind") == "faq":
        return "اصلاح دستی: این پیام همیشه با پرسش متداول معین پاسخ داده می‌شود"
    if fn_name == "step_route_fix" and ctx.forced_model:
        return "اصلاح دستی: این پیام همیشه به مدل می‌رود؛ پاسخ آماده، FAQ مستقیم و حافظه کنار گذاشته می‌شوند"
    if fn_name == "step_off_topic" and chat_active:
        return "گفتگوی فعال فرض شد"
    if fn_name == "step_announcement" and hit:
        return "؛ ".join(app.ann.matching(ctx.text))
    if fn_name == "step_faq" and ctx.faq:
        d = ctx.faq_detail or {}
        kind = "تطابق مستقیم" if ctx.faq_mode == "direct" else "تطابق نزدیک؛ فقط متن کمکی برای مدل"
        return f"{kind}: {ctx.faq[0]} | پوشش پیام {d.get('message_coverage')}، پوشش پرسش {d.get('faq_coverage')}"
    if fn_name == "step_cache" and chat_active:
        return "گفتگوی فعال فرض شد؛ فقط حافظهٔ همین گفتگو (برای پرسش مشخص) بررسی می‌شود"
    if fn_name == "step_confidence" and ctx.sel is not None and ctx.sel.ranked:
        return f"بالاترین امتیاز {round(ctx.sel.ranked[0][0], 2)}"
    if fn_name == "step_rate_limit":
        return "در پیش‌نمایش بررسی نمی‌شود (سهمیه مصرف نمی‌شود)"
    return ""


def _faq_question_of(p: Any) -> str:
    """پرسش یک پاراگراف FAQ مدیریتی («پرسش متداول: …») را برمی‌گرداند؛ برای بقیهٔ پاراگراف‌ها خالی."""
    head = p.text.split("\n", 1)[0]
    prefix = "پرسش متداول: "
    return head[len(prefix):].strip() if head.startswith(prefix) else ""


def _admin_faq_match(app, ctx: Ctx) -> Optional[Dict[str, Any]]:
    """پرسش متداول نزدیک به پیام با نوع منبعش: «panel» (هنوز در جدول مانده) یا «kb» (داخل متن پایگاه دانش)."""
    names = ([ctx.faq[0]] if ctx.faq else []) + [_faq_question_of(p) for p in (ctx.sel.picked if ctx.sel is not None else []) if p.service == -1]
    panel = {item["question"]: item["id"] for item in app.store.faq_list()}
    in_kb = {f["question"] for f in app.knowledge.kb_faqs}
    for name in names:
        if name and name in panel:
            return {"id": panel[name], "question": name, "source": "panel"}
        if name and name in in_kb:
            return {"id": None, "question": name, "source": "kb"}
    return None


def _summary(code: str, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    """خلاصهٔ کوتاه مسیر: دستهٔ نهایی، مرحلهٔ تصمیم و دلیل آن (بدون نیاز به خواندن همهٔ مرحله‌ها)."""
    hit = next((s for s in steps if s["hit"]), None)
    category = category_of(code) if code else ("" if hit else STATUS_MODEL)
    return {"category": category, "categories": list(SIX_STATUSES),
            "decided_by": hit["name"] if hit else "", "reason": hit["detail"] if hit else ""}


def preview_route(app, text: str, chat_active: bool = False) -> Dict[str, Any]:
    """آزمایش بدون اثر جانبی: پیام در کدام مرحله پاسخ داده می‌شود و کدام بخش مستندات به مدل می‌رود."""
    text = text.strip()
    # گفتگوی فعال = یک گفتگوی فرضیِ بدون متن (فقط وجودش مهم است، نه محتوایش)
    conv = [{"role": "user", "content": ""}, {"role": "assistant", "content": ""}] if chat_active else []
    ctx = Ctx(app=app, message={}, chat_id="preview", text=text, dry_run=True, _conv_state=(conv, time.time() if chat_active else None))
    steps: List[Dict[str, Any]] = []
    first = None
    for title, fn in PIPELINE:
        out = fn(ctx)
        steps.append({"name": title, "hit": out is not None, "detail": _detail(fn.__name__, ctx, out is not None, chat_active),
                      "code": out.route if out is not None else ""})
        if out is not None and first is None:
            first = out
    retrieval: Dict[str, Any] = {}
    if first is not None:
        code = first.route
        route = first.status if code else COMMAND_LABEL
    else:
        sel = ctx.sel
        prompt, note = app.knowledge.prompt_for(text, ctx.faq_mode, ctx.faq, sel)
        retrieval = {
            "note": note, "level": sel.level, "prompt_chars": len(prompt), "est_tokens": estimate_tokens(len(prompt)),
            "faq_context": ctx.faq_mode == "context", "cutoff_percent": round(app.s.chunk_rel_cutoff * 100), "top_k": app.s.chunk_top_k,
            "ranked": [
                {"title": p.title, "score": round(sc, 2), "chars": len(p.text), "picked": any(p is x for x in sel.picked), "preview": p.text[:160]}
                for sc, p in sel.ranked[:6]
            ],
        }
        code = "model.answer"
        route = label(code, note)
    faq_question = ctx.faq[0] if (first is not None and first.route == "faq.direct" and ctx.faq) else ""
    # متن پاسخی که بدون مدل ارسال می‌شود (FAQ مستقیم، حافظه، پاسخ آماده، بی‌ربط، ...)؛ در مسیر مدل خالی است
    answer = first.text if (first is not None and first.text and not first.silent) else ""
    # پیش‌نمایش مدل را صدا نمی‌زند؛ نزدیک‌ترین FAQ فقط به‌عنوان متن کمکی به مدل می‌رود
    faq_context = ctx.faq[0] if (first is None and ctx.faq) else ""
    # پرسش متداول مدیریتیِ نزدیک (اگر باشد) تا از پنل بتوان عبارت این پیام را به آن افزود
    faq_match = _admin_faq_match(app, ctx) if first is None else None
    result = {"route": route, "code": code, "faq": faq_question, "answer": answer, "faq_context": faq_context,
              "faq_match": faq_match, "steps": steps, "retrieval": retrieval, "if_active": "", **_summary(code, steps)}
    # گفتگوی فعال در پیش‌نمایش پیش‌فرض خاموش است؛ اگر نتیجه با آن فرق دارد، همین‌جا گفته شود
    fix = app.route_fixes.info(text)
    result["route_fix"] = fix is not None
    result["route_fix_kind"] = fix["kind"] if fix else None
    fix_faq = None
    if fix and fix["kind"] == "faq":
        if "faq_id" in fix:
            fix_faq = next(({"id": f["id"], "question": f["question"]} for f in app.store.faq_list() if f["id"] == fix["faq_id"]), None)
        else:
            fix_faq = next(({"id": None, "question": f["question"]} for f in app.knowledge.kb_faqs if f["question"].strip() == fix["question"]), None)
    result["route_fix_faq"] = fix_faq
    if not chat_active and first is not None and first.route == "off_topic.irrelevant":
        active = preview_route(app, text, True)
        if active["code"] != code:  # فقط وقتی واقعاً فرق دارد نشان داده شود
            result["if_active"] = active["route"]
    return result
