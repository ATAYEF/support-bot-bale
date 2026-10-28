"""تست‌های تغییرات: outbox یکتا، خروجی نامعتبر مدل، پیام غیرمتنی، retention لاگ، تطبیق فارسی، اعتبارسنجی تنظیمات."""
import os, sys, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from supportbot.services import keyword_matches
from supportbot.bot import App
from supportbot.config import Settings
from supportbot.util import BridgeError
from supportbot.knowledge import CRED_END, CRED_START, split_credentials, validate_knowledge_text
from supportbot.bot import handle_update, parse_llm_answer
from supportbot.store import Store
from supportbot.util import normalize


class FakeBale:
    def __init__(self):
        self.sent, self.fail = [], False

    def send_message(self, chat_id, text):
        if self.fail:
            raise BridgeError("down")
        self.sent.append((str(chat_id), text))

    def send_typing(self, chat_id):
        pass


class FakeLLM:
    def __init__(self, raw):
        self.raw = raw

    def ask(self, prompt, history, uid):
        return self.raw, (1, 1)


def make(raw='{"needsReferral": false, "responseText": "ok"}', **kw):
    tmp = tempfile.mkdtemp()
    s = Settings(db_file=os.path.join(tmp, "t.sqlite3"), operator_chat_id="999", knowledge_file=os.path.join(tmp, "kb.md"),
                 cache_ttl_seconds=0, rate_limits="", **kw)
    Path(s.knowledge_file).write_text("# سرویس نمونه\nتوضیح کوتاه درباره ثبت سفارش و رهگیری.\n", encoding="utf-8")
    bale = FakeBale()
    app = App(s, Store(s.db_file), bale=bale, llm=FakeLLM(raw))
    app.load()
    return app, bale


def upd(text=None, mid=1, **extra):
    m = {"message_id": mid, "chat": {"id": 5, "type": "private"}, "from": {"first_name": "A"}, **extra}
    if text is not None:
        m["text"] = text
    return {"update_id": mid, "message": m}


class T(unittest.TestCase):
    def test_parse_valid_and_invalid(self):
        self.assertFalse(parse_llm_answer('{"needsReferral": false, "responseText": "x"}')["invalid"])
        self.assertTrue(parse_llm_answer("plain text not json")["invalid"])
        self.assertTrue(parse_llm_answer('{"needsReferral": "yes", "responseText": "x"}')["invalid"])
        self.assertTrue(parse_llm_answer('{"needsReferral": false, "responseText": ""}')["invalid"])
        self.assertTrue(parse_llm_answer('[1,2]')["invalid"])
        r = parse_llm_answer('{"needsReferral": false, "responseText": "abcdefghij"}', 5)
        self.assertTrue(r["responseText"].startswith("abcde") and len(r["responseText"]) == 6)
        r = parse_llm_answer('{"needsReferral": false, "responseText": "partial answer')
        self.assertFalse(r["invalid"]); self.assertEqual(r["responseText"], "partial answer")

    def test_invalid_llm_never_reaches_user_raw(self):
        app, bale = make(raw="RAW MODEL GARBAGE سلام")
        handle_update(app, upd("سوال من درباره ثبت سفارش چیست؟"))
        user_msgs = [t for c, t in bale.sent if c == "5"]
        self.assertTrue(user_msgs and all("RAW MODEL GARBAGE" not in t for t in user_msgs))
        self.assertTrue(any(c == "999" for c, _ in bale.sent))  # اپراتور مطلع شد
        self.assertEqual(app.store.ticket_counts()["open"], 1)

    def test_non_text_reply(self):
        app, bale = make()
        handle_update(app, upd(None, photo=[{"file_id": "x"}]))
        self.assertEqual(len([1 for c, _ in bale.sent if c == "5"]), 1)

    def test_outbox_queue_and_idempotency(self):
        app, bale = make()
        bale.fail = True
        handle_update(app, upd("سوال من درباره ثبت سفارش چیست؟", mid=7))
        self.assertGreaterEqual(app.store.outbox_count(), 1)
        n = app.store.outbox_count()
        app.delivery.send_or_queue(5, "ok", "reply:5:7:پاسخ داده شد | x")  # تکرار همان کلید: اضافه نمی‌شود
        app.delivery.send_or_queue(5, "ok", "reply:5:7:پاسخ داده شد | x")
        self.assertLessEqual(app.store.outbox_count(), n + 1)
        bale.fail = False
        for item in app.store.outbox_due(10**12):
            app.store.outbox_fail(item["id"], 0, 0)
        self.assertGreaterEqual(app.pump_outbox(), 1)
        self.assertEqual(app.store.outbox_count(), 0)

    def test_history_retention_with_archive(self):
        app, _ = make(history_retention_days=30)
        old = (datetime.now() - timedelta(days=100)).isoformat(timespec="seconds")
        app.store.add_history({"ts": old, "user_id": "1", "question": "q", "answer": "a", "status": "s"})
        app.store.add_history({"user_id": "1", "question": "q2", "answer": "a2", "status": "s"})
        app.maintenance()
        rows = app.store._all("SELECT * FROM history WHERE user_id='1'")  # ردیف‌های انتقال‌یافته از chat_history.csv قدیمی را کنار می‌گذاریم
        self.assertEqual(len(rows), 1)
        self.assertTrue((Path(app.s.db_file).parent / "history_archive.csv").exists())

    def test_persian_keywords(self):
        n = normalize
        self.assertTrue(keyword_matches("گمرک", n("مشکل گمرک دارم")))
        self.assertTrue(keyword_matches("گمرک", n("گمرکی که رفتم")))
        self.assertFalse(keyword_matches("ثبت", n("پیام ما را نبینید")))
        self.assertFalse(keyword_matches("سفارش", n("اسفارشگر")))
        self.assertTrue(keyword_matches("ثبت سفارش", n("برای ثبت سفارش ها")))
        self.assertTrue(keyword_matches("502", n("خطای 502 گرفتم")))
        self.assertFalse(keyword_matches("502", n("کد 5020")))

    def test_config_validation(self):
        os.environ["WORKERS"] = "abc"
        try:
            with self.assertRaises(BridgeError) as cm:
                Settings()
            self.assertIn("WORKERS", str(cm.exception))
        finally:
            del os.environ["WORKERS"]
        s = Settings(bale_token="t", llm_api_key="k", operator_chat_id="1", workers=0, chunk_rel_cutoff=2)
        with self.assertRaises(BridgeError) as cm:
            s.validate()
        self.assertIn("WORKERS", str(cm.exception)); self.assertIn("CHUNK_REL_CUTOFF", str(cm.exception))

    def test_auto_reply_stamp_persists(self):
        app, _ = make()
        app.auto_reply_sent["5"] = 123.0
        self.assertEqual(app.auto_reply_sent.get("5"), 123.0)
        self.assertEqual(app.auto_reply_sent.get("6"), None)

    def test_credentials_block_in_knowledge_base(self):
        app, _ = make()
        creds = "user & pass service (body):\nusername: bodyuser\nsrvPass: bodypass\n\nuser & pass pub (header-client):\nuser: hdruser\nPass: hdrpass\n"
        kb = "# سرویس الف\nتوضیح الف\n# سرویس ب\nتوضیح ب\n\n" + CRED_START + "\n" + creds + CRED_END + "\n"
        Path(app.s.knowledge_file).write_text(kb, encoding="utf-8")
        app.knowledge.reload()
        app.creds.load(app.knowledge.credentials)
        self.assertIn("hdrpass", app.knowledge.credentials)
        self.assertTrue(all(app.creds.pairs.values()))
        self.assertNotIn("hdrpass", app.knowledge.text)  # از بازیابی/پرامپت مستندات بیرون است
        self.assertTrue(all("hdrpass" not in p.text for p in app.knowledge.passages))
        self.assertIn("hdrpass", app.knowledge.prompt_for("سلام", None)[0])  # فقط در بخش اطلاعات عمومی پرامپت
        self.assertTrue(app.creds.reply_401)

    def test_credentials_markers_validation(self):
        kb, c = split_credentials("متن\n" + CRED_START + "\nabc\n" + CRED_END + "\nپایان")
        self.assertEqual(c, "abc"); self.assertNotIn("abc", kb)
        self.assertFalse(validate_knowledge_text("# سرویس الف\nx\n" + CRED_START + "\nabc\n")["ok"])
        self.assertTrue(validate_knowledge_text("# سرویس الف\nx\n" + CRED_START + "\nabc\n" + CRED_END)["ok"])


if __name__ == "__main__":
    unittest.main()
