"""آزمون پاسخ‌نامه: پیش‌فرض‌ها، اعتبارسنجی، بازنویسی ادمین، اتصال به زنجیره و API پنل.

اجرا: python tests/test_replies.py   (یا با pytest)
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.replies import MAX_CHARS, REPLIES, ReplyBook, fill, validate  # noqa: E402
from backend.store import Store  # noqa: E402
from backend.util import HELP_TEXT, IRRELEVANT_REPLY_KEY  # noqa: E402

PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_]+)\}")


def _book():
    tmp = tempfile.mkdtemp()
    return ReplyBook(Store(os.path.join(tmp, "r.sqlite3")))


def _app():
    tmp = tempfile.mkdtemp()
    os.environ.update(BALE_BOT_TOKEN="1:a", LLM_API_KEY="k", DB_FILE=os.path.join(tmp, "a.sqlite3"))
    from backend.bot import App
    from backend.config import Settings
    app = App(Settings())
    app.knowledge.reload()
    return app


def test_registry_defaults_are_consistent():
    assert len(REPLIES) == len({r.key for r in REPLIES.values()})
    for key, r in REPLIES.items():
        assert r.key == key and r.default.strip() and r.title and r.group and r.where, key
        assert len(r.default) <= MAX_CHARS, key
        used = set(PLACEHOLDER_RE.findall(r.default))
        assert used <= set(r.placeholders), f"{key}: جانشین اعلام‌نشده {used - set(r.placeholders)}"
        assert validate(key, r.default) == (r.default if r.keep_edges else r.default.strip()), key  # پیش‌فرض خودش معتبر است


def test_defaults_equal_previous_hardcoded_texts():
    from backend.services import WINDOW_LABELS, format_wait
    limit, window, wait = 5, 60, 37.2
    old_rate = (f"⏳ سقف پیام‌های مجاز شما ({limit} پیام {WINDOW_LABELS[window]}) تکمیل شده است. "
                f"حدود {format_wait(wait)} دیگر می‌توانید دوباره پیام بفرستید.")
    new_rate = fill(REPLIES["rate.limit"].default, ("limit", "window", "wait"),
                    {"limit": limit, "window": WINDOW_LABELS[window], "wait": format_wait(wait)})
    assert new_rate == old_rate
    old_long = ("⚠️ پیام شما 1500 کاراکتر است و از سقف مجاز (1000 کاراکتر) بیشتر است. "
                "لطفاً پیام را کوتاه‌تر و فقط با بخش لازم بفرستید (متن خطا، نام سرویس و ورودی پاک‌سازی‌شده).")
    assert fill(REPLIES["rate.long"].default, ("len", "limit"), {"len": 1500, "limit": 1000}) == old_long
    assert REPLIES["off_topic.irrelevant"].default == HELP_TEXT


def test_validation_rules():
    for bad in ("", "   ", None, 5, "x" * (MAX_CHARS + 1)):
        try:
            validate("faq.low_confidence", bad)
        except ValueError:
            continue
        raise AssertionError(f"باید رد می‌شد: {bad!r}")
    try:
        validate("rate.long", "سلام {nope}")
    except ValueError as exc:
        assert "{nope}" in str(exc) and "{len}" in str(exc)
    else:
        raise AssertionError("جانشین ناشناخته باید رد شود")
    assert validate("rate.long", "طول {len} از {limit}") == "طول {len} از {limit}"
    assert validate("faq.low_confidence", '  JSON نمونه: {"a": 1}  ') == 'JSON نمونه: {"a": 1}'   # آکولاد غیرجانشین مجاز و strip
    assert validate("referral.suffix", "\n\nکارشناس تماس می‌گیرد.") == "\n\nکارشناس تماس می‌گیرد."  # متن پیوست‌شونده: حاشیه حفظ می‌شود
    # fill هرگز با آکولاد دیگر خطا نمی‌دهد
    assert fill('{"a": {len}}', ("len",), {"len": 3}) == '{"a": 3}'


def test_book_override_reset_and_legacy_key():
    book = _book()
    default = REPLIES["faq.low_confidence"].default
    assert book.get("faq.low_confidence") == default
    book.set("faq.low_confidence", "جزئیات بیشتر بدهید")
    assert book.get("faq.low_confidence") == "جزئیات بیشتر بدهید"
    item = next(i for i in book.listing() if i["key"] == "faq.low_confidence")
    assert item["custom"] and item["default"] == default and item["text"] == "جزئیات بیشتر بدهید"
    book.reset("faq.low_confidence")
    assert book.get("faq.low_confidence") == default
    # متن بی‌ربط روی همان کلید قدیمی ذخیره می‌شود؛ پس ذخیره‌های قبلی ادمین و صفحهٔ «سوالات نامرتبط» همگام می‌مانند
    book.store.meta_set(IRRELEVANT_REPLY_KEY, "پاسخ قدیمی ادمین")
    assert book.get("off_topic.irrelevant") == "پاسخ قدیمی ادمین"
    book.set("off_topic.irrelevant", "پاسخ تازه")
    assert book.store.meta_get(IRRELEVANT_REPLY_KEY) == "پاسخ تازه"
    try:
        book.get("no.such.key")
    except KeyError:
        pass
    else:
        raise AssertionError("کلید ناشناخته باید KeyError بدهد")


def test_book_never_fails_when_store_breaks():
    class Broken:
        def meta_get(self, key):
            raise RuntimeError("db down")
    book = ReplyBook(Broken())
    assert book.get("faq.low_confidence") == REPLIES["faq.low_confidence"].default


def test_pipeline_uses_overrides():
    from backend.pipeline import Ctx, step_confidence, step_length, step_off_topic
    app = _app()
    app.replies.set("faq.low_confidence", "لطفاً جزئیات بفرستید (سفارشی)")
    app.s.chunk_min_score, app.s.chunk_high_score = 1e9, 1e9 + 1     # اطمینان پایین را مستقل از مستندات اجباری می‌کند
    out = step_confidence(Ctx(app=app, message={"from": {}}, chat_id="c1", text="چطور توکن بگیرم؟"))
    assert out is not None and out.route == "faq.low_confidence" and out.text == "لطفاً جزئیات بفرستید (سفارشی)"
    limit = app.s.max_user_message_length
    app.replies.set("rate.long", "طول {len} > {limit}")
    out = step_length(Ctx(app=app, message={"from": {}}, chat_id="c2", text="x" * (limit + 3)))
    assert out is not None and out.text == f"طول {limit + 3} > {limit}"
    app.replies.set("off_topic.irrelevant", "فقط سؤال فنی بپرسید")
    out = step_off_topic(Ctx(app=app, message={"from": {}}, chat_id="c3", text="سلام"))
    assert out is not None and out.text == "فقط سؤال فنی بپرسید"
    app.replies.set("command.start", "شروع سفارشی")
    from backend.pipeline import step_commands
    assert step_commands(Ctx(app=app, message={"from": {}}, chat_id="c4", text="/start")).text == "شروع سفارشی"


def test_rate_limit_message_uses_book():
    app = _app()
    app.replies.set("rate.limit", "حداکثر {limit} پیام ({window}) — صبر: {wait}")
    app.limiter.set_limits([(60, 1)])
    assert app.limiter.check("k1")[0] is None
    msg, _ = app.limiter.check("k1")
    assert msg.startswith("حداکثر 1 پیام (در هر دقیقه) — صبر:"), msg


def test_admin_api_roundtrip():
    from backend.admin import AdminAPI, HTTPError
    api = AdminAPI(_app())
    items = api.replies_list()["items"]
    assert {i["key"] for i in items} == set(REPLIES) and all(not i["custom"] for i in items)
    saved = api.reply_save({"key": "image.too_big"}, {"text": "تصویر بزرگ است!"})
    assert saved["custom"] and saved["text"] == "تصویر بزرگ است!"
    assert api.reply_reset({"key": "image.too_big"})["custom"] is False
    for call in (lambda: api.reply_save({"key": "x.y"}, {"text": "a"}), lambda: api.reply_reset({"key": "x.y"})):
        try:
            call()
        except HTTPError as exc:
            assert exc.status == 404
        else:
            raise AssertionError("کلید ناشناخته باید ۴۰۴ بدهد")
    try:
        api.reply_save({"key": "rate.long"}, {"text": "{bad}"})
    except ValueError:
        pass
    else:
        raise AssertionError("جانشین نامعتبر باید ValueError بدهد")


def test_every_reply_key_is_used_in_code():
    import ast
    used = set()
    for name in ("bot.py", "pipeline.py", "services.py"):
        for node in ast.walk(ast.parse((ROOT / "backend" / name).read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get"
                    and getattr(getattr(node.func, "value", None), "attr", "") == "replies"):
                used.add(node.args[0].value)
    assert used == set(REPLIES), f"ناهمخوان: بی‌استفاده={set(REPLIES) - used} ثبت‌نشده={used - set(REPLIES)}"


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
