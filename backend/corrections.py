"""اصلاح پاسخ ربات توسط کارشناس (از صفحهٔ «آزمایش پیام»).

هر قاعده برای یک پرسش ثبت می‌شود: پاسخ درست و (اختیاری) رفتار ممنوع، مثلاً «درخواست تماس با پشتیبانی».
سه اثر دارد:
1) پرسشی که واژه‌های محتوایی‌اش با قاعده هم‌پوشانی زیادی دارد، همان پاسخ درست را بی‌مدل می‌گیرد (مرحلهٔ «اصلاح پاسخ»).
2) برای پرسش‌های مشابه‌تر، قاعده به پرامپت مدل اضافه می‌شود تا پاسخ درست داده و رفتار ممنوع رعایت شود.
3) اگر مدل باز هم «ارجاع به کارشناس» بدهد و قاعده‌ای منطبق باشد، پاسخ درست جایگزین ارجاع می‌شود.
ذخیره در جدول meta با کلید «correction:rules» به‌صورت JSON است. تغییر قاعده، حافظهٔ پاسخ را پاک می‌کند تا پاسخ قدیمی و اشتباه دوباره داده نشود.
(به cache برای توکنیزه کردن وابسته است.)
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Set

from .cache import AnswerCache

RULES_META_KEY = "correction:rules"
RULES_LIMIT = 200
Q_MAX = 500
ANSWER_MAX = 4000
FORBID_MAX = 600
RULE_SIMILAR = 0.6    # پاسخ مستقیم: پرسش به‌اندازهٔ کافی همان پرسش قاعده است
REFERRAL_SIMILAR = 0.4  # جایگزینی ارجاعِ مدل: پرسش مرتبط‌تر از حد پاسخ مستقیم کافی است
PROMPT_SIMILAR = 0.25  # پرامپت مدل: پرسش‌های مرتبط
PROMPT_MAX = 8


def _tokens(text: str) -> Set[str]:
    return set(AnswerCache.tokens(text or ""))


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class Corrections:
    def __init__(self, store: Any):
        self.store = store

    def _load(self) -> List[Dict[str, Any]]:
        try:
            data = json.loads(self.store.meta_get(RULES_META_KEY) or "[]")
        except (ValueError, TypeError):
            return []
        return data if isinstance(data, list) else []

    def _save(self, rules: List[Dict[str, Any]]) -> None:
        self.store.meta_set(RULES_META_KEY, json.dumps(rules, ensure_ascii=False))
        # پاسخ‌های حافظه‌شده ممکن است همان پاسخ اشتباه باشند؛ پاک می‌شوند تا دوباره داده نشوند
        self.store.am_prune(time.time())

    def list(self) -> List[Dict[str, Any]]:
        return sorted(self._load(), key=lambda r: -int(r.get("id", 0)))

    def add(self, question: str, answer: str, forbid: str = "") -> Dict[str, Any]:
        q = " ".join(str(question or "").split())[:Q_MAX]
        a = str(answer or "").strip()[:ANSWER_MAX]
        f = " ".join(str(forbid or "").split())[:FORBID_MAX]
        if not q or not _tokens(q):
            raise ValueError("متن پرسش خالی یا بی‌معناست.")
        if not a:
            raise ValueError("پاسخ درست را بنویسید.")
        rules = self._load()
        if len(rules) >= RULES_LIMIT:
            raise ValueError(f"حداکثر {RULES_LIMIT} اصلاح پاسخ مجاز است.")
        rid = max([int(r.get("id", 0)) for r in rules] + [0]) + 1
        rule = {"id": rid, "question": q, "answer": a, "forbid": f, "ts": time.time()}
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

    def match(self, text: str, threshold: float = RULE_SIMILAR) -> Optional[Dict[str, Any]]:
        """قاعدهٔ منطبق بر پیام (بیشترین هم‌پوشانی واژگانی، از حد threshold)؛ وگرنه None."""
        toks = _tokens(text)
        best, best_score = None, 0.0
        for r in self._load():
            score = _jaccard(toks, _tokens(r.get("question", "")))
            if score >= threshold and score > best_score:
                best, best_score = r, score
        return best

    def prompt_block(self, text: str) -> str:
        """بخش پرامپت مدل برای قواعد مرتبط با پیام؛ اگر قاعده‌ای نباشد رشتهٔ خالی."""
        toks = _tokens(text)
        scored = []
        for r in self._load():
            score = _jaccard(toks, _tokens(r.get("question", "")))
            if score >= PROMPT_SIMILAR:
                scored.append((score, r))
        if not scored:
            return ""
        scored.sort(key=lambda x: -x[0])
        lines = [
            "اصلاح‌های کارشناس (قطعی؛ باید رعایت شوند):",
        ]
        for _, r in scored[:PROMPT_MAX]:
            lines.append(f"- اگر پرسش شبیه «{r.get('question', '')}» بود، پاسخ درست این است: «{r.get('answer', '')}»")
            if r.get("forbid"):
                lines.append(f"  هرگز این را نگو (پاسخ اشتباه قبلی): «{r['forbid']}»")
        return "\n".join(lines)
