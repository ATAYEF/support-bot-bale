"""پشتیبانان ربات: چندین چت بله که ارجاع‌ها را می‌گیرند و با دستورهای #REPLY_ و #FILE_ پاسخ می‌دهند.

فهرست در جدول meta با کلید «support:staff» به‌صورت JSON ذخیره می‌شود. بار اول از OPERATOR_CHAT_ID
(یا مقدار ذخیره‌شدهٔ قبلی) یک پشتیبان می‌سازد تا هیچ پیکربندی‌ای از دست نرود.
(فقط به store و util وابسته است.)
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List

from .util import ConflictError

STAFF_META_KEY = "support:staff"
STAFF_LIMIT = 20
NAME_MAX = 40
SEED_NAME = "پشتیبان اصلی"
DEFAULT_NAME = "پشتیبان"
CHAT_ID_RE = re.compile(r"-?\d{3,20}")


class SupportStaff:
    def __init__(self, store: Any, seed_chat_id: Any):
        self.store = store
        self.seed_chat_id = str(seed_chat_id or "").strip()

    # ── ذخیره‌سازی ──
    def _load(self) -> List[Dict[str, Any]]:
        raw = self.store.meta_get(STAFF_META_KEY)
        if raw is None:  # بار اول: از تنظیم قبلی یک پشتیبان بساز
            items = [{"chat_id": self.seed_chat_id, "name": SEED_NAME, "added": time.time()}] if self.seed_chat_id else []
            self._save(items)
            return items
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []
        return [d for d in data if isinstance(d, dict) and d.get("chat_id")]

    def _save(self, items: List[Dict[str, Any]]) -> None:
        self.store.meta_set(STAFF_META_KEY, json.dumps(items, ensure_ascii=False))

    # ── خواندن ──
    def ids(self) -> List[str]:
        return [str(i["chat_id"]) for i in self._load()]

    def is_staff(self, chat_id: Any) -> bool:
        return str(chat_id) in set(self.ids())

    def name_of(self, chat_id: Any) -> str:
        for item in self._load():
            if str(item["chat_id"]) == str(chat_id):
                return str(item.get("name") or DEFAULT_NAME)
        return DEFAULT_NAME

    def listing(self) -> List[Dict[str, Any]]:
        return [{"chat_id": str(i["chat_id"]), "name": i.get("name") or DEFAULT_NAME, "added": i.get("added")}
                for i in self._load()]

    # ── تغییر ──
    def add(self, chat_id: Any, name: Any) -> Dict[str, Any]:
        text = str(chat_id if chat_id is not None else "").strip()
        if not CHAT_ID_RE.fullmatch(text):
            raise ValueError("شناسهٔ چت باید عدد باشد (مثلاً 564087714؛ برای گروه با علامت منفی).")
        label = " ".join(str(name if name is not None else "").split())
        if not label:
            raise ValueError("نام نمایشی نباید خالی باشد.")
        if len(label) > NAME_MAX:
            raise ValueError(f"نام نمایشی بیش از {NAME_MAX} نویسه است.")
        items = self._load()
        if any(str(i["chat_id"]) == text for i in items):
            raise ConflictError("این شناسه قبلاً در فهرست پشتیبان‌ها ثبت شده است.")
        if len(items) >= STAFF_LIMIT:
            raise ValueError(f"حداکثر {STAFF_LIMIT} پشتیبان مجاز است.")
        item = {"chat_id": text, "name": label, "added": time.time()}
        items.append(item)
        self._save(items)
        return item

    def remove(self, chat_id: Any) -> bool:
        items = self._load()
        kept = [i for i in items if str(i["chat_id"]) != str(chat_id)]
        if len(kept) == len(items):
            return False
        if not kept:
            raise ValueError("حداقل یک پشتیبان باید باقی بماند؛ ارجاع‌ها به هیچ‌کس نمی‌رسد.")
        self._save(kept)
        return True
