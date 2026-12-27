"""مدیریت توکن‌های سرویس مدل (LLM_API_KEY): افزودن، ویرایش، حذف و انتخاب توکن فعال از پنل.

- توکن‌ها در فایل llm_tokens.json کنار برنامه نگه‌داری می‌شوند (تا حد امکان با دسترسی فقط-مالک).
- توکن فعال بلافاصله در settings.llm_api_key قرار می‌گیرد؛ هم مدل پاسخ و هم امبدینگ از همان استفاده می‌کنند.
- مقدار LLM_API_KEY در .env همیشه به‌عنوان گزینهٔ «env» در فهرست می‌ماند (فقط‌خواندنی).
- متن کامل توکن هرگز به مرورگر برگردانده نمی‌شود؛ فقط نسخهٔ پوشیده (مثل sk-a…9xYz).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("bot.tokens")

ENV_ID = "env"
MAX_TOKENS = 20
_TOKEN_RE = re.compile(r"^[\x21-\x7e]{8,512}$")  # نویسه‌های قابل‌چاپ اسکی، بدون فاصله


def mask(token: str) -> str:
    token = token or ""
    if len(token) < 12:
        return "••••••••"
    return f"{token[:4]}…{token[-4:]}"


class TokenStore:
    def __init__(self, settings: Any) -> None:
        self.s = settings
        self.path = Path(getattr(settings, "llm_tokens_file", "") or "llm_tokens.json")
        self.env_key: str = (settings.llm_api_key or "").strip()  # مقدار .env پیش از هر تغییر
        self._lock = threading.RLock()
        self._tokens: List[Dict[str, Any]] = []
        self._active: str = ENV_ID
        self.load()

    # ── ذخیره و بارگذاری ──
    def load(self) -> None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            items = data.get("tokens") if isinstance(data, dict) else None
            self._tokens = []
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict) and isinstance(it.get("id"), str) and isinstance(it.get("token"), str) and _TOKEN_RE.match(it["token"]):
                    self._tokens.append({
                        "id": it["id"], "label": str(it.get("label") or "")[:40], "token": it["token"],
                        "created": float(it.get("created") or 0),
                    })
            self._active = str(data.get("active") or ENV_ID) if isinstance(data, dict) else ENV_ID
            self._normalize_active()
            self.apply()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"active": self._active, "tokens": self._tokens}, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def _ids(self) -> List[str]:
        ids = [t["id"] for t in self._tokens]
        return ([ENV_ID] if self.env_key else []) + ids

    def _normalize_active(self) -> None:
        if self._active not in self._ids():
            ids = self._ids()
            self._active = ids[0] if ids else ENV_ID

    def apply(self) -> None:
        """توکن فعال را در تنظیمات برنامه می‌گذارد (بدون ری‌استارت)."""
        self.s.llm_api_key = self._value(self._active)

    def _value(self, tid: str) -> str:
        if tid == ENV_ID:
            return self.env_key
        for t in self._tokens:
            if t["id"] == tid:
                return t["token"]
        return ""

    def _find(self, tid: str) -> Dict[str, Any]:
        for t in self._tokens:
            if t["id"] == tid:
                return t
        raise KeyError(tid)

    # ── خواندن ──
    def listing(self) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            if self.env_key:
                out.append({"id": ENV_ID, "label": "کلید فایل .env", "masked": mask(self.env_key), "source": "env", "active": self._active == ENV_ID, "created": 0})
            for t in self._tokens:
                out.append({"id": t["id"], "label": t["label"], "masked": mask(t["token"]), "source": "panel", "active": self._active == t["id"], "created": t["created"]})
            return out

    def value(self, tid: str) -> str:
        with self._lock:
            return self._value(tid)

    # ── تغییر ──
    @staticmethod
    def _clean_token(raw: Any) -> str:
        token = (raw or "").strip() if isinstance(raw, str) else ""
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not _TOKEN_RE.match(token):
            raise ValueError("توکن باید بین ۸ تا ۵۱۲ نویسهٔ اسکیِ بدون فاصله باشد.")
        return token

    @staticmethod
    def _clean_label(raw: Any) -> str:
        label = (raw or "").strip() if isinstance(raw, str) else ""
        if len(label) > 40:
            raise ValueError("نام توکن حداکثر ۴۰ نویسه باشد.")
        return label

    def _duplicate(self, token: str, except_id: Optional[str] = None) -> bool:
        if token == self.env_key and except_id != ENV_ID:
            return True
        return any(t["token"] == token and t["id"] != except_id for t in self._tokens)

    def add(self, label: Any, token: Any, activate: bool = False) -> Dict[str, Any]:
        with self._lock:
            if len(self._tokens) >= MAX_TOKENS:
                raise ValueError(f"حداکثر {MAX_TOKENS} توکن می‌توان ذخیره کرد.")
            value = self._clean_token(token)
            if self._duplicate(value):
                raise ValueError("این توکن پیش‌تر ثبت شده است.")
            name = self._clean_label(label) or f"توکن {len(self._tokens) + 1}"
            item = {"id": secrets.token_hex(4), "label": name, "token": value, "created": time.time()}
            self._tokens.append(item)
            if activate or not self._value(self._active):
                self._active = item["id"]
            self._save()
            self.apply()
            return {"id": item["id"]}

    def update(self, tid: str, label: Any = None, token: Any = None) -> None:
        with self._lock:
            if tid == ENV_ID:
                raise ValueError("کلید فایل .env از پنل قابل‌ویرایش نیست؛ توکن جدید اضافه کنید یا فایل .env را تغییر دهید.")
            try:
                item = self._find(tid)
            except KeyError:
                raise LookupError("توکن پیدا نشد.") from None
            if label is not None:
                item["label"] = self._clean_label(label) or item["label"]
            if isinstance(token, str) and token.strip():  # خالی = بدون تغییر
                value = self._clean_token(token)
                if self._duplicate(value, tid):
                    raise ValueError("این توکن پیش‌تر ثبت شده است.")
                item["token"] = value
            self._save()
            self.apply()

    def delete(self, tid: str) -> None:
        with self._lock:
            if tid == ENV_ID:
                raise ValueError("کلید فایل .env از پنل حذف نمی‌شود؛ برای حذف، آن را از فایل .env بردارید.")
            before = len(self._tokens)
            self._tokens = [t for t in self._tokens if t["id"] != tid]
            if len(self._tokens) == before:
                raise LookupError("توکن پیدا نشد.")
            self._normalize_active()
            self._save()
            self.apply()

    def activate(self, tid: str) -> None:
        with self._lock:
            if tid not in self._ids():
                raise LookupError("توکن پیدا نشد.")
            self._active = tid
            self._save()
            self.apply()
