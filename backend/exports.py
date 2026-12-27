"""داده‌ها در دیتابیس‌اند؛ این فایل‌ها نمود قابل‌خواندن‌اند و فقط با «پشتیبان‌گیری» به‌روز می‌شوند.

- مستندات، مترادف‌ها و عبارت‌های مشابه: متن‌شان در جدول documents است و با «بازیابی از فایل‌ها» می‌توان از فایل خواند.
- لاگ گفتگوها (شامل ردیف‌های آرشیوشده در history_archive.csv)، اطلاعیه‌ها، عبارت‌های بی‌ربط، ارجاع‌ها و
  همهٔ پرسش‌های متداول (مدیریتی از جدول faqs و داخل مستندات): در دیتابیس ذخیره می‌شوند و فایل‌هایشان خروجی‌اند.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .knowledge import alias_owner, alias_rows, parse_kb_faqs

logger = logging.getLogger("support-bot.backup")

# نام مستند در جدول documents ← نام فایل نمود
DOC_FILES: Dict[str, str] = {"knowledge": "Knowledge_Base.md", "faq_aliases": "faq_aliases.txt", "synonyms": "synonyms.txt"}
# نام داده ← نام فایل خروجی (فقط خواندنی)
DATA_FILES: Dict[str, str] = {
    "chat_logs": "chat_logs.csv", "announcements": "announcements.json", "irrelevant": "irrelevant.json",
    "tickets": "tickets.json", "faqs": "faqs.json",
}
ARCHIVE_FILE = "history_archive.csv"  # ردیف‌های لاگ پیش از پاک‌سازی (services.py) در پوشهٔ data
DESCRIPTIONS: Dict[str, str] = {
    "knowledge": "متن مستندات (شامل بلوک اطلاعات دسترسی عمومی)",
    "faq_aliases": "عبارت‌های مشابه پرسش‌های پایگاه دانش",
    "synonyms": "مترادف‌ها برای بازیابی",
    "chat_logs": "لاگ کامل گفتگوها، شامل آرشیو پاک‌سازی‌شده (فقط خروجی)",
    "announcements": "اطلاعیه‌ها (فقط خروجی)",
    "irrelevant": "عبارت‌های بی‌ربط (فقط خروجی)",
    "tickets": "ارجاع‌های باز و بسته (فقط خروجی)",
    "faqs": "همهٔ پرسش‌های متداول (مدیریتی و داخل مستندات) در یک فایل (فقط خروجی)",
}
BACKUP_LAST, BACKUP_HASH = "backup:last", "backup:hash"


def _norm(text: str) -> str:
    return (text or "").replace("\r\n", "\n")


def ensure_documents(store, settings) -> List[str]:
    """یک‌بار: اگر متن مستندی در دیتابیس نیست، از فایل فعلی آن وارد می‌شود. بعد از آن دیتابیس مرجع است."""
    paths = {"knowledge": settings.knowledge_file, "faq_aliases": settings.faq_aliases_file, "synonyms": settings.synonyms_file}
    created: List[str] = []
    for name, path in paths.items():
        if store.doc_exists(name):
            continue
        text = ""
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except OSError:
            logger.warning("فایل %s برای ورود به دیتابیس پیدا نشد؛ متن خالی ذخیره شد.", path)
        store.doc_set(name, _norm(text))
        created.append(name)
    if created:
        logger.info("متن فایل‌ها به دیتابیس منتقل شد: %s", ", ".join(created))
    return created


def _chat_logs_csv(store, data_dir: Optional[Path]) -> str:
    """لاگ کامل: اول ردیف‌های آرشیوشده (قدیمی‌تر)، بعد ردیف‌های فعلی. BOM برای نمایش درست فارسی در Excel."""
    cols = [r["name"] for r in store._all("PRAGMA table_info(history)")]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(cols)  # سرستون حتی وقتی لاگی نیست
    archive = Path(data_dir) / ARCHIVE_FILE if data_dir is not None else None
    if archive is not None and archive.is_file():
        with archive.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                writer.writerow([row.get(c) or "" for c in cols])
    for r in store._all("SELECT * FROM history ORDER BY id"):
        writer.writerow([r[c] for c in cols])
    return "\ufeff" + buf.getvalue()


def _faqs_json(store) -> str:
    """یک فهرست برای همهٔ پرسش‌های متداولی که در پنل دیده می‌شوند: مدیریتی (جدول faqs) و داخل مستندات.
    عبارت‌های مشابه هر پرسش هم در همان آیتم می‌آیند (مدیریتی: ستون aliases؛ داخل مستندات: faq_aliases)."""
    panel = store.faq_list()
    kb = parse_kb_faqs(store.doc_get("knowledge") or "")
    questions = sorted({f["question"] for f in panel} | {q for q, _ in kb})
    owned: Dict[str, List[str]] = {}
    for _i, key, phrases in alias_rows(store.doc_get("faq_aliases") or ""):
        owner = alias_owner(key, questions)
        if owner is not None:
            owned.setdefault(owner, []).extend(phrases)
    items: List[Dict[str, Any]] = [
        {"question": f["question"], "answer": f["answer"], "aliases": list(dict.fromkeys(f["aliases"]))} for f in panel
    ]
    items += [{"question": q, "answer": a, "aliases": list(dict.fromkeys(owned.get(q, [])))} for q, a in kb]
    return json.dumps(items, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def build_exports(store, data_dir: Optional[Path] = None) -> Dict[str, str]:
    """فایل‌های نمود از دیتابیس؛ خروجی قطعی (با ترتیب ثابت) تا هش‌گیری و مقایسه ممکن باشد."""
    out: Dict[str, str] = {}
    for name, filename in DOC_FILES.items():
        out[filename] = _norm(store.doc_get(name) or "")
    out[DATA_FILES["chat_logs"]] = _chat_logs_csv(store, data_dir)
    for key, sql in (("announcements", "SELECT * FROM announcements ORDER BY id"),
                     ("irrelevant", "SELECT * FROM irrelevant ORDER BY id"),
                     ("tickets", "SELECT * FROM tickets ORDER BY id")):
        items = []
        for r in store._all(sql):
            d = dict(r)
            for field in ("thread", "aliases", "keywords"):
                if isinstance(d.get(field), str):
                    try:
                        d[field] = json.loads(d[field])
                    except ValueError:
                        pass
            items.append(d)
        out[DATA_FILES[key]] = json.dumps(items, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    out[DATA_FILES["faqs"]] = _faqs_json(store)
    return out


def content_hash(exports: Dict[str, str]) -> str:
    h = hashlib.sha256()
    for name in sorted(exports):
        h.update(name.encode("utf-8") + b"\0" + exports[name].encode("utf-8") + b"\0")
    return h.hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def export_all(store, data_dir: Path) -> Dict[str, Any]:
    exports = build_exports(store, data_dir)
    written = []
    for filename, text in exports.items():
        _atomic_write(data_dir / filename, text)
        written.append(filename)
    now = time.time()
    store.meta_set(BACKUP_LAST, str(now))
    store.meta_set(BACKUP_HASH, content_hash(exports))
    logger.info("پشتیبان‌گیری انجام شد: %s فایل در %s", len(written), data_dir)
    return {"at": now, "files": written}


def status(store, data_dir: Path) -> Dict[str, Any]:
    exports = build_exports(store, data_dir)
    current = content_hash(exports)
    last = store.meta_get(BACKUP_LAST)
    stored = store.meta_get(BACKUP_HASH)
    missing = [fn for fn in exports if not (data_dir / fn).is_file()]
    manual = []
    for name, filename in DOC_FILES.items():
        path = data_dir / filename
        if path.is_file() and _norm(path.read_text(encoding="utf-8-sig", errors="replace")) != exports[filename]:
            manual.append(name)
    return {
        "last": float(last) if last else None,
        "dirty": stored != current or bool(missing),
        "missing": missing,
        "manual_edits": manual,
        "files": [{"name": n, "file": f, "description": DESCRIPTIONS.get(n, "")} for n, f in {**DOC_FILES, **DATA_FILES}.items()],
    }


def import_documents(store, data_dir: Path, names: List[str]) -> Dict[str, int]:
    """متن فایل‌های نمود مستندات را به دیتابیس برمی‌گرداند (ویرایش دستی فایل را اعمال می‌کند)."""
    result: Dict[str, int] = {}
    for name in names:
        if name not in DOC_FILES:
            raise ValueError(f"فقط مستندات قابل بازیابی‌اند: {', '.join(DOC_FILES)}")
        path = data_dir / DOC_FILES[name]
        if not path.is_file():
            raise FileNotFoundError(f"فایل {DOC_FILES[name]} در data پیدا نشد.")
        text = _norm(path.read_text(encoding="utf-8-sig", errors="replace"))
        store.doc_set(name, text)
        result[name] = len(text)
    return result


def exit_message(st: Dict[str, Any], reason: str) -> str:
    lines = [f"⚠ {reason}: پشتیبان‌گیری از آخرین تغییرات انجام نشده است؛ فایل‌های data به‌روز نیستند."]
    if st.get("missing"):
        lines.append("  فایل‌های نمود که وجود ندارند: " + ", ".join(st["missing"]))
    if st.get("manual_edits"):
        lines.append("  فایل‌های مستندات با دیتابیس فرق دارند (ویرایش دستی): " + ", ".join(st["manual_edits"])
                     + " — با پشتیبان‌گیری بازنویسی می‌شوند؛ اگر لازم است، اول از «بازیابی از فایل‌ها» استفاده کنید.")
    lines.append("  برای ذخیره: از پنل بخش «پشتیبان‌گیری» را بزنید.")
    return "\n".join(lines)


def check_on_exit(store, data_dir: Path, reason: str, interactive: bool,
                  notify: Optional[Callable[[str], Any]] = None,
                  ask: Optional[Callable[[str], str]] = None) -> str:
    """در زمان بستن یا ری‌استارت: اگر پشتیبان تازه نیست، هشدار (کنسول و پیام به اپراتور)؛ در حالت تعاملی می‌پرسد."""
    st = status(store, data_dir)
    if not st["dirty"] and not st["manual_edits"]:
        return "clean"
    message = exit_message(st, reason)
    logger.warning(message)
    if notify is not None:
        try:
            notify(message)
        except Exception:
            logger.exception("ارسال هشدار پشتیبان به کارشناس انجام نشد")
    if interactive and ask is not None:
        try:
            answer = ask("آیا همین حالا پشتیبان‌گیری شود؟ [y/N]: ").strip().lower()
        except (EOFError, OSError):
            answer = ""
        if answer in ("y", "yes", "بله", "ب"):
            export_all(store, data_dir)
            return "exported"
    return "warned"
