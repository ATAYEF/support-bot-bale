"""قواعد خروجی مدل: کارشناس در پنل می‌نویسد مدل چه چیزی را همیشه رعایت کند یا هرگز نگوید.

هر قاعده دو بخش دارد:
- متن قاعده: به‌عنوان دستور در پرامپت مدل می‌آید (کمک به مدل).
- عبارت ممنوع (اختیاری): اگر پاسخ مدل شامل آن باشد، جمله‌ای که آن را دارد پیش از ارسال به کاربر حذف می‌شود.
  این حذف تضمین‌شده است؛ دستور در پرامپت به‌تنهایی کافی نیست.

کش پاسخ‌ها با هر تغییر قاعده پاک می‌شود تا پاسخ قدیمیِ حاوی عبارت ممنوع دوباره داده نشود.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Tuple

import math
from typing import Callable, Optional, Set, Tuple

from .util import content_tokens, normalize, stems

META_KEY = "output:rules"
LIMIT = 50
TEXT_MAX = 400
FORBID_MAX = 200
_SPLIT_RE = re.compile(r"(?<=[.!؟?؛;\n])")  # جمله‌ها (با جداکننده) و خط‌های فهرست
_PUNCT_RE = re.compile(r"[\W_]+")
ANSWER_MAX = 1500
UNKNOWN_METHOD = "@unknown_method"  # شرط خاص: نام متدی در پرسش که در مستندات نیست
UNKNOWN_TERM = "@unknown_term"      # شرط خاص: واژهٔ اصلی پرسش که هیچ‌جای مستندات نیامده (مثلاً «بارنامه»)
# واژه‌های پرسشی و عمومی که موضوع نیستند؛ اگر فقط همین‌ها در پرسش باشد، «ناشناخته» حساب نمی‌شود
_GENERIC_TERMS = {normalize(w) for w in [
    # موضوع نیستند: واژه‌های پرسشی، فعل‌های کمکی و عبارت‌های درخواست
    "جزئیات", "جزیئات", "اطلاعات", "کجاست", "کجا", "چیست", "چطور", "چگونه", "نحوه", "روش", "مراحل",
    "استعلام", "سرویس", "مستندات", "پارامتر", "پارامترها", "توضیح", "توضیحات", "بگو", "بگویید", "لطفا",
    "نام", "متد", "خروجی", "ورودی", "مثال", "نمونه", "کد",
    "چقدر", "کدام", "کدامند", "کی", "آیا", "چرا", "چند", "بیشتر", "کمتر", "هست", "است", "باشد",
    "میشود", "شود", "میشوند", "شوند", "کنم", "کنیم", "کنید", "بدهم", "بدهید", "بگیرم", "بگیرید",
    "دارد", "دارم", "داریم", "داشته", "میکنم", "میکنیم", "میکنید", "میکند", "کنند", "میکنند",
]}
# پیام‌هایی که با این کلمات شروع شوند ادامهٔ گفتگوی قبلی‌اند و شرط موضوع روی‌شان اعمال نمی‌شود
_FOLLOWUP_STARTS = {normalize(w) for w in ["و", "ولی", "اما", "ضمناً", "همچنین", "پس"]}
UNKNOWN_RATIO = 0.5  # حداقل نسبت واژه‌های ناشناخته به واژه‌های اصلی پرسش تا شرط برقرار شود
# واژه‌های فنی عمومی که نام متد نیستند (بی‌حساسیت به بزرگی حروف)
_GENERIC_TOKENS = {"http", "https", "tls", "ssl", "xml", "json", "rest", "soap", "api", "url", "html", "csv", "utf", "oauth", "wsdl", "xsd", "uuid", "guid", "linux", "windows"}
_IDENT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{4,}")
MATCH_RATIO = 0.75  # عبارت ممنوع وقتی تطبیق می‌شود که این نسبت از واژه‌های معنادارش (با مترادف و ریشه) در جمله باشد


_HARAKAT_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")  # اعراب و کشیده (ـ)


def _key(text: str) -> str:
    """کلید مقایسه: بدون اعراب، کشیده، علامت نگارشی، فاصله و نیم‌فاصله؛ «ی/ي» و رقم‌های فارسی یکی‌اند."""
    return " ".join(_PUNCT_RE.sub(" ", normalize(_HARAKAT_RE.sub("", text or ""))).split())


# چند عبارت ممنوع را می‌شود در یک قاعده با این جداکننده‌ها نوشت؛ هر عبارت جدا تطبیق داده می‌شود
_PHRASE_SPLIT_RE = re.compile(r"[،,;؛|\n]+")

# مترادف‌های پیش‌فرض واژگان پشتیبانی و تماس؛ با فایل مترادف‌های پایگاه دانش ترکیب می‌شوند
_DEFAULT_GROUPS = [
    {"پشتیبان", "پشتیبانی", "پشتیبانان", "کارشناس", "کارشناسان"},
    {"تماس", "ارتباط", "مکالمه"},
]
_DEFAULT_OF = {w: frozenset(g) for g in _DEFAULT_GROUPS for w in g}


def method_names(text: str) -> List[str]:
    """نام‌هایی شبیه متد در متن: یا زیرخط دارند، یا حرف بزرگ میانی (CamelCase) و نام عمومی فنی نیستند."""
    out: List[str] = []
    for tok in _IDENT_RE.findall(text or ""):
        if tok.lower() in _GENERIC_TOKENS:
            continue
        if "_" in tok or any(c.isupper() for c in tok[1:]):
            if tok not in out:
                out.append(tok)
    return out


def _phrases(forbid: str) -> List[str]:
    return [p.strip() for p in _PHRASE_SPLIT_RE.split(forbid or "") if _key(p)]


def _canonical(word: str, syn: dict) -> str:
    """کوچک‌ترین عضو گروه مترادف (از فایل پایگاه دانش یا پیش‌فرض)؛ اگر گروهی نداشت، خود واژه."""
    group = syn.get(word) or _DEFAULT_OF.get(word)
    return min({word} | set(group)) if group else word


def _concept(word: str, syn: dict, colloq: dict) -> Set[str]:
    """مفهوم یک واژه: فعل محاوره‌ای → واژهٔ اصلی؛ هر ریشهٔ آن به عضو اصلی گروه مترادف می‌رود و ریشه‌یابی می‌شود."""
    base = colloq.get(word, word)
    out: Set[str] = set()
    for root in set(stems(base)) | {base}:
        out |= set(stems(_canonical(root, syn)))
    return out


def _forbid_concepts(forbid: str, syn: dict, colloq: dict) -> List[Set[str]]:
    return [_concept(t, syn, colloq) for t in sorted(content_tokens(forbid))]


def _is_match(part: str, exact: str, concepts: List[Set[str]], syn: dict, colloq: dict) -> bool:
    if exact and exact in _key(part):
        return True
    if not concepts:
        return False
    sentence = [_concept(t, syn, colloq) for t in content_tokens(part)]
    if not sentence:
        return False
    matched = sum(1 for c in concepts if any(c & s for s in sentence))
    need = max(1, math.ceil(MATCH_RATIO * len(concepts)))
    return matched >= need and matched >= min(2, len(concepts))


class OutputRules:
    def __init__(self, store: Any, lookup: Callable[[], Tuple[dict, dict]] | None = None):
        self.store = store
        # مترادف‌های پایگاه دانش (فایل مترادف‌ها) و نگاشت فعل‌های محاوره‌ای؛ همان منابع تطبیق FAQ
        self._lookup = lookup or (lambda: ({}, {}))

    def _load(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.store.meta_get(META_KEY) or "[]")
        except (ValueError, TypeError):
            return []
        return data if isinstance(data, list) else []

    def _save(self, rules: List[Dict[str, Any]]) -> None:
        self.store.meta_set(META_KEY, json.dumps(rules, ensure_ascii=False))
        self.store.am_prune(time.time())  # پاسخ‌های حافظه‌شده ممکن است عبارت ممنوع داشته باشند

    def list(self) -> List[Dict[str, Any]]:
        return sorted(self._load(), key=lambda r: -int(r.get("id", 0)))

    def add(self, text: str, forbid: str = "", when: str = "", answer: str = "") -> Dict[str, Any]:
        t = " ".join(str(text or "").split())[:TEXT_MAX]
        f = " ".join(str(forbid or "").split())[:FORBID_MAX]
        w = " ".join(str(when or "").split())[:FORBID_MAX]
        a = str(answer or "").strip()[:ANSWER_MAX]
        if not _key(t):
            raise ValueError("متن قاعده را بنویسید.")
        if bool(w) != bool(a):
            raise ValueError("برای پاسخ ثابت، هم «شرط پرسش» و هم «پاسخ» لازم است.")
        if w and w not in (UNKNOWN_METHOD, UNKNOWN_TERM) and not any(_key(p) for p in _phrases(w)):
            raise ValueError("شرط پرسش خالی است.")
        rules = self._load()
        if len(rules) >= LIMIT:
            raise ValueError(f"حداکثر {LIMIT} قاعده مجاز است.")
        rid = max([int(r.get("id", 0)) for r in rules] + [0]) + 1
        rule = {"id": rid, "text": t, "forbid": f, "when": w, "answer": a, "ts": time.time()}
        rules.append(rule)
        self._save(rules)
        return rule

    def remove(self, rid: int) -> bool:
        rules = self._load()
        kept = [r for r in rules if int(r.get("id", 0)) != int(rid)]
        if len(kept) == len(rules):
            return False
        self._save(kept)
        return True

    def _docs_index(self, docs: str, syn: dict, colloq: dict) -> Tuple[Set[str], Set[str]]:
        """(مفاهیم ریشه‌ای همهٔ واژه‌های مستندات، خود واژه‌های مستندات). برای هر متن یکتا یک بار و کش می‌شود."""
        key = (hash(docs), len(syn), len(colloq))
        cached = getattr(self, "_docs_cache", None)
        if cached and cached[0] == key:
            return cached[1], cached[2]
        words = set(content_tokens(docs or ""))
        concepts: Set[str] = set()
        for w in words:
            concepts |= _concept(w, syn, colloq)
        self._docs_cache = (key, concepts, words)
        return concepts, words

    @staticmethod
    def _joined_from_known(term: str, words: Set[str]) -> bool:
        """«اسنادتجارت» = «اسناد» + «تجارت»؛ اگر دو نیمه هر دو در مستندات باشند، واژه شناخته است (خطای فاصله در تایپ)."""
        for i in range(3, len(term) - 2):
            if term[:i] in words and term[i:] in words:
                return True
        return False

    def unknown_terms(self, question: str, docs: str, syn: dict, colloq: dict) -> List[str]:
        """واژه‌های اصلی پرسش که در مستندات نیامده‌اند، مرتب از مهم‌ترین (بلندترین).
        برای برقراری شرط، باید دست‌کم UNKNOWN_RATIO از واژه‌های اصلی ناشناخته باشند.
        پیام‌های ادامه‌ای (با «و»، «ولی» و …) و مستندات خالی بررسی نمی‌شوند."""
        norm = normalize(question or "")
        words_raw = norm.split()
        if not words_raw or words_raw[0].strip(".،,؟?!") in _FOLLOWUP_STARTS:
            return []
        concepts, doc_words = self._docs_index(docs, syn, colloq)
        if not concepts:
            return []
        meaningful = [t for t in content_tokens(question) if t not in _GENERIC_TERMS]
        if not meaningful:
            return []
        unknown = [t for t in meaningful
                   if not (_concept(t, syn, colloq) & concepts) and not self._joined_from_known(t, doc_words)]
        if not unknown or len(unknown) / len(meaningful) < UNKNOWN_RATIO:
            return []
        return sorted(set(unknown), key=lambda t: (-len(t), t))

    def match_direct(self, question: str, docs: str = "") -> Optional[Tuple[Dict[str, Any], str]]:
        """اگر پرسش شرط یک قاعدهٔ پاسخ ثابت را داشته باشد، (قاعده، متن پاسخ) را برمی‌گرداند؛ وگرنه None.
        شرط «@unknown_method»: نام متدی در پرسش که در مستندات نیست؛ جای {name} در پاسخ همان نام می‌شود."""
        rules = [r for r in self._load() if r.get("when") and r.get("answer")]
        if not rules or not question:
            return None
        syn, colloq = self._lookup()
        docs_low = (docs or "").lower()
        for r in rules:
            when = r["when"]
            if when == UNKNOWN_METHOD:
                unknown = [n for n in method_names(question) if n.lower() not in docs_low]
                if unknown:
                    return r, r["answer"].replace("{name}", unknown[0])
                continue
            if when == UNKNOWN_TERM:
                unknown = self.unknown_terms(question, docs, syn, colloq)
                if unknown:
                    return r, r["answer"].replace("{name}", unknown[0])
                continue
            for phrase in _phrases(when):
                if _is_match(question, _key(phrase), _forbid_concepts(phrase, syn, colloq), syn, colloq):
                    return r, r["answer"].replace("{name}", phrase)
        return None

    def prompt_block(self) -> str:
        """بخش پرامپت مدل؛ اگر قاعده‌ای نباشد رشتهٔ خالی."""
        rules = self._load()
        if not rules:
            return ""
        lines = ["قواعد خروجی (از کارشناس؛ همیشه رعایت شوند):"]
        for r in rules:
            line = f"- {r.get('text', '')}"
            if r.get("forbid"):
                line += f" (هرگز این را نگو: «{r['forbid']}»)"
            lines.append(line)
        return "\n".join(lines)

    def clean(self, text: str) -> Tuple[str, int]:
        """جمله‌ها و خط‌های حاوی عبارت ممنوع را حذف می‌کند؛ برمی‌گرداند (متن تمیز، تعداد حذف‌شده).
        تطبیق دو مرحله دارد: اول عین عبارت (بی‌اعراب و علامت)، سپس تطبیق مفهومی: واژه‌های معنادار عبارت ممنوع
        با مترادف‌ها و ریشه‌یابی (مثلاً «ارتباط بگیرید» به‌جای «تماس بگیرید») در جمله پیدا شوند."""
        phrases = [p for r in self._load() for p in _phrases(r.get("forbid", ""))]
        if not phrases or not text:
            return text, 0
        syn, colloq = self._lookup()
        targets = [(_key(p), _forbid_concepts(p, syn, colloq)) for p in phrases]
        kept: List[str] = []
        removed = 0
        for part in _SPLIT_RE.split(text):
            if not part:
                continue
            if any(_is_match(part, exact, concepts, syn, colloq) for exact, concepts in targets):
                removed += 1
                continue
            kept.append(part)
        if not removed:
            return text, 0
        # خط‌های فهرست که بعد از حذف خالی مانده‌اند (فقط علامت یا شماره) هم کنار می‌روند
        out_lines = [ln for ln in "".join(kept).split("\n") if _key(ln) or not ln.strip()]
        return "\n".join(out_lines).strip(), removed
