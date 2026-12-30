"""مقدار اولیهٔ شمارهٔ نسخه و تاریخ (فقط «بذر» نخستین راه‌اندازی).

شمارهٔ نسخه و تاریخ به‌روزرسانی واقعی در پایگاه داده نگه‌داری می‌شود و فقط از پنل مدیریت تغییر می‌کند
(backend/release.py). با جایگزین‌کردن فایل‌های پروژه یا ویرایش این فایل، مقدار ثبت‌شده عوض نمی‌شود؛ این دو ثابت
فقط وقتی خوانده می‌شوند که پایگاه داده هنوز نسخه‌ای نداشته باشد یا از پنل «همگام‌سازی با version.py» را بزنید.
فایل خراب یا ناقص هم راه‌اندازی را نمی‌شکند.

توابع پایین فقط برای سازگاری با فایل‌های قدیمی‌ترِ پروژه‌اند که هنوز از این ماژول واردسازی می‌کنند.
"""

from __future__ import annotations

from datetime import date
from typing import Dict, Optional

from . import release as _release

VERSION = "8.6.10"
RELEASE_DATE = date(2026, 12, 30)  # تاریخ میلادی

OVERRIDE_META_KEY = _release.LEGACY_META_KEY


def release_info() -> Dict[str, str]:
    return _release.info()


def default_release_info() -> Dict[str, str]:
    return _release.seed_info()


def is_overridden() -> bool:
    return _release.differs_from_code()


def load_override(raw: Optional[str]) -> None:
    _release.apply_raw(raw)


def set_override(new_version: Optional[str], new_date: Optional[date]) -> None:
    if new_version and _release.valid_version(new_version):
        _release.apply_raw(f"{new_version}|{new_date.isoformat() if isinstance(new_date, date) else ''}")
    elif isinstance(new_date, date):
        _release.apply_raw(f"|{new_date.isoformat()}")


def override_payload() -> str:
    import json

    return json.dumps(_release.info(), ensure_ascii=False)
