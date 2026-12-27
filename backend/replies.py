"""پاسخ‌نامه: همهٔ متن‌های آمادهٔ ثابتی که ربات بدون مدل به کاربر می‌فرستد.

پیش‌فرض‌ها در کد (نسخه‌بندی و آزموده می‌شوند) و بازنویسی ادمین در جدول meta نگه داشته می‌شود. متن‌هایی که از داده ساخته
می‌شوند (پاسخ 401 و جابه‌جایی یوزر/رمز از روی اطلاعات دسترسی، اطلاعیه‌ها، FAQ) اینجا نیستند؛ ویرایشگر خودشان را دارند.
(فقط به util و routes وابسته است.)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from .routes import SERVICE_DOWN_PREFIX, SERVICE_DOWN_SUFFIX
from .util import (
    DEFAULT_WAITING,
    HELP_TEXT,
    IMAGE_OFF_TOPIC_REPLY,
    IMAGE_TOO_BIG_REPLY,
    IMAGE_UNREADABLE_REPLY,
    IMAGE_UNSUPPORTED_REPLY,
    INVALID_LLM_REPLY,
    IRRELEVANT_REPLY_KEY,
    LOW_CONFIDENCE_REPLY,
    CLARIFY_REPLY,
    NON_TEXT_HELP,
    PROCESSING_MESSAGE,
    REFERRAL_SUFFIX,
)

logger = logging.getLogger("support-bot.replies")

MAX_CHARS = 3500
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_]+)\}")


@dataclass(frozen=True)
class Reply:
    key: str                      # شناسهٔ پایدار (همان کد مسیر وقتی متن به یک مسیر وصل است)
    title: str                    # عنوان فارسی در پنل
    group: str                    # گروه نمایش در پنل
    where: str                    # کی و کجا برای کاربر ارسال می‌شود
    default: str
    placeholders: Tuple[str, ...] = ()   # جانشین‌های مجاز مثل {limit}
    meta_key: str = ""            # کلید ذخیره در meta؛ خالی = «reply:<key>»
    keep_edges: bool = False      # فاصله/خط خالی ابتدا و انتها معنا دارد (متن پیوست‌شونده)


G_FILTER, G_IMAGE, G_REFERRAL, G_LIMIT, G_SYSTEM = "بی‌ربط و غیرمتنی", "تصویر", "ارجاع و خطا", "محدودیت‌ها", "دستورها و سیستم"

REPLIES: Dict[str, Reply] = {r.key: r for r in (
    Reply("off_topic.irrelevant", "پاسخ سوال نامرتبط", G_FILTER,
          "پیام نامرتبط (سلام، تشکر، موضوع خارج از سرویس‌ها)", HELP_TEXT, meta_key=IRRELEVANT_REPLY_KEY),
    Reply("off_topic.non_text", "پیام غیرمتنی", G_FILTER, "فایل، صدا یا ویدیو (غیر از تصویر قابل‌تحلیل)", NON_TEXT_HELP),
    Reply("faq.low_confidence", "درخواست جزئیات بیشتر", G_FILTER,
          "اولین پیام گفتگو وقتی بازیابی مستندات اطمینان کافی ندارد", LOW_CONFIDENCE_REPLY),
    Reply("model.clarify", "پیام مبهم: درخواست جزئیات", G_FILTER,
          "پیام کوتاه یا مبهم است و مدل به‌جای ارجاع به کارشناس، جزئیات لازم را از کاربر می‌خواهد", CLARIFY_REPLY),
    Reply("off_topic.image_irrelevant", "تصویر نامرتبط", G_IMAGE, "تصویری که مربوط به کدنویسی یا API نیست", IMAGE_OFF_TOPIC_REPLY),
    Reply("off_topic.image_unreadable", "تصویر ناخوانا", G_IMAGE, "متن تصویر قابل‌خواندن نبود یا خروجی دروازه نامعتبر بود", IMAGE_UNREADABLE_REPLY),
    Reply("image.too_big", "تصویر بزرگ", G_IMAGE, "حجم تصویر از سقف مجاز بیشتر است", IMAGE_TOO_BIG_REPLY),
    Reply("image.unsupported", "قالب تصویر نامعتبر", G_IMAGE, "تصویر JPG/PNG/WEBP نیست", IMAGE_UNSUPPORTED_REPLY),
    Reply("image.fetch_failed", "دریافت تصویر ناموفق", G_IMAGE, "دانلود تصویر از بله شکست خورد",
          "متأسفانه دریافت تصویر ناموفق بود. دوباره تلاش کنید یا متن خطا را بنویسید."),
    Reply("image.vision_failed", "خطای تحلیل تصویر", G_IMAGE, "سرویس مدل بینایی خطا داد",
          "متأسفانه در بررسی تصویر خطایی رخ داد. دوباره تلاش کنید یا متن خطا را بنویسید."),
    Reply("referral.invalid_output", "خروجی نامعتبر مدل", G_REFERRAL, "خروجی مدل قابل‌پردازش نبود؛ ارجاع کنترل‌شده", INVALID_LLM_REPLY),
    Reply("referral.auth_401_repeat", "تکرار خطای 401", G_REFERRAL, "کاربر پس از راهنمای 401 دوباره همین خطا را گزارش کرد",
          "راهنمای قبلی مشکل را برطرف نکرد؛ درخواست شما به کارشناس ارجاع داده شد."),
    Reply("referral.suffix", "پیوست ارجاع", G_REFERRAL, "به انتهای هر پیامِ ارجاع‌شده به کارشناس اضافه می‌شود", REFERRAL_SUFFIX, keep_edges=True),
    Reply("referral.waiting", "متن انتظار ارجاع", G_REFERRAL, "مدل ارجاع داده ولی متنی برای کاربر ننوشته است",
          DEFAULT_WAITING),
    Reply("referral.expert_request", "درخواست صریح کارشناس", G_REFERRAL, "کاربر صریحاً کارشناس یا تماس با پشتیبانی خواسته؛ بدون پرسیدن از مدل ثبت و ارجاع می‌شود",
          "درخواست شما برای ارتباط با کارشناس ثبت شد."),
    Reply("referral.model_closing", "پایان پیام ارجاع از مدل", G_REFERRAL, "متنی که زیر تحلیل مدل می‌آید، وقتی مدل مطمئن نیست و پیام را به کارشناس ارجاع می‌دهد",
          "\n\nدر صورت نیاز، کارشناس پشتیبانی با شما ارتباط می‌گیرد. با تشکر از صبر شما."),
    Reply("support.mode_forward", "پیام کاربر در حالت پشتیبان", G_REFERRAL, "کاربری که در حالت پشتیبان است پیام می‌فرستد؛ پیامش فقط به پشتیبان می‌رود و این متن برای کاربر فرستاده می‌شود",
          "پیام شما به پشتیبان ارسال شد؛ به‌زودی پاسخ داده می‌شود."),
    Reply("model.error", "خطای سرویس مدل", G_REFERRAL, "مدل در دسترس نیست و بخش مرتبطی از مستندات هم پیدا نشد",
          "متأسفانه در ارتباط با سرویس خطایی رخ داد. دوباره تلاش کنید."),
    Reply("model.service_down_prefix", "ابتدای پاسخ هنگام قطع مدل", G_REFERRAL,
          "قبل از نزدیک‌ترین بخش مستندات، وقتی مدل در دسترس نیست", SERVICE_DOWN_PREFIX, keep_edges=True),
    Reply("model.service_down_suffix", "انتهای پاسخ هنگام قطع مدل", G_REFERRAL,
          "بعد از نزدیک‌ترین بخش مستندات، وقتی مدل در دسترس نیست", SERVICE_DOWN_SUFFIX, keep_edges=True),
    Reply("rate.long", "پیام بیش از حد بلند", G_LIMIT, "طول پیام از سقف مجاز بیشتر است",
          "⚠️ پیام شما {len} کاراکتر است و از سقف مجاز ({limit} کاراکتر) بیشتر است. "
          "لطفاً پیام را کوتاه‌تر و فقط با بخش لازم بفرستید (متن خطا، نام سرویس و ورودی پاک‌سازی‌شده).",
          placeholders=("len", "limit")),
    Reply("rate.limit", "سقف تعداد پیام", G_LIMIT, "سقف تعداد پیام کاربر پر شده است",
          "⏳ سقف پیام‌های مجاز شما ({limit} پیام {window}) تکمیل شده است. حدود {wait} دیگر می‌توانید دوباره پیام بفرستید.",
          placeholders=("limit", "window", "wait")),
    Reply("command.start", "دستور /start و /help", G_SYSTEM, "کاربر /start یا /help فرستاد",
          "سلام! سؤال خود را دربارهٔ وب‌سرویس‌های سامانه جامع تجارت بفرستید.\n\nدستورهای مفید:\n/new — شروع گفتگوی تازه و پاک‌شدن زمینهٔ قبلی\n/status — اطلاعیه‌ها و وضعیت سرویس‌ها\n/version — نسخهٔ ربات\n/rate — ثبت میزان رضایت شما از عملکرد ربات\n/help — همین راهنما\n\nبرای خطا، متن کامل خطا یا کد خطا را بفرستید."),
    Reply("command.version", "دستور /version", G_SYSTEM, "کاربر /version فرستاد",
          "🤖 نسخهٔ ربات: {version}\n🗓 آخرین به‌روزرسانی: {date}", placeholders=("version", "date")),
    Reply("command.new_chat", "دستور /new", G_SYSTEM, "کاربر گفتگوی جاری را پاک کرد", "مکالمهٔ قبلی پاک شد. پیام جدیدتان را بفرستید."),
    Reply("command.rate_prompt", "دستور /rate — درخواست امتیاز", G_SYSTEM, "کاربر /rate فرستاد و تاکنون امتیاز نداده است",
          "میزان رضایت خود را از عملکرد ربات با عددی از ۱ (خیلی ضعیف) تا ۵ (عالی) پاسخ بدهید."),
    Reply("command.rate_already", "دستور /rate — امتیاز قبلی", G_SYSTEM, "کاربر دوباره /rate فرستاد ولی قبلاً امتیاز داده است",
          "شما پیش‌تر به عملکرد ربات امتیاز داده‌اید؛ همین یک امتیاز ثبت می‌ماند."),
    Reply("command.rate_thanks", "دستور /rate — ثبت امتیاز", G_SYSTEM, "کاربر بعد از /rate عددی از ۱ تا ۵ فرستاد",
          "ممنون از ثبت امتیاز {rating} از ۵! نظر شما کمک می‌کند ربات را بهتر کنیم.", placeholders=("rating",)),
    Reply("system.processing", "در حال پردازش", G_SYSTEM, "پیش از پاسخ مدل (وقتی نشانگر «در حال تایپ» خاموش است)", PROCESSING_MESSAGE),
)}


def fill(text: str, placeholders: Tuple[str, ...], values: Dict[str, Any]) -> str:
    """جانشینی ایمن {name}: آکولاد دیگر (مثلاً JSON داخل متن) هرگز خطا نمی‌دهد."""
    for name in placeholders:
        text = text.replace("{" + name + "}", str(values.get(name, "")))
    return text


def validate(key: str, text: Any) -> str:
    """متن بازنویسی را بررسی و پاک‌سازی می‌کند؛ خطا = ValueError با پیام فارسی."""
    reply = REPLIES[key]
    if not isinstance(text, str):
        raise ValueError("متن باید رشته باشد.")
    if not reply.keep_edges:
        text = text.strip()
    elif not text.strip():
        text = ""
    if not text:
        raise ValueError("متن نباید خالی باشد (برای بازگشت به پیش‌فرض از «بازگشت به پیش‌فرض» استفاده کنید).")
    if len(text) > MAX_CHARS:
        raise ValueError(f"متن بیش از {MAX_CHARS} نویسه است.")
    unknown = sorted({m for m in _PLACEHOLDER_RE.findall(text) if m not in reply.placeholders})
    if unknown:
        allowed = "، ".join("{" + p + "}" for p in reply.placeholders) or "هیچ"
        raise ValueError("جانشین نامعتبر: " + "، ".join("{" + u + "}" for u in unknown) + f" — مجاز: {allowed}")
    return text


class ReplyBook:
    """خواندن/نوشتن پاسخ‌نامه روی جدول meta. خواندن هرگز شکست نمی‌خورد: در خطای ذخیره‌ساز، پیش‌فرض برمی‌گردد."""

    def __init__(self, store: Any):
        self.store = store

    @staticmethod
    def _meta_key(reply: Reply) -> str:
        return reply.meta_key or f"reply:{reply.key}"

    def override(self, key: str) -> str:
        try:
            return self.store.meta_get(self._meta_key(REPLIES[key])) or ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("خواندن پاسخ‌نامهٔ %s شکست خورد؛ پیش‌فرض استفاده شد: %s", key, exc)
            return ""

    def _deleted_key(self, reply: Reply) -> str:
        return f"{self._meta_key(reply)}:deleted"

    def is_deleted(self, key: str) -> bool:
        try:
            return self.store.meta_get(self._deleted_key(REPLIES[key])) == "1"
        except Exception as exc:  # noqa: BLE001
            logger.warning("خواندن وضعیت حذف پاسخ‌نامهٔ %s شکست خورد: %s", key, exc)
            return False

    def get(self, key: str, **values: Any) -> str:
        reply = REPLIES[key]  # کلید ناشناخته = خطای برنامه‌نویس (KeyError)
        if self.is_deleted(key):
            return ""  # پاسخ حذف‌شده: متن خالی؛ finish متن خالی را نمی‌فرستد و مرحلهٔ مربوط بی‌صدا تمام می‌شود
        return fill(self.override(key) or reply.default, reply.placeholders, values)

    def set(self, key: str, text: Any) -> None:
        new_text = validate(key, text)
        self.store.meta_set(self._meta_key(REPLIES[key]), new_text)
        self.store.meta_set(self._deleted_key(REPLIES[key]), "")  # ذخیرهٔ متن جدید، پاسخ حذف‌شده را برمی‌گرداند

    def delete(self, key: str) -> None:
        self.store.meta_set(self._deleted_key(REPLIES[key]), "1")

    def reset(self, key: str) -> None:
        self.store.meta_set(self._meta_key(REPLIES[key]), "")
        self.store.meta_set(self._deleted_key(REPLIES[key]), "")

    def listing(self) -> List[Dict[str, Any]]:
        out = []
        for r in REPLIES.values():
            override = self.override(r.key)
            deleted = self.is_deleted(r.key)
            out.append({
                "key": r.key, "title": r.title, "group": r.group, "where": r.where, "default": r.default,
                "override": override, "deleted": deleted, "text": "" if deleted else (override or r.default),
                "custom": bool(override) and override != r.default and not deleted,
                "placeholders": list(r.placeholders), "max": MAX_CHARS, "keep_edges": r.keep_edges,
            })
        return out
