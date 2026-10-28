"""آزمون رجیستری مسیرهای پاسخ، ستون route در لاگ، آمار بر پایهٔ کد و تشخیص 401.

اجرا: python tests/test_routes.py   (یا با pytest)
"""

from __future__ import annotations

import ast
import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.routes import DEFAULT_BY_CATEGORY, ROUTES, SIX_STATUSES, label, route_from_status  # noqa: E402
from backend.services import Credentials  # noqa: E402
from backend.store import Store  # noqa: E402

CODE_RE = re.compile(r"^[a-z_]+\.[a-z_0-9]+$")


def test_registry_is_closed_over_six_categories():
    assert len(ROUTES) == len({r.code for r in ROUTES.values()})
    for code, route in ROUTES.items():
        assert route.category in SIX_STATUSES, code
        assert CODE_RE.match(code), code
        assert code.split(".")[0] in {"off_topic", "faq", "cache", "model", "referral", "rate"}, code
    for category, code in DEFAULT_BY_CATEGORY.items():
        assert ROUTES[code].category == category and not ROUTES[code].title_fa


def test_label_roundtrip_and_notes():
    for code in ROUTES:
        assert route_from_status(label(code)) == code, code
        assert route_from_status(label(code, "جزئیات پویا")) == code, code
    assert label("model.answer", "چانک: X") == "پاسخ از مدل | چانک: X"
    assert label("referral.invalid_output", "N") == "ارجاع به کارشناس | خروجی نامعتبر مدل | N"
    assert label("faq.auth_401") == "پاسخ از FAQ | خطای 401"
    assert route_from_status("وضعیت ناشناخته") == "" and route_from_status("") == ""


def _scan_sources():
    """(کدهای مسیر، کلیدهای پاسخ‌نامه) استفاده‌شده در کد، با AST دقیق (نه جستجوی متنی)."""
    routes_used, replies_used = set(), set()
    for name in ("bot.py", "pipeline.py", "services.py"):
        tree = ast.parse((ROOT / "backend" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = getattr(node.func, "id", "")
                if fn == "Outcome":
                    assert "status" not in {k.arg for k in node.keywords}, f"Outcome(status=…) در {name} خط {node.lineno}"
                if fn == "reply" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):  # تابع محلی handle_image
                    routes_used.add(node.args[1].value)
                if getattr(node.func, "attr", "") == "get" and getattr(getattr(node.func, "value", None), "attr", "") == "replies":
                    assert node.args and isinstance(node.args[0], ast.Constant), f"کلید پاسخ‌نامه باید ثابت باشد: {name}:{node.lineno}"
                    replies_used.add(node.args[0].value)
                for kw in node.keywords:
                    if kw.arg == "route" and isinstance(kw.value, ast.Constant):
                        routes_used.add(kw.value.value)
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "status":
                        assert isinstance(v, ast.Attribute) and v.attr == "status", f"وضعیت خام در دیکشنری {name} خط {node.lineno}"
                    if isinstance(k, ast.Constant) and k.value == "route" and isinstance(v, ast.Constant):
                        routes_used.add(v.value)
    return routes_used, replies_used


def test_bot_builds_statuses_only_through_registry():
    routes_used, _ = _scan_sources()
    assert routes_used - set(ROUTES) == set(), f"کد مسیر ثبت‌نشده: {routes_used - set(ROUTES)}"
    assert set(ROUTES) - routes_used == set(), f"مسیرهای بی‌استفاده: {set(ROUTES) - routes_used}"  # مسیر مرده نداریم


def test_is_401_needs_error_context():
    yes = ["401", "خطای 401 می‌گیرم", "ارور ۴۰۱", "401 unauthorized", '{"status": 401}', "HTTP/1.1 401 Unauthorized", "401 میده",
           "کد خطا 401", "unauthorized", "Error 401", "StatusCode=401", "401 خطا"]
    no = ["سند شماره 401 را ثبت کردم", "کد رهگیری 401 چیست", "مبلغ 401 هزار تومان است", "تعداد 4010 سند", "سلام", "کد 401 یعنی چی؟", "شماره 401"]
    assert [x for x in yes if not Credentials.is_401(x)] == []
    assert [x for x in no if Credentials.is_401(x)] == []
    long_bare = "ما برای ثبت اسناد از سرویس REST استفاده می‌کنیم و در پاسخ شماره 401 را می‌بینیم که مربوط به سند دیگری است"
    assert not Credentials.is_401(long_bare)


def _old_db(path: str) -> None:
    """لاگ نسخهٔ قدیمی: بدون ستون route و با نام‌های وضعیت قدیمی و فعلی."""
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE history(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, message_id TEXT, user_id TEXT, user_name TEXT,
      username TEXT, question TEXT, answer TEXT, referral INTEGER NOT NULL DEFAULT 0, status TEXT, tok_in INTEGER, tok_out INTEGER);
    """)
    rows = [
        ("پاسخ از FAQ | خطای 401", "q1", None), ("پاسخ از FAQ", "q2", None), ("پاسخ از حافظه", "q3", None),
        ("پاسخ از مدل | چانک: سرویس الف", "q4", 100), ("پاسخ از مدل | اطمینان پایین: فقط بخش عمومی", "q5", 90),
        ("پاسخ از مدل | خطای سرویس", "q6", None), ("ارجاع به کارشناس | سرویس ب", "q7", 80),
        ("ارجاع به کارشناس | پاسخ کارشناس", "q8", None), ("ارجاع به کارشناس | 401 تکراری", "q9", None),
        ("پاسخ از FAQ | نیاز به جزئیات بیشتر", "q10", None), ("محدودیت نرخ | پیام بلند", "q11", None),
        ("بی‌ربط", "q12", None), ("بی‌ربط | تصویر نامرتبط", "q13", 50),
        ("پیام بلند", "q14", None), ("پاسخ داده شد | چانک: x", "q15", 70),  # نام‌های قدیمی (normalize_statuses)
    ]
    for i, (status, q, tok) in enumerate(rows):
        con.execute("INSERT INTO history(ts,user_id,question,answer,status,tok_in,tok_out) VALUES(?,?,?,?,?,?,?)",
                    ("2099-01-01T00:00:%02d" % i, "u1", q, "a", status, tok, 10 if tok else None))
    con.commit()
    con.close()


def test_store_migration_backfill_and_stats():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "t.sqlite3")
        _old_db(path)
        store = Store(path)
        by = {r["question"]: r["route"] for r in store.query_history({}, 100, 0)[0]}
        assert by["q1"] == "faq.auth_401" and by["q2"] == "faq.direct" and by["q3"] == "cache.hit"
        assert by["q4"] == "model.answer" and by["q6"] == "model.error" and by["q7"] == "referral.model"
        assert by["q8"] == "referral.expert_reply" and by["q9"] == "referral.auth_401_repeat"
        assert by["q10"] == "faq.low_confidence" and by["q11"] == "rate.long" and by["q12"] == "off_topic.irrelevant"
        assert by["q13"] == "off_topic.image_irrelevant" and by["q14"] == "rate.long" and by["q15"] == "model.answer"
        assert Store(path)._migrate_history_route() == 0  # اجرای دوباره بی‌اثر است

        st = store.stats("2000-01-01T00:00:00")
        assert st["total"] == 15 and st["by_route"]["faq.auth_401"] == 1
        assert st["by_status"]["پاسخ از مدل"] == 4 and st["by_status"]["ارجاع به کارشناس"] == 3  # q4 q5 q6 q15 / q7 q8 q9
        assert st["expert_rows"] == 1 and st["error_rows"] == 1
        kinds = {r["question"]: r["route"] for r in store.unanswered_rows("2000-01-01T00:00:00")}
        assert set(kinds) == {"q5", "q7", "q10"}, kinds  # اطمینان پایین، ارجاع واقعی، درخواست جزئیات؛ پاسخ کارشناس و 401 تکراری نه
        day = store.usage_by_day("2000-01-01T00:00:00")
        assert sum(r["n"] for r in day) == 15 and {r["status"] for r in day} <= set(SIX_STATUSES)

        store.add_history({"user_id": "u2", "answer": "x", "route": "referral.expert_file"})
        store.add_history({"user_id": "u2", "answer": "y", "status": "پاسخ از FAQ | اطلاعیه هدفمند"})
        rows = {r["answer"]: r for r in store.history_for_chat("u2")}
        assert rows["x"]["status"] == label("referral.expert_file") and rows["y"]["route"] == "faq.announcement"


def test_outcome_status_comes_from_route():
    from backend.pipeline import Outcome
    assert Outcome(route="model.answer", note="چانک: X").status == "پاسخ از مدل | چانک: X"
    assert Outcome().status == ""
    try:
        Outcome(route="no.such.code")
    except KeyError:
        pass
    else:
        raise AssertionError("کد ناشناخته باید رد شود")


def test_preview_route_returns_codes():
    tmp = tempfile.mkdtemp()
    os.environ.update(BALE_BOT_TOKEN="1:a", LLM_API_KEY="k", DB_FILE=os.path.join(tmp, "p.sqlite3"))
    from backend.bot import App
    from backend.config import Settings
    from backend.preview import preview_route
    app = App(Settings())
    app.knowledge.reload()
    expect = {
        "سلام": "off_topic.irrelevant",
        "ساختار JSON درخواست ثبت اسناد چیست؟": "model.answer",
    }
    for text, code in expect.items():
        res = preview_route(app, text)
        assert res["code"] == code and res["code"] in ROUTES, (text, res["code"])
        assert res["route"].startswith(ROUTES[code].category)


def _make_app():
    tmp = tempfile.mkdtemp()
    os.environ.update(BALE_BOT_TOKEN="1:a", LLM_API_KEY="k", DB_FILE=os.path.join(tmp, "p.sqlite3"))
    from backend.bot import App
    from backend.config import Settings
    app = App(Settings())
    app.knowledge.reload()
    return app


def _real_code(app, chat_id, text):
    """همان زنجیرهٔ واقعی (بدون dry_run و بدون مدل): کد مسیر نخستین مرحله‌ای که جواب می‌دهد؛ وگرنه model.answer."""
    from backend.pipeline import PRE_LLM_STEPS, Ctx
    ctx = Ctx(app=app, message={"from": {}}, chat_id=chat_id, text=text)
    for step in PRE_LLM_STEPS:
        out = step(ctx)
        if out is not None:
            return out.route
    return "model.answer"


def test_preview_matches_real_pipeline():
    from backend.preview import preview_route
    app = _make_app()
    cases = ["سلام", "/start", "/status", "خطای 401 می‌گیرم", "سند شماره 401 را ثبت کردم", "راهنمای وب‌سرویس را از کجا دریافت کنم؟",
             "چطور توکن بگیرم؟", "ساختار JSON درخواست ثبت اسناد چیست؟", "x" * (app.s.max_user_message_length + 5),
             "curl -X POST https://api.example.ir/v1/x -H 'Authorization: Bearer t' -d '{\"a\":1}'", "آب و هوا امروز چطوره؟"]
    for i, text in enumerate(cases):
        assert preview_route(app, text)["code"] == _real_code(app, f"p{i}", text), text
    # گفتگوی فعال: همان پیام با و بدون گفتگو (فالوآپ کوتاه نباید «جزئیات بیشتر» بخواهد)
    app.remember("pc", {"role": "user", "content": "ثبت اسناد"}, {"role": "assistant", "content": "{}"})
    for text in ("و برای POST؟", "سلام", "چطور توکن بگیرم؟"):
        assert preview_route(app, text, chat_active=True)["code"] == _real_code(app, "pc", text), text


def test_preview_has_no_side_effects():
    from backend.preview import preview_route
    app = _make_app()
    app.remember("preview", {"role": "user", "content": "q"}, {"role": "assistant", "content": "{}"})
    before_conv = app.store.conv_get("preview")[0]
    before_hits = app.store._one("SELECT COUNT(*) AS n FROM rate_hits")["n"]
    before_hist = app.store._one("SELECT COUNT(*) AS n FROM history")["n"]
    for text in ("/new", "خطای 401 می‌گیرم", "خطای 401 می‌گیرم", "ساختار JSON درخواست ثبت اسناد چیست؟"):
        preview_route(app, text)
    assert app.store.conv_get("preview")[0] == before_conv                              # /new گفتگو را پاک نکرد
    assert app.auto_reply_sent.get("preview") is None                                    # مهر 401 نخورد؛ بار دوم هم «تکراری» نشد
    assert app.store._one("SELECT COUNT(*) AS n FROM rate_hits")["n"] == before_hits      # سهمیه مصرف نشد
    assert app.store._one("SELECT COUNT(*) AS n FROM history")["n"] == before_hist        # لاگی ثبت نشد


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
