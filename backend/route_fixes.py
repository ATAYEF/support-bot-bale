"""اصلاح مسیر دستی از پنل «آزمایش پیام».

هر اصلاح یکی از دو نوع دارد:
- «model»: پیام همیشه با مدل و مستندات پاسخ داده می‌شود؛ پاسخ آماده، FAQ مستقیم و حافظه کنار گذاشته می‌شوند.
- «faq»: پیام همیشه با پاسخ یک پرسش متداول مشخص داده می‌شود (شناسهٔ FAQ ذخیره می‌شود). اگر آن پرسش حذف شود،
  مسیر عادی برمی‌گردد.

کلید هر اصلاح متن نرمال‌شده‌ی پیام است (بدون فاصله و علامت نگارشی اضافه). ذخیره در جدول meta با کلید
«route:fixes» به‌صورت JSON است: {کلید: {"kind": ..., "q": متن اصلی, "ts": زمان, "faq_id": (فقط برای faq)}}.
اصلاح‌های قدیمی که نوع ندارند، «model» در نظر گرفته می‌شوند.
(فقط به util وابسته است.)
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, Optional

from .util import normalize

FIXES_META_KEY = "route:fixes"
FIXES_LIMIT = 300
TEXT_MAX = 1000
KIND_MODEL = "model"
KIND_FAQ = "faq"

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

    def _entry(self, text: str) -> Optional[Dict[str, Any]]:
        key = self.key_of(text)
        if not key:
            return None
        return self._load().get(key)

    # ── پرسش‌ها ──
    def info(self, text: str) -> Optional[Dict[str, Any]]:
        """اصلاح فعال برای این پیام: {"kind": "model"} یا {"kind": "faq", "faq_id": n}؛ اگر نباشد None."""
        entry = self._entry(text)
        if entry is None:
            return None
        if entry.get("kind") == KIND_FAQ:
            if entry.get("question"):  # پرسش متداول پایگاه دانش (بدون شناسه؛ با متن پرسش شناخته می‌شود)
                return {"kind": KIND_FAQ, "question": str(entry["question"])}
            return {"kind": KIND_FAQ, "faq_id": int(entry.get("faq_id") or 0)}
        return {"kind": KIND_MODEL}

    def count(self) -> int:
        return len(self._load())

    def model_forced(self, text: str) -> bool:
        info = self.info(text)
        return bool(info) and info["kind"] == KIND_MODEL

    def faq_forced(self, text: str) -> Optional[int]:
        info = self.info(text)
        if info and info["kind"] == KIND_FAQ and info.get("faq_id"):
            return info["faq_id"]
        return None

    # ── تغییر ──
    def _put(self, text: str, entry: Dict[str, Any]) -> None:
        key = self.key_of(text)
        if not key:
            raise ValueError("متن پیام خالی است.")
        data = self._load()
        if key not in data and len(data) >= FIXES_LIMIT:
            raise ValueError(f"حداکثر {FIXES_LIMIT} اصلاح مسیر مجاز است.")
        entry.update({"q": " ".join(str(text).split())[:TEXT_MAX], "ts": time.time()})
        data[key] = entry
        self._save(data)

    def set_model(self, text: str) -> None:
        self._put(text, {"kind": KIND_MODEL})

    def set_faq_question(self, text: str, question: str) -> None:
        q = str(question or "").strip()
        if not q:
            raise ValueError("پرسش متداول نامعتبر است.")
        self._put(text, {"kind": KIND_FAQ, "question": q[:TEXT_MAX]})

    def set_faq(self, text: str, faq_id: int) -> None:
        if not isinstance(faq_id, int) or faq_id <= 0:
            raise ValueError("شناسهٔ پرسش متداول نامعتبر است.")
        self._put(text, {"kind": KIND_FAQ, "faq_id": faq_id})

    def remove(self, text: str) -> bool:
        key = self.key_of(text)
        data = self._load()
        if key not in data:
            return False
        del data[key]
        self._save(data)
        return True
