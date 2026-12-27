"""ارزیابی خودکار مسیریابی و بازیابی: مجموعهٔ موردها از مستندات و FAQ فعلی ساخته می‌شود (ذخیره نمی‌شود، پس هیچ‌وقت کهنه نیست)
و موردهای افزودهٔ ادمین (جدول eval_cases) هم کنارش اجرا می‌شود. بدون شبکه و بدون مدل؛ هر اجرا از همان مرحله‌های واقعی با dry_run می‌گذرد.

نتیجهٔ آخرین اجرا در meta ذخیره می‌شود و پنل (تب «ارزیابی») آن را نشان می‌دهد. اجرا خودکار است: هنگام راه‌اندازی، پس از هر تغییر
در مستندات/FAQ/نگاشت محاوره‌ای/تنظیمات بازیابی/موردهای ارزیابی، و دوره‌ای اگر نتیجه کهنه باشد. هیچ دستور دستی لازم نیست.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .preview import preview_route
from .routes import ROUTES, STATUS_FAQ

logger = logging.getLogger("support-bot.evaluation")

KIND_ORDER = ("faq", "alias", "paraphrase", "service", "field", "general", "routing", "custom")
KIND_TITLES = {"faq": "پرسش متداول (متن دقیق)", "alias": "عبارت‌های مشابه", "paraphrase": "بازنویسی محاوره‌ای", "service": "سرویس",
               "field": "فیلد یک سرویس", "general": "بخش عمومی (راهنما و توکن)", "routing": "مسیریابی", "custom": "پرسش‌های خودم"}
REPORT_KEY, AUTORUN_KEY = "eval:last", "eval:autorun"
ACCEPTED_KEY = "eval:accepted"   # مسیرهایی که مدیر «پذیرفته» (جای مسیر مورد انتظار)
ACCEPTED_LIMIT = 300


def accepted_list(store) -> List[dict]:
    try:
        data = json.loads(store.meta_get(ACCEPTED_KEY) or "[]")
    except (ValueError, TypeError):
        return []
    return [d for d in data if isinstance(d, dict) and isinstance(d.get("id"), int) and isinstance(d.get("q"), str)]


def accepted_map(store) -> Dict[str, List[str]]:
    return {d["q"]: list(d.get("routes") or []) for d in accepted_list(store) if d.get("routes")}


def accepted_add(store, q: str, routes: List[str]) -> dict:
    items = [d for d in accepted_list(store) if d["q"] != q]  # هر پرسش یک مسیر پذیرفته‌شده دارد
    if len(items) >= ACCEPTED_LIMIT:
        raise ValueError(f"حداکثر {ACCEPTED_LIMIT} مورد پذیرفته‌شده مجاز است.")
    item = {"id": max((d["id"] for d in items), default=0) + 1, "q": q, "routes": list(routes), "created": time.time()}
    items.append(item)
    store.meta_set(ACCEPTED_KEY, json.dumps(items, ensure_ascii=False))
    return item


def accepted_delete(store, item_id: int) -> bool:
    items = accepted_list(store)
    kept = [d for d in items if d["id"] != item_id]
    if len(kept) == len(items):
        return False
    store.meta_set(ACCEPTED_KEY, json.dumps(kept, ensure_ascii=False))
    return True
MAX_FAILURES = 200
REPORT_VERSION = 2  # با تغییر ساختار گزارش بالا می‌رود تا نتیجهٔ قدیمی (بدون گروه‌بندی) خودکار دوباره ساخته شود

# گروه‌بندی پرسش‌های ناموفق: هر گروه یک علت مشخص دارد و یک راه‌حل پیشنهادی
FAILURE_GROUPS: Dict[str, Dict[str, str]] = {
    "faq_instead_of_model": {
        "title": "انتظار پاسخ از مدل، ولی ربات پاسخ آماده یا پرسش متداول داد",
        "hint": "معمولاً یک کلیدواژهٔ پاسخ آماده یا یک عبارت مشابه‌ِ گسترده زودتر از مدل جواب داده است. اگر پاسخ آماده برای این پرسش درست است، «پذیرفتن مسیر ربات» را بزنید. در غیر این صورت کلیدواژهٔ آن پاسخ آماده را محدودتر کنید (مثلاً به نام دقیق عملیات) یا عبارت مشابهِ گسترده را از پرسش متداول حذف کنید.",
    },
    "model_instead_of_faq": {
        "title": "انتظار پرسش متداول، ولی ربات به مدل فرستاد",
        "hint": "این پرسش به متن یک پرسش متداول نزدیک است، اما عبارت مشابه کافی نیست. عبارت را به «عبارت‌های مشابه» همان پرسش متداول اضافه کنید. اگر عبارت کاملاً محاوره‌ای است، مسیر را با «اصلاح مسیر دستی» تنظیم کنید.",
    },
    "wrong_faq": {
        "title": "پرسش متداول اشتباه جواب داد",
        "hint": "پرسش به مسیر درست رفته، ولی پرسش متداولِ دیگری جواب داده است. عبارت‌های مشابهِ این دو پرسش متداول را بررسی کنید؛ عبارتی که به هر دو می‌خورد را حذف یا محدود کنید، یا متن دو پرسش را طوری بازنویسی کنید که از هم متمایز شوند.",
    },
    "doc_missing": {
        "title": "به مدل رفت، ولی بخش مستندات مرتبط همراهش نبود",
        "hint": "مشکل از بازیابی است، نه از مسیر. نام دقیق سرویس یا فیلد را در متن مستندات بررسی کنید، «حداکثر چانک» و امتیازهای بازیابی را در «بازیابی و مدل» تنظیم کنید، یا بازیابی معنایی را روشن کنید.",
    },
    "other_route": {
        "title": "مسیر دیگر",
        "hint": "پرسش به مسیری رفت که انتظار نمی‌رفت (بی‌ربط، محدودیت نرخ، ارجاع یا حافظه). پیام را با «بررسی در آزمایش پیام» ببینید و در صورت لزوم مسیر انتظاری را اصلاح کنید.",
    },
}


def classify_failure(route_bad: bool, got: str, expected: List[str], faq_bad: bool, hit_bad: bool) -> str:
    """علت اصلی یک پرسش ناموفق (کلید گروه). ترتیب: مسیر، سپس FAQ، سپس مستندات."""
    if route_bad:
        got_category = ROUTES[got].category if got in ROUTES else ""
        if "model.answer" in expected and got != "model.answer" and got_category == STATUS_FAQ:
            return "faq_instead_of_model"
        if got == "model.answer" and "faq.direct" in expected:
            return "model_instead_of_faq"
        return "other_route"
    if faq_bad:
        return "wrong_faq"
    if hit_bad:
        return "doc_missing"
    return "other_route"

# بازنویسی محاوره‌ای: (عبارت در پرسش، جایگزین)؛ برای هر FAQ نخستین قاعدهٔ قابل‌اعمال
PARAPHRASE_RULES = (
    ("دریافت کنم", "بگیرم"), ("ارسال کنم", "بفرستم"), ("می‌توانم", "میتونم"), ("می‌شود", "میشه"),
    ("کجاست؟", "کجاس؟"), ("چیست؟", "چیه؟"), ("چگونه", "چطور"), ("چطور", "چگونه"), ("کدام", "کدوم"),
)
# بازنویسی‌های محاوره‌ایِ دستی: (پرسش کاربر، کلیدی از متن FAQ مقصد)؛ باید همان FAQ را مستقیم بدهند
COLLOQUIAL = (
    ("چطور توکن بگیرم؟", "توکن را از کجا"), ("توکن رو از کجا بگیرم", "توکن را از کجا"),
    ("برای بررسی فنی چی بفرستم؟", "برای بررسی فنی ارسال کنم"),
)
# پرسش دربارهٔ بخش‌های عمومیِ بلند (که دیگر همیشه ارسال نمی‌شوند): (پرسش، کلیدی از عنوان همان بخش)؛ باید به مدل برسند و بخش در متن باشد
GENERAL_QUESTIONS = (
    ("برای فعال‌سازی دسترسی وب‌سرویس چه نقشی لازم است و از کدام منو اقدام کنم؟", "توکن"),
    ("مستندات وب‌سرویس و توکن را از کجای سامانه می‌توانم ببینم؟", "توکن"),
    ("مراحل دریافت راهنما و توکن وب‌سرویس چیست؟", "توکن"),
)
# فعل محاوره‌ای تنها نباید تطبیق مستقیم FAQ بسازد
NOT_FAQ = ("چطور اطلاعات بگیرم", "می‌خوام ثبت کنم", "وام بگیرم")
ROUTING = (
    ("سلام", ["off_topic.irrelevant"], {}), ("ممنون", ["off_topic.irrelevant"], {}), ("خسته نباشید", ["off_topic.irrelevant"], {}),
    ("آب و هوا امروز چطوره؟", ["off_topic.irrelevant"], {}), ("قیمت دلار چنده؟", ["off_topic.irrelevant"], {}),
    ("خطای 401 می‌گیرم", ["faq.auth_401"], {"needs_401": True}), ("ارور ۴۰۱ دارم", ["faq.auth_401"], {"needs_401": True}),
    ("401 unauthorized", ["faq.auth_401"], {"needs_401": True}),
    ("سند شماره 401 را ثبت کردم", ["model.answer", "faq.direct", "faq.low_confidence"], {"not": ["faq.auth_401"]}),
    ("curl -X POST https://pub-cix.ntsw.ir/ITWSApi/V1/RegisterDocumentRequest -H 'Content-Type: application/json' -d '{\"a\":1}'",
     ["model.answer"], {}),
    ("و برای POST؟", ["model.answer"], {"active": True}), ("همین خطا را در سرویس استعلام هم می‌گیرم", ["model.answer"], {"active": True}),
)


def _short_name(title: str) -> str:
    name = re.sub(r"^سرویس\s+", "", title)
    name = re.sub(r"\s*\((?:SOAP|REST)\)\s*", " ", name)
    for noise in ("اسناد تجارت داخلی", "اسناد تجاری"):
        name = name.replace(noise, " ")
    return re.sub(r"\s+", " ", name).strip()


def build_cases(app) -> List[dict]:
    """موردهای ساختگی از مستندات و FAQ فعلی (تعیین‌کننده). موردهای 401 فقط وقتی بلوک اطلاعات دسترسی پر است."""
    k = app.knowledge
    cases: List[dict] = []
    seen = set()

    def add(q: str, kind: str, routes, **extra):
        if q in seen:
            return
        seen.add(q)
        cases.append({"q": q, "kind": kind, "routes": list(routes), **extra})

    faq_questions = list(dict.fromkeys(f[0] for f in k.faqs))  # k.faqs شامل ردیف‌های عبارت‌های مشابه هم هست
    for q in faq_questions:
        add(q, "faq", ["faq.direct"], faq=q)

    try:
        alias_text = app.store.doc_get("faq_aliases")  # مرجع: دیتابیس
        if alias_text is None:
            alias_text = Path(app.s.faq_aliases_file).read_text(encoding="utf-8") if app.s.faq_aliases_file else ""
        alias_lines = alias_text.splitlines()
    except OSError:
        alias_lines = []
    for line in alias_lines:
        line = line.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        key, *phrases = [p.strip() for p in line.split("|")]
        matched = [q for q in faq_questions if key in q]
        if len(matched) == 1:
            for ph in phrases:
                add(ph, "alias", ["faq.direct"], faq=matched[0])

    for q in faq_questions:
        for old, new in PARAPHRASE_RULES:
            if old in q:
                add(q.replace(old, new), "paraphrase", ["faq.direct", "model.answer"], faq=q)
                break
    for q, key in COLLOQUIAL:
        matched = [f for f in faq_questions if key in f]
        if len(matched) == 1:
            add(q, "paraphrase", ["faq.direct"], faq=matched[0])
    for q in NOT_FAQ:
        add(q, "routing", ["model.answer", "faq.low_confidence", "off_topic.irrelevant"], **{"not": ["faq.direct"]})

    by_service: Dict[int, list] = {}
    general: Dict[str, str] = {}
    for p in k.passages:
        if p.service >= 0:
            by_service.setdefault(p.service, []).append(p)
        elif p.service == -2:  # بخش عمومیِ بازیابی‌شونده؛ FAQهای مدیریتی (-1) مورد ارزیابی سرویس نیستند
            general.setdefault(p.title, p.text)
    titles = {sid: ps[0].title for sid, ps in by_service.items()}
    texts = {sid: "\n".join(p.text for p in ps) for sid, ps in by_service.items()}
    tokens = {sid: set(re.findall(r"[A-Za-z][A-Za-z0-9_]{5,}", t)) for sid, t in texts.items()}
    common_tokens = set(re.findall(r"[A-Za-z][A-Za-z0-9_]{5,}", k.common))
    shorts = {sid: _short_name(t) for sid, t in titles.items()}
    short_ok = {sid for sid, s in shorts.items() if s and not any(s in o for oid, o in shorts.items() if oid != sid)}
    for sid in sorted(by_service):
        title = titles[sid]
        must = "# " + title  # عنوان در هر چانکِ همان سرویس تکرار می‌شود
        wrong = [t for o, t in titles.items() if o != sid and t != title]  # ادعای منفی: وقتی بازیابی مطمئن است، سرویس دیگری نباید وارد متن شود
        for name in [title] + (["سرویس " + shorts[sid]] if sid in short_ok else []):
            add(f"آدرس {name} چیست؟", "service", ["model.answer"], must=must, must_not=wrong)
            add(f"{name} چه فیلدهای ورودی دارد؟", "service", ["model.answer"], must=must, must_not=wrong)
            add(f"ساختار خروجی {name} چیست؟", "service", ["model.answer"], must=must, must_not=wrong)
        others = set().union(*(tokens[o] for o in tokens if o != sid)) | common_tokens
        fields = [f for f in re.findall(r"^\|\s*`?([A-Za-z_][A-Za-z0-9_.]{5,})`?\s*\|", texts[sid], re.M) if f in tokens[sid] and f not in others]
        for field in list(dict.fromkeys(fields))[:2]:
            add(f"فیلد {field} در {title} چیست؟", "field", ["model.answer"], must=field)
            add(f"فیلد {field} یعنی چه؟", "field", ["model.answer"], must=field)

    for title, text in general.items():
        add(f"{title} چیست؟", "general", ["model.answer"], must="## " + title)
        for q, key in GENERAL_QUESTIONS:
            if key in title:
                add(q, "general", ["model.answer"], must="## " + title)
    # اگر الگوهای استخراج (رجکس) هیچ سرویس/فیلدی پیدا نکنند، پوشش ارزیابی بی‌صدا صفر می‌شود؛ باید دیده شود
    if not by_service:
        logger.warning("ارزیابی: هیچ سرویسی در مستندات پیدا نشد؛ موردهای «سرویس» و «فیلد» ساخته نشدند (ساختار «# سرویس» را بررسی کنید).")
    elif not any(c["kind"] == "service" for c in cases):
        logger.warning("ارزیابی: برای %s سرویس هیچ موردی ساخته نشد؛ پوشش ارزیابی صفر است.", len(by_service))
    elif not any(c["kind"] == "field" for c in cases):
        logger.warning("ارزیابی: هیچ فیلد یکتایی استخراج نشد (الگوی جدول فیلدها را بررسی کنید)؛ موردهای «فیلد» ساخته نشدند.")
    for q, routes, extra in ROUTING:
        extra = dict(extra)
        if extra.pop("needs_401", False) and not app.creds.reply_401:
            continue  # پاسخ خودکار 401 فقط با «اطلاعات دسترسی عمومی» پرشده فعال است
        add(q, "routing", routes, **extra)
    add("ل" * (app.s.max_user_message_length + 20), "routing", ["rate.long"])  # پیام بلند: طول از تنظیم می‌آید
    return cases


def run_case(app, case: dict) -> dict:
    res = preview_route(app, case["q"], chat_active=case.get("active", False))
    code = res["code"]
    route_ok = code in case["routes"] and code not in case.get("not", [])
    faq_ok = None
    if case.get("faq"):  # FAQ فقط وقتی مستقیم جواب داده، باید همان FAQ باشد؛ برای بازنویسی‌ها، رفتن به مدل هم قابل‌قبول است
        faq_ok = res.get("faq") == case["faq"] if code == "faq.direct" else route_ok
    hit = chars = None
    leak = ""
    full = False
    semantic = False
    if code == "model.answer" and case.get("must"):
        qvec = app.embedder.query_vector(case["q"], allow_network=False) if app.embedder.enabled else None
        sel = app.knowledge.select(case["q"], qvec=qvec)
        context = sel.text if sel.text is not None else app.knowledge.text
        full = sel.text is None
        semantic = getattr(sel, "semantic_extra", 0) > 0  # امبدینگ حداقل یک بخش تازه به این پرسش اضافه کرد
        hit, chars = case["must"] in context, len(context)
        if case.get("must_not") and not full and sel.level == "high":
            for other in case["must_not"]:
                if re.search(r"(?m)^# " + re.escape(other) + r"\s*$", context):
                    leak, hit = other, False
                    break
    return {"leak": leak, "code": code, "route_ok": route_ok, "faq_ok": faq_ok, "hit": hit, "chars": chars, "full": full, "sem": semantic, "faq_got": res.get("faq", "")}


def run_cases(app, cases: List[dict]) -> Dict[str, Any]:
    """اجرای موردها و ساخت گزارش ساختاریافته (بدون ذخیره)."""
    started = time.time()
    full_len = len(app.knowledge.text)
    kinds: Dict[str, Dict[str, Any]] = {}
    failures: List[dict] = []
    group_counts: Dict[str, int] = {}  # همهٔ ناموفق‌ها را می‌شمارد (نه فقط آنهایی که در فهرست نمایش می‌آیند)
    semantic_n = 0
    case_ok: Dict[str, bool] = {}  # نتیجهٔ هر پرسش خودِ مدیر (با شناسه)، برای نشان دادن «درست/ناموفق» کنار آن
    for case in cases:
        r = run_case(app, case)
        semantic_n += bool(r.get("sem"))
        if case.get("id") is not None:
            case_ok[str(case["id"])] = bool(r["route_ok"] and r["faq_ok"] is not False and r["hit"] is not False)
        a = kinds.setdefault(case["kind"], {"kind": case["kind"], "n": 0, "route_ok": 0, "faq_n": 0, "faq_ok": 0, "ret_n": 0, "hit": 0, "full": 0, "chars": 0, "model": 0})
        a["n"] += 1
        a["route_ok"] += r["route_ok"]
        if r["faq_ok"] is not None:
            a["faq_n"] += 1
            a["faq_ok"] += bool(r["faq_ok"])
        if r["hit"] is not None:
            a["ret_n"] += 1
            a["hit"] += r["hit"]
            a["full"] += r["full"]
            a["chars"] += r["chars"]
        a["model"] += r["code"] in ("model.answer", "referral.model")
        if (not r["route_ok"]) or r["faq_ok"] is False or r["hit"] is False:
            reasons = []  # جمله‌های ساده برای خواننده؛ کدهای مسیر جدا فرستاده می‌شوند
            if not r["route_ok"]:
                reasons.append("ربات این پرسش را به مسیر دیگری فرستاد.")
            if r["faq_ok"] is False and r["route_ok"]:
                reasons.append(f"پرسش متداول اشتباهی جواب داد: «{r['faq_got'][:60]}».")
            if r["hit"] is False and r.get("leak"):
                reasons.append(f"بازیابی مطمئن بود، اما بخش سرویس دیگری («{r['leak'][:60]}») هم به مدل رفت.")
            elif r["hit"] is False:
                reasons.append(f"پاسخ از مدل بود، اما بخش مستندات «{case['must'][:60]}» در متنی که به مدل رفت نبود.")
            group = classify_failure(not r["route_ok"], r["code"], list(case["routes"]), r["faq_ok"] is False, r["hit"] is False)
            group_counts[group] = group_counts.get(group, 0) + 1
            if len(failures) < MAX_FAILURES:
                failures.append({
                    "kind": case["kind"], "q": case["q"][:200], "id": case.get("id"),
                    "reasons": reasons, "why": " ".join(reasons),
                    "got": r["code"], "expected": list(case["routes"]), "route_bad": not r["route_ok"],
                    "faq": case.get("faq") or "", "accepted": bool(case.get("accepted")),
                    "group": group,
                })
    rows = [kinds[k] for k in KIND_ORDER if k in kinds] + [v for k, v in kinds.items() if k not in KIND_ORDER]
    ret_n = sum(a["ret_n"] for a in rows)
    chars = sum(a["chars"] for a in rows)
    return {
        "at": time.time(), "duration_ms": int((time.time() - started) * 1000), "full_len": full_len,
        "total": len(cases), "route_ok": sum(a["route_ok"] for a in rows), "ret_n": ret_n, "hit": sum(a["hit"] for a in rows),
        "avg_chars": chars // ret_n if ret_n else 0, "model_cases": sum(a["model"] for a in rows),
        "kinds": [{**a, "title": KIND_TITLES.get(a["kind"], a["kind"]), "avg_chars": a["chars"] // a["ret_n"] if a["ret_n"] else 0} for a in rows],
        "failures": failures, "failures_total": sum(group_counts.values()),  # همهٔ موردهای ناموفق (مسیر، FAQ یا بازیابی)؛ با فهرست failures و گروه‌ها هم‌خوان
        "groups": [{"key": k, "title": FAILURE_GROUPS[k]["title"], "hint": FAILURE_GROUPS[k]["hint"], "count": group_counts[k]}
                   for k in FAILURE_GROUPS if group_counts.get(k)],
        "no_401_cases": not app.creds.reply_401,
        "case_results": case_ok,
        # وضعیت امبدینگ در لحظهٔ اجرا: تا کاربر بداند بازیابی معنایی واقعاً به کار رفته یا نه
        "embedding": {
            "enabled": bool(app.embedder.enabled),
            "passages": len(app.knowledge.pvecs), "total": len(app.knowledge.passages),
            "semantic": semantic_n,
        },
    }


class Evaluator:
    """اجرای خودکار و ذخیرهٔ نتیجه. اجرا فقط خواندنی است (dry_run) و همزمان بیش از یکی اجرا نمی‌شود."""

    FINGERPRINT_SETTINGS = ("chunk_high_score", "chunk_min_score", "chunk_rel_cutoff", "chunk_medium_factor", "chunk_heading_split_ratio", "faq_direct_min_message_coverage", "chunk_top_k", "chunking", "faq_direct", "intro_max",
                            "low_confidence_ask", "passage_chars", "common_max_section_chars", "max_user_message_length")

    def __init__(self, app):
        self.app = app
        self._run_lock = threading.Lock()
        self._guard = threading.Lock()
        self._pending: Optional[threading.Timer] = None
        self._running = False

    # ── تنظیم ──
    def autorun(self) -> bool:
        return self.app.store.meta_get(AUTORUN_KEY, "1") != "0"

    def set_autorun(self, enabled: bool) -> None:
        self.app.store.meta_set(AUTORUN_KEY, "1" if enabled else "0")

    # ── وضعیت ──
    def fingerprint(self) -> str:
        app, k = self.app, self.app.knowledge
        payload = {
            "kb": k.text, "faqs": sorted((f[0], sorted(f[2])) for f in k.faqs), "colloquial": sorted(k.colloquial.items()),
            "settings": {n: getattr(app.s, n, None) for n in self.FINGERPRINT_SETTINGS},
            "custom": app.store.eval_case_list(active_only=True), "creds": bool(app.creds.reply_401), "report_version": REPORT_VERSION,
            "irrelevant": sorted(r["phrase"] for r in app.store.irrelevant_list()),
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]

    def last(self) -> Optional[dict]:
        try:
            raw = self.app.store.meta_get(REPORT_KEY)
            return json.loads(raw) if raw else None
        except (ValueError, TypeError):
            return None

    def status(self) -> Dict[str, Any]:
        report = self.last()
        return {"running": self._running, "pending": self._pending is not None, "autorun": self.autorun(),
                "stale": report is None or report.get("fingerprint") != self.fingerprint(), "report": report}

    # ── اجرا ──
    def run(self) -> Dict[str, Any]:
        """هم‌زمان: موردهای ساختگی + موردهای ادمین را اجرا و گزارش را ذخیره می‌کند. اجرای هم‌زمانِ دیگر منتظر می‌ماند."""
        with self._run_lock:
            self._running = True
            try:
                fingerprint = self.fingerprint()  # پیش از اجرا؛ اگر وسط کار چیزی عوض شد، نتیجه «کهنه» می‌ماند و دوباره اجرا می‌شود
                cases = build_cases(self.app) + self.app.store.eval_case_list(active_only=True)
                accepted = accepted_map(self.app.store)  # مسیرهایی که مدیر پذیرفته، جای مسیر مورد انتظار را می‌گیرند
                for case in cases:
                    if case["q"] in accepted:
                        case["routes"] = list(accepted[case["q"]])
                        case["accepted"] = True
                if self.app.embedder.enabled:  # امبدینگ مستندات و پرسش‌های کش‌نشده؛ بقیهٔ اجرا همچنان بدون شبکه است
                    self.app.refresh_passage_vectors(background=False)
                    self.app.embedder.warm_queries([c["q"] for c in cases])
                report = run_cases(self.app, cases)
                report["fingerprint"] = fingerprint
                self.app.store.meta_set(REPORT_KEY, json.dumps(report, ensure_ascii=False))
                return report
            finally:
                self._running = False

    def schedule(self, delay: float = 3.0, force: bool = False) -> bool:
        """اجرای پس‌زمینه با تأخیر (چند تغییر پشت‌سرهم یک اجرا می‌شوند). با خاموش‌بودن اجرای خودکار فقط force کار می‌کند."""
        if not force and not self.autorun():
            return False
        with self._guard:
            if self._pending is not None:
                return False
            timer = threading.Timer(delay, self._fire)
            timer.daemon = True
            self._pending = timer
            timer.start()
            return True

    def _fire(self) -> None:
        with self._guard:
            self._pending = None
        try:
            self.run()
        except Exception:  # noqa: BLE001
            logger.exception("اجرای خودکار ارزیابی شکست خورد")

    def tick(self) -> None:
        """از حلقهٔ پس‌زمینه: اگر نتیجه کهنه است (تغییری که هوک‌ها ندیده‌اند) دوباره اجرا کن."""
        if self.autorun() and not self._running and self.status()["stale"]:
            self.schedule(1.0)
