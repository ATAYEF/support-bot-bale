"""گزارش زندهٔ سیستم: همان رکوردهای logging که در پنجرهٔ cmd (کنسول) نشان داده می‌شوند، در حافظه نگه داشته می‌شوند
تا در پنل «گزارش سیستم» دیده شوند. فقط آخرین رکوردها (سقف LIMIT) نگه داشته می‌شود و با ری‌استارت پاک می‌شود.
هر رکورد با همان قالب کنسول و در صورت وجود، با تریس خطا ذخیره می‌شود.
"""

from __future__ import annotations

import collections
import logging
import threading
from typing import Any, Dict, List

LIMIT = 1000
CONSOLE_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


class RingLogHandler(logging.Handler):
    def __init__(self, maxlen: int = LIMIT):
        super().__init__(level=logging.NOTSET)
        self._buf: "collections.deque[Dict[str, Any]]" = collections.deque(maxlen=maxlen)
        self._seq = 0
        self._guard = threading.Lock()
        self.setFormatter(logging.Formatter(CONSOLE_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)  # همان خط کنسول، با تریس خطا اگر باشد (برای جست‌وجو و کپی)
            msg = record.getMessage()  # فقط متن پیام، برای ستون «پیام» جدول
            exc = self.formatter.formatException(record.exc_info) if record.exc_info else ""
            with self._guard:
                self._seq += 1
                self._buf.append({
                    "id": self._seq,
                    "ts": record.created,
                    "level": record.levelname,
                    "levelno": record.levelno,
                    "logger": record.name,
                    "msg": msg,
                    "exc": exc,
                    "text": text,
                })
        except Exception:
            self.handleError(record)

    def items(self, min_level: str = "", q: str = "", limit: int = 300) -> List[Dict[str, Any]]:
        """جدیدترین رکوردها اول؛ فیلتر سطح حداقل و جست‌وجوی متنی (بدون حساسیت به بزرگی حروف)."""
        threshold = getattr(logging, str(min_level or "").upper(), 0) if min_level else 0
        needle = str(q or "").strip().lower()
        with self._guard:
            snapshot = list(self._buf)
        out: List[Dict[str, Any]] = []
        for rec in reversed(snapshot):
            if rec["levelno"] < threshold:
                continue
            if needle and needle not in rec["text"].lower():
                continue
            out.append(rec)
            if len(out) >= limit:
                break
        return out


RING = RingLogHandler()


def install() -> RingLogHandler:
    """ریشهٔ logging را به حافظهٔ گزارش وصل می‌کند (یک بار؛ تکرار بی‌اثر است)."""
    root = logging.getLogger()
    if RING not in root.handlers:
        root.addHandler(RING)
    return RING
