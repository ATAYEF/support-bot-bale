"""تنظیمات برنامه؛ همه‌ی مقدارها از env (و فایل .env کنار برنامه) خوانده می‌شوند."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from .access import DEFAULT_LOCAL_HOST, DEFAULT_PORT, is_loopback_host, load_stored_access  # noqa: F401  (is_loopback_host از اینجا هم import می‌شود)
from .util import BridgeError

# کنار فایل اجرایی (.exe) یا ریشه‌ی پروژه؛ در حالت exe، __file__ به پوشه‌ی موقت اشاره می‌کند
IS_FROZEN = bool(getattr(sys, "frozen", False))
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR)) if IS_FROZEN else BASE_DIR
_LOCAL_APP_DATA = Path(os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
USER_DATA_DIR = Path(os.getenv("SUPPORTBOT_DATA_DIR") or (BASE_DIR if IS_FROZEN else BASE_DIR / "data"))
FROZEN_DATA_DIR = USER_DATA_DIR / "data"
DATA_FILE_NAMES = (
    "Knowledge_Base.md", "Dify_Knowledge_Base.md", "faq_aliases.txt", "synonyms.txt",
    "announcements.json", "answer_memory.txt", "faqs.json", "irrelevant.json", "tickets.json",
    "chat_logs.csv", "history_archive.csv",
)


def migrate_frozen_install_data() -> None:
    if not IS_FROZEN or not BASE_DIR.is_dir():
        return
    USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("bot_data.sqlite3", "admin_settings.json", "llm_tokens.json", "admin_access.json", "history_archive.csv"):
        source = BASE_DIR / name
        target = USER_DATA_DIR / name
        if source.is_file() and not target.exists():
            shutil.copy2(source, target)
    target_data = FROZEN_DATA_DIR
    target_data.mkdir(parents=True, exist_ok=True)
    for source_dir in (BASE_DIR / "data", RESOURCE_DIR / "data"):
        if source_dir.is_dir():
            for source in source_dir.iterdir():
                target = target_data / source.name
                if source.is_file() and not target.exists():
                    shutil.copy2(source, target)
    for name in DATA_FILE_NAMES:
        source = BASE_DIR / name
        target = target_data / name
        if source.is_file() and not target.exists():
            shutil.copy2(source, target)


def load_dotenv(path: "Path | None" = None) -> None:
    """مقادیر .env را به محیط اضافه می‌کند؛ متغیرهای محیطی اولویت دارند."""
    if path:
        candidates = [Path(path)]
    elif IS_FROZEN:
        candidates = [USER_DATA_DIR / ".env", BASE_DIR / ".env"]
        # اجرای بستهٔ محلی از ساختار پروژه: github_publish/SupportBot/.env ← ریشهٔ پروژه/.env
        if BASE_DIR.parent.name.lower() == "github_publish":
            candidates.append(BASE_DIR.parent.parent / ".env")
    else:
        candidates = [BASE_DIR / ".env"]
    path = next((candidate for candidate in candidates if candidate.is_file()), candidates[0])
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        os.environ.setdefault(key, value.strip().strip('"').strip("'"))


def _s(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _i(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        return int(raw)
    except ValueError:
        raise BridgeError(f"مقدار {name}=«{raw}» عدد صحیح معتبر نیست.") from None


def _f(name: str, default: float) -> float:
    raw = os.getenv(name, str(default)).strip()
    try:
        return float(raw)
    except ValueError:
        raise BridgeError(f"مقدار {name}=«{raw}» عدد معتبر نیست.") from None


def _flag(name: str, default: bool = True) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", ""}


def resolve_path(value: str) -> Path:
    """مسیر نسبی (مثل cert.pem) نسبت به پوشهٔ برنامه خوانده می‌شود."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else BASE_DIR / path


def _legacy(name: str) -> str:
    """فایل‌های نسخهٔ قدیمی (فقط برای انتقال یک‌باره): ابتدا پوشهٔ legacy/، وگرنه کنار برنامه."""
    roots = [USER_DATA_DIR, RESOURCE_DIR] if IS_FROZEN else [BASE_DIR]
    for root in roots:
        candidate = root / "legacy" / name
        if candidate.is_file():
            return str(candidate)
        candidate = root / name
        if candidate.is_file():
            return str(candidate)
    return str(USER_DATA_DIR / name if IS_FROZEN else BASE_DIR / name)


def _data_file(*names: str) -> str:
    """فایل داده: ابتدا پوشهٔ data/، سپس کنار برنامه (سازگاری با ساختار قدیمی)؛ اگر نبود مسیر data/ نخستین نام."""
    if IS_FROZEN:
        USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
        for name in names:
            FROZEN_DATA_DIR.mkdir(parents=True, exist_ok=True)
            user_file = FROZEN_DATA_DIR / name
            if user_file.is_file():
                return str(user_file)
            seed = next((candidate for candidate in (RESOURCE_DIR / "data" / name, RESOURCE_DIR / name) if candidate.is_file()), None)
            if seed is not None:
                shutil.copy2(seed, user_file)
                return str(user_file)
        return str(FROZEN_DATA_DIR / names[0])
    folders = [BASE_DIR / "data", BASE_DIR]
    for folder in folders:
        for name in names:
            candidate = folder / name
            if candidate.is_file():
                return str(candidate)
    return str(BASE_DIR / "data" / names[0])


class Settings:
    """نمونه‌ای از تنظیمات؛ برای تست می‌توان با آرگومان نام‌دار مقدارها را عوض کرد."""

    def __init__(self, **overrides):
        self.bale_token = _s("BALE_BOT_TOKEN")
        self.bale_api_base = _s("BALE_API_BASE", "https://tapi.bale.ai").rstrip("/")
        self.llm_api_key = _s("LLM_API_KEY")
        self.llm_base_url = _s("LLM_BASE_URL", "https://api.avalai.ir/v1").rstrip("/")
        self.llm_tokens_file = _s("LLM_TOKENS_FILE") or str(USER_DATA_DIR / "llm_tokens.json" if IS_FROZEN else BASE_DIR / "llm_tokens.json")
        self.llm_model = _s("LLM_MODEL", "gpt-4o-mini")
        self.llm_temperature = _f("LLM_TEMPERATURE", 0.2)  # پایین = پاسخ‌های ثابت‌تر؛ از پنل (بازیابی و مدل) هم قابل‌تغییر است
        self.llm_max_tokens = _i("LLM_MAX_TOKENS", 800)  # سقف خروجی؛ اگر پاسخ‌های واقعی قطع شدند تا 900 بالا ببرید
        self.llm_retries = _i("LLM_RETRIES", 1)
        self.llm_json_mode = _s("LLM_JSON_MODE", "1").lower() in {"1", "true", "yes"}  # در صورت 400 از سمت سرویس خودکار خاموش می‌شود
        self.llm_timeout = _f("LLM_TIMEOUT", 60)  # مهلت خواندن پاسخ مدل؛ فراخوانی گیرکرده تا این مدت یک صف پردازش را نگه می‌دارد (پاسخ معمول چند ثانیه است)
        # تحلیل تصویر (فقط تصویر محیط کدنویسی/API): مدل بینایی هم دروازه است و هم متن مهم تصویر را به متن تبدیل می‌کند
        self.image_analysis = _flag("IMAGE_ANALYSIS", True)
        self.image_model = _s("IMAGE_MODEL")  # خالی = همان LLM_MODEL (باید ورودی تصویر را پشتیبانی کند)
        self.image_max_bytes = _i("IMAGE_MAX_BYTES", 4 * 1024 * 1024)
        self.image_detail = _s("IMAGE_DETAIL", "auto").lower()  # low | high | auto؛ برای اسکرین‌شات متن‌دار auto/high بهتر است
        self.image_max_tokens = _i("IMAGE_MAX_TOKENS", 900)
        self.operator_chat_id = _s("OPERATOR_CHAT_ID", "564087714")

        self.knowledge_file = _s("KNOWLEDGE_FILE") or _data_file("Knowledge_Base.md", "Dify_Knowledge_Base.md")  # نام قدیمی هم پشتیبانی می‌شود
        self.public_credentials_file = _s("PUBLIC_CREDENTIALS_FILE")  # اختیاری و فقط برای سازگاری؛ پیش‌فرض: بلوک داخل Knowledge_Base.md
        self.faq_aliases_file = _s("FAQ_ALIASES_FILE") or _data_file("faq_aliases.txt")
        self.synonyms_file = _s("SYNONYMS_FILE") or _data_file("synonyms.txt")  # مترادف‌ها برای بازیابی: هر خط «واژه | مترادف | ...»
        self.db_file = _s("DB_FILE") or str(USER_DATA_DIR / "bot_data.sqlite3" if IS_FROZEN else BASE_DIR / "bot_data.sqlite3")
        self.data_dir = _s("DATA_DIR") or str(FROZEN_DATA_DIR if IS_FROZEN else BASE_DIR / "data")
        self.admin_settings_file = _s("ADMIN_SETTINGS_FILE") or str(USER_DATA_DIR / "admin_settings.json" if IS_FROZEN else BASE_DIR / "admin_settings.json")
        # فایل‌های نسخه‌ی قبلی؛ فقط یک بار به پایگاه داده منتقل می‌شوند
        self.legacy_history_file = _s("HISTORY_FILE") or _legacy("chat_history.csv")
        self.legacy_announcements_file = _s("ANNOUNCEMENTS_FILE") or _legacy("announcements.json")
        self.legacy_faqs_file = _s("FAQS_FILE") or _legacy("admin_faqs.json")
        self.legacy_rate_limits_file = _s("RATE_LIMITS_FILE") or _legacy("rate_limits.json")
        self.legacy_suggested_faq_file = _s("SUGGESTED_FAQ_FILE") or _legacy("suggested_faq.md")

        self.max_history = _i("MAX_HISTORY", 4)  # تعداد پیام‌های قبلی گفتگو (۴ = دو رفت‌وبرگشت) که همراه پیام فعلی به مدل می‌رود
        self.history_message_chars = _i("HISTORY_MESSAGE_CHARS", 600)  # سقف طول هر پیام قدیمی در تاریخچهٔ ارسالی به مدل؛ 0 = بدون سقف
        self.request_timeout = _f("REQUEST_TIMEOUT", 30)
        self.connect_timeout = _f("CONNECT_TIMEOUT", 10)  # زمان برقراری اتصال؛ جدا از زمان خواندن پاسخ
        self.bale_retries = _i("BALE_RETRIES", 2)
        self.poll_timeout = _i("POLL_TIMEOUT", 25)
        self.retry_delay = _i("RETRY_DELAY", 5)
        self.max_message_length = _i("MAX_MESSAGE_LENGTH", 4000)
        self.workers = _i("WORKERS", 8)
        # «1» یعنی همه‌ی پیام‌های زمان خاموشی نادیده گرفته شود؛ «0»: پیام‌های جدیدتر از pending_max_age_seconds پاسخ داده می‌شوند
        self.skip_pending_on_start = _flag("SKIP_PENDING_ON_START", False)
        self.pending_max_age_seconds = _i("PENDING_MAX_AGE_SECONDS", 1800)
        self.typing_indicator = _flag("TYPING_INDICATOR", True)  # نشانگر «در حال تایپ» تا آمدن پاسخ
        # پیام متنی «⏳ پیام شما دریافت شد، در حال پردازش…» پیش از پاسخ مدل؛ می‌تواند همراه نشانگر تایپ هم باشد.
        # برای سازگاری با تنظیم قدیمی، TYPING_INDICATOR=0 آن را روشن می‌کند. هر دو از پنل (بازیابی و مدل) قابل‌تغییرند.
        self.processing_message = _flag("PROCESSING_MESSAGE", not self.typing_indicator)

        self.relevance_min_count = _i("RELEVANCE_MIN_COUNT", 3)
        self.active_chat_seconds = _i("ACTIVE_CHAT_SECONDS", 600)
        self.vocab_dump_file = _s("VOCAB_DUMP_FILE")
        self.chunking = _flag("CHUNKING", True)
        self.chunk_top_k = _i("CHUNK_TOP_K", 3)
        self.chunk_min_score = _f("CHUNK_MIN_SCORE", 3.0)  # کمتر از این: اطمینان پایین (هرگز کل مستندات ارسال نمی‌شود)
        self.chunk_high_score = _f("CHUNK_HIGH_SCORE", 6.0)  # از این به بالا: اطمینان بالا؛ بین دو آستانه: اطمینان متوسط (یک چانک بیشتر و برش ملایم‌تر)
        self.chunk_rel_cutoff = _f("CHUNK_REL_CUTOFF", 0.6)
        self.chunk_medium_factor = _f("CHUNK_MEDIUM_FACTOR", 0.75)  # در اطمینان متوسط، برش نسبی در این ضریب ضرب می‌شود (گزینه‌های بیشتری می‌ماند)
        self.chunk_heading_split_ratio = _f("CHUNK_HEADING_SPLIT_RATIO", 0.4)  # تیتر جدید وقتی پاراگراف به این نسبت از سقف طول رسیده باشد، پاراگراف را می‌شکند
        self.faq_direct_min_message_coverage = _f("FAQ_DIRECT_MIN_MESSAGE_COVERAGE", 0.3)  # حداقل سهم واژه‌های پیام که با FAQ تطبیق دارند تا پاسخ مستقیم از FAQ داده شود
        self.intro_max = _i("INTRO_MAX", 2)  # حداکثر تعداد «معرفی سرویس» که کنار چانک‌ها می‌آید
        self.passage_chars = _i("PASSAGE_CHARS", 1200)
        # بخش‌های «## …» از قسمت عمومی (پیش از نخستین «# سرویس») که از این طول بلندترند، به‌جای ارسال همیشگی، مثل چانک‌ها فقط وقتی مرتبط‌اند به مدل می‌روند؛ ۰ = همه همیشه (رفتار قدیمی)
        self.common_max_section_chars = _i("COMMON_MAX_SECTION_CHARS", 1500)
        self.faq_direct = _flag("FAQ_DIRECT", True)
        # قیمت مدل برای محاسبهٔ هزینه در پنل (به ازای هر یک میلیون توکن؛ 0 = نامشخص)
        self.price_in_per_m = _f("PRICE_IN_PER_M", 0.0)
        self.price_out_per_m = _f("PRICE_OUT_PER_M", 0.0)
        self.price_unit = _s("PRICE_UNIT", "$")
        # بازیابی معنایی (هیبرید با BM25): پیش‌فرض خاموش تا بعد از سنجش در آزمون ربات روشن شود
        self.embed_enabled = _flag("EMBED_ENABLED", False)
        self.embed_model = _s("EMBED_MODEL", "cohere.embed-multilingual-v3")
        self.embed_timeout = _f("EMBED_TIMEOUT", 3.0)     # مهلت امبدینگ هر پرسش؛ بیشتر از این = فقط BM25
        self.embed_connect_timeout = _f("EMBED_CONNECT_TIMEOUT", 2.0)  # مهلت اتصال امبدینگ؛ جدا از CONNECT_TIMEOUT تا کندی میزبان امبدینگ پاسخ کاربر را معطل نکند
        self.embed_low_sim = _f("EMBED_LOW_SIM", 0.55)    # BM25 ضعیف ولی شباهت معنایی بالاتر از این = اطمینان متوسط
        self.embed_gap = _f("EMBED_GAP", 0.05)            # چانک معنایی وقتی پذیرفته می‌شود که نزدیک بهترین شباهت باشد
        self.rrf_k = _i("RRF_K", 60)
        self.embed_extra = _i("EMBED_EXTRA", 1)  # حداکثر بخش معنایی اضافه در حالت عادی (BM25 هیچ بخشی را حذف نمی‌کند)
        self.low_confidence_ask = _flag("LOW_CONFIDENCE_ASK", False)
        self.relevance_precheck = _flag("RELEVANCE_PRECHECK", True)  # سطح بازیابی متوسط/پایین: پیش‌بررسی بله/نه پیش از ارسال مستندات  # اطمینان پایین + بدون گفتگو: درخواست جزئیات بیشتر بدون مدل

        self.rate_limits = _s("RATE_LIMITS", "60:4,900:12,3600:20,86400:40,2592000:300")  # «ثانیه:تعداد»؛ فقط پیام‌های رسیده به مدل شمرده می‌شوند. اگر از پنل (سقف پیام‌ها) ذخیره شده باشد، آن مقدار اولویت دارد
        self.max_user_message_length = _i("MAX_USER_MESSAGE_LENGTH", 1000)
        self.cache_ttl_seconds = _i("CACHE_TTL_SECONDS", 86400)
        self.cache_max_entries = _i("CACHE_MAX_ENTRIES", 2000)
        # حافظهٔ معنایی (L2 امبدینگ): پرسشِ هم‌معنای پاسخ‌داده‌شده، با شباهت کسینوسی ≥ آستانه از حافظه پاسخ داده شود.
        # فقط وقتی امبدینگ فعال باشد کار می‌کند؛ پیش‌فرض خاموش است چون پاسخ اشتباه از حافظه گران‌تر از یک بار خطای کش است.
        self.cache_semantic = _flag("CACHE_SEMANTIC", False)
        self.cache_semantic_threshold = _f("CACHE_SEMANTIC_THRESHOLD", 0.92)
        self.answer_memory_file = _s("ANSWER_MEMORY_FILE") or str(BASE_DIR / "data" / "answer_memory.txt")  # نمود متنی حافظهٔ پاسخ‌ها (فقط خواندنی؛ منبع اصلی در پایگاه داده)
        self.announcement_default_hours = _f("ANNOUNCEMENT_DEFAULT_HOURS", 24)
        self.auto_reply_repeat_seconds = _i("AUTO_REPLY_REPEAT_SECONDS", 21600)
        self.referral_pending_seconds = _i("REFERRAL_PENDING_SECONDS", 3600)
        self.conversation_ttl_seconds = _i("CONVERSATION_TTL_SECONDS", 172800)
        self.keep_kb_versions = _i("KEEP_KB_VERSIONS", 30)
        self.history_retention_days = _i("HISTORY_RETENTION_DAYS", 90)  # لاگ گفتگو؛ 0 = برای همیشه
        self.history_archive = _flag("HISTORY_ARCHIVE", True)  # ردیف‌های حذف‌شده پیش از پاک‌سازی در CSV آرشیو می‌شوند
        self.llm_max_response_chars = _i("LLM_MAX_RESPONSE_CHARS", 3500)
        self.ticket_retention_days = _i("TICKET_RETENTION_DAYS", 0)  # آرشیو ارجاع‌ها؛ 0 = برای همیشه

        # پیش‌فرض: فقط همین رایانه. دسترسی از سیستم دیگر را از پنل (بخش «دسترسی ادمین») یا با ADMIN_HOST=0.0.0.0 و ADMIN_PASSWORD در .env فعال کنید.
        self.admin_host = _s("ADMIN_HOST", DEFAULT_LOCAL_HOST)
        self.admin_port = _i("ADMIN_PORT", DEFAULT_PORT)
        self.admin_default_host, self.admin_default_port = self.admin_host, self.admin_port  # مقدار .env؛ اگر آدرس ذخیره‌شده از پنل اجرا نشد، به همین برمی‌گردیم
        self.admin_password = _s("ADMIN_PASSWORD")
        self.admin_tls_cert = _s("ADMIN_TLS_CERT")  # اختیاری: HTTPS؛ هر دو مقدار (گواهی و کلید) باید با هم تنظیم شوند
        self.admin_tls_key = _s("ADMIN_TLS_KEY")
        self.admin_access_file = _s("ADMIN_ACCESS_FILE") or str(BASE_DIR / "admin_access.json")
        self.admin_password_hash = None  # None: رمز از .env؛ رشته (حتی خالی): تنظیم‌شده از پنل و بر .env اولویت دارد
        self.admin_access_from_file = False
        stored_access = load_stored_access(self.admin_access_file)
        if stored_access:
            self.admin_access_from_file = True
            self.admin_host = stored_access.get("host", self.admin_host)
            self.admin_port = stored_access.get("port", self.admin_port)
            if "password_hash" in stored_access:
                self.admin_password_hash = stored_access["password_hash"]
        self.open_browser = _flag("OPEN_BROWSER", True)
        self.log_level = _s("LOG_LEVEL", "INFO").upper()

        for key, value in overrides.items():
            if not hasattr(self, key):
                raise AttributeError(f"تنظیم ناشناخته: {key}")
            setattr(self, key, value)

    @property
    def bale_token_clean(self) -> str:
        """توکن بدون پیشوند اختیاری bot یا bot:؛ تا آدرس /botbot... ساخته نشود."""
        token = self.bale_token.strip()
        if token.lower().startswith("bot"):
            token = token[3:]
            if token.startswith(":"):
                token = token[1:]
        return token

    def validate(self) -> None:
        from .util import BridgeError

        missing = []
        if not self.bale_token_clean:
            missing.append("BALE_BOT_TOKEN")
        if not self.llm_api_key:
            missing.append("LLM_API_KEY")
        if not self.operator_chat_id:
            missing.append("OPERATOR_CHAT_ID")
        if missing:
            raise BridgeError(f"تنظیمات ضروری وارد نشده‌اند: {', '.join(missing)}")
        rules = [
            ("REQUEST_TIMEOUT", self.request_timeout, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("CONNECT_TIMEOUT", self.connect_timeout, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("LLM_TIMEOUT", self.llm_timeout, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("EMBED_CONNECT_TIMEOUT", self.embed_connect_timeout, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("POLL_TIMEOUT", self.poll_timeout, lambda v: v >= 0, "نباید منفی باشد"),
            ("RETRY_DELAY", self.retry_delay, lambda v: v >= 0, "نباید منفی باشد"),
            ("MAX_MESSAGE_LENGTH", self.max_message_length, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("MAX_HISTORY", self.max_history, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("WORKERS", self.workers, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("LLM_RETRIES", self.llm_retries, lambda v: v >= 0, "نباید منفی باشد"),
            ("BALE_RETRIES", self.bale_retries, lambda v: v >= 0, "نباید منفی باشد"),
            ("LLM_MAX_TOKENS", self.llm_max_tokens, lambda v: v >= 0, "نباید منفی باشد"),
            ("LLM_TEMPERATURE", self.llm_temperature, lambda v: 0 <= v <= 2, "باید بین ۰ و ۲ باشد"),
            ("LLM_MAX_RESPONSE_CHARS", self.llm_max_response_chars, lambda v: v >= 0, "نباید منفی باشد"),
            ("CHUNK_TOP_K", self.chunk_top_k, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("CHUNK_HIGH_SCORE", self.chunk_high_score, lambda v: v >= self.chunk_min_score, "باید از CHUNK_MIN_SCORE کمتر نباشد"),
            ("INTRO_MAX", self.intro_max, lambda v: v >= 0, "نباید منفی باشد"),
            ("HISTORY_MESSAGE_CHARS", self.history_message_chars, lambda v: v >= 0, "نباید منفی باشد"),
            ("CHUNK_MIN_SCORE", self.chunk_min_score, lambda v: v >= 0, "نباید منفی باشد"),
            ("CHUNK_REL_CUTOFF", self.chunk_rel_cutoff, lambda v: 0 <= v <= 1, "باید بین ۰ و ۱ باشد"),
            ("CHUNK_MEDIUM_FACTOR", self.chunk_medium_factor, lambda v: 0 < v <= 1, "باید بیشتر از ۰ و حداکثر ۱ باشد"),
            ("CHUNK_HEADING_SPLIT_RATIO", self.chunk_heading_split_ratio, lambda v: 0 < v <= 1, "باید بیشتر از ۰ و حداکثر ۱ باشد"),
            ("FAQ_DIRECT_MIN_MESSAGE_COVERAGE", self.faq_direct_min_message_coverage, lambda v: 0 <= v <= 1, "باید بین ۰ و ۱ باشد"),
            ("PASSAGE_CHARS", self.passage_chars, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("COMMON_MAX_SECTION_CHARS", self.common_max_section_chars, lambda v: v >= 0, "نباید منفی باشد"),
            ("MAX_USER_MESSAGE_LENGTH", self.max_user_message_length, lambda v: v >= 0, "نباید منفی باشد"),
            ("CACHE_TTL_SECONDS", self.cache_ttl_seconds, lambda v: v >= 0, "نباید منفی باشد"),
            ("CACHE_MAX_ENTRIES", self.cache_max_entries, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("CONVERSATION_TTL_SECONDS", self.conversation_ttl_seconds, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("ACTIVE_CHAT_SECONDS", self.active_chat_seconds, lambda v: v >= 0, "نباید منفی باشد"),
            ("AUTO_REPLY_REPEAT_SECONDS", self.auto_reply_repeat_seconds, lambda v: v >= 0, "نباید منفی باشد"),
            ("REFERRAL_PENDING_SECONDS", self.referral_pending_seconds, lambda v: v >= 0, "نباید منفی باشد"),
            ("KEEP_KB_VERSIONS", self.keep_kb_versions, lambda v: v >= 1, "حداقل ۱ باشد"),
            ("TICKET_RETENTION_DAYS", self.ticket_retention_days, lambda v: v >= 0, "نباید منفی باشد"),
            ("HISTORY_RETENTION_DAYS", self.history_retention_days, lambda v: v >= 0, "نباید منفی باشد"),
            ("PENDING_MAX_AGE_SECONDS", self.pending_max_age_seconds, lambda v: v >= 0, "نباید منفی باشد"),
            ("IMAGE_MAX_BYTES", self.image_max_bytes, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("IMAGE_MAX_TOKENS", self.image_max_tokens, lambda v: v > 0, "باید بزرگ‌تر از صفر باشد"),
            ("IMAGE_DETAIL", self.image_detail, lambda v: v in {"low", "high", "auto"}, "باید low، high یا auto باشد"),
            ("ADMIN_PORT", self.admin_port, lambda v: 1 <= v <= 65535, "باید بین ۱ و ۶۵۵۳۵ باشد"),
        ]
        problems = [f"{name}={value}: {msg}" for name, value, ok, msg in rules if not ok(value)]
        if problems:
            raise BridgeError("مقدار پیکربندی نامعتبر است: " + "؛ ".join(problems))
        self._validate_admin_access()

    def admin_has_password(self) -> bool:
        return bool(self.admin_password_hash) if isinstance(self.admin_password_hash, str) else bool(self.admin_password)

    def _validate_admin_access(self) -> None:
        """دسترسی پنل از راه دور بدون رمز مجاز نیست؛ برنامه با خطای روشن شروع نمی‌شود."""
        from .util import BridgeError

        if not is_loopback_host(self.admin_host) and not self.admin_has_password():
            raise BridgeError(f"پنل روی آدرس {self.admin_host} (شبکه) تنظیم شده ولی رمز عبور ندارد؛ ADMIN_PASSWORD (حداقل ۸ نویسه) را در .env بگذارید یا برای بازگشت به حالت محلی فایل {self.admin_access_file} را پاک کنید.")
        if not isinstance(self.admin_password_hash, str) and self.admin_password and len(self.admin_password) < 8:
            raise BridgeError("ADMIN_PASSWORD باید حداقل ۸ نویسه باشد.")
        if bool(self.admin_tls_cert) != bool(self.admin_tls_key):
            raise BridgeError("ADMIN_TLS_CERT و ADMIN_TLS_KEY باید با هم تنظیم شوند.")
        for name, value in (("ADMIN_TLS_CERT", self.admin_tls_cert), ("ADMIN_TLS_KEY", self.admin_tls_key)):
            if value and not resolve_path(value).is_file():
                raise BridgeError(f"فایل {name} پیدا نشد: {resolve_path(value)}")


def load_settings() -> Settings:
    migrate_frozen_install_data()
    load_dotenv()
    return Settings()
