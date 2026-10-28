"""شمارهٔ نسخه و تاریخ آخرین به‌روزرسانی ربات + امکان تغییر دستی از پنل مدیریت.

دو ثابت پایین مقدار «پیش‌فرض» انتشارند و هنگام هر انتشار باید به‌روز شوند. از پنل مدیریت
(کارت نسخه) می‌توان موقتاً شماره/تاریخ را دستی تغییر داد؛ این تغییر در پایگاه داده (meta)
ذخیره می‌شود و در شروع بعدی ربات با load_override بازیابی می‌گردد. پاسخ /version، لاگ
راه‌اندازی و کارت پنل همیشه مقدار «مؤثر» (تغییر دستی اگر باشد، وگرنه پیش‌فرض) را نشان می‌دهند.

سازگاری: قالب JSON با کلیدهای version + (updated_at_iso | updated_at | date) و قالب‌های
قدیمی «نسخه|تاریخ» و فقط-شماره‌نسخه خوانده می‌شوند؛ ورودی بد هرگز ربات را نمی‌بندد.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Dict, Optional

VERSION = "8.5.9"
RELEASE_DATE = date(2026, 10, 27)  # تاریخ میلادی آخرین به‌روزرسانی (قابل ویرایش دستی)

OVERRIDE_META_KEY = "version_override"  # کلید ذخیرهٔ تغییر دستی در meta پایگاه داده

# مقدار دستی فعال در حافظه: {"version": ..., "updated_at_iso": ...} (هر کدام اختیاری)
_override: Dict[str, str] = {}


def default_release_info() -> Dict[str, str]:
    """مقادیر پیش‌فرض (بدون تغییر دستی)؛ با همان ساختار خروجی release_info."""
    from .util import format_jalali  # واردسازی محلی: جلوگیری از وابستگی چرخشی

    return {
        "version": VERSION,
        "updated_at": format_jalali(RELEASE_DATE.isoformat(), with_time=False),
        "updated_at_iso": RELEASE_DATE.isoformat(),
    }


def is_overridden() -> bool:
    """آیا شماره نسخه یا تاریخ به‌روزرسانی دستی از پنل تنظیم شده است؟"""
    return bool(_override)


def release_info() -> Dict[str, str]:
    """شماره نسخه و تاریخ «مؤثر» (تغییر دستی اگر باشد، وگرنه پیش‌فرض)؛ تاریخ به شمسی برای نمایش."""
    from .util import format_jalali

    iso = _override.get("updated_at_iso") or RELEASE_DATE.isoformat()
    return {
        "version": _override.get("version") or VERSION,
        "updated_at": format_jalali(iso, with_time=False),
        "updated_at_iso": iso,
    }


def set_override(new_version: Optional[str], new_date: Optional[date]) -> None:
    """تنظیم تغییر دستی؛ هر دو پارامتر None یعنی پاک‌کردن. اعتبارسنجی ورودی در admin.py انجام شده است.

    امکان تغییر فقط شماره (تاریخ پیش‌فرض بماند) یا فقط تاریخ (شماره پیش‌فرض بماند) هم هست.
    """
    global _override
    _override = {}
    if new_version:
        _override["version"] = str(new_version).strip()[:20]
    if isinstance(new_date, date):
        _override["updated_at_iso"] = new_date.isoformat()
    elif new_date is not None:  # رشتهٔ تاریخ (سازگاری): فقط ISO معتبر پذیرفته می‌شود
        try:
            _override["updated_at_iso"] = date.fromisoformat(str(new_date).strip()).isoformat()
        except ValueError:
            pass


def override_payload() -> str:
    """بستهٔ ذخیره‌سازی تغییر دستی برای meta_set؛ اگر چیزی تنظیم نشده باشد رشتهٔ خالی."""
    if not _override:
        return ""
    return json.dumps(_override, ensure_ascii=False)


# _VERSION_RE فقط همان قاعده‌ای است که admin.py هنگام ثبت دستی می‌پذیرد؛ هر چیز دیگر بی‌سروصدا نادیده می‌شود
_VERSION_RE = re.compile(r"\d+(\.\d+){1,3}")


def _apply_plain(raw: str) -> None:
    """قالب سادهٔ «نسخه|تاریخ» یا فقط «نسخه» (سازگاری با ذخیره‌های قدیمی)."""
    parts = [p.strip() for p in raw.split("|")]
    if parts and parts[0] and _VERSION_RE.fullmatch(parts[0]):
        _override["version"] = parts[0][:20]
    if len(parts) > 1 and parts[1]:
        try:
            _override["updated_at_iso"] = date.fromisoformat(parts[1]).isoformat()
        except ValueError:
            pass


def load_override(raw: Optional[str]) -> None:
    """اعمال شمارهٔ نسخه/تاریخ دستی ذخیره‌شده در جدول meta؛ ورودی نامعتبر نادیده گرفته می‌شود."""
    global _override
    _override = {}
    if not raw or not isinstance(raw, str):
        return
    raw = raw.strip()
    if not raw:
        return
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            version = str(data.get("version") or "").strip()
            updated = str(data.get("updated_at_iso") or data.get("updated_at") or data.get("date") or "").strip()
            if version and _VERSION_RE.fullmatch(version):
                _override["version"] = version[:20]
            if updated:
                try:
                    _override["updated_at_iso"] = date.fromisoformat(updated).isoformat()
                except ValueError:
                    pass  # تاریخ بد نادیده می‌شود؛ شماره نسخه معتبر می‌ماند
            return
        if isinstance(data, str) and data.strip():
            _apply_plain(data.strip())
            return
    except ValueError:
        _apply_plain(raw)
