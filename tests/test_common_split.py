"""آزمون بخش‌های عمومیِ بلند که دیگر همیشه به مدل نمی‌روند (split_common و بازیابی آن‌ها).

اجرا: python tests/test_common_split.py   (یا با pytest)
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from backend.knowledge import GENERAL_SERVICE, GENERAL_WHOLE_MAX, split_common  # noqa: E402

LONG_BODY = "\n".join(f"مرحله {i}: از منوی تنظیمات وارد شوید و گزینهٔ ZZTOKENPATH{i} را برای دریافت توکن انتخاب کنید." for i in range(1, 30))
MINI_KB = f"""# راهنمای کلی وب‌سرویس‌ها
مقدمهٔ کوتاه همیشه ارسال می‌شود.

## بخش کوتاه
این بخش کوتاه است و همیشه به مدل می‌رود.

## راهنمای دریافت توکن
{LONG_BODY}

# سرویس الف (REST)
آدرس: https://example.ir/alpha
| فیلد | توضیح |
|---|---|
| alphaFieldOne | نخستین فیلد سرویس الف |

# سرویس ب (REST)
آدرس: https://example.ir/beta
| فیلد | توضیح |
|---|---|
| betaFieldOne | نخستین فیلد سرویس ب |
"""


def _knowledge(common_max: int):
    from evalkit import make_app
    app = make_app()
    k = app.knowledge
    k.s.common_max_section_chars = common_max
    k.s.chunk_min_score, k.s.chunk_high_score = 0.01, 0.02   # پیکرهٔ کوچک آزمون امتیاز پایینی دارد
    k._build_passages(MINI_KB)
    return app, k


def test_split_common_rules():
    always, moved = split_common(MINI_KB.split("# سرویس الف")[0].strip(), 1500)
    assert "مقدمهٔ کوتاه" in always and "بخش کوتاه" in always and "ZZTOKENPATH" not in always
    assert len(moved) == 1 and moved[0].startswith("## راهنمای دریافت توکن") and "ZZTOKENPATH29" in moved[0]
    common = MINI_KB.split("# سرویس الف")[0].strip()
    assert split_common(common, 0) == (common, [])                       # صفر = رفتار قدیمی
    big_always, big_moved = split_common(common, 10_000)               # سقف بالا: هیچ بخشی بیرون نمی‌رود
    assert big_moved == [] and "ZZTOKENPATH29" in big_always
    assert split_common("فقط پیش‌گفتار بدون بخش", 100) == ("فقط پیش‌گفتار بدون بخش", [])   # بدون «## » دست‌نخورده
    assert split_common("", 100) == ("", [])


def test_long_section_becomes_one_retrievable_passage():
    _, k = _knowledge(1500)
    assert "ZZTOKENPATH" not in k.common and "مقدمهٔ کوتاه" in k.common and "بخش کوتاه" in k.common
    general = [p for p in k.passages if p.service == GENERAL_SERVICE]
    assert len(general) == 1 and general[0].title == "راهنمای دریافت توکن" and general[0].text.startswith("## راهنمای دریافت توکن")
    assert len(general[0].text) <= GENERAL_WHOLE_MAX and "ZZTOKENPATH29" in general[0].text   # یک‌تکه و کامل
    assert {p.service for p in k.passages if p.service >= 0} == {0, 1}                       # سرویس‌ها دست‌نخورده


def test_selection_includes_guide_only_when_relevant():
    _, k = _knowledge(1500)
    token_q = k.select("راهنمای دریافت توکن چطور است؟")
    assert "ZZTOKENPATH5" in token_q.text and "مقدمهٔ کوتاه" in token_q.text
    service_q = k.select("فیلد alphaFieldOne در سرویس الف چیست؟")
    assert "alphaFieldOne" in service_q.text and "ZZTOKENPATH" not in service_q.text        # حجم کمتر: راهنما نرفت
    assert len(service_q.text) < len(token_q.text)


def test_zero_keeps_legacy_behavior():
    _, k = _knowledge(0)
    assert "ZZTOKENPATH" in k.common and not [p for p in k.passages if p.service == GENERAL_SERVICE]
    assert "ZZTOKENPATH5" in k.select("فیلد alphaFieldOne در سرویس الف چیست؟").text          # همیشه ارسال می‌شود


def test_very_long_section_is_split_with_repeated_heading():
    from evalkit import make_app
    app = make_app()
    k = app.knowledge
    k.s.common_max_section_chars = 1500
    huge = "# راهنما\n\n## بخش خیلی بلند\n" + "\n".join(f"خط {i} " + "ک" * 80 for i in range(120)) + "\n\n"
    k._build_passages(huge + "# سرویس الف\nمتن\n\n# سرویس ب\nمتن\n")
    chunks = [p for p in k.passages if p.service == GENERAL_SERVICE]
    assert len(chunks) > 1 and all(p.text.startswith("## بخش خیلی بلند") for p in chunks)


def test_setting_change_rebuilds_from_panel():
    tmp = tempfile.mkdtemp()
    os.environ["ADMIN_SETTINGS_FILE"] = os.path.join(tmp, "admin_settings.json")
    from evalkit import make_app
    app = make_app()
    app.evaluator.set_autorun(False)
    k = app.knowledge
    default_common = len(k.common)
    app.save_settings({"tuning": {"common_max_section_chars": 0}})
    assert app.s.common_max_section_chars == 0 and len(k.common) >= default_common and not [p for p in k.passages if p.service == GENERAL_SERVICE]
    app.save_settings({"tuning": {"common_max_section_chars": 1500}})
    assert len(k.common) == default_common
    from backend.bot import validate_tuning
    try:
        validate_tuning({"common_max_section_chars": -1})
    except ValueError:
        pass
    else:
        raise AssertionError("مقدار منفی باید رد شود")
    os.environ.pop("ADMIN_SETTINGS_FILE", None)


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
