"""رجیستری مسیرهای پاسخ: هر پیام کاربر با یک «کد مسیر» پایدار (انگلیسی) ثبت می‌شود و برچسب فارسی فقط برای نمایش است.

آمار، پنل و فیلترها روی کد می‌ایستند، نه روی متن فارسی؛ پس تغییر برچسب، تاریخچهٔ لاگ را نمی‌شکند.
(وابستگی ندارد؛ همه‌جا می‌شود import کرد.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

# ═══ شش دستهٔ اصلی ═══ (دستهٔ هفتم هرگز اضافه نمی‌شود؛ مسیر تازه یعنی «کد تازه» زیر یکی از این‌ها)
#   بی‌ربط            ← از جدول واژگان/جمله‌های تعریف‌شده یا پاسخ ثابت داده می‌شود (بدون مدل)
#   پاسخ از FAQ       ← پاسخ آماده: پرسش متداول، اطلاعیه، راهنمای 401، جابه‌جایی یوزر/رمز، درخواست جزئیات (بدون مدل)
#   پاسخ از حافظه     ← پاسخی که پیش‌تر مدل برای همین پرسش ساخته و در حافظهٔ موقت مانده است (بدون هزینه و بدون سهمیه)
#   پاسخ از مدل       ← هوش مصنوعی با خواندن بخش مرتبط پایگاه دانش پاسخ می‌دهد
#   ارجاع به کارشناس  ← پاسخ را کارشناس می‌دهد
#   محدودیت نرخ       ← سقف پیام کاربر پر شده یا پیام بیش از حد بلند است
STATUS_OFF_TOPIC = "بی‌ربط"
STATUS_FAQ = "پاسخ از FAQ"
STATUS_CACHE = "پاسخ از حافظه"
STATUS_MODEL = "پاسخ از مدل"
STATUS_REFERRAL = "ارجاع به کارشناس"
STATUS_RATE = "محدودیت نرخ"
SIX_STATUSES = (STATUS_OFF_TOPIC, STATUS_FAQ, STATUS_CACHE, STATUS_MODEL, STATUS_REFERRAL, STATUS_RATE)

SERVICE_DOWN_PREFIX = "⚠️ سرویس هوش مصنوعی موقتاً در دسترس نیست. نزدیک‌ترین بخش مستندات:\n\n"
SERVICE_DOWN_SUFFIX = "\n\nاگر این بخش پاسخ شما را نداد، چند دقیقه بعد دوباره بپرسید."

# کلید گروه در پنل (آمار و هزینه) برای هر دسته
GROUP_OF_CATEGORY: Dict[str, str] = {
    STATUS_OFF_TOPIC: "filtered", STATUS_FAQ: "faq", STATUS_CACHE: "cache",
    STATUS_MODEL: "model", STATUS_REFERRAL: "referral", STATUS_RATE: "rate",
}


@dataclass(frozen=True)
class Route:
    code: str            # شناسهٔ پایدار؛ در ستون history.route ذخیره می‌شود و هرگز عوض نمی‌شود
    category: str        # یکی از SIX_STATUSES
    title_fa: str = ""   # برچسب نمایشی بعد از « | » (خالی = فقط نام دسته)
    uses_model: bool = False  # ممکن است در این مسیر مدل صدا زده شود (هزینه دارد)


def _r(code: str, category: str, title_fa: str = "", uses_model: bool = False) -> Route:
    return Route(code, category, title_fa, uses_model)


ROUTES: Dict[str, Route] = {r.code: r for r in (
    _r("off_topic.irrelevant", STATUS_OFF_TOPIC),
    _r("off_topic.non_text", STATUS_OFF_TOPIC, "پیام غیرمتنی"),
    _r("off_topic.image_irrelevant", STATUS_OFF_TOPIC, "تصویر نامرتبط", uses_model=True),
    _r("off_topic.image_unreadable", STATUS_OFF_TOPIC, "تصویر ناخوانا", uses_model=True),
    _r("faq.direct", STATUS_FAQ),
    _r("correction.direct", STATUS_FAQ, "اصلاح پاسخ کارشناس"),
    _r("rule.direct", STATUS_FAQ, "پاسخ قاعدهٔ کارشناس"),
    _r("faq.announcement", STATUS_FAQ, "اطلاعیه هدفمند"),
    _r("faq.custom", STATUS_FAQ, "پاسخ آماده سفارشی"),
    _r("faq.auth_401", STATUS_FAQ, "خطای 401"),
    _r("faq.mixup", STATUS_FAQ, "جابه\u200cجایی یوزر/رمز"),
    _r("faq.low_confidence", STATUS_FAQ, "نیاز به جزئیات بیشتر"),
    _r("cache.hit", STATUS_CACHE),
    _r("model.answer", STATUS_MODEL, uses_model=True),
    _r("model.clarify", STATUS_MODEL, "درخواست جزئیات", uses_model=True),
    _r("correction.model", STATUS_MODEL, "اصلاح پاسخ کارشناس", uses_model=True),
    _r("model.error", STATUS_MODEL, "خطای سرویس", uses_model=True),
    _r("referral.model", STATUS_REFERRAL, uses_model=True),
    _r("referral.invalid_output", STATUS_REFERRAL, "خروجی نامعتبر مدل", uses_model=True),
    _r("referral.auth_401_repeat", STATUS_REFERRAL, "401 تکراری"),
    _r("referral.expert_reply", STATUS_REFERRAL, "پاسخ کارشناس"),
    _r("referral.expert_file", STATUS_REFERRAL, "فایل کارشناس"),
    _r("referral.expert_request", STATUS_REFERRAL, "درخواست صریح کارشناس"),
    _r("referral.support_mode", STATUS_REFERRAL, "پیام کاربر در حالت پشتیبان"),
    _r("rate.limit", STATUS_RATE),
    _r("rate.long", STATUS_RATE, "پیام بلند"),
)}

# وقتی از متن وضعیت فقط دسته مشخص است (ردیف‌های قدیمی یا بدون جزئیات)
DEFAULT_BY_CATEGORY: Dict[str, str] = {
    STATUS_OFF_TOPIC: "off_topic.irrelevant", STATUS_FAQ: "faq.direct", STATUS_CACHE: "cache.hit",
    STATUS_MODEL: "model.answer", STATUS_REFERRAL: "referral.model", STATUS_RATE: "rate.limit",
}

# رنگ نشان در پنل (ok | warn | danger | muted | info)
_TONE_BY_CATEGORY = {
    STATUS_OFF_TOPIC: "muted", STATUS_FAQ: "ok", STATUS_CACHE: "ok", STATUS_MODEL: "ok",
    STATUS_REFERRAL: "warn", STATUS_RATE: "danger",
}


def _validate() -> None:
    for code, route in ROUTES.items():
        if code != route.code or route.category not in SIX_STATUSES:
            raise ValueError(f"مسیر نامعتبر در رجیستری: {code}")
    for category, code in DEFAULT_BY_CATEGORY.items():
        if ROUTES[code].category != category or ROUTES[code].title_fa:
            raise ValueError(f"مسیر پیش‌فرض دستهٔ {category} باید بدون برچسب باشد")


_validate()


def label(code: str, note: str = "") -> str:
    """متن نمایشی/ذخیره‌شده در ستون وضعیت: «دسته | برچسب | جزئیات» (بخش‌های خالی حذف می‌شوند). کد ناشناخته KeyError می‌دهد."""
    route = ROUTES[code]
    return " | ".join(p for p in (route.category, route.title_fa, note) if p)


def tone_of(code: str) -> str:
    if code == "model.error":
        return "danger"
    return _TONE_BY_CATEGORY[ROUTES[code].category]


def route_from_status(status: str) -> str:
    """کد مسیر را از متن وضعیت ذخیره‌شده برمی‌گرداند (برای ردیف‌های قدیمی)؛ ناشناخته = رشتهٔ خالی."""
    status = (status or "").strip()
    if not status:
        return ""
    parts = status.split(" | ")
    category = parts[0]
    if category not in SIX_STATUSES:
        return ""
    for route in ROUTES.values():  # اول مسیرهای دارای برچسب (دقیق‌تر)
        if route.category == category and route.title_fa and len(parts) > 1 and parts[1] == route.title_fa:
            return route.code
    return DEFAULT_BY_CATEGORY[category]


def category_of(code: str) -> str:
    """دستهٔ یکی از شش دسته برای کد مسیر؛ کد ناشناخته (مثلاً دستور سیستمی) = «»."""
    route = ROUTES.get(code)
    return route.category if route else ""


def codes_for_category(category: str) -> list:
    """همهٔ کدهای مسیرِ یک دسته؛ برای ثبت «مسیر درست» در موردهای ارزیابی."""
    return sorted(code for code, route in ROUTES.items() if route.category == category)

