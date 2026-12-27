"""شمارهٔ نسخه و تاریخ آخرین به‌روزرسانی ربات: تنها منبع حقیقت، جدول meta پایگاه داده است و از پنل مدیریت
(کارت «شماره نسخه و تاریخ به‌روزرسانی») تغییر می‌کند.

- هیچ ثابتی در کد برای نسخه لازم نیست: جابه‌جایی یا جایگزین‌کردن فایل‌های backend (حتی version.py) نه نسخهٔ
  ثبت‌شده را عوض می‌کند و نه راه‌اندازی را می‌شکند.
- فقط وقتی پایگاه داده هنوز نسخه‌ای ندارد (نخستین راه‌اندازی)، مقدار اولیه به‌صورت «بذر» از version.py
  خوانده و در پایگاه داده ذخیره می‌شود؛ اگر آن فایل ناقص یا خراب یا حذف شده باشد، مقدار پیش‌فرض ثابت می‌آید.
- تغییر دستی نسخه‌های قبلی (کلید version_override) هنگام اولین راه‌اندازی خودکار منتقل می‌شود.
- ورودی بد یا ناقص هرگز ربات را نمی‌بندد.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import date
from typing import Any, Dict, Optional

logger = logging.getLogger("bot.release")

META_KEY = "release_info"            # منبع حقیقت: {"version": "8.5.9", "updated_at_iso": "2026-10-27"}
LEGACY_META_KEY = "version_override"  # کلید نسخه‌های قبلی (تغییر دستی)؛ فقط برای انتقال خودکار خوانده می‌شود
FALLBACK_VERSION = "1.0.0"
_VERSION_RE = re.compile(r"\d+(\.\d+){1,3}")

_lock = threading.RLock()
_state: Dict[str, str] = {}  # مقدار فعال در حافظه (همان چیزی که در meta ذخیره شده)


def valid_version(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 20 and bool(_VERSION_RE.fullmatch(value))


def parse(raw: Any) -> Dict[str, str]:
    """متن ذخیره‌شده (JSON یا قالب قدیمی «نسخه|تاریخ» یا فقط نسخه) را به {version, updated_at_iso} تبدیل می‌کند؛
    فقط بخش‌های معتبر برمی‌گردند."""
    out: Dict[str, str] = {}
    if not raw or not isinstance(raw, str) or not raw.strip():
        return out
    raw = raw.strip()
    try:
        data: Any = json.loads(raw)
    except ValueError:
        data = raw
    if isinstance(data, (int, float)):  # مثلاً «8.5» که JSON آن را عدد می‌خواند
        data = raw
    if isinstance(data, dict):
        version = str(data.get("version") or "").strip()
        updated = str(data.get("updated_at_iso") or data.get("updated_at") or data.get("date") or "").strip()
    elif isinstance(data, str):
        parts = [p.strip() for p in data.split("|")]
        version, updated = parts[0], (parts[1] if len(parts) > 1 else "")
    else:
        return out
    if valid_version(version):
        out["version"] = version
    if updated:
        try:
            out["updated_at_iso"] = date.fromisoformat(updated).isoformat()
        except ValueError:
            pass  # تاریخ بد نادیده می‌شود؛ شمارهٔ نسخهٔ معتبر می‌ماند
    return out


def _seed() -> Dict[str, str]:
    """مقدار اولیه برای نخستین راه‌اندازی: از version.py (اگر سالم بود)، وگرنه پیش‌فرض ثابت. هرگز خطا نمی‌دهد."""
    version, iso = FALLBACK_VERSION, date.today().isoformat()
    try:
        from . import version as code  # فقط بذر؛ نبود فایل/نماد یا خطای نحوی نادیده گرفته می‌شود

        candidate = str(getattr(code, "VERSION", "") or "").strip()
        if valid_version(candidate):
            version = candidate
        released = getattr(code, "RELEASE_DATE", None)
        if isinstance(released, date):
            iso = released.isoformat()
    except Exception:  # noqa: BLE001 — عمداً گسترده: نباید راه‌اندازی را بشکند
        pass
    return {"version": version, "updated_at_iso": iso}


def _jalali(iso: str) -> str:
    try:
        from .util import format_jalali

        return format_jalali(iso, with_time=False)
    except Exception:  # noqa: BLE001
        return iso


def _view(raw: Dict[str, str]) -> Dict[str, str]:
    return {"version": raw["version"], "updated_at": _jalali(raw["updated_at_iso"]), "updated_at_iso": raw["updated_at_iso"]}


def _save(store: Any, data: Dict[str, str]) -> None:
    store.meta_set(META_KEY, json.dumps(data, ensure_ascii=False))


def load(store: Any) -> Dict[str, str]:
    """هنگام راه‌اندازی: مقدار ذخیره‌شده را می‌خواند؛ اگر نبود، از تغییر دستی قدیمی یا بذر کد می‌سازد و ذخیره می‌کند."""
    global _state
    with _lock:
        try:
            current = parse(store.meta_get(META_KEY))
            if "version" not in current or "updated_at_iso" not in current:
                legacy = parse(store.meta_get(LEGACY_META_KEY))
                seed = _seed()
                current = {
                    "version": current.get("version") or legacy.get("version") or seed["version"],
                    "updated_at_iso": current.get("updated_at_iso") or legacy.get("updated_at_iso") or seed["updated_at_iso"],
                }
                _save(store, current)
        except Exception as exc:  # noqa: BLE001 — خطای پایگاه داده نباید راه‌اندازی را بشکند
            logger.warning("خواندن شمارهٔ نسخه از پایگاه داده ممکن نشد؛ مقدار اولیه به‌کار رفت: %s", exc)
            current = _seed()
        _state = current
        return dict(_state)


def info() -> Dict[str, str]:
    """نسخه و تاریخ فعال؛ تاریخ برای نمایش شمسی است."""
    with _lock:
        return _view(dict(_state) if _state else _seed())


def seed_info() -> Dict[str, str]:
    """مقداری که فایل version.py می‌دهد (برای نمایش در پنل و دکمهٔ همگام‌سازی)."""
    return _view(_seed())


def update(store: Any, new_version: Optional[str], new_date: Optional[date]) -> Dict[str, str]:
    """تغییر از پنل: هر کدام None باشد بدون تغییر می‌ماند. ابتدا ذخیره در پایگاه داده، سپس حافظه."""
    global _state
    with _lock:
        current = dict(_state) if _state else _seed()
        if new_version:
            if not valid_version(new_version):
                raise ValueError("شماره نسخه باید مثل 8.5.2 باشد (حداکثر ۲۰ نویسه).")
            current["version"] = new_version
        if new_date is not None:
            current["updated_at_iso"] = new_date.isoformat()
        _save(store, current)
        _state = current
        return info()


def reset_to_code(store: Any) -> Dict[str, str]:
    """جایگزین‌کردن مقدار فعلی با مقدار فایل version.py (اختیاری؛ فقط با درخواست صریح از پنل)."""
    global _state
    with _lock:
        seed = _seed()
        _save(store, seed)
        _state = seed
        return info()


def differs_from_code() -> bool:
    with _lock:
        return bool(_state) and _state != _seed()


def apply_raw(raw: Any) -> None:
    """فقط برای سازگاری با فایل‌های قدیمی‌تر: متن ذخیره‌شده را در حافظه اعمال می‌کند (بدون نوشتن در پایگاه داده)."""
    global _state
    with _lock:
        merged = dict(_state) if _state else _seed()
        merged.update(parse(raw))
        _state = merged
