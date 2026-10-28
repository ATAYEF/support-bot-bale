"""آزمون ارزیابی خودکار (backend/evaluation.py)، موردهای ادمین، API پنل و نگاشت محاوره‌ای قابل‌مدیریت از پنل.

اجرا: python tests/test_eval_cases.py   (یا با pytest) — برای اجرای ارزیابی روی داده‌های خودتان هیچ دستوری لازم نیست؛ تب «ارزیابی» پنل است.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from backend.evaluation import KIND_ORDER, build_cases  # noqa: E402
from backend.routes import ROUTES  # noqa: E402

MINI_KB = (
    "پرسش متداول: توکن را از کجا دریافت کنم؟\nپاسخ: از منوی مدیریت دسترسی وب‌سرویس.\n\n"
    "پرسش متداول: چه چیزهایی را برای بررسی فنی ارسال کنم؟\nپاسخ: متن خطا و نام سرویس.\n"
)


def _app(autorun: bool = False):
    from evalkit import make_app
    app = make_app()
    app.evaluator.set_autorun(autorun)  # در آزمون‌ها اجرای خودکارِ پس‌زمینه خاموش است مگر تست مربوطه
    return app


def test_generated_cases_are_valid_and_deterministic():
    app = _app()
    first, second = build_cases(app), build_cases(app)
    assert first == second and first
    assert len({c["q"] for c in first}) == len(first), "پرسش تکراری"
    for c in first:
        assert c["kind"] in KIND_ORDER and c["routes"] and set(c["routes"]) <= set(ROUTES) and set(c.get("not", [])) <= set(ROUTES), c
        if c["kind"] in ("service", "field"):
            assert c["routes"] == ["model.answer"] and c.get("must"), c["q"]
        if c["kind"] in ("faq", "alias", "paraphrase"):
            assert c.get("faq"), c["q"]


def test_run_persists_report_and_clears_stale():
    app = _app()
    ev = app.evaluator
    assert ev.last() is None and ev.status()["stale"] is True
    report = ev.run()
    assert report["total"] > 0 and report["kinds"] and report["fingerprint"] and report["duration_ms"] >= 0
    assert ev.last()["total"] == report["total"] and ev.status()["stale"] is False and ev.status()["running"] is False
    for a in report["kinds"]:
        assert a["n"] >= a["route_ok"] >= 0 and a["title"], a


def test_custom_cases_crud_and_effect_on_report():
    app = _app()
    ev, store = app.evaluator, app.store
    ok = store.eval_case_add("سلام", ["off_topic.irrelevant"], [], "", "", "")
    bad = store.eval_case_add("ممنون از شما", ["faq.direct"], [], "", "", "")  # انتظار عمداً غلط
    try:
        store.eval_case_add("سلام", ["off_topic.irrelevant"], [], "", "", "")
    except ValueError:
        pass
    else:
        raise AssertionError("پرسش تکراری باید رد شود")
    report = ev.run()
    custom = next(a for a in report["kinds"] if a["kind"] == "custom")
    assert custom["n"] == 2 and custom["route_ok"] == 1
    fail = next(f for f in report["failures"] if f["id"] == bad["id"])
    assert "faq.direct" in fail["why"] and fail["kind"] == "custom"
    assert store.eval_case_set_active(bad["id"], False)["active"] is False
    assert next(a for a in ev.run()["kinds"] if a["kind"] == "custom")["n"] == 1   # غیرفعال اجرا نمی‌شود
    assert store.eval_case_delete(ok["id"]) and not store.eval_case_delete(ok["id"])


def test_stale_detection_follows_content_settings_and_cases():
    app = _app()
    ev, k = app.evaluator, app.knowledge
    ev.run()
    assert ev.status()["stale"] is False
    app.store.meta_set(k.COLLOQUIAL_META_KEY, '{"میگیره": "دریافت"}')
    k.reload_faqs()
    assert ev.status()["stale"] is True          # نگاشت محاوره‌ای عوض شد
    ev.run()
    assert ev.status()["stale"] is False
    app.s.chunk_min_score = app.s.chunk_min_score + 0.5
    assert ev.status()["stale"] is True          # آستانهٔ بازیابی عوض شد
    ev.run()
    app.store.eval_case_add("پرسش تازه", ["model.answer"], [], "", "", "")
    assert ev.status()["stale"] is True          # مورد ادمین اضافه شد


def test_autorun_toggle_hooks_and_debounce():
    app = _app(autorun=False)
    ev = app.evaluator
    assert ev.schedule(0.05) is False and ev.status()["autorun"] is False         # خاموش: فقط force کار می‌کند
    app.on_content_changed()
    assert ev._pending is None                                                     # هوک وقتی خاموش است چیزی زمان‌بندی نمی‌کند
    ev.set_autorun(True)
    assert ev.schedule(0.05) is True and ev.schedule(0.05) is False                # چند درخواست پشت‌سرهم = یک اجرا
    for _ in range(100):
        time.sleep(0.1)
        if ev.last() and not ev._running and ev._pending is None:
            break
    assert ev.last() is not None and ev.status()["stale"] is False
    app.on_content_changed()                                                       # هوک تغییر محتوا اجرای تازه را زمان‌بندی می‌کند
    assert ev._pending is not None
    ev._pending.cancel()


def test_admin_api_eval_and_cases():
    from backend.admin import AdminAPI, HTTPError
    app = _app(autorun=True)
    api = AdminAPI(app)
    st = api.eval_status()                          # باز کردن تب خودش اجرا را شروع می‌کند
    assert st["report"] is None and st["pending"] is True and st["cases"] == []
    app.evaluator._pending.cancel()
    app.evaluator._pending = None
    item = api.eval_case_create({"q": "ممنون", "routes": ["off_topic.irrelevant", "off_topic.irrelevant"], "must": ""})
    assert item["routes"] == ["off_topic.irrelevant"] and item["active"] is True
    for bad in ({"q": "x", "routes": []}, {"q": "x", "routes": ["no.such"]}, {"q": "", "routes": ["faq.direct"]}, {"q": "x", "routes": ["faq.direct"], "not": ["zzz"]}):
        try:
            api.eval_case_create(bad)
        except ValueError:
            continue
        raise AssertionError(f"باید رد می‌شد: {bad}")
    assert api.eval_case_update({"id": str(item["id"])}, {"active": False})["active"] is False
    try:
        api.eval_case_update({"id": "999"}, {"active": True})
    except HTTPError as exc:
        assert exc.status == 404
    else:
        raise AssertionError("۴۰۴ لازم بود")
    assert api.eval_autorun({"enabled": False}) == {"autorun": False}
    try:
        api.eval_autorun({"enabled": "yes"})
    except ValueError:
        pass
    else:
        raise AssertionError("مقدار غیرمنطقی باید رد شود")
    assert api.eval_case_delete({"id": str(item["id"])}) == {"ok": True}
    for t in (app.evaluator._pending,):
        if t:
            t.cancel()
    assert api.eval_run()["pending"] is True
    app.evaluator._pending.cancel()


def test_colloquial_managed_from_panel():
    from backend.admin import AdminAPI
    from backend.util import COLLOQUIAL_SYNONYMS
    app = _app()
    api, k = AdminAPI(app), app.knowledge
    k.reload_faqs(MINI_KB)
    assert api.colloquial_get() == {"pairs": COLLOQUIAL_SYNONYMS, "defaults": COLLOQUIAL_SYNONYMS, "custom": False}
    assert k.match_faq("چطور توکن میگیره؟")[0] != "direct"                          # «میگیره» هنوز نگاشت ندارد
    info = api.colloquial_save({"pairs": {**COLLOQUIAL_SYNONYMS, " میگیره ": "دریافت"}})
    assert info["custom"] is True and info["pairs"]["میگیره"] == "دریافت"
    k.reload_faqs(MINI_KB)                                                           # نگاشت از ذخیره‌ساز خوانده می‌شود (ماندگار)
    assert k.match_faq("چطور توکن میگیره؟")[0] == "direct"
    for bad in ({"pairs": {"بگیرم": "کنم"}}, {"pairs": {"ab": "دریافت"}}, {"pairs": {"دو کلمه": "دریافت"}}, {"pairs": "x"}, {}):
        try:
            api.colloquial_save(bad)
        except ValueError:
            continue
        raise AssertionError(f"باید رد می‌شد: {bad}")
    assert api.colloquial_get()["pairs"]["میگیره"] == "دریافت"                        # ذخیرهٔ نامعتبر چیزی را خراب نکرد
    reset = api.colloquial_reset()
    assert reset["custom"] is False and reset["pairs"] == COLLOQUIAL_SYNONYMS
    k.reload_faqs(MINI_KB)
    assert k.match_faq("چطور توکن میگیره؟")[0] != "direct"


def test_invalid_stored_colloquial_falls_back_to_defaults():
    from backend.util import COLLOQUIAL_SYNONYMS
    app = _app()
    k = app.knowledge
    for raw in ("not json", '{"بگیرم": "کنم"}', "[1,2]"):
        app.store.meta_set(k.COLLOQUIAL_META_KEY, raw)
        assert k.colloquial_load() == COLLOQUIAL_SYNONYMS, raw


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
