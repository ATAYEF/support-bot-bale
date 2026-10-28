"""حافظهٔ موقت پاسخ پرسش‌های تکراری (دو سطحی).

منبع اصلی: جدول answer_memory در پایگاه داده (همان SQLite ربات) — با ری‌استارت باقی می‌ماند و از پنل قابل مدیریت است.
نمود متنی: data/answer_memory.txt فقط برای خواندن است؛ چند ثانیه بعد از هر تغییر از روی پایگاه داده بازنویسی می‌شود
و ویرایش دستی آن روی ربات اثری ندارد.
اثرانگشت مستندات/FAQ/تنظیمات در جدول meta ذخیره می‌شود؛ اگر هنگام راه‌اندازی با وضعیت فعلی فرق کند، حافظه پاک می‌شود.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from .util import CACHE_DROP_WORDS, WORD_RE, normalize

logger = logging.getLogger("support-bot.cache")


def entry_id(key: str) -> str:
    """شناسهٔ کوتاه و پایدار هر پاسخ برای مدیریت در پنل."""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _render_mirror(rows: List[Dict[str, Any]], ttl: int) -> str:
    from .pipeline import parse_llm_answer  # وارد نکردن در سطح ماژول: جلوگیری از وابستگی چرخشی

    out = [
        "# حافظهٔ پاسخ‌ها — نمود متنی (فقط خواندنی)",
        "# منبع اصلی جدول answer_memory در پایگاه داده است؛ ویرایش این فایل روی ربات اثری ندارد و با هر تغییر بازنویسی می‌شود.",
        f"# تعداد: {len(rows)} | مدت نگهداری: {ttl} ثانیه | به‌روزرسانی: {_fmt_time(time.time())}",
        "",
    ]
    for i, r in enumerate(rows, 1):
        is_global = r["key"].startswith("g|")
        scope = "سراسری" if is_global else "گفتگوی " + r["key"][2:].split("|", 1)[0]
        try:
            answer = parse_llm_answer(r["raw"]).get("responseText", "")
        except Exception:
            answer = r["raw"]
        out += [
            "=" * 60,
            f"[{i}] {_fmt_time(r['ts'])} | {scope} | انقضا: {_fmt_time(r['ts'] + ttl)} | id: {r['id']}",
            f"پرسش: {r['q']}",
            "پاسخ:",
            str(answer),
            "",
        ]
    return "\n".join(out) + "\n"


def _light_stem(tok: str) -> str:
    """ریشه‌یابی سبک فقط برای کلید حافظه: «خطای/خطاها/خطاهای» ← «خطا»؛ کلمه‌های لاتین دست‌نخورده می‌مانند."""
    if tok.isascii():
        return tok
    for suf in ("های", "ها", "ی"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            return tok[: -len(suf)]
    return tok


class AnswerCache:
    """حافظهٔ موقت پاسخ پرسش‌های تکراری، در دو سطح:

    L1 — مخصوص یک گفتگو (کلید: شناسهٔ گفتگو + پرسش)؛ L2 — سراسری بین همهٔ کاربران (کلید: فقط پرسش).
    کلید پرسش بدون احوال‌پرسی، علامت، واژه‌های پرسشی و ترتیب کلمه‌هاست؛ اما عدد، کلمه‌های محتوایی و نفی حفظ می‌شوند.
    """

    FP_KEY = "answer_memory:fp"

    def __init__(self, ttl: int, max_entries: int, store: Any, fingerprint: Optional[Callable[[], str]] = None,
                 mirror_path: Optional[str] = None, mirror_delay: float = 5.0):
        self.ttl, self.max_entries = ttl, max_entries
        self.store = store
        self._fingerprint = fingerprint
        self.mirror_path = Path(mirror_path) if mirror_path else None
        self.mirror_delay = mirror_delay
        self._lock = threading.Lock()  # فقط برای flights (قفل پرسش‌های هم‌زمان)
        self._flights: Dict[str, list] = {}
        self._mirror_event = threading.Event()
        self._active = False
        if self.mirror_path is not None:
            threading.Thread(target=self._mirror_loop, name="answer-memory-mirror", daemon=True).start()

    # ── اثرانگشت و راه‌اندازی ──
    def _fp(self) -> str:
        if self._fingerprint is None:
            return ""
        try:
            return str(self._fingerprint())
        except Exception as exc:  # بدون اثرانگشت معتبر، پاسخ قدیمی هم نباید دوباره استفاده شود
            logger.warning("محاسبهٔ اثرانگشت حافظهٔ پاسخ‌ها شکست خورد: %s", exc)
            return "error"

    def _min_ts(self) -> float:
        return time.time() - self.ttl

    def activate(self) -> int:
        """بار اول پس از آماده شدن مستندات و تنظیمات. اگر وضعیت از آخرین اجرا فرق کرده باشد، حافظه پاک می‌شود."""
        self._active = True
        fp = self._fp()
        if self.store.meta_get(self.FP_KEY) != fp:
            dropped = self.store.am_bounds(0)["n"]
            if dropped:
                logger.info("مستندات یا تنظیمات از آخرین اجرا تغییر کرده؛ %s پاسخ قدیمی از حافظه کنار گذاشته شد.", dropped)
            self.store.am_clear()
            self.store.meta_set(self.FP_KEY, fp)
        self._mirror_event.set()
        return self.store.am_bounds(self._min_ts())["n"]

    # ── نمود متنی ──
    def _mirror_loop(self) -> None:
        while True:
            self._mirror_event.wait()
            time.sleep(self.mirror_delay)  # تغییرهای پشت‌سرهم در یک بازنویسی جمع می‌شوند
            self._mirror_event.clear()
            self.write_mirror()

    def write_mirror(self) -> bool:
        if self.mirror_path is None:
            return False
        try:
            text = _render_mirror(self.store.am_rows(self._min_ts()), self.ttl)
            tmp = self.mirror_path.with_name(self.mirror_path.name + ".tmp")
            self.mirror_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self.mirror_path)
            return True
        except (OSError, ValueError) as exc:
            logger.warning("نوشتن نمود متنی حافظهٔ پاسخ‌ها (%s) شکست خورد: %s", self.mirror_path, exc)
            return False

    # ── قفل پرسش‌های هم‌زمان ──
    @contextmanager
    def flight(self, text: str, chat: Optional[str] = None, timeout: float = 130.0) -> Iterator[None]:
        """قفل «در حال پردازش» برای یک پرسش؛ درخواست‌های هم‌زمانِ یکسان به‌ترتیب اجرا می‌شوند تا دومی از حافظه جواب بگیرد."""
        k = self._full_key(text, chat)
        with self._lock:
            entry = self._flights.setdefault(k, [threading.Lock(), 0])
            entry[1] += 1
        got = entry[0].acquire(timeout=timeout)
        try:
            yield
        finally:
            if got:
                entry[0].release()
            with self._lock:
                entry[1] -= 1
                if entry[1] <= 0:
                    self._flights.pop(k, None)

    @staticmethod
    def tokens(text: str) -> List[str]:
        out = set()
        for tok in WORD_RE.findall(normalize(text)):
            if tok in CACHE_DROP_WORDS or (len(tok) < 3 and not tok.isdigit()):
                continue
            out.add(_light_stem(tok))
        return sorted(out)

    @classmethod
    def key(cls, text: str) -> str:
        toks = cls.tokens(text)
        if toks:
            return " ".join(toks)
        return re.sub(r"[\s؟?!.،,]+", " ", normalize(text)).strip()  # پیام بدون واژهٔ محتوایی: همان نرمال‌سازی ساده

    @classmethod
    def is_specific(cls, text: str, min_tokens: int = 3) -> bool:
        """پرسش به‌اندازهٔ کافی مشخص و مستقل است (نه یک فالوآپ کوتاه مثل «و برای POST؟»)."""
        return len(cls.tokens(text)) >= min_tokens

    def _full_key(self, text: str, chat: Optional[str]) -> str:
        return f"u:{chat}|{self.key(text)}" if chat is not None else f"g|{self.key(text)}"

    def get(self, text: str, chat: Optional[str] = None) -> Optional[str]:
        row = self.store.am_get(self._full_key(text, chat))
        if row and time.time() - row["ts"] < self.ttl:
            return row["raw"]
        return None

    def put(self, text: str, raw: str, chat: Optional[str] = None) -> None:
        k = self._full_key(text, chat)
        now = time.time()
        q = " ".join(text.split())[:500]
        self.store.am_prune(now - self.ttl)
        self.store.am_put(entry_id(k), k, now, q, raw, self.max_entries)
        self._mirror_event.set()

    def clear(self) -> int:
        n = self.store.am_clear()
        if self._fingerprint is not None:
            self.store.meta_set(self.FP_KEY, self._fp())
        self._mirror_event.set()
        return n

    def delete_ids(self, ids: Iterable[str]) -> int:
        n = self.store.am_delete(list(ids))
        if n:
            self._mirror_event.set()
        return n

    def list_entries(self, scope: str = "all", query: str = "", offset: int = 0, limit: int = 30) -> Tuple[List[dict], int]:
        """پاسخ‌های فعال، جدیدترین اول. scope: all | global | user."""
        rows, total = self.store.am_query(scope, query.strip(), self._min_ts(), limit, offset)
        items = []
        for r in rows:
            is_global = r["key"].startswith("g|")
            items.append({
                "id": r["id"], "ts": r["ts"], "expires": r["ts"] + self.ttl, "question": r["q"], "raw": r["raw"],
                "scope": "global" if is_global else "user",
                "chat_id": None if is_global else r["key"][2:].split("|", 1)[0],
            })
        return items, total

    def stats(self) -> Dict[str, object]:
        b = self.store.am_bounds(self._min_ts())
        size = 0
        try:
            size = self.mirror_path.stat().st_size if self.mirror_path is not None and self.mirror_path.is_file() else 0
        except OSError:
            pass
        return {
            "entries": b["n"], "max_entries": self.max_entries, "ttl": self.ttl,
            "file": str(self.mirror_path) if self.mirror_path is not None else "", "file_bytes": size, "active": self._active,
            "oldest": b["lo"], "newest": b["hi"],
        }

    def __len__(self) -> int:
        return self.store.am_bounds(self._min_ts())["n"]
