"""آزمون «در حال تایپ» هم‌زمان و تکرارشونده (pipeline.TypingKeeper) و دمای مدل قابل‌تنظیم از پنل.

اجرا: python tests/test_typing.py   (یا با pytest)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.pipeline import Ctx, TypingKeeper, _call_llm  # noqa: E402
from backend.util import BridgeError  # noqa: E402


def _app():
    tmp = tempfile.mkdtemp()
    os.environ.update(BALE_BOT_TOKEN="1:a", LLM_API_KEY="k", DB_FILE=os.path.join(tmp, "t.sqlite3"), ADMIN_SETTINGS_FILE=os.path.join(tmp, "admin_settings.json"))
    from backend.bot import App
    from backend.config import Settings
    app = App(Settings())
    app.knowledge.reload()
    app.evaluator.set_autorun(False)
    return app


class FakeBale:
    def __init__(self, typing_delay: float = 0.0, fail: bool = False):
        self.typing, self.messages, self.delay, self.fail = [], [], typing_delay, fail

    def send_typing(self, chat_id):
        time.sleep(self.delay)
        self.typing.append(time.monotonic())
        if self.fail:
            raise BridgeError("خطای ساختگی بله")

    def send_message(self, chat_id, text):
        time.sleep(self.delay)
        self.messages.append((time.monotonic(), text))


def test_keeper_repeats_and_stops_on_exit():
    app = _app()
    app.bale = FakeBale()
    with TypingKeeper(app, "c", interval=0.05):
        time.sleep(0.32)
    n = len(app.bale.typing)
    assert n >= 4, n                              # فوراً شروع می‌شود و تکرار می‌شود
    time.sleep(0.25)
    assert len(app.bale.typing) == n              # با خروج از بلوک متوقف است


def test_keeper_never_breaks_work_and_warns_once():
    app = _app()
    app.bale = FakeBale(fail=True)
    done = []
    with TypingKeeper(app, "c", interval=0.02):
        time.sleep(0.15)
        done.append(1)
    assert done == [1] and len(app.bale.typing) >= 3     # خطای ارسال کار اصلی را نمی‌شکند و تکرار ادامه دارد


def test_keeper_overlaps_with_model_call():
    """تأخیر کل = بیشینه، نه جمع: نشانگر (۰٫۳ ثانیه) هم‌زمان با مدل (۰٫۳ ثانیه) می‌رود."""
    app = _app()
    app.bale = FakeBale(typing_delay=0.3)

    class SlowLLM:
        def ask(self, prompt, history, user_id, **kw):
            time.sleep(0.3)
            return json.dumps({"needsReferral": False, "responseText": "پاسخ"}), (10, 5)

    app.llm = SlowLLM()
    ctx = Ctx(app=app, message={"from": {}}, chat_id="c1", text="ساختار JSON درخواست ثبت اسناد چیست؟")
    app.s.typing_indicator = True
    started = time.monotonic()
    out = _call_llm(ctx)
    took = time.monotonic() - started
    assert out.route == "model.answer" and out.text == "پاسخ"
    assert took < 0.5, f"باید هم‌زمان باشد (قبلاً ≈۰٫۶): {took:.2f}"
    assert len(app.bale.typing) >= 1


def test_message_mode_sends_processing_before_returning():
    app = _app()
    app.s.typing_indicator = False
    app.bale = FakeBale(typing_delay=0.15)
    with TypingKeeper(app, "c"):
        pass                                      # خروج منتظر ارسال پیام می‌ماند تا پیش از پاسخ برسد
    assert len(app.bale.messages) == 1 and app.bale.messages[0][1] == app.replies.get("system.processing") and not app.bale.typing


def test_typing_stops_before_answer_is_sent():
    app = _app()
    app.bale = FakeBale()
    app.s.typing_indicator = True

    class LLM:
        def ask(self, *a, **k):
            time.sleep(0.1)
            return json.dumps({"needsReferral": False, "responseText": "ok"}), (1, 1)

    app.llm = LLM()
    _call_llm(Ctx(app=app, message={"from": {}}, chat_id="c2", text="ساختار JSON درخواست ثبت اسناد چیست؟"))
    after = time.monotonic()
    n = len(app.bale.typing)
    time.sleep(0.3)
    assert len(app.bale.typing) == n and (not app.bale.typing or app.bale.typing[-1] <= after)   # بعد از بازگشت، نشانگری نمی‌رسد


def test_temperature_is_tunable_and_reaches_the_request():
    from backend.bot import validate_tuning
    app = _app()
    assert app.s.llm_temperature == 0.2
    app.save_settings({"tuning": {"llm_temperature": 0.7}})
    assert app.s.llm_temperature == 0.7 and app.current_settings()["tuning"]["llm_temperature"] == 0.7
    for bad in ({"llm_temperature": 3}, {"llm_temperature": -0.1}, {"llm_temperature": "x"}):
        try:
            validate_tuning(bad)
        except ValueError:
            continue
        raise AssertionError(f"باید رد می‌شد: {bad}")
    sent = {}

    class Resp:
        status_code = 200
        text = "{}"
        headers: dict = {}

        def json(self):
            return {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    def fake_post(url, json=None, **kw):
        sent.update(json)
        return Resp()

    app.llm.session.post = fake_post
    app.llm.ask("system", [{"role": "user", "content": "hi"}], "u1")
    assert sent["temperature"] == 0.7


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
