"""پاسخ‌های پیش‌فرض سفارشی: پاسخ‌هایی که مدیر زیر یکی از دسته‌های پنل «پاسخ‌های پیش‌فرض» تعریف می‌کند.

هر پاسخ عنوان، دسته، متن و کلیدواژه‌ها دارد. اگر پیام کاربر شامل یکی از کلیدواژه‌ها باشد، همان متن بدون مدل
فرستاده می‌شود (مسیر «faq.custom»). ذخیره در جدول meta با کلید «reply:custom» به‌صورت فهرست JSON است.
(فقط به replies، services و util وابسته است.)
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from .replies import MAX_CHARS, REPLIES
from .services import keyword_matches
from .util import normalize

CUSTOM_META_KEY = "reply:custom"
CUSTOM_PREFIX = "custom:"          # کلید یکتای هر پاسخ سفارشی در API و پنل: custom:<id>
CUSTOM_LIMIT = 50
KEYWORD_LIMIT = 10
TITLE_MAX = 80
KEYWORD_MAX = 40


class CustomReplies:
    def __init__(self, store: Any):
        self.store = store

    # ── ذخیره‌سازی ──
    def _load(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.store.meta_get(CUSTOM_META_KEY) or "[]")
        except (ValueError, TypeError):
            return []
        return [d for d in data if isinstance(d, dict) and isinstance(d.get("id"), int)]

    def _save(self, items: List[Dict[str, Any]]) -> None:
        self.store.meta_set(CUSTOM_META_KEY, json.dumps(items, ensure_ascii=False))

    # ── اعتبارسنجی ──
    @staticmethod
    def _payload(body: Any, need_group: bool) -> Dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("داده نامعتبر است.")
        title = " ".join(str(body.get("title") or "").split())
        if not title:
            raise ValueError("عنوان نباید خالی باشد.")
        if len(title) > TITLE_MAX:
            raise ValueError(f"عنوان بیش از {TITLE_MAX} نویسه است.")
        text = str(body.get("text") or "").strip()
        if not text:
            raise ValueError("متن پاسخ نباید خالی باشد.")
        if len(text) > MAX_CHARS:
            raise ValueError(f"متن بیش از {MAX_CHARS} نویسه است.")
        raw = body.get("keywords") or []
        if isinstance(raw, str):
            raw = re.split(r"[,،]", raw)
        if not isinstance(raw, list):
            raise ValueError("کلیدواژه‌ها نامعتبر است.")
        keywords: List[str] = []
        seen = set()
        for item in raw:
            kw = " ".join(str(item).split()).strip()
            if not kw:
                continue
            if len(kw) > KEYWORD_MAX:
                raise ValueError(f"هر کلیدواژه حداکثر {KEYWORD_MAX} نویسه است.")
            norm = normalize(kw)
            if len(re.sub(r"[\W_]", "", norm)) < 2:
                raise ValueError("هر کلیدواژه باید دست‌کم دو حرف یا رقم داشته باشد.")
            if norm not in seen:
                seen.add(norm)
                keywords.append(kw)
        if not keywords:
            raise ValueError("دست‌کم یک کلیدواژه لازم است.")
        if len(keywords) > KEYWORD_LIMIT:
            raise ValueError(f"حداکثر {KEYWORD_LIMIT} کلیدواژه مجاز است.")
        data: Dict[str, Any] = {"title": title, "text": text, "keywords": keywords}
        if need_group:
            group = str(body.get("group") or "").strip()
            if group not in {r.group for r in REPLIES.values()}:
                raise ValueError("دستهٔ نامعتبر است.")
            data["group"] = group
        return data

    # ── عملیات ──
    def create(self, body: Any) -> Dict[str, Any]:
        data = self._payload(body, need_group=True)
        items = self._load()
        if len(items) >= CUSTOM_LIMIT:
            raise ValueError(f"حداکثر {CUSTOM_LIMIT} پاسخ سفارشی مجاز است.")
        new_id = max((i["id"] for i in items), default=0) + 1
        item = {"id": new_id, **data, "created": time.time()}
        items.append(item)
        self._save(items)
        return item

    def update(self, cid: int, body: Any) -> Optional[Dict[str, Any]]:
        items = self._load()
        for item in items:
            if item["id"] == cid:
                item.update(self._payload(body, need_group=False))
                self._save(items)
                return item
        return None

    def delete(self, cid: int) -> bool:
        items = self._load()
        kept = [i for i in items if i["id"] != cid]
        if len(kept) == len(items):
            return False
        self._save(kept)
        return True

    # ── خواندن و تطبیق ──
    def listing(self) -> List[Dict[str, Any]]:
        out = []
        for item in self._load():
            kws = item.get("keywords") or []
            out.append({
                "key": f"{CUSTOM_PREFIX}{item['id']}",
                "title": item.get("title", ""),
                "group": item.get("group", ""),
                "where": "وقتی پیام کاربر شامل «" + "، ".join(kws) + "» باشد؛ بدون مدل",
                "default": "",
                "override": item.get("text", ""),
                "text": item.get("text", ""),
                "custom": True,
                "user": True,
                "keywords": kws,
                "placeholders": [],
                "max": MAX_CHARS,
                "keep_edges": False,
            })
        return out

    def match(self, text: str) -> Optional[Dict[str, Any]]:
        norm = normalize(text)
        for item in self._load():
            if any(keyword_matches(k, norm) for k in item.get("keywords") or []):
                return item
        return None


# ── نمونه‌های پیش‌فرض (فایل JSON همراه کد): یک‌بار هنگام راه‌اندازی، بدون تکرار ──
SAMPLES_FILE = os.path.join(os.path.dirname(__file__), "csharp_samples.json")
SAMPLES_FLAG = "samples:csharp:v1"


def import_builtin_samples(store: Any, path: str = SAMPLES_FILE) -> Dict[str, int]:
    """نمونه‌های C# را به پاسخ‌های پیش‌فرض سفارشی اضافه می‌کند؛ عنوان تکراری رد می‌شود و پرچم در meta می‌ماند."""
    if store.meta_get(SAMPLES_FLAG):
        return {"added": 0, "skipped": 0, "failed": 0}
    with open(path, encoding="utf-8") as fh:
        samples = json.load(fh)
    cr = CustomReplies(store)
    existing = {i.get("title") for i in cr._load()}
    added = skipped = failed = 0
    for item in samples:
        if item.get("title") in existing:
            skipped += 1
            continue
        try:
            cr.create(item)
            added += 1
        except ValueError:
            failed += 1
    store.meta_set(SAMPLES_FLAG, "1")
    return {"added": added, "skipped": skipped, "failed": failed}
