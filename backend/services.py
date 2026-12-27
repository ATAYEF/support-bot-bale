"""سرویس‌ها: سقف نرخ، یوزر/رمز و 401، اطلاعیه‌ها، کلاینت‌های شبکه، صف تحویل و نگه‌داری دوره‌ای."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import math
import threading
import time
import base64
import re
import logging
import uuid
import requests
from datetime import datetime, timedelta
from pathlib import Path

from .replies import ReplyBook
from .util import (
    BridgeError,
    FileTooBig,
    PERSIAN_DIGITS,
    SUFFIXES,
    WORD_RE,
    format_jalali,
    normalize,
    split_text,
)

logger = logging.getLogger("support-bot.services")


# ═══ ratelimit — محدودیت نرخ هر کاربر با پنجره‌های لغزان؛ شمارنده‌ها در SQLite می‌مانند. ═══
WINDOW_LABELS = {60: "در هر دقیقه", 900: "در هر ۱۵ دقیقه", 3600: "در هر ساعت", 86400: "در هر روز", 2592000: "در هر ماه"}


def parse_limits(spec: str) -> List[Tuple[int, int]]:
    """«ثانیه:تعداد» با کاما → فهرست مرتب‌شده؛ «0»/«off» یعنی بدون محدودیت."""
    if spec.strip().lower() in {"", "0", "off", "false", "no"}:
        return []
    limits = []
    for part in spec.split(","):
        if ":" not in part:
            continue
        window, count = part.split(":", 1)
        try:
            window, count = int(window), int(count)
        except ValueError:
            continue
        if window > 0 and count > 0:
            limits.append((window, count))
    return sorted(limits)


def format_wait(seconds: float) -> str:
    sec = max(1, math.ceil(seconds))
    if sec < 90:
        return f"{sec} ثانیه"
    minutes = math.ceil(sec / 60)
    if minutes < 90:
        return f"{minutes} دقیقه"
    hours = math.ceil(minutes / 60)
    if hours < 48:
        return f"{hours} ساعت"
    return f"{math.ceil(hours / 24)} روز"


RATE_STRIPES = 64  # قفل هر کاربر از میان این تعداد قفل انتخاب می‌شود: کاربران مختلف هم‌دیگر را معطل نمی‌کنند


class RateLimiter:
    def __init__(self, store, settings):
        self.store = store
        self.limits: List[Tuple[int, int]] = parse_limits(settings.rate_limits)
        self.replies = ReplyBook(store)
        self._lock = threading.Lock()  # فقط برای وضعیت مشترک کوتاه (حدها و هشدارها)، نه برای دسترسی به پایگاه داده
        self._stripes = [threading.Lock() for _ in range(RATE_STRIPES)]
        self._warned: dict = {}

    def _stripe(self, key: str) -> threading.Lock:
        return self._stripes[hash(key) % RATE_STRIPES]

    def set_limits(self, limits: List[Tuple[int, int]]) -> None:
        with self._lock:
            self.limits = sorted(limits)

    def check(self, key: str) -> Tuple[Optional[str], bool]:
        """(متن محدودیت یا None، آیا هشدار باید به کاربر برود). فقط پیام‌های پذیرفته‌شده شمرده می‌شوند.
        قفل کاربر فقط روی همین کلید است؛ کاربران دیگر تا پایان خواندن/نوشتن این کاربر منتظر نمی‌مانند."""
        with self._lock:
            limits = list(self.limits)
        if not limits:
            return None, False
        with self._stripe(key):
            now = time.time()
            stamps = self.store.rate_stamps(key, now - limits[-1][0])
            worst = None  # (انتظار، پنجره، سقف)
            for window, limit in limits:
                inside = [t for t in stamps if t > now - window]
                if len(inside) >= limit:
                    wait = inside[0] + window - now
                    if worst is None or wait > worst[0]:
                        worst = (wait, window, limit)
            if worst is None:
                self.store.rate_add(key, now)
                return None, False
            wait, window, limit = worst
            warn_key = f"{key}:{window}"
            with self._lock:
                warn = now - self._warned.get(warn_key, float("-inf")) >= min(window, 900)
                if warn:
                    self._warned[warn_key] = now
        label = WINDOW_LABELS.get(window, f"در هر {window} ثانیه")
        return self.replies.get("rate.limit", limit=limit, window=label, wait=format_wait(wait)), warn

    def refund(self, key: str) -> None:
        """وقتی پیام به‌خاطر خطای سرویس جواب نگرفت، سهمیه‌اش برگردانده می‌شود."""
        with self._stripe(key):
            self.store.rate_refund(key)

    def sweep(self) -> None:
        with self._lock:
            limits = list(self.limits)
            self._warned = {k: t for k, t in self._warned.items() if time.time() - t < 900}
        now = time.time()
        if limits:
            self.store.rate_purge(now - limits[-1][0])

# ═══ credentials — تشخیص جابه‌جایی یوزر/رمز هدر و بادی و پاسخ خودکار خطای 401 (بدون مدل)، بر پایه‌ی بلوک اطلاعات دسترسی عمومی.txt. ═══
_KV_JSON_RE = re.compile(r"""(?<!\w)["']?([A-Za-z_]\w*)["']?\s*:\s*["']([^"'\n]*)["']""")
_KV_PLAIN_RE = re.compile(r"""(?<![\w"'])([A-Za-z_]\w*)\s*[:=]\s*(?!["'])([^\s,;"'}\]]+)""")
_BASIC_RE = re.compile(r"Authorization\s*:\s*Basic\s+([A-Za-z0-9+/=]{8,})", re.I)
_CURL_U_RE = re.compile(r"""(?:^|\s)(?:-u|--user)\s+["']?([^\s"':]+):([^\s"']+)""")
_CS_USER_RE = re.compile(r"""UserName\.UserName\s*=\s*"([^"]*)"\s*;?""")
_CS_PASS_RE = re.compile(r"""UserName\.Password\s*=\s*"([^"]*)"\s*;?""")
_BODY_KEYS = {"username", "password", "srvpass", "pwd"}  # نام‌گذاری فیلدهای بادی
_HEADER_KEYS = {"user", "pass"}                           # نام‌گذاری هدر در بلوک اطلاعات دسترسی عمومی


def _mixup_reply(pairs: List[Tuple[str, str]], what: str, instead: str) -> str:
    seen, lines = set(), []
    for k, v in pairs:
        if (k, v) not in seen:
            seen.add((k, v))
            lines.append(f'"{k}": "{v}",')
    return "سلام\n" + "\n".join(lines) + f"\nاین مقادیر {what} است\nمقادیر مربوط به {instead} را وارد کنید"


_401_BARE_RE = re.compile(r"(?<!\d)401(?!\d)")
_401_STRONG_RE = re.compile(
    r"unauthori[sz]ed|(?:http/\d(?:\.\d)?|status(?:[ _]?code)?|statuscode|code)[\"'\s:=\-]{0,8}401(?!\d)",
    re.I,
)
_401_NEAR_RE = re.compile(
    r"(?:خطا|خطای|ارور|error)\W{0,3}(?:(?:شماره|کد|code)\W{0,3})?401(?!\d)|(?<!\d)401(?!\d)\W{0,3}(?:خطا|ارور|error)",
    re.I,
)
_401_COMPLAINT_RE = re.compile(r"می ?(?:ده|دهد|گیرم|گیره|گیریم|آید|اد|شه|شود)|برمی ?گرد|دارم|داره")


class Credentials:
    def __init__(self) -> None:
        self.pairs = {"body_user": "", "body_pass": "", "header_user": "", "header_pass": ""}
        self.reply_401 = ""

    def load(self, credentials: str) -> Tuple[bool, bool]:
        """(تشخیص جابه‌جایی فعال شد؟، پاسخ 401 فعال شد؟)"""
        return self._load_pairs(credentials), self._build_401(credentials)

    def _load_pairs(self, credentials: str) -> bool:
        m = re.search(r"header", credentials, re.I)
        body_part, header_part = (credentials[: m.start()], credentials[m.start():]) if m else (credentials, "")

        def grab(pattern: str, part: str) -> str:
            found = re.search(pattern, part, re.I)
            return found.group(1) if found else ""

        self.pairs.update(
            body_user=grab(r"\busername\s*:\s*(\S+)", body_part),
            body_pass=grab(r"\bsrvPass\s*:\s*(\S+)", body_part),
            header_user=grab(r"\buser\s*:\s*(\S+)", header_part),
            header_pass=grab(r"\bpass\s*:\s*(\S+)", header_part),
        )
        return all(self.pairs.values())

    def _build_401(self, credentials: str) -> bool:
        text = "\n".join(line.rstrip() for line in credentials.replace("\ufeff", "").strip().splitlines())
        text = re.sub(r"(?m)^[ \t]{5,}", "    ", text)
        blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
        header_blocks = [b for b in blocks if not re.search(r"\(body\)|srvpass|otpcode", b, re.I)]
        if not header_blocks:
            self.reply_401 = ""
            return False
        self.reply_401 = (
            "خطای 401 (Unauthorized) به یوزر و رمز بادی ربطی ندارد و معمولاً به این برمی‌گردد که یوزر و رمز هدر "
            "(header-client) ست نشده یا مقدارشان اشتباه است. مقادیر زیر را با درخواست خود مقایسه کنید:\n\n"
            + "\n\n".join(header_blocks)
            + "\n\nنکته‌ها:\n"
            "- یوزر و رمز هدر را در تنظیمات احراز هویت کلاینت/هدر بگذارید، نه در فیلدهای بادی درخواست.\n"
            "- بعد از ست‌کردن یا اصلاح مقادیر، درخواست را دوباره ارسال کنید.\n"
            "- اطلاعات اختصاصی خود (توکن، کد ملی) را در چت نفرستید.\n\n"
            "اگر با این مقادیر هم خطای 401 ادامه داشت، دوباره پیام بدهید تا به کارشناس ارجاع شود."
        )
        return True

    @staticmethod
    def is_401(text: str) -> bool:
        """پیام دربارهٔ خطای 401 است؟ عدد 401 تنها کافی نیست («سند شماره 401»)؛ باید بافتار خطا داشته باشد.

        نشانهٔ قوی: unauthorized، HTTP/1.1 401، status: 401، code=401. نزدیکی به واژهٔ خطا: «خطای 401»، «ارور ۴۰۱»، «401 خطا».
        عدد تنها: فقط در پیام کوتاه (تا ۴۰ نویسه) که یا فقط «401» است یا فعل شکایت دارد («401 می‌ده»).
        پیام بلندتر با عدد تنها از زنجیرهٔ عادی (FAQ/بازیابی/مدل) می‌گذرد تا کل پیام دیده شود.
        """
        norm = text.translate(PERSIAN_DIGITS).replace("\u200c", "")
        if _401_STRONG_RE.search(norm) or _401_NEAR_RE.search(norm):
            return True
        stripped = norm.strip()
        if len(stripped) <= 40 and _401_BARE_RE.search(stripped):
            return bool(re.fullmatch(r"\W*401\W*", stripped) or _401_COMPLAINT_RE.search(stripped))
        return False

    def detect_mixup(self, text: str) -> Optional[str]:
        """اگر یوزر/رمز هدر در فیلدهای بادی (یا برعکس) باشد، پاسخ آماده؛ وگرنه None.
        فقط مقدارهای عمومی همین دو جفت در پاسخ تکرار می‌شوند."""
        if not all(self.pairs.values()):
            return None
        text = text[:20000]
        found = _KV_JSON_RE.findall(text) + _KV_PLAIN_RE.findall(text)
        hu, hp = self.pairs["header_user"], self.pairs["header_pass"]
        bu, bp = self.pairs["body_user"], self.pairs["body_pass"]

        wrong_in_body = []
        for k, v in found:
            kl = k.lower()
            if kl in _BODY_KEYS and ((kl == "username" and v.lower() == hu.lower()) or (kl != "username" and v == hp)):
                wrong_in_body.append((k, v))
        if wrong_in_body:
            return _mixup_reply(wrong_in_body, "هدر", "بادی")

        wrong_in_header = []
        for k, v in found:
            kl = k.lower()
            if kl in _HEADER_KEYS and ((kl == "user" and v.lower() == bu.lower()) or (kl == "pass" and v == bp)):
                wrong_in_header.append((k, v))
        auth_pairs = []
        for token in _BASIC_RE.findall(text):
            try:
                user, _, password = base64.b64decode(token + "=" * (-len(token) % 4)).decode("utf-8", "ignore").partition(":")
                auth_pairs.append((user, password))
            except (ValueError, TypeError):
                pass
        auth_pairs += _CURL_U_RE.findall(text)
        cs_user, cs_pass = _CS_USER_RE.search(text), _CS_PASS_RE.search(text)
        if cs_user or cs_pass:
            auth_pairs.append((cs_user.group(1) if cs_user else "", cs_pass.group(1) if cs_pass else ""))
        for user, password in auth_pairs:
            if user.lower() == bu.lower():
                wrong_in_header.append(("user", user))
            if password == bp:
                wrong_in_header.append(("Pass", password))
        if wrong_in_header:
            return _mixup_reply(wrong_in_header, "بادی", "هدر (header-client)")
        return None

# ═══ announcements — اطلاعیه‌های عمومی و هدفمند (در SQLite ذخیره می‌شوند و با راه‌اندازی دوباره می‌مانند). ═══
ANN_RE = re.compile(r"^#ANN(LIST|CLEAR|DEL|KEY)?(?:\s+(.*))?$", re.S | re.I)
DURATION_RE = re.compile(r"^(\d+)([mhd])$", re.I)


def _token_matches(word: str, kw: str) -> bool:
    """کلمهٔ متن با کلیدواژه: برابر، یا کلیدواژه + یک پسوند رایج فارسی (ها، های، ی، ...)."""
    if word == kw:
        return True
    return word.startswith(kw) and word[len(kw):] in SUFFIXES


def keyword_matches(keyword: str, norm_text: str) -> bool:
    """تطبیق مرزی کلمه.

    - کلیدواژهٔ عددی/لاتین (مثل 502) باید کلمهٔ کامل باشد تا «5020» تطبیق نخورد.
    - کلیدواژهٔ فارسی (تک‌کلمه‌ای یا چندکلمه‌ای) باید دنباله‌ای پیوسته از کلمه‌های متن باشد؛ هر کلمه می‌تواند
      پسوند رایج داشته باشد («گمرک» ← «گمرکی»، «ثبت» ← «ثبت‌ها») ولی داخل کلمهٔ دیگر تطبیق نمی‌خورد.
    """
    kw = normalize(keyword).strip()
    if not kw:
        return False
    if re.fullmatch(r"[0-9a-z_.\-]+", kw):
        return re.search(r"(?<![0-9a-z_])" + re.escape(kw) + r"(?![0-9a-z_])", norm_text) is not None
    kw_tokens = WORD_RE.findall(kw)
    words = WORD_RE.findall(norm_text)
    if not kw_tokens:
        return False
    n = len(kw_tokens)
    for i in range(len(words) - n + 1):
        if all(_token_matches(words[i + j], kw_tokens[j]) for j in range(n)):
            return True
    return False


class Announcements:
    def __init__(self, store, settings):
        self.store = store
        self.s = settings

    def active(self) -> List[dict]:
        # فقط خواندن: منقضی‌ها در همین کوئری کنار می‌روند و هر پیام کاربر نوشتنی اضافه روی پایگاه داده ندارد
        return self.store.ann_active(time.time())

    def add(self, text: str, keywords: list, hours: Optional[float], exclusive: bool = False) -> dict:
        return self.store.ann_add(text, keywords, time.time() + hours * 3600 if hours else None, exclusive and not keywords)

    def update(self, ann_id: int, text: str, keywords: list, hours: Optional[float], exclusive: bool = False) -> Optional[dict]:
        return self.store.ann_update(ann_id, text, keywords, time.time() + hours * 3600 if hours else None, exclusive and not keywords)

    def delete(self, ann_id: int) -> bool:
        return self.store.ann_delete(ann_id)

    def clear(self) -> int:
        return self.store.ann_clear()

    @staticmethod
    def describe_expiry(item: dict) -> str:
        if not item.get("expires"):
            return "بدون انقضا"
        return "تا " + format_jalali(item["expires"])

    def format_list(self) -> str:
        items = self.active()
        if not items:
            return "ℹ️ اطلاعیه‌ی فعالی وجود ندارد."
        lines = []
        for a in items:
            kind = "هدفمند: " + "، ".join(a["keywords"]) if a["keywords"] else "عمومی"
            lines.append(f"#{a['id']} [{kind}] ({self.describe_expiry(a)})\n{a['text']}")
        return "📢 اطلاعیه‌های فعال:\n\n" + "\n\n".join(lines)

    def banner(self) -> str:
        return "\n".join(f"📢 {a['text']}" for a in self.active() if not a["keywords"])

    def with_banner(self, text: str) -> str:
        banner = self.banner()
        return f"{text}\n\n{banner}" if banner else text

    def solo(self) -> List[str]:
        """اطلاعیه‌های عمومیِ «فقط اطلاعیه»: هر پیامی که برسد، فقط همین متن‌ها فرستاده می‌شود و پاسخ دیگری داده نمی‌شود."""
        return [a["text"] for a in self.active() if a.get("exclusive") and not a["keywords"]]

    def matching(self, text: str) -> List[str]:
        norm = normalize(text)
        return [a["text"] for a in self.active() if a["keywords"] and any(keyword_matches(k, norm) for k in a["keywords"])]

    def help_text(self) -> str:
        return (
            "🛠 راهنمای دستورهای مدیر/کارشناس\n\n"
            "✏️ پاسخ به کاربر ارجاع‌شده:\n#REPLY_<chatId> متن پاسخ\nیا روی اعلان همان کاربر ریپلای (Reply) کنید و متن یا فایل را بفرستید.\nحالت پشتیبان با ریپلای روی اعلان: 1 = روشن، 0 = خاموش\n\n"
            "📎 ارسال فایل به کاربر:\nفایل (سند یا عکس) را با کپشن #FILE_<chatId> بفرستید.\n\n"
            "📄 فایل متنی به کاربر (از متنِ پیام ساخته می‌شود):\n#TXT_<chatId> نام‌فایل (اختیاری)\nمتن فایل از خط دوم\n← یک‌خطی هم: #TXT_<chatId> متن\n\n"
            "📢 اطلاعیه‌ها:\n"
            "#ANN [مدت] متن\n← عمومی؛ به انتهای هر پاسخ ربات اضافه می‌شود\n"
            "#ANNKEY [مدت] کلید۱،کلید۲ | متن\n← فقط وقتی پیام کاربر یکی از کلیدواژه‌ها را داشته باشد؛ بدون مدل و بدون ارجاع\n"
            "#ANNLIST ← فهرست اطلاعیه‌های فعال\n#ANNDEL <شناسه> ← حذف یک اطلاعیه\n#ANNCLEAR ← حذف همه‌ی اطلاعیه‌ها\n\n"
            f"مدت: 30m (دقیقه)، 6h (ساعت)، 2d (روز)، perm (بدون انقضا). اگر ننویسید {self.s.announcement_default_hours:g} ساعت.\n\n"
            "نمونه‌ها:\n#ANN 3h سرویس ثبت اسناد موقتاً قطع است.\n"
            "#ANNKEY 1d 502،خطای 503 | مشکل خطای 502 و 503 در دست بررسی است.\n"
            "#ANN 7d نسخه‌ی جدید سرویس منتشر شد؛ لطفاً دریافت کنید.\n\n"
            "ℹ️ /status فهرست اطلاعیه‌ها را همان‌طور که کاربر می‌بیند نشان می‌دهد.\n"
            "ℹ️ پنل مدیریت: بخش «ارجاع‌ها» همین پاسخ‌ها را با یک کلیک ارسال می‌کند."
        )

    def handle_command(self, cmd: Optional[str], arg: str) -> str:
        cmd = (cmd or "").upper()
        arg = arg.strip()
        if cmd == "LIST":
            return self.format_list()
        if cmd == "CLEAR":
            return f"✅ {self.clear()} اطلاعیه حذف شد."
        if cmd == "DEL":
            if not arg.isdigit():
                return "قالب: #ANNDEL <شناسه>"
            return "✅ اطلاعیه حذف شد." if self.delete(int(arg)) else "⚠️ اطلاعیه‌ای با این شناسه پیدا نشد."
        hours: Optional[float] = self.s.announcement_default_hours
        parts = arg.split(None, 1)
        if parts:
            duration = DURATION_RE.match(parts[0])
            if parts[0].lower() == "perm":
                hours, arg = None, (parts[1] if len(parts) > 1 else "")
            elif duration:
                hours = int(duration.group(1)) * {"m": 1 / 60, "h": 1, "d": 24}[duration.group(2).lower()]
                arg = parts[1] if len(parts) > 1 else ""
        keywords: list = []
        if cmd == "KEY":
            if "|" not in arg:
                return "قالب: #ANNKEY [مدت] کلیدواژه۱،کلیدواژه۲ | متن اطلاعیه"
            raw_keys, arg = arg.split("|", 1)
            keywords = [k.strip() for k in re.split(r"[,،]", raw_keys) if k.strip()]
            if not keywords:
                return "⚠️ حداقل یک کلیدواژه لازم است."
        text = arg.strip()
        if not text:
            return f"قالب: #ANN [مدت] متن اطلاعیه   (مدت: 30m یا 6h یا 2d یا perm؛ پیش‌فرض {self.s.announcement_default_hours:g} ساعت)"
        item = self.add(text, keywords, hours)
        kind = "هدفمند" if keywords else "عمومی"
        return f"✅ اطلاعیه {kind} #{item['id']} ثبت شد ({self.describe_expiry(item)})."

# ═══ clients — کلاینت‌های HTTP: API بله و API سازگار با OpenAI (AvalAI). ═══
TRANSIENT_STATUS = {429, 500, 502, 503, 504}


def _safe_json(response: requests.Response) -> Dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise BridgeError(f"پاسخ JSON معتبر نیست (HTTP {response.status_code}): {response.text[:300]}") from exc
    if not isinstance(data, dict):
        raise BridgeError("ساختار پاسخ API مورد انتظار نیست.")
    return data


def retry_delay(response: "Optional[requests.Response]", attempt: int, cap: float = 60.0) -> float:
    """مهلت قبل از تلاش بعدی: اگر سرور Retry-After (ثانیه) داده همان (با سقف)، وگرنه backoff نمایی ساده."""
    if response is not None:
        raw = response.headers.get("Retry-After")
        if raw:
            try:
                return max(0.0, min(cap, float(raw)))
            except ValueError:
                pass
    return min(cap, 1.0 + 2.0 * attempt)


_QUOTA_MARKERS = ("insufficient_quota", "exceeded your current quota", "insufficient credit", "insufficient_credit", "billing")


def _is_quota_error(response: requests.Response) -> bool:
    """429 به‌دلیل تمام‌شدن اعتبار/سهمیهٔ حساب دائمی است و تکرار آن بی‌فایده؛ فقط 429 ناشی از شلوغی (rate limit) تکرار می‌شود."""
    if response.status_code != 429:
        return False
    body = (response.text or "")[:2000].lower()
    return any(marker in body for marker in _QUOTA_MARKERS)


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


class BaleClient:
    def __init__(self, settings):
        self.s = settings
        self.base = f"{settings.bale_api_base}/bot{settings.bale_token_clean}"
        self.session = requests.Session()  # اتصال‌ها بین درخواست‌ها نگه داشته می‌شوند

    def request(self, method: str, payload: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None, files: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = f"{self.base}/{method}"
        rid = new_request_id()
        read_timeout = timeout or self.s.request_timeout
        # getUpdates را حلقهٔ اصلی خودش دوباره امتحان می‌کند؛ برای بقیه فقط خطاهای گذرا تکرار می‌شود
        retries = 0 if method == "getUpdates" else max(0, self.s.bale_retries)
        attempt = 0
        while True:
            response = None
            try:
                if files:  # ارسال فایل: multipart (بایت‌های فایل در هر تلاش از ابتدا خوانده می‌شود)
                    response = self.session.post(
                        url, data=payload or {}, files=files, timeout=(self.s.connect_timeout, max(read_timeout, 60)), headers={"X-Request-ID": rid},
                    )
                else:
                    response = self.session.post(
                        url, json=payload or {}, timeout=(self.s.connect_timeout, read_timeout), headers={"X-Request-ID": rid},
                    )
            except requests.ConnectTimeout as exc:  # هنوز چیزی ارسال نشده؛ تکرار امن است
                if attempt < retries:
                    attempt += 1
                    time.sleep(retry_delay(None, attempt))
                    continue
                raise BridgeError(f"[req {rid}] اتصال به Bale برقرار نشد: {exc}") from exc
            except requests.RequestException as exc:
                raise BridgeError(f"[req {rid}] ارتباط با Bale برقرار نشد: {exc}") from exc
            if response.status_code in TRANSIENT_STATUS and attempt < retries:
                attempt += 1
                delay = retry_delay(response, attempt)
                logger.warning("[req %s] Bale %s → HTTP %s؛ تلاش مجدد %s پس از %.0f ثانیه", rid, method, response.status_code, attempt, delay)
                time.sleep(delay)
                continue
            break
        data = _safe_json(response)
        if response.status_code >= 400 or data.get("ok") is False:
            raise BridgeError(f"[req {rid}] خطای API Bale در {method}: {data}")
        return data

    def get_updates(self, offset: Optional[int], timeout: Optional[int] = None) -> List[Dict[str, Any]]:
        poll = self.s.poll_timeout if timeout is None else timeout
        payload: Dict[str, Any] = {"timeout": poll}
        if offset is not None:
            payload["offset"] = offset
        result = self.request("getUpdates", payload, timeout=poll + self.s.request_timeout).get("result", [])
        return result if isinstance(result, list) else []

    def send_message(self, chat_id: Any, text: str) -> List[str]:
        """پیام را می‌فرستد و شناسهٔ پیام‌های ارسال‌شده را برمی‌گرداند (برای پاک‌کردن بعدی)."""
        ids: List[str] = []
        for part in split_text(text, self.s.max_message_length):
            data = self.request("sendMessage", {"chat_id": chat_id, "text": part})
            mid = ((data or {}).get("result") or {}).get("message_id")
            if mid is not None:
                ids.append(str(mid))
        return ids

    def send_file(self, chat_id: Any, filename: str, data: bytes, caption: str = "", as_photo: bool = False) -> None:
        """فایل (یا عکس) را با آپلود مستقیم برای کاربر می‌فرستد؛ توضیح (caption) اختیاری است."""
        method, field = ("sendPhoto", "photo") if as_photo else ("sendDocument", "document")
        payload: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            payload["caption"] = caption[:1000]
        self.request(method, payload, files={field: (filename, data)})

    def download_file(self, file_id: str, max_bytes: int) -> bytes:
        """فایل را با getFile و دانلود از مسیر فایل Bale می‌گیرد؛ اگر از max_bytes بزرگ‌تر باشد BridgeError می‌دهد (FileTooBig)."""
        info = self.request("getFile", {"file_id": file_id}).get("result") or {}
        path, size = info.get("file_path"), info.get("file_size")
        if not path:
            raise BridgeError("مسیر فایل از Bale دریافت نشد")
        if isinstance(size, int) and size > max_bytes:
            raise FileTooBig(f"حجم فایل {size} بایت است")
        url = f"{self.s.bale_api_base}/file/bot{self.s.bale_token_clean}/{str(path).lstrip('/')}"
        rid = new_request_id()
        try:
            with self.session.get(url, stream=True, timeout=(self.s.connect_timeout, max(self.s.request_timeout, 60)), headers={"X-Request-ID": rid}) as response:
                if response.status_code >= 400:
                    raise BridgeError(f"[req {rid}] دانلود فایل از Bale ناموفق بود (HTTP {response.status_code})")
                chunks, total = [], 0
                for chunk in response.iter_content(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        raise FileTooBig(f"حجم فایل از {max_bytes} بایت بیشتر است")
                    chunks.append(chunk)
        except requests.RequestException as exc:
            raise BridgeError(f"[req {rid}] دانلود فایل از Bale ناموفق بود: {exc}") from exc
        return b"".join(chunks)

    def send_typing(self, chat_id: Any) -> None:
        self.request("sendChatAction", {"chat_id": chat_id, "action": "typing"})

    def close(self) -> None:
        self.session.close()


class LLMClient:
    def __init__(self, settings):
        self.s = settings
        self.session = requests.Session()

    def ask(self, system_prompt: str, history: List[Dict[str, Any]], user_id: str, *, model: Optional[str] = None, max_tokens: Optional[int] = None) -> Tuple[str, Tuple[Optional[int], Optional[int]]]:
        """(متن خام پاسخ، (توکن ورودی، توکن خروجی)). محتوای پیام می‌تواند لیست بخش‌ها (متن + image_url) باشد."""
        s = self.s
        url = f"{s.llm_base_url}/chat/completions"
        rid = new_request_id()
        headers = {"Authorization": f"Bearer {s.llm_api_key}", "Content-Type": "application/json", "X-Request-ID": rid}
        payload: Dict[str, Any] = {
            "model": model or s.llm_model,
            "messages": [{"role": "system", "content": system_prompt}] + history,
            "temperature": s.llm_temperature,
            "user": user_id,
        }
        limit_tokens = max_tokens if max_tokens is not None else s.llm_max_tokens
        if limit_tokens > 0:
            payload["max_tokens"] = limit_tokens
        if s.llm_json_mode:
            payload["response_format"] = {"type": "json_object"}
        attempts = 0
        while True:
            try:
                response = self.session.post(url, headers=headers, json=payload, timeout=(s.connect_timeout, s.llm_timeout))
            except requests.ReadTimeout as exc:  # درخواست به مدل رسیده و ممکن است هزینه شده باشد؛ تکرار فقط هزینه را دو برابر می‌کند
                raise BridgeError(f"[req {rid}] سرویس مدل در مهلت {s.llm_timeout:.0f} ثانیه پاسخ نداد: {exc}") from exc
            except (requests.ConnectTimeout, requests.ConnectionError) as exc:
                if attempts < s.llm_retries:
                    attempts += 1
                    time.sleep(retry_delay(None, attempts))
                    continue
                raise BridgeError(f"[req {rid}] ارتباط با سرویس مدل برقرار نشد: {exc}") from exc
            except requests.RequestException as exc:  # خطای غیرگذرا (مثلاً آدرس نامعتبر): تکرار بی‌فایده است
                raise BridgeError(f"[req {rid}] درخواست به سرویس مدل ناموفق بود: {exc}") from exc
            if response.status_code in TRANSIENT_STATUS and attempts < s.llm_retries and not _is_quota_error(response):
                attempts += 1
                delay = retry_delay(response, attempts)
                logger.warning("[req %s] مدل → HTTP %s؛ تلاش مجدد %s پس از %.0f ثانیه", rid, response.status_code, attempts, delay)
                time.sleep(delay)
                continue
            if response.status_code == 400 and "response_format" in payload:
                payload.pop("response_format")  # مدل/سرویس از JSON mode پشتیبانی نمی‌کند
                continue
            break
        data = _safe_json(response)
        if response.status_code >= 400 or data.get("error"):
            raise BridgeError(f"[req {rid}] خطای API مدل (HTTP {response.status_code}): {data}")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        try:
            choice = data["choices"][0]
            answer = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise BridgeError(f"ساختار پاسخ مدل نامعتبر است: {data}") from exc
        if isinstance(choice, dict) and choice.get("finish_reason") == "length":
            logger.warning("[req %s] خروجی مدل به سقف LLM_MAX_TOKENS=%s رسید و قطع شد؛ اگر تکرار می‌شود سقف را کمی بالا ببرید.", rid, s.llm_max_tokens)
        if not isinstance(answer, str) or not answer.strip():
            raise BridgeError(f"مدل پاسخ متنی معتبری برنگرداند: {data}")
        return answer.strip(), (usage.get("prompt_tokens"), usage.get("completion_tokens"))

    def models(self, api_key: Optional[str] = None) -> List[str]:
        """فهرست شناسهٔ مدل‌های سرویس (GET {LLM_BASE_URL}/models)؛ با api_key می‌توان توکن دلخواه را آزمود."""
        s = self.s
        key = (api_key if api_key is not None else s.llm_api_key) or ""
        if not key:
            raise BridgeError("هیچ توکنی تنظیم نشده است.")
        try:
            response = self.session.get(
                f"{s.llm_base_url}/models",
                headers={"Authorization": f"Bearer {key}", "X-Request-ID": new_request_id()},
                timeout=(s.connect_timeout, 20),
            )
        except requests.RequestException as exc:
            raise BridgeError(f"ارتباط با سرویس مدل برقرار نشد: {exc}") from exc
        if response.status_code in (401, 403):
            raise BridgeError("توکن نامعتبر است یا اجازهٔ دسترسی ندارد.")
        if response.status_code == 429:
            raise BridgeError("سقف درخواست سرویس پر شده؛ کمی بعد دوباره امتحان کنید.")
        data = _safe_json(response)
        if response.status_code >= 400:
            raise BridgeError(f"خطای سرویس مدل (HTTP {response.status_code}): {str(data)[:200]}")
        items = data.get("data")
        ids = {m["id"] for m in items if isinstance(m, dict) and isinstance(m.get("id"), str)} if isinstance(items, list) else set()
        return sorted(ids)

    def credit(self) -> Dict[str, Any]:
        """باقیماندهٔ اعتبار حساب AvalAI (GET /user/v1/credit)؛ کلید همان LLM_API_KEY است."""
        s = self.s
        if not s.llm_api_key:
            raise BridgeError("کلید LLM_API_KEY تنظیم نشده است.")
        root = s.llm_base_url[:-3] if s.llm_base_url.endswith("/v1") else s.llm_base_url
        try:
            response = self.session.get(
                f"{root}/user/v1/credit",
                headers={"Authorization": f"Bearer {s.llm_api_key}", "X-Request-ID": new_request_id()},
                timeout=(s.connect_timeout, 20),
            )
        except requests.RequestException as exc:
            raise BridgeError(f"ارتباط با AvalAI برقرار نشد: {exc}") from exc
        if response.status_code in (401, 403):
            raise BridgeError("کلید AvalAI نامعتبر است یا اجازهٔ خواندن اعتبار را ندارد.")
        if response.status_code == 429:
            raise BridgeError("سقف درخواست AvalAI پر شده؛ کمی بعد دوباره امتحان کنید.")
        data = _safe_json(response)
        if response.status_code >= 400:
            raise BridgeError(f"خطای AvalAI (HTTP {response.status_code}): {str(data)[:200]}")
        return data

    def close(self) -> None:
        self.session.close()

# ═══ delivery — تحویل پیام: ارسال مستقیم و در صورت شکست، صف پایدار (outbox) با کلید یکتایی و تلاش مجدد. ═══
MAX_ATTEMPTS = 40


class Delivery:
    def __init__(self, bale, store, settings):
        self.bale = bale
        self.store = store
        self.s = settings
        self.on_drop = None  # تابع اختیاری (item, attempts) هنگام حذف پیام پس از سقف تلاش

    def send_or_queue(self, chat_id, text: str, idem: Optional[str] = None, track_user: Optional[str] = None) -> bool:
        """پیام را می‌فرستد؛ از بخشی که شکست خورد به بعد در صف می‌گذارد.

        کلید idem برای هر بخش جدا ساخته می‌شود (idem:i)؛ بخش‌های ارسال‌شده دوباره صف نمی‌شوند
        و صف‌کردن تکراریِ همان بخش نادیده گرفته می‌شود.
        """
        parts = split_text(text, self.s.max_message_length)
        for i, part in enumerate(parts):
            try:
                ids = self.bale.send_message(chat_id, part) or []
                if track_user:  # ارجاع به پشتیبان: شناسهٔ پیام نگه داشته می‌شود تا بعد از پاسخ پاک شود
                    for mid in ids:
                        self.store.notice_add(track_user, str(chat_id), mid, part)
            except BridgeError as exc:
                logger.error("ارسال به %s شکست خورد؛ %s بخش در صف تلاش مجدد قرار گرفت: %s", chat_id, len(parts) - i, exc)
                for j in range(i, len(parts)):
                    self.store.outbox_add(chat_id, parts[j], f"{idem}:{j}" if idem else None)
                return False
        return True

    def send_operator(self, text: str, recipients: List[str], track_user: Optional[str] = None) -> bool:
        """پیام را به همهٔ پشتیبان‌ها می‌فرستد؛ هرکدام جداگانه در صورت خطا به صف می‌رود."""
        results = [self.send_or_queue(rid, text, track_user=track_user) for rid in recipients]
        return bool(results) and all(results)

    def pump(self) -> int:
        sent = 0
        now = time.time()
        for item in self.store.outbox_due(now):
            try:
                self.bale.send_message(item["chat_id"], item["text"])
                self.store.outbox_done(item["id"])
                sent += 1
            except BridgeError as exc:
                attempts = item["attempts"] + 1
                if attempts >= MAX_ATTEMPTS:
                    logger.error("پیام صف‌شده پس از %s تلاش حذف شد: %s", attempts, exc)
                    self.store.outbox_done(item["id"])
                    if self.on_drop is not None:
                        try:
                            self.on_drop(item, attempts)
                        except Exception:
                            logger.exception("اطلاع‌رسانی حذف پیام صف‌شده شکست خورد")
                else:
                    self.store.outbox_fail(item["id"], attempts, now + min(600, 15 * 2 ** min(attempts, 6)))
        return sent

# ═══ maintenance — پاک‌سازی دوره‌ای تا حافظه و پایگاه داده بی‌نهایت رشد نکنند. ═══

def run(app) -> None:
    s, store = app.s, app.store
    now = time.time()
    store.conv_purge(now - s.conversation_ttl_seconds)
    if s.ticket_retention_days > 0:
        store.ticket_purge_archived(now - s.ticket_retention_days * 86400)
    if s.history_retention_days > 0:
        cutoff = (datetime.now() - timedelta(days=s.history_retention_days)).isoformat(timespec="seconds")
        archive = str(Path(s.data_dir) / "history_archive.csv") if s.history_archive and s.db_file != ":memory:" else None
        removed = store.history_purge(cutoff, archive)
        if removed:
            logger.info("%s ردیف لاگ قدیمی‌تر از %s روز پاک‌سازی شد%s.", removed, s.history_retention_days, " (آرشیو CSV)" if archive else "")
    store.ann_purge_expired(now)
    app.limiter.sweep()
    app.auto_reply_sent.sweep(now - s.auto_reply_repeat_seconds)
    with app._locks_guard:
        for k in list(app._locks):
            lock = app._locks[k]
            if lock.acquire(blocking=False):
                lock.release()
                del app._locks[k]
