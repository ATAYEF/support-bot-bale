"""بازیابی معنایی (هیبرید با BM25): امبدینگ AvalAI، کش در جدول meta و ادغام رتبه‌ها.

- امبدینگ مستندات یک بار محاسبه و با کلید «متن + مدل» ذخیره می‌شود؛ با تغییر متن دوباره محاسبه می‌شود.
- امبدینگ پرسش‌ها هم کش می‌شود، پس پرسش تکراری هزینه و تأخیر ندارد.
- خطای سرویس، timeout یا کمبود داده یعنی بازگشت به BM25؛ پاسخ ربات هرگز به این سرویس وابسته نیست.
- اگر یک دسته با کد ۴۰۰ رد شود، ورودی‌ها تک‌تک امتحان می‌شوند تا ورودی مشکل‌دار جدا شود.
- allow_network=False فقط از کش می‌خواند و هیچ درخواستی نمی‌فرستد.
(فقط به requests وابسته است.)
"""

from __future__ import annotations

import array
import base64
import hashlib
import json
import logging
import math
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

logger = logging.getLogger("support-bot.embeddings")

PASSAGE_META = "emb:passages"
QUERY_PREFIX = "emb:q:"
QUERY_CACHE_MAX = 2000  # بیشترین بردار پرسش در کش دیتابیس؛ قدیمی‌ترها حذف می‌شوند
QUERY_PRUNE_EVERY = 50   # هر این تعداد ذخیره، کش بررسی و در صورت لزوم کم می‌شود
BATCH = 16              # حداکثر متن در هر درخواست (کوچک‌تر = خطای جزئی کمتر کل دسته را خراب می‌کند)
MAX_QUERY_CHARS = 800   # پرسش‌های خیلی بلند برش داده می‌شوند تا از حد توکن مدل بیرون نروند
MAX_PASSAGE_CHARS = 1500
MEM_LIMIT = 512         # کش کوچک در حافظه برای پرسش‌های اخیر
PASSAGE_RETRIES = 3      # تلاش مجدد برای امبدینگ مستندات (خطای ۴۲۹، ۵xx، قطع شبکه) با فاصلهٔ افزایشی
WARM_RETRIES = 2         # تلاش مجدد برای آماده‌سازی پرسش‌های آزمون (پشت صحنه)
RETRY_BASE_SECONDS = 2.0 # ۲ ثانیه، ۴ ثانیه، ۸ ثانیه …
RETRY_MAX_SECONDS = 20.0 # سقف هر فاصله، حتی اگر Retry-After بزرگ‌تر باشد
PASSAGE_TIMEOUT = 30.0  # محاسبهٔ امبدینگ مستندات در پس‌زمینه؛ مهلت بیشتر
WARM_TIMEOUT = 30.0     # آماده‌سازی گروهی پرسش‌های آزمون


def _digest(text: str, model: str) -> str:
    return hashlib.sha1(f"{model}\n{text}".encode("utf-8")).hexdigest()


def _prepare(text: str, limit: int) -> str:
    return " ".join(str(text).split())[:limit]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def rrf_fuse(rankings: List[List[Any]], k: int = 60) -> List[Any]:
    """ادغام چند فهرست رتبه‌بندی‌شده با Reciprocal Rank Fusion. آیتم‌ها با هویت شیء یکتا می‌شوند."""
    score: Dict[int, float] = {}
    first: Dict[int, Any] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            key = id(item)
            score[key] = score.get(key, 0.0) + 1.0 / (k + rank)
            first.setdefault(key, item)
    order = sorted(score, key=lambda key: score[key], reverse=True)  # پایداری: ترتیب اولین دیدن برای برابری
    return [first[key] for key in order]


def _zero_fill(vectors: List[Optional[List[float]]]) -> Optional[List[List[float]]]:
    """پاراگراف‌های بی‌بردار را با بردار صفر پر می‌کند (چنین بردارِی در بازیابی معنایی انتخاب نمی‌شود)."""
    dim = next((len(v) for v in vectors if v), 0)
    if not dim:
        return None
    return [v if v else [0.0] * dim for v in vectors]


class Embedder:
    def __init__(self, settings: Any, store: Any):
        self.s = settings
        self.store = store
        self._mem: Dict[str, List[float]] = {}
        self._mem_lock = threading.Lock()
        self._last_log = 0.0
        self._sleep = time.sleep  # جدا برای آزمون؛ در کار عادی همان time.sleep است
        self._saves = 0

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.s, "embed_enabled", False) and self.s.llm_api_key)

    # ── درخواست ──
    def _pause(self, attempt: int, retry_after: Optional[str]) -> None:
        """فاصلهٔ افزایشی بین تلاش‌ها؛ اگر سرویس Retry-After بفرستد، از آن کمک می‌گیریم (با سقف)."""
        wait = RETRY_BASE_SECONDS * (2 ** attempt)
        try:
            if retry_after is not None:
                wait = max(wait, float(retry_after))
        except (TypeError, ValueError):
            pass
        self._sleep(min(wait, RETRY_MAX_SECONDS))

    def _post(self, texts: List[str], input_type: str, timeout: float, retries: int = 0) -> Tuple[Optional[List[List[float]]], Optional[int]]:
        """برمی‌گرداند (بردارها, کد وضعیت). کد None یعنی خطای شبکه؛ کد ۰ یعنی پاسخ نامفهوم.
        برای خطای ۴۲۹، ۵xx و قطع شبکه تا `retries` بار دیگر با فاصلهٔ افزایشی تلاش می‌کند؛ بقیهٔ خطاها بلافاصله برمی‌گردند."""
        body: Dict[str, Any] = {"model": self.s.embed_model, "input": texts}
        if "cohere" in self.s.embed_model.lower():
            body["input_type"] = input_type  # Cohere: search_document برای مستندات و search_query برای پرسش
        r = None
        for attempt in range(retries + 1):
            try:
                r = requests.post(
                    f"{self.s.llm_base_url}/embeddings",
                    headers={"Authorization": f"Bearer {self.s.llm_api_key}", "Content-Type": "application/json"},
                    json=body,
                    timeout=(getattr(self.s, "embed_connect_timeout", self.s.connect_timeout), timeout),
                )
            except requests.RequestException as exc:
                self._log(f"امبدینگ انجام نشد (خطای شبکه): {exc.__class__.__name__}")
                if attempt < retries:
                    self._pause(attempt, None)
                    continue
                return None, None
            if r.ok:
                break
            detail = r.text[:300].replace("\n", " ")  # متن خطای سرویس؛ کلید در آن نیست
            self._log(f"امبدینگ انجام نشد (کد {r.status_code}): {detail}")
            if (r.status_code == 429 or r.status_code >= 500) and attempt < retries:
                self._pause(attempt, r.headers.get("Retry-After"))
                continue
            return None, r.status_code
        try:
            items = r.json()["data"]
            vectors: List[Optional[List[float]]] = [None] * len(texts)
            for pos, item in enumerate(items):
                vectors[int(item.get("index", pos))] = [float(x) for x in item["embedding"]]
            if any(v is None for v in vectors):
                raise ValueError("تعداد بردارها کمتر از ورودی است")
            return vectors, 200  # type: ignore[return-value]
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            self._log(f"امبدینگ: پاسخ نامفهوم از سرویس: {exc}")
            return None, 0

    def _log(self, message: str) -> None:
        now = time.time()
        if now - self._last_log > 60:  # هشدار هر دقیقه یک بار، تا لاگ پر نشود
            self._last_log = now
            logger.warning("%s؛ بازیابی با BM25 ادامه می‌یابد", message)

    def _embed_many(self, texts: List[str], input_type: str, timeout: float, limit: int, retries: int = 0) -> List[Optional[List[float]]]:
        """بردار هر متن را برمی‌گرداند؛ متن‌های خالی یا شکست‌خورده None می‌گیرند."""
        out: List[Optional[List[float]]] = [None] * len(texts)
        work = [(i, _prepare(t, limit)) for i, t in enumerate(texts)]
        work = [(i, t) for i, t in work if t]
        for start in range(0, len(work), BATCH):
            chunk = work[start:start + BATCH]
            got, status = self._post([t for _, t in chunk], input_type, timeout, retries)
            if got is not None:
                for (i, _), vec in zip(chunk, got):
                    out[i] = vec
                continue
            if status == 400 and len(chunk) > 1:  # یک ورودی ممکن است کل دسته را رد کرده باشد؛ تک‌تک امتحان می‌کنیم
                for i, t in chunk:
                    single, _ = self._post([t], input_type, timeout, retries)
                    if single:
                        out[i] = single[0]
                continue
            break  # خطای شبکه، کلید، سهمیه یا سرور: ادامه بی‌فایده است
        return out

    # ── کش پرسش‌ها ──
    @staticmethod
    def _encode_query(vec: List[float]) -> str:
        """قالب فشرده: «زمان:float32 به base64» (حدود ۵٫۵ کیلوبایت برای ۱۰۲۴ بُعد؛ قبلاً ۱۰ کیلوبایت JSON)."""
        return f"{int(time.time())}:" + base64.b64encode(array.array("f", vec).tobytes()).decode("ascii")

    @staticmethod
    def _decode_query(raw: str) -> Tuple[Optional[List[float]], int]:
        """(بردار، زمان ذخیره). ردیف‌های قدیمی JSON هم خوانده می‌شوند و زمانشان ۰ در نظر گرفته می‌شود."""
        try:
            if raw.startswith("["):
                return [float(x) for x in json.loads(raw)], 0
            ts, _, b64 = raw.partition(":")
            arr = array.array("f")
            arr.frombytes(base64.b64decode(b64))
            return list(arr), int(ts)
        except (ValueError, TypeError):
            return None, 0

    def _prune_query_cache(self) -> int:
        """اگر کش پرسش‌ها از QUERY_CACHE_MAX بیشتر شد، قدیمی‌ترها (بر اساس زمان ذخیره) حذف می‌شوند."""
        rows = self.store.meta_keys_with_prefix(QUERY_PREFIX)
        excess = len(rows) - QUERY_CACHE_MAX
        if excess <= 0:
            return 0
        oldest = sorted(rows, key=lambda kv: self._decode_query(kv[1])[1])[:excess]
        for key, _ in oldest:
            self.store.meta_delete(key)
        logger.info("کش بردار پرسش‌ها کم شد: %d ردیف قدیمی حذف شد (سقف %d)", excess, QUERY_CACHE_MAX)
        return excess

    def _cached_query(self, text: str) -> Optional[List[float]]:
        key = _digest(text, self.s.embed_model)
        with self._mem_lock:
            vec = self._mem.get(key)
        if vec is not None:
            return vec
        raw = self.store.meta_get(QUERY_PREFIX + key)
        if not raw:
            return None
        vec, _ts = self._decode_query(raw)
        if vec is None:
            return None
        self._remember(key, vec)
        return vec

    def _remember(self, key: str, vec: List[float]) -> None:
        with self._mem_lock:
            self._mem[key] = vec
            while len(self._mem) > MEM_LIMIT:
                self._mem.pop(next(iter(self._mem)))

    def _save_query(self, text: str, vec: List[float]) -> None:
        key = _digest(text, self.s.embed_model)
        self.store.meta_set(QUERY_PREFIX + key, self._encode_query(vec))
        self._remember(key, vec)
        self._saves += 1
        if self._saves % QUERY_PRUNE_EVERY == 0:
            self._prune_query_cache()

    def query_vector(self, text: str, allow_network: bool = True) -> Optional[List[float]]:
        if not self.enabled or not _prepare(text, MAX_QUERY_CHARS):
            return None
        vec = self._cached_query(text)
        if vec is None and allow_network:
            got = self._embed_many([text], "search_query", float(self.s.embed_timeout), MAX_QUERY_CHARS)
            if got and got[0]:
                vec = got[0]
                self._save_query(text, vec)
        return vec

    def warm_queries(self, texts: List[str]) -> int:
        """امبدینگ پرسش‌هایی را که هنوز کش نشده‌اند (گروهی) حساب و ذخیره می‌کند. تعداد ذخیره‌شده را برمی‌گرداند."""
        if not self.enabled:
            return 0
        todo = [t for t in dict.fromkeys(x.strip() for x in texts) if t and self._cached_query(t) is None]
        if not todo:
            return 0
        vectors = self._embed_many(todo, "search_query", WARM_TIMEOUT, MAX_QUERY_CHARS, retries=WARM_RETRIES)
        saved = 0
        for text, vec in zip(todo, vectors):
            if vec:
                self._save_query(text, vec)
                saved += 1
        if saved:
            logger.info("امبدینگ %d پرسش آزمون ذخیره شد", saved)
        return saved

    # ── مستندات ──
    def passage_vectors(self, texts: List[str], allow_network: bool = True) -> Optional[List[List[float]]]:
        """بردار مستندات با کش در meta. پاراگراف‌هایی که امبدینگشان شکست خورده (مثلاً خطای ۴۲۹) با null
        ذخیره می‌شوند؛ در تلاش بعدی فقط همان‌ها دوباره فرستاده می‌شوند و پاراگراف‌های موفق دوباره محاسبه نمی‌شوند."""
        if not self.enabled or not texts:
            return None
        fingerprint = hashlib.sha1((self.s.embed_model + "\x1e" + "\x1e".join(texts)).encode("utf-8")).hexdigest()
        raw = self.store.meta_get(PASSAGE_META)
        try:
            saved = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            saved = {}
        same = saved.get("key") == fingerprint and len(saved.get("vectors") or []) == len(texts)
        cached: List[Optional[List[float]]] = list(saved["vectors"]) if same else [None] * len(texts)
        if same and all(v is not None for v in cached):
            return [[float(x) for x in v] for v in cached]
        if not allow_network:
            return _zero_fill(cached) if same else None
        todo = [i for i, v in enumerate(cached) if v is None]
        if todo:
            fresh = self._embed_many([texts[i] for i in todo], "search_document", PASSAGE_TIMEOUT, MAX_PASSAGE_CHARS, retries=PASSAGE_RETRIES)
            for i, vec in zip(todo, fresh):
                cached[i] = vec
        dim = next((len(v) for v in cached if v), 0)
        missing = sum(1 for v in cached if v is None)
        # پیشرفت همیشه ذخیره می‌شود: پاراگراف‌های موفق بماند و بقیه در تلاش بعدی امتحان شوند
        self.store.meta_set(PASSAGE_META, json.dumps(
            {"key": fingerprint, "vectors": [[round(x, 6) for x in v] if v else None for v in cached]}))
        if not dim or missing * 2 > len(texts):
            return None  # بیشتر متن‌ها نشده‌اند؛ بازیابی معنایی این بار خاموش است
        if missing:
            logger.warning("%d پاراگراف بدون امبدینگ ماند (در بازیابی معنایی انتخاب نمی‌شوند؛ BM25 همچنان کار می‌کند؛ در تلاش بعدی دوباره امتحان می‌شوند)", missing)
        else:
            logger.info("امبدینگ مستندات آماده شد: %d پاراگراف (ابعاد %d)", len(texts), dim)
        return _zero_fill(cached)
