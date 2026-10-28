"""بازیابی معنایی (هیبرید با BM25): امبدینگ AvalAI، کش در جدول meta و ادغام رتبه‌ها.

- امبدینگ مستندات یک بار محاسبه و با کلید «متن + مدل» ذخیره می‌شود؛ با تغییر متن دوباره محاسبه می‌شود.
- امبدینگ پرسش‌ها هم کش می‌شود، پس پرسش تکراری هزینه و تأخیر ندارد.
- خطای سرویس، timeout یا کمبود داده یعنی بازگشت به BM25؛ پاسخ ربات هرگز به این سرویس وابسته نیست.
- اگر یک دسته با کد ۴۰۰ رد شود، ورودی‌ها تک‌تک امتحان می‌شوند تا ورودی مشکل‌دار جدا شود.
- allow_network=False فقط از کش می‌خواند و هیچ درخواستی نمی‌فرستد.
(فقط به requests وابسته است.)
"""

from __future__ import annotations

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
BATCH = 16              # حداکثر متن در هر درخواست (کوچک‌تر = خطای جزئی کمتر کل دسته را خراب می‌کند)
MAX_QUERY_CHARS = 800   # پرسش‌های خیلی بلند برش داده می‌شوند تا از حد توکن مدل بیرون نروند
MAX_PASSAGE_CHARS = 1500
MEM_LIMIT = 512         # کش کوچک در حافظه برای پرسش‌های اخیر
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


class Embedder:
    def __init__(self, settings: Any, store: Any):
        self.s = settings
        self.store = store
        self._mem: Dict[str, List[float]] = {}
        self._mem_lock = threading.Lock()
        self._last_log = 0.0

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.s, "embed_enabled", False) and self.s.llm_api_key)

    # ── درخواست ──
    def _post(self, texts: List[str], input_type: str, timeout: float) -> Tuple[Optional[List[List[float]]], Optional[int]]:
        """برمی‌گرداند (بردارها, کد وضعیت). کد None یعنی خطای شبکه؛ کد ۰ یعنی پاسخ نامفهوم."""
        body: Dict[str, Any] = {"model": self.s.embed_model, "input": texts}
        if "cohere" in self.s.embed_model.lower():
            body["input_type"] = input_type  # Cohere: search_document برای مستندات و search_query برای پرسش
        try:
            r = requests.post(
                f"{self.s.llm_base_url}/embeddings",
                headers={"Authorization": f"Bearer {self.s.llm_api_key}", "Content-Type": "application/json"},
                json=body,
                timeout=(self.s.connect_timeout, timeout),
            )
        except requests.RequestException as exc:
            self._log(f"امبدینگ انجام نشد (خطای شبکه): {exc.__class__.__name__}")
            return None, None
        if not r.ok:
            detail = r.text[:300].replace("\n", " ")  # متن خطای سرویس؛ کلید در آن نیست
            self._log(f"امبدینگ انجام نشد (کد {r.status_code}): {detail}")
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

    def _embed_many(self, texts: List[str], input_type: str, timeout: float, limit: int) -> List[Optional[List[float]]]:
        """بردار هر متن را برمی‌گرداند؛ متن‌های خالی یا شکست‌خورده None می‌گیرند."""
        out: List[Optional[List[float]]] = [None] * len(texts)
        work = [(i, _prepare(t, limit)) for i, t in enumerate(texts)]
        work = [(i, t) for i, t in work if t]
        for start in range(0, len(work), BATCH):
            chunk = work[start:start + BATCH]
            got, status = self._post([t for _, t in chunk], input_type, timeout)
            if got is not None:
                for (i, _), vec in zip(chunk, got):
                    out[i] = vec
                continue
            if status == 400 and len(chunk) > 1:  # یک ورودی ممکن است کل دسته را رد کرده باشد؛ تک‌تک امتحان می‌کنیم
                for i, t in chunk:
                    single, _ = self._post([t], input_type, timeout)
                    if single:
                        out[i] = single[0]
                continue
            break  # خطای شبکه، کلید، سهمیه یا سرور: ادامه بی‌فایده است
        return out

    # ── کش پرسش‌ها ──
    def _cached_query(self, text: str) -> Optional[List[float]]:
        key = _digest(text, self.s.embed_model)
        with self._mem_lock:
            vec = self._mem.get(key)
        if vec is not None:
            return vec
        raw = self.store.meta_get(QUERY_PREFIX + key)
        if not raw:
            return None
        try:
            vec = [float(x) for x in json.loads(raw)]
        except (ValueError, TypeError):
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
        self.store.meta_set(QUERY_PREFIX + key, json.dumps([round(x, 6) for x in vec]))
        self._remember(key, vec)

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
        vectors = self._embed_many(todo, "search_query", WARM_TIMEOUT, MAX_QUERY_CHARS)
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
        if not self.enabled or not texts:
            return None
        fingerprint = hashlib.sha1((self.s.embed_model + "\x1e" + "\x1e".join(texts)).encode("utf-8")).hexdigest()
        raw = self.store.meta_get(PASSAGE_META)
        try:
            saved = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            saved = {}
        if saved.get("key") == fingerprint and len(saved.get("vectors") or []) == len(texts):
            return [[float(x) for x in v] for v in saved["vectors"]]
        if not allow_network:
            return None
        vectors = self._embed_many(texts, "search_document", PASSAGE_TIMEOUT, MAX_PASSAGE_CHARS)
        dim = next((len(v) for v in vectors if v), 0)
        missing = sum(1 for v in vectors if v is None)
        if not dim or missing * 2 > len(texts):
            return None  # بیشتر متن‌ها نشده‌اند؛ بعداً دوباره امتحان می‌شود
        if missing:
            logger.warning("%d پاراگراف بدون امبدینگ ماند (در بازیابی معنایی انتخاب نمی‌شوند؛ BM25 همچنان کار می‌کند)", missing)
        full = [v if v is not None else [0.0] * dim for v in vectors]
        self.store.meta_set(PASSAGE_META, json.dumps(
            {"key": fingerprint, "vectors": [[round(x, 6) for x in v] for v in full]}))
        logger.info("امبدینگ مستندات آماده شد: %d پاراگراف (ابعاد %d)", len(full), dim)
        return full
