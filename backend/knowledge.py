"""پایگاه دانش: بارگذاری، شکستن به پاراگراف‌های قابل‌بازیابی (BM25)، پرسش‌های متداول و فیلتر نامرتبط."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .embeddings import cosine, rrf_fuse
from .util import BridgeError
from .util import QUESTION_WORDS, SEED_WORDS
from .util import IRRELEVANT_DEFAULT_PHRASES, IRRELEVANT_MAX_CHARS, IRRELEVANT_PUNCT_RE, IRRELEVANT_SEPARATORS, build_system_prompt, phrase_compact, phrase_key
from .util import COLLOQUIAL_SYNONYMS, WORD_RE, content_tokens, faq_tokens, index_tokens, looks_like_code, normalize, stems, term_counts, validate_colloquial

logger = logging.getLogger("support-bot.knowledge")

SERVICE_HEADING_RE = re.compile(r"^# سرویس", re.M)
# بخشی که پرسش‌های متداول تازه (از پنل) در آن نوشته می‌شوند؛ عنوان آن یک «# سرویس» است ولی سرویس واقعی نیست
# تشکر و احوال‌پرسیِ کوتاه (بدون سؤال): در گفتگوی فعال هم بی‌ربط است، چون مدل برای آن هزینه می‌کند و پاسخی ندارد
_COURTESY_CORE = frozenset({"سلام", "درود", "صبح", "ظهر", "عصر", "شب", "بخیر", "روز", "وقتتون", "وقتتان", "ممنون", "ممنونم",
                            "متشکر", "متشکرم", "تشکر", "مرسی", "سپاس", "سپاسگزارم", "خداحافظ", "بدرود", "thanks", "thank", "bye"})
_COURTESY_FILLER = frozenset({"خیلی", "بسیار", "واقعا", "واقعاً", "لطفا", "لطفاً", "شما", "هم", "و", "به", "زحمتتون", "زحمتتان", "you"})
COURTESY_MAX_TOKENS = 8


_PERSIAN_DIGITS = "".join(chr(0x06F0 + i) for i in range(10))
_ARABIC_DIGITS = "".join(chr(0x0660 + i) for i in range(10))
_DIGIT_MAP = str.maketrans(_PERSIAN_DIGITS + _ARABIC_DIGITS, "0123456789" * 2)


def is_bare_phone(text: str) -> bool:
    """فقط یک شماره تلفن است و هیچ کلمهٔ دیگری ندارد (مثل «09122308873» یا «+98 912 230 8873»)."""
    core = re.sub(r"[\s\-()\u200c\u200f\u200e]", "", (text or "").translate(_DIGIT_MAP))
    return bool(re.fullmatch(r"(?:\+|00)?\d{7,15}", core))


def is_courtesy_only(text: str) -> bool:
    """فقط تشکر یا احوال‌پرسیِ کوتاه است (مثل «سلام، وقتتون بخیر. خیلی ممنون»)؛ هر سؤال یا واژهٔ دیگری آن را رد می‌کند."""
    tokens = re.findall(r"\w+", normalize(text))
    if not tokens or len(tokens) > COURTESY_MAX_TOKENS:
        return False
    if any(t not in _COURTESY_CORE and t not in _COURTESY_FILLER for t in tokens):
        return False
    return any(t in _COURTESY_CORE for t in tokens)


SUPPLEMENT_TITLE = "پرسش\u200cهای تکمیلی"
BM25_K1, BM25_B = 1.4, 0.75


CRED_START = "<!-- PUBLIC_CREDENTIALS_START -->"
CRED_END = "<!-- PUBLIC_CREDENTIALS_END -->"
_CRED_RE = re.compile(re.escape(CRED_START) + r"(.*?)" + re.escape(CRED_END), re.S)


def split_credentials(raw: str) -> Tuple[str, str]:
    """(مستندات بدون بلوک، متن اطلاعات دسترسی عمومی). بلوک بین دو مارکر HTML-comment در همان فایل مستندات است."""
    raw = raw.replace("\r\n", "\n")
    found = _CRED_RE.search(raw)
    if not found:
        return raw, ""
    kb = raw[: found.start()] + raw[found.end():]
    return kb, found.group(1).strip("\n").strip()


def read_knowledge_file(path: str) -> Tuple[str, str]:
    """(مستندات فشرده‌شده، اطلاعات دسترسی عمومی)؛ بلوک پیش از فشرده‌سازی خطوط خالی جدا می‌شود."""
    file = Path(path)
    if not file.is_file():
        raise BridgeError(f"فایل مستندات پیدا نشد: {file}")
    kb, creds = split_credentials(file.read_text(encoding="utf-8", errors="replace"))
    text = re.sub(r"\n{2,}", "\n", kb).strip()
    if not text:
        raise BridgeError(f"فایل مستندات خالی است: {file}")
    return text, creds


def load_knowledge(path: str) -> str:
    """فایل مستندات را می‌خواند و خط‌های خالی اضافه را حذف می‌کند تا توکن کمتری مصرف شود."""
    return read_knowledge_file(path)[0]


def sha_of(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def estimate_tokens(chars: int) -> int:
    return round(chars / 3)  # برای فارسی/ترکیبی حدوداً ۳ نویسه در هر توکن (از میانگین‌های ثبت‌شده)


@dataclass(eq=False)
class Passage:
    service: int  # -1 = پرسش متداول مدیریتی (خارج از سرویس‌های مستندات)
    title: str
    text: str
    intro: bool
    tf: Counter = field(default_factory=Counter)
    length: int = 0
    boost_text: str = ""  # متنی که وزن بیشتر دارد؛ خالی = تیتر سرویس (برای FAQ: پرسش و عبارت‌های مشابه)


@dataclass
class Selection:
    text: Optional[str]  # None یعنی کل مستندات (فقط وقتی مستندات ساختار «# سرویس» ندارد و بازیابی ممکن نیست)
    note: str
    ranked: List[Tuple[float, Passage]] = field(default_factory=list)
    picked: List[Passage] = field(default_factory=list)
    level: str = ""  # high | medium | low | full
    semantic_extra: int = 0  # چند بخش به کمک امبدینگ اضافه شد (بخش‌های BM25 هرگز حذف نمی‌شوند)


GENERAL_SERVICE = -2          # بخش‌های بلند قسمت عمومی مستندات (راهنمای کلی، دریافت توکن، ...)
GENERAL_WHOLE_MAX = 6000      # بخش عمومی تا این طول یک‌تکه می‌ماند (راهنمای مرحله‌به‌مرحله نباید وسط بریده شود)
_H2_SPLIT_RE = re.compile(r"(?m)^(?=## )")


def split_common(common: str, max_section_chars: int) -> Tuple[str, List[str]]:
    """قسمت عمومی را به (بخش همیشه‌ارسالی، بخش‌های بلند «## …») می‌شکند.

    پیش‌گفتار (پیش از نخستین «## ») و بخش‌های کوتاه‌تر یا مساوی max_section_chars همیشه به مدل می‌روند؛ بخش‌های بلندتر
    به‌جای آن مثل چانک‌ها بازیابی می‌شوند. max_section_chars ≤ ۰ یعنی همه همیشه (رفتار قدیمی).
    """
    if max_section_chars <= 0 or not common:
        return common, []
    parts = [p.strip() for p in _H2_SPLIT_RE.split(common) if p.strip()]
    keep = [p for p in parts if not p.startswith("## ") or len(p) <= max_section_chars]
    moved = [p for p in parts if p.startswith("## ") and len(p) > max_section_chars]
    return "\n\n".join(keep), moved


def split_service(service: int, body: str, max_chars: int, heading_ratio: float = 0.4) -> List[Passage]:
    """یک بخش «# سرویس …» را به پاراگراف‌های حداکثر max_chars می‌شکند؛ تیتر سرویس و سربرگ جدول در ادامه‌ها تکرار می‌شود."""
    lines = body.split("\n")
    head = lines[0]
    title = head.lstrip("# ").strip()
    out: List[Passage] = []
    cur: List[str] = [head]
    cur_len = len(head)
    table_head: List[str] = []
    in_table = False
    in_code = False  # داخل بلوک ``` : دستور و نمونه‌کد هرگز وسط بریده نمی‌شود و خط‌های «#» داخلش تیتر حساب نمی‌شوند

    def flush(next_is_table: bool) -> None:
        nonlocal cur, cur_len
        text = "\n".join(cur).strip()
        if text and (len(cur) > 1 or not out):
            out.append(Passage(service, title, text, intro=not out))
        cur = [f"{head} (ادامه)"] + (list(table_head) if next_is_table else [])
        cur_len = sum(len(x) + 1 for x in cur)

    for line in lines[1:]:
        splittable = not in_code  # برش فقط بیرون از بلوک کد مجاز است (خط ``` بازکننده هم بیرون حساب می‌شود)
        if line.lstrip().startswith("```"):
            in_code = not in_code
        is_table = splittable and line.lstrip().startswith("|")
        if is_table and not in_table:
            in_table, table_head = True, [line]
        elif is_table and in_table and len(table_head) == 1 and set(line.replace("|", "").strip()) <= set("-: "):
            table_head.append(line)
        elif not is_table and splittable:
            in_table, table_head = False, []
        if not splittable:
            pass  # داخل نمونه‌کد: بدون برش، حتی اگر از سقف طول بگذرد
        elif line.startswith("#") and cur_len >= max_chars * heading_ratio:
            flush(False)
        elif cur_len + len(line) + 1 > max_chars and len(cur) > 1:
            flush(is_table and len(table_head) == 2 and line not in table_head)
        cur.append(line)
        cur_len += len(line) + 1
    flush(False)
    if not out:
        out.append(Passage(service, title, body.strip(), intro=True))
    return out


def alias_rows(raw: str) -> List[Tuple[int, str, List[str]]]:
    """(شماره خط، کلید، عبارت‌ها) برای خطوط معتبر faq_aliases.txt؛ همان قاعدهٔ KnowledgeBase._load_aliases."""
    rows: List[Tuple[int, str, List[str]]] = []
    for i, line in enumerate(raw.splitlines()):
        s = line.strip()
        if not s or s.startswith("#") or "|" not in s:
            continue
        key, *phrases = [p.strip() for p in s.split("|")]
        rows.append((i, key, [p for p in phrases if p]))
    return rows


def alias_owner(key: str, questions: List[str]) -> Optional[str]:
    """پرسشی که کلید به آن تطبیق می‌کند؛ فقط وقتی یکتا باشد (وگرنه None)."""
    nk = normalize(key)
    owners = sorted({q for q in questions if nk and nk in normalize(q)})
    return owners[0] if len(owners) == 1 else None


def parse_kb_faqs(text: str) -> List[Tuple[str, str]]:
    """پرسش‌های «پرسش متداول: … / پاسخ: …» داخل متن پایگاه دانش، به همان ترتیب: [(پرسش، پاسخ)]."""
    out: List[Tuple[str, str]] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^پرسش متداول:\s*(.+)$", lines[i])
        if not (m and i + 1 < len(lines) and lines[i + 1].startswith("پاسخ:")):
            i += 1
            continue
        answer = [lines[i + 1][len("پاسخ:"):].strip()]
        j = i + 2
        while j < len(lines) and lines[j].lstrip().startswith("- "):
            answer.append(lines[j].strip())
            j += 1
        body = "\n".join(a for a in answer if a)
        if body:
            out.append((m.group(1).strip(), body))
        i = j
    return out


class Knowledge:
    def __init__(self, settings, store):
        self.s = settings
        self.store = store
        self.lock = threading.RLock()
        self._irrelevant_re: Optional[re.Pattern] = None  # الگوی ساخته‌شده از پایگاه بی‌ربط (SQLite)
        self.credentials = ""
        self.text = ""
        self.version = ""
        self.common = ""
        self.kb_passages: List[Passage] = []   # پاراگراف‌های خود مستندات
        self.passages: List[Passage] = []      # kb_passages + FAQهای مدیریتی (هم‌ایندکس برای بازیابی)
        self.pvecs: List[List[float]] = []     # امبدینگ هر پاراگراف، هم‌ترتیب با passages؛ خالی = بدون امبدینگ
        self.admin_entries: List[Tuple[str, str, List[str]]] = []  # (پرسش، پاسخ، عبارت‌های مشابه) از پنل
        self.synonyms: Dict[str, frozenset] = {}  # واژهٔ نرمال‌شده → مترادف‌ها (برای گسترش پرس‌وجوی بازیابی)
        self.idf: Dict[str, float] = {}
        self.avgdl = 1.0
        self.vocab: set = set()
        self.faqs: List[tuple] = []        # (سؤال، پاسخ، کلمه‌ها)
        self.colloquial: Dict[str, str] = dict(COLLOQUIAL_SYNONYMS)
        self.kb_faqs: List[Dict[str, str]] = []  # پرسش‌های داخل خود پایگاه دانش (برای نمایش در پنل)
        self.admin_block = ""
        self._full_prompt: Optional[str] = None

    # ── بارگذاری ──
    def _doc(self, name: str, path: str, encoding: str = "utf-8") -> str:
        """متن مرجع از دیتابیس (جدول documents)؛ فایل فقط وقتی هنوز در دیتابیس نیست خوانده می‌شود."""
        doc = self.store.doc_get(name) if self.store is not None else None
        if doc is not None:
            return doc
        return Path(path).read_text(encoding=encoding)

    def reload(self) -> None:
        raw = self.read_raw()
        kb, creds = split_credentials(raw)
        text = re.sub(r"\n{2,}", "\n", kb).strip()
        if not text:
            raise BridgeError("متن مستندات خالی است (دیتابیس/فایل Knowledge_Base.md).")
        if not creds and self.s.public_credentials_file:  # سازگاری با نسخه‌های قدیمی: فایل جدا
            try:
                creds = Path(self.s.public_credentials_file).read_text(encoding="utf-8-sig").strip()
            except OSError:
                logger.warning("بلوک اطلاعات دسترسی عمومی در مستندات نیست و فایل جدا هم خوانده نشد؛ پاسخ خودکار یوزر/رمز غیرفعال است.")
        with self.lock:
            self.credentials = creds
            self.text = text
            self.version = sha_of(text)
            self._build_passages(text)
            self._set_vocabulary(text)
            self._load_synonyms()
            self.reload_faqs()
            self.reload_irrelevant()
        logger.info("مستندات: %s کاراکتر، %s پاراگراف، نسخه %s", len(text), len(self.passages), self.version)

    def read_raw(self) -> str:
        return self._doc("knowledge", self.s.knowledge_file)

    def _build_passages(self, text: str) -> None:
        self.kb_passages = []
        starts = [m.start() for m in SERVICE_HEADING_RE.finditer(text)]
        if len(starts) < 2:
            self.common = ""
            self._index()
            return
        always, moved = split_common(text[: starts[0]].strip(), self.s.common_max_section_chars)
        self.common = always
        for section in moved:  # یک‌تکه (تا GENERAL_WHOLE_MAX)؛ عنوان بخش همان تیتر پروزن BM25 است
            if len(section) <= GENERAL_WHOLE_MAX:
                self.kb_passages.append(Passage(GENERAL_SERVICE, section.split("\n", 1)[0].lstrip("# ").strip(), section, intro=False))
            else:
                self.kb_passages.extend(split_service(GENERAL_SERVICE, section, self.s.passage_chars, self.s.chunk_heading_split_ratio))
        bounds = starts + [len(text)]
        for idx, (begin, end) in enumerate(zip(bounds, bounds[1:])):
            self.kb_passages.extend(split_service(idx, text[begin:end].strip(), self.s.passage_chars, self.s.chunk_heading_split_ratio))
        self._index()

    def _index(self) -> None:
        """ایندکس BM25 روی پاراگراف‌های مستندات + FAQهای مدیریتی؛ تا فقط FAQ مرتبط (نه همه‌ی آن‌ها) به مدل برود."""
        self.pvecs = []  # هر بار که پاراگراف‌ها عوض می‌شوند، امبدینگ قدیمی دیگر معتبر نیست
        if not self.kb_passages:
            self.passages, self.idf, self.avgdl = [], {}, 1.0
            return
        faq_passages = [
            Passage(-1, "پرسش متداول: " + (q if len(q) <= 60 else q[:57] + "…"), f"پرسش متداول: {q}\nپاسخ: {a}", False, boost_text=" ".join([q] + aliases))
            for q, a, aliases in self.admin_entries
        ]
        # نسخهٔ تازه از هر پاراگراف: خواننده‌ای که فهرست قبلی را در دست دارد (امتیازدهی بیرون از قفل) هیچ‌وقت نیمه‌به‌روز نمی‌بیند
        allp = [replace(p) for p in self.kb_passages] + faq_passages
        boost_tf: Dict[str, Counter] = {}
        for p in allp:
            boost = p.boost_text or p.title
            if boost not in boost_tf:
                boost_tf[boost] = term_counts(boost)
            p.tf = term_counts(p.text)
            for term, n in boost_tf[boost].items():
                p.tf[term] += 3 * n  # تیتر سرویس / پرسش FAQ وزن بیشتری دارد
            p.length = sum(p.tf.values())
        df: Counter = Counter()
        for p in allp:
            df.update(p.tf.keys())
        n = len(allp)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.avgdl = (sum(p.length for p in allp) / n) or 1.0
        self.passages = allp

    def rebuild(self) -> None:
        """بازسازی پاراگراف‌ها با تنظیمات فعلی (مثلاً پس از تغییر PASSAGE_CHARS از پنل)؛ فایل دوباره خوانده نمی‌شود."""
        with self.lock:
            if self.text:
                self._build_passages(self.text)

    def _load_synonyms(self) -> int:
        """هر خط فایل مترادف‌ها: «واژه | مترادف۱ | مترادف۲». فقط واژه‌های تک‌کلمه‌ای؛ عبارت چندکلمه‌ای نادیده گرفته می‌شود."""
        self.synonyms = {}
        try:
            raw = self._doc("synonyms", self.s.synonyms_file, encoding="utf-8-sig")
        except OSError:
            return 0
        groups = 0
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "|" not in line:
                continue
            words = []
            for part in line.split("|"):
                part = part.strip()
                toks = WORD_RE.findall(normalize(part))
                if len(toks) == 1 and len(toks[0]) >= 2:
                    words.append(toks[0])
                elif part:
                    logger.warning("مترادف «%s» چندکلمه‌ای یا نامعتبر است و نادیده گرفته شد.", part)
            words = list(dict.fromkeys(words))
            if len(words) < 2:
                continue
            groups += 1
            for w in words:
                self.synonyms[w] = frozenset(self.synonyms.get(w, frozenset()) | (set(words) - {w}))
        if groups:
            logger.info("مترادف‌ها: %s گروه از %s", groups, self.s.synonyms_file)
        return groups

    def _set_vocabulary(self, text: str) -> None:
        counts: Counter = Counter()
        for tok in WORD_RE.findall(normalize(text)):
            if tok in content_tokens(tok):
                counts[tok] += 1
        self.vocab = {t for t, c in counts.items() if c >= self.s.relevance_min_count}
        if self.s.vocab_dump_file:
            try:
                Path(self.s.vocab_dump_file).write_text("\n".join(sorted(self.vocab)), encoding="utf-8")
            except OSError as exc:
                logger.warning("ذخیره واژگان انجام نشد: %s", exc)

    # ── فیلتر نامرتبط (بدون مدل) ──
    def reload_irrelevant(self) -> int:
        """پایگاه بی‌ربط را از SQLite می‌خواند (بار اول با فهرست پیش‌فرض پر می‌شود) و الگوی تطبیق را می‌سازد."""
        self.store.irrelevant_seed([(p, phrase_compact(p)) for p in IRRELEVANT_DEFAULT_PHRASES])
        keys = sorted({phrase_key(r["phrase"]).strip(IRRELEVANT_SEPARATORS) for r in self.store.irrelevant_list()} - {""}, key=len, reverse=True)
        pattern = None
        if keys:
            # فاصلهٔ بین کلمه‌های هر عبارت اختیاری است؛ «دمت گرم» با «دمت‌گرم» و «دمتگرم» هم تطبیق می‌خورد
            body = "|".join(" ?".join(re.escape(w) for w in k.split(" ")) for k in keys)
            pattern = re.compile(rf"^(?:(?:{body})[{re.escape(IRRELEVANT_SEPARATORS)}]*)+$", re.I)
        with self.lock:
            self._irrelevant_re = pattern
        return len(keys)

    def irrelevant_reason(self, text: str) -> str:
        """دلیل بی‌ربط‌بودن (یا رشتهٔ خالی): پیام خیلی کوتاه، فقط علامت، یا فقط عبارت‌های پایگاه بی‌ربط."""
        if len(text) < 4 and not re.search(r"\d", text):  # پیام دارای عدد، مثل 401، کوتاه حساب نمی‌شود
            return "پیام خیلی کوتاه است"
        norm = phrase_key(text)
        if IRRELEVANT_PUNCT_RE.search(norm):
            return "فقط علامت یا ایموجی است"
        pattern = self._irrelevant_re
        if pattern is not None and len(norm) <= IRRELEVANT_MAX_CHARS and pattern.search(norm):
            return "فقط از واژه/جمله‌های سوالات نامرتبط ساخته شده است"
        return ""

    def is_irrelevant(self, text: str) -> bool:
        return bool(self.irrelevant_reason(text))

    def has_domain_signal(self, text: str) -> bool:
        norm = normalize(text)
        if re.search(r"\d|https?://|curl\b", norm):
            return True
        if looks_like_code(text):  # کد کلاینت وب‌سرویس: مشکل پیاده‌سازی است، نه موضوع نامرتبط
            return True
        if re.search(r"c#|سی ?شارپ|\.net\b|dotnet|httpclient|svcutil|\b\w+_si\b", norm):  # C# و نام متدهای SOAP (…_SI)
            return True
        for tok in WORD_RE.findall(norm):
            if any(st in SEED_WORDS or st in self.vocab for st in stems(tok)):
                return True
        return False

    def is_off_topic(self, text: str, chat_active: bool) -> bool:
        if self._off_topic_by_rules(text, chat_active):
            # پرسشی که عیناً با یک پرسش متداول (مستندات یا مدیریتی) تطبیق دارد بی‌ربط نیست؛
            # وگرنه FAQ تعریف‌شده با واژه‌های عمومی (مثل «کمک نیاز دارم») هرگز به مرحلهٔ FAQ نمی‌رسید
            return not (self.s.faq_direct and self.match_faq(text)[0] == "direct")
        return False

    def _off_topic_by_rules(self, text: str, chat_active: bool) -> bool:
        if self.is_irrelevant(text):
            return True
        if is_courtesy_only(text):  # تشکر/سلامِ تنها: حتی در گفتگوی فعال بی‌ربط، بدون صدا زدن مدل
            return True
        if is_bare_phone(text):  # فقط شماره تماس، بدون پرسش: بی‌ربط و بدون صدا زدن مدل
            return True
        if self.has_domain_signal(text):
            return False
        return not chat_active

    # ── بازیابی ──
    def _query_terms(self, text: str) -> List[str]:
        terms, seen = [], set()
        tokens = index_tokens(text)
        for tok in tokens:
            for form in stems(tok):
                if form in self.idf:
                    if form not in seen:
                        seen.add(form)
                        terms.append(form)
                    break
        if self.synonyms:  # گسترش با مترادف‌ها (حداکثر ۶ واژهٔ اضافه) تا «ارور» و «پسورد» هم به بخش‌های «خطا» و «رمز» برسند
            extra = 0
            for tok in tokens:
                for form in stems(tok):
                    for syn in self.synonyms.get(form, ()):
                        for sform in stems(syn):
                            if sform in self.idf:
                                if sform not in seen and extra < 6:
                                    seen.add(sform)
                                    terms.append(sform)
                                    extra += 1
                                break
        return terms

    @staticmethod
    def _bm25_with(terms: List[str], p: Passage, idf: Dict[str, float], avgdl: float) -> float:
        score = 0.0
        norm = BM25_K1 * (1 - BM25_B + BM25_B * p.length / avgdl)
        for t in terms:
            tf = p.tf.get(t, 0)
            if tf:
                score += idf[t] * tf * (BM25_K1 + 1) / (tf + norm)
        return score

    def _bm25(self, terms: List[str], p: Passage) -> float:
        return self._bm25_with(terms, p, self.idf, self.avgdl)

    def attach_vectors(self, passages_ref: List[Passage], vectors: List[List[float]]) -> bool:
        """امبدینگ مستندات را فقط وقتی می‌پذیرد که همان فهرست پاراگراف‌های فعلی باشد (اگر وسط کار مستندات عوض شده، کنار گذاشته می‌شود)."""
        with self.lock:
            if self.passages is not passages_ref or len(vectors) != len(self.passages):
                return False
            self.pvecs = vectors
            return True

    @staticmethod
    def _vector_ranking(qvec: Optional[List[float]], passages: List[Passage], pvecs: List[List[float]]) -> List[Tuple[float, Passage]]:
        if not qvec or not pvecs or len(pvecs) != len(passages) or len(qvec) != len(pvecs[0]):
            return []
        ranked = [(cosine(qvec, v), p) for p, v in zip(passages, pvecs)]
        ranked.sort(key=lambda x: x[0], reverse=True)
        return ranked

    def select(self, text: str, faq: Optional[tuple] = None, qvec: Optional[List[float]] = None) -> Selection:
        """انتخاب بخش‌های مرتبط. هرگز کل مستندات را برنمی‌گرداند مگر مستندات ساختار «# سرویس» نداشته باشد.

        سطح اطمینان: high (چانک‌های برتر) | medium (یک چانک بیشتر و برش ملایم‌تر) | low (فقط بخش عمومی).
        faq: پرسش متداولِ نزدیک (از match_faq) که در هر سطح به متن اضافه می‌شود.
        qvec: امبدینگ پرسش (اختیاری). بدون آن یا بدون امبدینگ مستندات، رفتار دقیقاً همان BM25 قبلی است؛
              با آن، رتبه‌های BM25 و معنایی با RRF ادغام می‌شوند و سطح «متوسط» هم می‌تواند از معنا بیاید.
        """
        s = self.s
        with self.lock:  # فقط تصویری ثابت از ایندکس گرفته می‌شود؛ امتیازدهی سنگین بیرون از قفل انجام می‌شود
            if not s.chunking or not self.passages:
                return Selection(None, "کل مستندات", level="full")
            terms = self._query_terms(text)
            passages, idf, avgdl, pvecs = self.passages, self.idf, self.avgdl, self.pvecs
        ranked = sorted(((self._bm25_with(terms, p, idf, avgdl), p) for p in passages), key=lambda x: x[0], reverse=True)
        top = ranked[0][0]
        vec_ranked = self._vector_ranking(qvec, passages, pvecs)
        hybrid = bool(vec_ranked)
        vtop = vec_ranked[0][0] if hybrid else 0.0
        lexical_ok = bool(terms) and top >= s.chunk_min_score
        semantic_ok = hybrid and vtop >= s.embed_low_sim
        picked: List[Passage] = []
        if not lexical_ok and not semantic_ok:
            level = "low"
        elif lexical_ok and top >= s.chunk_high_score:
            level, k, cutoff = "high", s.chunk_top_k, s.chunk_rel_cutoff
        else:
            level, k, cutoff = "medium", s.chunk_top_k + 1, s.chunk_rel_cutoff * s.chunk_medium_factor
        semantic_extra = 0
        if level != "low":
            # بخش‌های BM25 و معرفی‌هایشان همان‌اند که قبلاً بود؛ امبدینگ فقط بخش «اضافه» می‌آورد و هیچ بخشی حذف نمی‌شود
            picked = [p for sc, p in ranked[:k] if sc >= top * cutoff] if lexical_ok else []
            bm_n = len(picked)
            chosen = {id(p) for p in picked}
            intros: List[Passage] = []
            for p in picked:  # به ترتیب رتبه؛ حداکثر intro_max «معرفی سرویس» (آدرس و نام متدها)
                if len(intros) >= s.intro_max:
                    break
                if p.service < 0 or p.intro:
                    continue
                intro = next((q for q in passages if q.service == p.service and q.intro and id(q) not in chosen), None)
                if intro is not None:
                    intros.append(intro)
                    chosen.add(id(intro))
            picked = picked + intros
            if hybrid:
                vs = {id(p): sim for sim, p in vec_ranked}
                fused = rrf_fuse([[p for sc, p in ranked if sc > 0], [p for _, p in vec_ranked]], s.rrf_k)
                floor = max(s.embed_low_sim, vtop - s.embed_gap)
                cap = max(s.embed_extra, k - bm_n)  # در حالت «فقط معنایی» همهٔ جای‌ها برای امبدینگ است
                extra: List[Passage] = []
                for p in fused:
                    if len(extra) >= cap:
                        break
                    if id(p) not in chosen and vs[id(p)] >= floor:
                        extra.append(p)
                picked = picked + extra
                semantic_extra = len(extra)
            pos = {id(p): i for i, p in enumerate(passages)}
            picked.sort(key=lambda p: pos[id(p)])
        pieces = [self.common] + [p.text for p in picked]
        if faq is not None and not any(faq[1] in piece for piece in pieces):
            pieces.append(f"پرسش متداول: {faq[0]}\nپاسخ: {faq[1]}")
        body = "\n\n".join(x for x in pieces if x)
        if level == "low":
            note = "اطمینان پایین: فقط بخش عمومی" + (" + پرسش متداول" if faq is not None else "")
        else:
            titles = "، ".join(dict.fromkeys(p.title for p in picked))
            note = ("چانک: " if level == "high" else "چانک (اطمینان متوسط): ") + titles
            if hybrid:
                note += " · معنایی"
        if semantic_extra:
            note += " · معنایی"
        return Selection(body, note, ranked, picked, level, semantic_extra)

    def fallback_excerpt(self, sel: Optional[Selection], faq: Optional[tuple] = None, max_chars: int = 1500) -> str:
        """وقتی مدل در دسترس نیست: نزدیک‌ترین بخش مستندات (یا پاسخ FAQ نزدیک) برای نمایش مستقیم به کاربر؛ خالی یعنی چیزی مطمئن نیست."""
        if faq is not None:
            return str(faq[1])[:max_chars]
        if sel is None:
            return ""
        for score, p in sel.ranked[:3]:
            if score < self.s.chunk_min_score:
                break
            text = p.text.split("\nپاسخ: ", 1)[1] if p.service < 0 and "\nپاسخ: " in p.text else p.text
            if len(text) > max_chars:
                cut = text.rfind("\n", 0, max_chars)
                text = text[: cut if cut > max_chars // 2 else max_chars].rstrip() + "…"
            return text
        return ""

    def full_prompt(self) -> str:
        """فقط برای مستندات بدون ساختار «# سرویس» (بازیابی ممکن نیست)."""
        with self.lock:
            if self._full_prompt is None:
                self._full_prompt = build_system_prompt(self.text + self.admin_block, self.credentials)
            return self._full_prompt

    def prompt_for(self, text: str, faq_mode: Optional[str] = None, faq: Optional[tuple] = None, sel: Optional[Selection] = None) -> Tuple[str, str]:
        """(پرامپت سیستم، توضیح برای ثبت در لاگ)."""
        sel = sel or self.select(text, faq if faq_mode in ("direct", "context") else None)
        if sel.text is None:
            return self.full_prompt(), "کل مستندات"
        return build_system_prompt(sel.text, self.credentials), sel.note

    # ── پرسش‌های متداول ──
    # ── نگاشت فعل‌های محاوره‌ای (قابل‌مدیریت از پنل؛ پیش‌فرض در util.COLLOQUIAL_SYNONYMS) ──
    COLLOQUIAL_META_KEY = "faq:colloquial"

    def _ftok(self, text: str) -> Set[str]:
        return faq_tokens(text, self.colloquial)

    def colloquial_load(self) -> Dict[str, str]:
        """نگاشت مؤثر: بازنویسی ادمین (meta) اگر معتبر باشد، وگرنه پیش‌فرض کد."""
        try:
            raw = self.store.meta_get(self.COLLOQUIAL_META_KEY)
            if raw:
                return validate_colloquial(json.loads(raw))
        except (ValueError, TypeError, sqlite3.Error) as exc:
            logger.warning("نگاشت محاوره‌ایِ ذخیره‌شده نامعتبر است؛ پیش‌فرض استفاده شد: %s", exc)
        return dict(COLLOQUIAL_SYNONYMS)

    def colloquial_info(self) -> Dict[str, Any]:
        raw = self.store.meta_get(self.COLLOQUIAL_META_KEY)
        return {"pairs": dict(self.colloquial), "defaults": dict(COLLOQUIAL_SYNONYMS), "custom": bool(raw)}

    def reload_faqs(self, text: Optional[str] = None) -> None:
        """پرسش‌های داخل پایگاه دانش + FAQهای مدیریتی (SQLite) + عبارت‌های مشابه."""
        with self.lock:
            self.colloquial = self.colloquial_load()
            text = text if text is not None else self.text
            faqs: List[tuple] = []
            kb_faqs: List[Dict[str, str]] = []
            for question, body in parse_kb_faqs(text):
                toks = self._ftok(question) - QUESTION_WORDS
                if toks and body:
                    faqs.append((question, body, toks))
                    kb_faqs.append({"question": question, "answer": body})
            admin = self.store.faq_list()
            block = []
            self.admin_entries = []
            for item in admin:
                self.admin_entries.append((item["question"], item["answer"], [str(a) for a in item["aliases"] if str(a).strip()]))
                for variant in [item["question"]] + [a for a in item["aliases"] if str(a).strip()]:
                    toks = self._ftok(str(variant)) - QUESTION_WORDS
                    if toks:
                        faqs.append((item["question"], item["answer"], toks))
                block.append(f"پرسش متداول: {item['question']}\nپاسخ: {item['answer']}")
            # admin_block فقط برای مستنداتِ بدون ساختار سرویس (مسیر «کل مستندات») استفاده می‌شود؛ در حالت عادی فقط FAQ مرتبط از ایندکس می‌آید
            self.admin_block = ("\n\n===== پرسش‌های متداول تأییدشده (مدیریتی) =====\n" + "\n".join(block)) if block else ""
            self.faqs = faqs
            self._index()
            self.kb_faqs = kb_faqs
            self._load_aliases()
            self._full_prompt = None

    def _load_aliases(self) -> int:
        """هر خط faq_aliases.txt: «کلیدی از متن پرسش | عبارت ۱ | عبارت ۲ …»."""
        try:
            raw = self._doc("faq_aliases", self.s.faq_aliases_file)
        except OSError:
            return 0
        base = list(self.faqs)
        added = 0
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "|" not in line:
                continue
            key, *phrases = [part.strip() for part in line.split("|")]
            owners = list({f[0]: f for f in base if normalize(key) in normalize(f[0])}.values())  # یکتا بر اساس خود پرسش
            if len(owners) != 1:
                logger.warning("کلید «%s» در فایل عبارت‌های مشابه با %s پرسش متداول تطبیق کرد (باید دقیقاً یکی باشد).", key, len(owners))
                continue
            for phrase in phrases:
                toks = self._ftok(phrase) - QUESTION_WORDS
                if toks:
                    self.faqs.append((owners[0][0], owners[0][1], toks))
                    added += 1
        return added

    def _faq_scores(self, text: str, faqs: list) -> list:
        """برای هر FAQ: (پوشش پیام، پوشش FAQ)، تعداد واژه‌های مشترک، و خود FAQ؛ نزولی.

        کدهای عددی (مثل 401 و 9999) معیار تشخیص‌اند: FAQی که کد دیگری دارد کنار گذاشته می‌شود و کد مشترک به تطابق می‌افزاید.
        """
        mt = [t for t in self._ftok(text) if t not in QUESTION_WORDS]
        msg_codes = _error_codes(text)
        if not mt and not msg_codes:
            return []
        m_sets = [set(stems(t)) for t in mt]
        out = []
        for faq in faqs:
            faq_codes = _error_codes(faq[0])
            if msg_codes and faq_codes and not (msg_codes & faq_codes):
                continue
            f_sets = _stem_sets(frozenset(faq[2]))  # ریشهٔ واژه‌های FAQ یک‌بار محاسبه و نگه داشته می‌شود
            if not f_sets or not mt:
                continue
            covered = sum(1 for ms in m_sets if any(ms & fs for fs in f_sets))
            matched = sum(1 for fs in f_sets if any(ms & fs for ms in m_sets))
            if msg_codes & faq_codes:
                matched += 1
            faq_cov = min(1.0, matched / len(f_sets))
            out.append(((covered / len(mt), faq_cov), matched, faq))
        out.sort(key=lambda x: x[0], reverse=True)
        return out

    def _ranked_faqs(self, text: str) -> list:
        """FAQها بر اساس «پرسش فهم‌شده» و متن کامل؛ برای هر FAQ بهترین خوانش نگه داشته می‌شود."""
        with self.lock:
            faqs = list(self.faqs)
        if not faqs:
            return []
        core = understand_query(text)
        scores = self._faq_scores(core, faqs)
        if core.strip() != (text or "").strip():
            best = {id(f): (k, m, f) for k, m, f in scores}
            for k, m, f in self._faq_scores(text, faqs):
                if id(f) not in best or k > best[id(f)][0]:
                    best[id(f)] = (k, m, f)
            scores = sorted(best.values(), key=lambda x: x[0], reverse=True)
        return scores

    def match_faq(self, text: str) -> Tuple[Optional[str], Optional[tuple], Dict[str, float]]:
        """(\"direct\"|\"context\"|None، FAQ، جزئیات). direct: پرسش به همان FAQ نزدیک است؛ context: تا حدی نزدیک.
        ترتیب نامزدها با پوشش پیام است، پس چند نامزد بالا بررسی می‌شوند: FAQی که پوشش پیامش کمی کمتر ولی پوشش خودش
        بالاست، با یک FAQ عمومی‌تر که اولی شده کنار گذاشته نمی‌شود. اول FAQ مستقیم، بعد FAQ تا حدی نزدیک."""
        ranked = self._ranked_faqs(text)
        if not ranked:
            return None, None, {}
        def detail_of(msg_cov: float, faq_cov: float, matched: int) -> Dict[str, float]:
            return {"message_coverage": round(msg_cov, 2), "faq_coverage": round(faq_cov, 2), "matched_words": matched}
        # پوشش خود FAQ و سازگاری کد خطا معیار اصلی‌اند؛ پوشش پیام فقط حداقل ربط را می‌سنجد (پیام بلند واژهٔ اضافه دارد)
        direct_min_cov = self.s.faq_direct_min_message_coverage
        for mode, ok in (("direct", lambda mc, fc, m: fc >= 0.75 and m >= 2 and mc >= direct_min_cov),
                         ("context", lambda mc, fc, m: fc >= 0.5 and m >= 2 and mc >= 0.1)):
            for (msg_cov, faq_cov), matched, faq in ranked[:FAQ_CANDIDATES]:
                if ok(msg_cov, faq_cov, matched):
                    return mode, faq, detail_of(msg_cov, faq_cov, matched)
        (msg_cov, faq_cov), matched, _best = ranked[0]
        return None, None, detail_of(msg_cov, faq_cov, matched)

    def match_faqs_multi(self, text: str) -> Tuple[Optional[str], list, Dict[str, float]]:
        """اگر پرسش به دو FAQ متفاوت نزدیک باشد، هر دو با هم برگردانده می‌شوند (حداکثر دو تا)."""
        mode, best, detail = self.match_faq(text)
        if mode != "direct" or best is None:
            return mode, ([best] if best else []), detail
        if detail.get("message_coverage", 0) >= 0.9:  # پرسش تقریباً همان FAQ است: پاسخ تک‌موضوعی
            return mode, [best], detail
        picks = [best]
        for (msg_cov, faq_cov), matched, faq in self._ranked_faqs(text)[1:]:
            if faq[0] == best[0] or faq[1] == best[1]:
                continue
            if faq_cov >= 0.75 and matched >= 2 and msg_cov >= self.s.faq_direct_min_message_coverage:
                picks.append(faq)
                break
        return mode, picks, detail


FAQ_CANDIDATES = 5  # چند نامزد بالای رتبه‌بندی FAQ برای تطبیق مستقیم یا تا حدی بررسی شوند

_CRED_PAIR_RE = re.compile(
    r"\b(?:user|username|pass|password|pwd|srvpass|pub|otpcode|password_otpcode|passwordotpcode|internalservicepass|token|authorization|header-client)\w*\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_CORE_TERM_RE = re.compile(
    r"خطا|ارور|error|احراز|هویت|basic|auth|هدر|header|بادی|body|یوزر|رمز|توکن|کد ملی|شناسه|انتقال|ثبت|استعلام|سرویس|\d{3,4}|[?؟]|چرا|چطور|چگونه|چیست|کجا|آیا|دریافت|بفرست",
    re.IGNORECASE,
)
_SENT_SPLIT_RE = re.compile(r"[\n.!؟?؛;]+")


@lru_cache(maxsize=4096)
def _stem_sets(tokens: frozenset) -> tuple:
    """مجموعهٔ ریشه‌های هر واژه (تابع خالص است و نتیجه‌اش برای همان واژه‌ها ثابت؛ پس کش امن است)."""
    return tuple(frozenset(stems(t)) for t in tokens)


@lru_cache(maxsize=4096)
def _error_codes(text: str) -> frozenset:
    """کدهای سه یا چهاررقمی (مثل 401، 9999) با ارقام لاتین و فارسی."""
    return frozenset(re.findall(r"(?<!\d)\d{3,4}(?!\d)", (text or "").translate(_DIGIT_MAP)))


def understand_query(text: str) -> str:
    """پرسش اصلیِ کاربر را از پیام بلند جدا می‌کند: زوج‌های یوزر/رمز و سلام و جمله‌های بی‌ربط حذف می‌شوند.

    پیام کوتاه همان‌طور برمی‌گردد. در پیام بلند، جمله‌هایی نگه داشته می‌شوند که واژهٔ موضوعی، کد خطا یا پرسش دارند.
    """
    raw = (text or "").strip()
    if len(raw) < 120:
        return raw
    cleaned = re.sub(r"\s+", " ", _CRED_PAIR_RE.sub(" ", raw)).strip()
    segments = [s.strip() for s in _SENT_SPLIT_RE.split(cleaned) if s.strip()]
    kept = [s for s in segments if _CORE_TERM_RE.search(s)]
    core = " ".join(kept) if kept else cleaned
    return core[:400]


_INDEX_HEAD_RE = re.compile(r"^##\s+.*فهرست.*سرویس")  # «## فهرست وب\u200cسرویس\u200cها» در بخش عمومی
_ZWNJ = "\u200c"


def norm_service_name(name: str) -> str:
    """نام سرویس برای مقایسه: بدون پرانتز (نوع/متد)، بدون نیم‌فاصله، با حروف یکدست."""
    s = re.sub(r"\([^)]*\)", " ", name).replace(_ZWNJ, "").replace("ي", "ی").replace("ك", "ک")
    return re.sub(r"\s+", " ", s).strip()


def same_service(a: str, b: str) -> bool:
    """دو نام یک سرویس‌اند؟ برابر باشند، یا یکی با یک کلمهٔ کامل شروع شده باشد («ثبت اسناد» و «ثبت اسناد تجارت داخلی»)."""
    na, nb = norm_service_name(a), norm_service_name(b)
    if not na or not nb:
        return False
    return na == nb or na.startswith(nb + " ") or nb.startswith(na + " ")


def index_table_bounds(lines: List[str]) -> Optional[Tuple[int, int]]:
    """(اندیس تیتر «## فهرست وب‌سرویس‌ها»، اندیس آخرین ردیف جدولش)؛ اگر چنین بخشی یا جدولی نباشد None."""
    head = next((i for i, ln in enumerate(lines) if _INDEX_HEAD_RE.match(ln)), None)
    if head is None:
        return None
    last = None
    for j in range(head + 1, len(lines)):
        if lines[j].startswith("#"):
            break
        if lines[j].lstrip().startswith("|"):
            last = j
    return None if last is None else (head, last)


def indexed_service_names(lines: List[str]) -> List[str]:
    """نام سرویس‌هایی که در ستون اول جدول فهرست آمده‌اند (سربرگ و خط جداکننده کنار گذاشته می‌شوند)."""
    bounds = index_table_bounds(lines)
    if bounds is None:
        return []
    head, last = bounds
    rows = [ln for ln in lines[head + 1:last + 1] if ln.lstrip().startswith("|")][2:]
    names = []
    for row in rows:
        first = row.strip().strip("|").split("|")[0].strip()
        if first:
            names.append(first)
    return names


def validate_knowledge_text(text: str) -> Dict[str, object]:
    """بررسی ساختار پیش از ذخیره: تعداد سرویس‌ها و پرسش‌ها، حجم تقریبی و هشدارها."""
    warnings: List[str] = []
    errors: List[str] = []
    if (CRED_START in text) != (CRED_END in text) or (CRED_START in text and text.index(CRED_START) > text.index(CRED_END)):
        errors.append("بلوک اطلاعات دسترسی عمومی ناقص است: مارکر شروع و پایان (PUBLIC_CREDENTIALS_START/END) باید هر دو باشند.")
        text = text.replace(CRED_START, "").replace(CRED_END, "")
    text, _creds = split_credentials(text)
    clean = re.sub(r"\n{2,}", "\n", text.replace("\r\n", "\n")).strip()
    if not clean:
        errors.append("متن خالی است.")
    starts = [m.start() for m in SERVICE_HEADING_RE.finditer(clean)]
    if len(starts) < 2 and clean:
        warnings.append("کمتر از دو تیتر «# سرویس …» دارد؛ بازیابی بخش‌به‌بخش غیرفعال می‌شود و همیشه کل مستندات به مدل می‌رود.")
    titles = [clean[s:].split("\n", 1)[0] for s in starts]
    for dup in sorted({t for t in titles if titles.count(t) > 1}):
        warnings.append(f"تیتر سرویس تکراری: {dup}")
    lines = clean.split("\n")
    names = [n for n in (t[len("# سرویس"):].strip() for t in titles) if n != SUPPLEMENT_TITLE]
    if index_table_bounds(lines):
        indexed = indexed_service_names(lines)
        missing = [n for n in names if not any(same_service(n, x) for x in indexed)]
        if missing:
            warnings.append("ردیف این سرویس‌ها در جدول «## فهرست وب\u200cسرویس\u200cها» نیست و پرسش «همه‌ی سرویس‌ها» آن‌ها را نشان نمی‌دهد: " + "، ".join(missing))
    faq_count = 0
    for i, line in enumerate(lines):
        if line.startswith("پرسش متداول:"):
            if i + 1 < len(lines) and lines[i + 1].startswith("پاسخ:"):
                faq_count += 1
            else:
                warnings.append(f"پرسش متداول بدون خط «پاسخ:» بلافاصله بعد از آن: {line[:60]}")
    if re.search(r"\n[ \t]*\n[ \t]*پاسخ:", text):
        warnings.append("بین «پرسش متداول» و «پاسخ» خط خالی هست؛ این قالب شناخته نمی‌شود.")
    common_len = starts[0] if starts else len(clean)
    if common_len > 12000:
        warnings.append("بخش عمومی (قبل از اولین سرویس) خیلی بزرگ است و همیشه به مدل می‌رود.")
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "chars": len(clean),
        "services": len(starts),
        "faqs": faq_count,
        "common_chars": common_len,
        "est_tokens_full": estimate_tokens(len(clean)),
    }
