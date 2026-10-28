"""اصلاح مسیر دستی از پنل «آزمایش پیام».

وقتی مدیر در «آزمایش پیام» برای یک پیام دستهٔ «پاسخ از مدل» را به‌عنوان مسیر درست ثبت می‌کند، همان پیام
(پس از نرمال‌سازی؛ بدون فاصله و علامت نگارشی اضافه) از این به بعد همیشه به مدل و مستندات می‌رود: پاسخ آماده،
پرسش متداول مستقیم و حافظهٔ پاسخ کنار گذاشته می‌شوند. مرحلهٔ بی‌ربط و اطلاعیه‌ها و دستورها همچنان اجرا می‌شوند.
ذخیره در جدول meta با کلید «route:fixes» به‌صورت JSON است: {کلید نرمال: {"q": متن اصلی، "ts": زمان}}.

فقط «پاسخ از مدل» در زمان اجرا اثر دارد؛ سایر دسته‌ها اصلاح قبلی همان پیام را پاک می‌کنند و فقط به موردهای ارزیابی می‌روند.
(فقط به util وابسته است.)
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict

from .util import normalize

FIXES_META_KEY = "route:fixes"
FIXES_LIMIT = 300
TEXT_MAX = 1000

_PUNCT_RE = re.compile(r"[\W_]+")


class RouteFixes:
    def __init__(self, store: Any):
        self.store = store

    # ── ذخیره‌سازی ──
    def _load(self) -> Dict[str, Dict[str, Any]]:
        try:
            data = json.loads(self.store.meta_get(FIXES_META_KEY) or "{}")
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: Dict[str, Dict[str, Any]]) -> None:
        self.store.meta_set(FIXES_META_KEY, json.dumps(data, ensure_ascii=False))

    # ── کلید: متن نرمال‌شده بدون علامت نگارشی («چیست؟» و «چیست» یکی‌اند) ──
    @staticmethod
    def key_of(text: str) -> str:
        return _PUNCT_RE.sub(" ", normalize(" ".join(str(text or "").split()))).strip()

    # ── عملیات ──
    def model_forced(self, text: str) -> bool:
        key = self.key_of(text)
        return bool(key) and key in self._load()

    def set_model(self, text: str) -> None:
        key = self.key_of(text)
        if not key:
            raise ValueError("متن پیام خالی است.")
        data = self._load()
        if key not in data and len(data) >= FIXES_LIMIT:
            raise ValueError(f"حداکثر {FIXES_LIMIT} اصلاح مسیر مجاز است.")
        data[key] = {"q": " ".join(str(text).split())[:TEXT_MAX], "ts": time.time()}
        self._save(data)

    def remove(self, text: str) -> bool:
        key = self.key_of(text)
        data = self._load()
        if key not in data:
            return False
        del data[key]
        self._save(data)
        return True
