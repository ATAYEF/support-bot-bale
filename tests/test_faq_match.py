"""آزمون تطبیق FAQ با فعل‌های محاوره‌ای (نگاشت متقارن COLLOQUIAL_SYNONYMS).

مستقل از داده‌های شما: با یک پایگاه دانش کوچک و فایل عبارت‌های مشابهِ موقت کار می‌کند.
اجرا: python tests/test_faq_match.py   (یا با pytest)
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from backend.util import COLLOQUIAL_SYNONYMS, content_tokens, faq_tokens  # noqa: E402

MINI_KB = (
    "پرسش متداول: توکن را از کجا دریافت کنم؟\nپاسخ: از منوی مدیریت دسترسی وب‌سرویس.\n\n"
    "پرسش متداول: چه چیزهایی را برای بررسی فنی ارسال کنم؟\nپاسخ: متن خطا و نام سرویس.\n"
)
Q_TOKEN, Q_TECH = "توکن را از کجا دریافت کنم؟", "چه چیزهایی را برای بررسی فنی ارسال کنم؟"


def _knowledge(aliases: str = ""):
    from evalkit import make_app
    app = make_app()
    path = os.path.join(tempfile.mkdtemp(), "aliases.txt")
    Path(path).write_text(aliases, encoding="utf-8")
    app.s.faq_aliases_file = path
    app.knowledge.reload_faqs(MINI_KB)
    return app.knowledge


def test_mapping_is_faq_only():
    assert {"توکن", "دریافت"} <= faq_tokens("توکن را از کجا بگیرم؟")
    assert faq_tokens("بفرستم") == {"ارسال"} and faq_tokens("بگیریم") == {"دریافت"}
    # content_tokens (مبنای سیگنال «نامرتبط» و بازیابی مستندات) دست‌نخورده است
    assert content_tokens("بگیرم") == {"بگیرم"} and "دریافت" not in content_tokens("بگیرم")
    assert set(COLLOQUIAL_SYNONYMS.values()) == {"دریافت", "ارسال"}


def test_colloquial_questions_hit_their_faq():
    k = _knowledge()
    for text, question in (("چطور توکن بگیرم؟", Q_TOKEN), ("توکن رو از کجا بگیرم", Q_TOKEN), ("توکن را از کجا بگیرم؟", Q_TOKEN),
                           ("برای بررسی فنی چی بفرستم؟", Q_TECH)):
        mode, faq, detail = k.match_faq(text)
        assert mode == "direct" and faq[0] == question, (text, mode, detail)
    # شکل رسمی همچنان کار می‌کند
    assert k.match_faq("توکن را از کجا دریافت کنم؟")[0] == "direct"


def test_verb_alone_never_matches():
    k = _knowledge()
    for text in ("چطور اطلاعات بگیرم", "می‌خوام ثبت کنم", "وام بگیرم", "بگیرم", "چی بفرستم؟"):
        assert k.match_faq(text)[0] != "direct", text


def test_aliases_use_the_same_mapping():
    # عبارت مشابه با «بگیرم» نوشته شده و کاربر با «دریافت»؛ فقط با نگاشت متقارن هر دو به یک مجموعه می‌رسند
    k = _knowledge("توکن را از کجا | توکن وب‌سرویس را بگیرم\n")
    mode, faq, _ = k.match_faq("توکن وب‌سرویس را دریافت کنم")
    assert mode == "direct" and faq[0] == Q_TOKEN
    mode, faq, _ = k.match_faq("توکن وب‌سرویس را بگیرم")
    assert mode == "direct" and faq[0] == Q_TOKEN


def main() -> int:
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("OK  ", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FAIL", name, "->", type(exc).__name__, exc)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
