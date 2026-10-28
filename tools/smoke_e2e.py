"""آزمون سرتاسری بدون شبکهٔ واقعی: یک سرور جعلی Bale + مدل بالا می‌آید، main.py واقعی اجرا می‌شود،
دو پیام می‌رسد (یکی مدل، یکی FAQ) و پاسخ‌ها، پایگاه داده و پنل بررسی می‌شوند."""
import json, os, signal, subprocess, sys, tempfile, threading, time, shutil, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sent, llm_calls, queue = [], [], []
lock = threading.Lock()

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path.endswith("/getUpdates"):
            time.sleep(0.3)
            with lock:
                res, queue[:] = list(queue), []
            out = {"ok": True, "result": res}
        elif self.path.endswith("/sendMessage"):
            sent.append(body); out = {"ok": True, "result": {}}
        elif self.path.endswith("/sendChatAction"):
            out = {"ok": True, "result": True}
        elif self.path.endswith("/chat/completions"):
            llm_calls.append(body)
            out = {"choices": [{"message": {"content": json.dumps({"needsReferral": False, "responseText": "پاسخ مدل جعلی"}, ensure_ascii=False)}}], "usage": {"prompt_tokens": 4321, "completion_tokens": 12}}
        else:
            out = {"ok": False}
        raw = json.dumps(out, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

def upd(i, chat, text):
    return {"update_id": i, "message": {"message_id": i, "date": int(time.time()), "chat": {"id": chat}, "text": text, "from": {"first_name": "تست"}}}

srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
tmp = Path(tempfile.mkdtemp())
for f in ("Knowledge_Base.md", "faq_aliases.txt"):
    shutil.copy(ROOT / "data" / f, tmp / f)
env = dict(os.environ, BALE_BOT_TOKEN="123:abc", LLM_API_KEY="k", OPERATOR_CHAT_ID="999", BALE_API_BASE=f"http://127.0.0.1:{port}",
           LLM_BASE_URL=f"http://127.0.0.1:{port}/v1", KNOWLEDGE_FILE=str(tmp / "Knowledge_Base.md"), FAQ_ALIASES_FILE=str(tmp / "faq_aliases.txt"),
           PUBLIC_CREDENTIALS_FILE=str(tmp / "none.txt"), DB_FILE=str(tmp / "bot.sqlite3"), ADMIN_SETTINGS_FILE=str(tmp / "as.json"),
           HISTORY_FILE=str(tmp / "n.csv"), ANNOUNCEMENTS_FILE=str(tmp / "n.json"), FAQS_FILE=str(tmp / "n2.json"), RATE_LIMITS_FILE=str(tmp / "n3.json"),
           ADMIN_PORT="8877", OPEN_BROWSER="0", POLL_TIMEOUT="0", PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT))
proc = subprocess.Popen([sys.executable, str(ROOT / "main.py")], env=env, cwd=str(tmp), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
try:
    time.sleep(2)
    with lock:
        queue += [upd(1, 11, "کد رهگیری خروجی RegisterDocumentRequest چیکار کنم؟"), upd(2, 12, "توکن را از کجا دریافت کنم؟"), upd(3, 13, "سلام")]
    for _ in range(40):
        time.sleep(0.25)
        if len([m for m in sent if m["chat_id"] in (11, 12, 13)]) >= 3: break
    by_chat = {m["chat_id"]: m["text"] for m in sent}
    assert "پاسخ مدل جعلی" in by_chat[11], by_chat
    assert "نقش تاجر" in by_chat[12] or "منوی" in by_chat[12], by_chat[12]
    assert len(llm_calls) == 1, len(llm_calls)
    assert "RegisterDocumentRequest" in llm_calls[0]["messages"][0]["content"]
    # پنل با توکن صفحه
    html = urllib.request.urlopen("http://127.0.0.2:8877/").read().decode()
    token = html.split('name="admin-token" content="')[1].split('"')[0]
    req = urllib.request.Request("http://127.0.0.2:8877/api/stats?days=1", headers={"X-Admin-Token": token})
    stats = json.loads(urllib.request.urlopen(req).read())
    assert stats["total"] == 3 and stats["llm_calls"] == 1 and stats["avg_in"] == 4321, stats
    assert stats["routes"] == {"model.answer": 1, "faq.direct": 1, "off_topic.irrelevant": 1}, stats["routes"]  # آمار به تفکیک کد مسیر

    def call(method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request("http://127.0.0.2:8877" + path, data=data, method=method, headers={"X-Admin-Token": token, "Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(r).read())

    reg = call("GET", "/api/routes")
    assert len(reg) == 19 and {"code", "category", "group", "label", "tone"} <= set(reg[0]), reg[:1]
    items = call("GET", "/api/replies")["items"]
    assert len(items) == 20 and not any(i["custom"] for i in items), [i["key"] for i in items if i["custom"]]
    saved = call("PUT", "/api/replies/image.too_big", {"text": "تصویر بزرگ است!"})
    assert saved["custom"] and saved["text"] == "تصویر بزرگ است!", saved
    assert call("POST", "/api/replies/image.too_big/reset", {})["custom"] is False
    # ارزیابی خودکار: باز کردن تب خودش اجرا را شروع می‌کند؛ هیچ دستور دستی لازم نیست
    st = call("GET", "/api/eval")
    for _ in range(80):
        if st["report"] and not st["running"] and not st["pending"]:
            break
        time.sleep(0.5)
        st = call("GET", "/api/eval")
    assert st["report"] and st["report"]["total"] > 100 and st["report"]["route_ok"] == st["report"]["total"], st["report"] and st["report"]["failures"][:3]
    col = call("GET", "/api/colloquial")
    assert col["pairs"]["بگیرم"] == "دریافت" and col["custom"] is False
    assert call("PUT", "/api/colloquial", {"pairs": {**col["pairs"], "میگیره": "دریافت"}})["custom"] is True
    assert call("POST", "/api/colloquial/reset", {})["custom"] is False
    case = call("POST", "/api/eval/cases", {"q": "سلام دوباره", "routes": ["off_topic.irrelevant"]})
    assert case["id"] and call("DELETE", f"/api/eval/cases/{case['id']}") == {"ok": True}
    print("OK  پاسخ‌ها:", {k: v[:30] for k, v in by_chat.items()}, "| آمار:", stats["groups"])
finally:
    proc.send_signal(signal.SIGINT)
    try:
        out = proc.communicate(timeout=10)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        proc.kill(); out = proc.communicate()[0].decode("utf-8", "replace")
    errors = [l for l in out.splitlines() if "[ERROR]" in l or "Traceback" in l]
    print("خطوط خطا در لاگ برنامه:", errors or "ندارد")
    if "--log" in sys.argv: print(out)
