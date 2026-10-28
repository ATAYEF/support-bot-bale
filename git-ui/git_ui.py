#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
گیت‌یار بله — رابط کاربری فارسی برای مدیریت نسخه‌ها (گیت) پروژهٔ ربات پشتیبانی
────────────────────────────────────────────────────────────────────────────
• فقط کتابخانهٔ استاندارد پایتون؛ هیچ نصب اضافه‌ای لازم نیست.
• اجرا:  دوبار کلیک روی START-GIT-UI.bat   (یا:  python git_ui.py)
• سپس مرورگر روی  http://127.0.0.1:8790  باز می‌شود.
• امنیت: سرور فقط روی 127.0.0.1 گوش می‌دهد و از بیرون قابل دسترسی نیست.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

APP_NAME = "گیت‌یار بله"
HOST = "127.0.0.1"
DEFAULT_PORT = 8790
MAX_BODY = 32 * 1024 * 1024          # سقف بدنهٔ درخواست (ذخیرهٔ فایل)
OUT_TAIL = 6000                      # سقف نگهداری خروجی هر دستور در ترمینال
_UI_DIR = Path(__file__).resolve().parent / "ui"

_lock = threading.RLock()            # قفل سراسری عملیات گیت (ابزار تک‌کاربره است)
_repo: dict = {"root": None}         # ریشهٔ مخزن فعال
_token: dict = {"value": None}       # توکن گیت‌هاب فقط در حافظهٔ همین اجرا
_termlog: deque = deque(maxlen=80)   # آخرین دستورهای اجراشده برای نمایش
_CFG_FILE = Path(__file__).resolve().parent / "git_ui_config.json"
_cfg: dict = {}                      # تنظیمات سبک ابزار (مثل مسیر پوشهٔ واسط هوش مصنوعی)


def _load_cfg():
    global _cfg
    try:
        _cfg = json.loads(_CFG_FILE.read_text(encoding="utf-8")) or {}
    except Exception:
        _cfg = {}


def _save_cfg():
    try:
        _CFG_FILE.write_text(json.dumps(_cfg, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    except Exception:
        pass


_load_cfg()

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".ttf": "font/ttf",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

GITIGNORE_TEMPLATE = """# ─── رمزها و تنظیمات محلی (هرگز وارد مخزن نشوند) ───
.env
.env.*
*.local
admin_settings.json
admin_access.json
git_ui_config.json

# ─── دیتابیس و داده‌های زمان اجرا ───
bot_data.sqlite3
*.sqlite3
*.sqlite3-wal
*.sqlite3-shm
*.db
data/
legacy/

# ─── پایتون ───
__pycache__/
*.py[cod]
*.egg-info/
.venv/
venv/
.pytest_cache/

# ─── لاگ و فایل‌های موقت ───
*.log
*.tmp
~$*

# ─── ابزارها و سیستم‌عامل ───
.idea/
.vscode/
.DS_Store
Thumbs.db
Desktop.ini
"""

# ─────────────────────────────── ابزارهای پایه ───────────────────────────────

def decode(b: bytes) -> str:
    """خروجی باینری گیت را با UTF-8 (و در خطا با cp1256) به متن تبدیل می‌کند."""
    for enc in ("utf-8", "cp1256", "latin-1"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", errors="replace")


def git_exe() -> str | None:
    return shutil.which("git")


def run_git(cwd: str | Path, args: list, timeout: int = 120, log: bool = True):
    """اجرای گیت با آرگومان‌های لیستی (بدون shell) و ثبت در ترمینال داخلی."""
    exe = git_exe()
    if not exe:
        return 127, "", "git روی این سیستم نصب نیست."
    cmd = [exe, "-c", "core.quotepath=false",
           "-c", "i18n.logoutputencoding=utf-8",
           "-c", "i18n.commitencoding=utf-8", "--no-pager"] + [str(a) for a in args]
    env = {**os.environ,
           "GIT_PAGER": "cat", "PAGER": "cat",
           "GIT_TERMINAL_PROMPT": "0",   # توقف ترمینالی ممنوع؛ پنجرهٔ ورود GCM ویندوز آزاد است
           "GIT_EDITOR": "true"}
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True,
                           timeout=timeout, env=env)
        rc, out, err = p.returncode, decode(p.stdout), decode(p.stderr)
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", "زمان اجرای دستور به پایان رسید."
    except Exception as e:  # نکتهٔ نادر: خطای خود پایتون
        rc, out, err = 1, "", str(e)
    if log:
        _termlog.append({
            "t": datetime.now().strftime("%H:%M:%S"),
            "cmd": " ".join(_mask(cmd[1:])),
            "cwd": str(cwd), "rc": rc,
            "out": out[-OUT_TAIL:], "err": err[-OUT_TAIL:],
        })
    return rc, out, err


def _mask(parts: list) -> list:
    """توکن احتمالی داخل URL را برای نمایش در ترمینال پوشانده می‌کند."""
    out = []
    for p in parts:
        out.append(re.sub(r"(://[^:/@]+:)[^@]+(@)", r"\1***\2", str(p)))
    return out


def ok(rc: int) -> bool:
    return rc == 0


def jload(handler) -> dict:
    n = int(handler.headers.get("Content-Length") or 0)
    if n <= 0:
        return {}
    if n > MAX_BODY:
        raise ValueError("بدنهٔ درخواست بیش از حد بزرگ است.")
    return json.loads(decode(handler.rfile.read(n)) or "{}")


def friendly(err: str) -> str:
    """خطاهای رایج گیت را به پیام فارسی قابل فهم تبدیل می‌کند."""
    e = (err or "").lower()
    if "not a git repository" in e:
        return "این پوشه هنوز مخزن گیت نیست؛ اول «ساخت مخزن» را بزنید."
    if "authentication failed" in e or "403" in e or "401" in e:
        return "احراز هویت ناموفق بود. توکن دسترسی را بررسی کنید یا دوباره وارد شوید."
    if "could not resolve host" in e or "unable to access" in e or "timed out" in e:
        return "اتصال به گیت‌هاب برقرار نشد؛ اینترنت/آدرس مخزن را بررسی کنید."
    if "repository not found" in e:
        return "مخزن روی گیت‌هاب پیدا نشد؛ آدرس را بررسی کنید و مطمئن شوید مخزن ساخته شده است."
    if "rejected" in e and "fetch first" in e:
        return "نسخهٔ سرور جلوتر است؛ اول «دریافت از گیت‌هاب (Pull)» را بزنید."
    if "non-fast-forward" in e:
        return "ارسال رد شد؛ تاریخچهٔ محلی با سرور هم‌خوان نیست. اول Pull بگیرید."
    if "merge conflict" in e or "automatic merge failed" in e or "conflict" in e:
        return "ادغام خودکار ممکن نشد؛ فایل‌های دارای تعارض در بخش «ادغام» آمادهٔ حل‌شدن‌اند."
    if "please tell me who you are" in e:
        return "نام و ایمیل گیت تنظیم نشده؛ در بخش «خانه ← تنظیم هویت» آن را وارد کنید."
    if "no upstream" in e or "has no upstream" in e:
        return "برای این شاخه هنوز مقصدی روی سرور تعیین نشده؛ دوباره ارسال کنید تا تنظیم شود."
    if "permission denied" in e:
        return "دسترسی فایل کافی نیست؛ مطمئن شوید برنامه یا فایل دیگری آن را قفل نکرده است."
    return err.strip() or "خطای نامشخص."


def _apply_token(url: str, token: str | None) -> str:
    """توکن را فقط برای همین یک فراخوانی داخل URL https جاسازی می‌کند."""
    if not token:
        return url
    m = re.match(r"^https://(.+)$", url.strip())
    if not m:
        return url
    return f"https://x-access-token:{token}@{m.group(1)}"


# ─────────────────────────── محاسبات روی مخزن ───────────────────────────

def resolve_root(path: str) -> tuple[bool, str]:
    """پوشهٔ انتخاب‌شده فقط خودش باید .git داشته باشد؛
    عمداً به مخزن‌های پوشه‌های بالاسر سرک نمی‌کشیم تا ابزار قابل پیش‌بینی و امن بماند."""
    if not path or not Path(path).is_dir():
        return False, "مسیر داده‌شده یک پوشهٔ معتبر نیست."
    p = Path(path).resolve()
    if (p / ".git").exists():          # پوشهٔ .git یا فایل آن (worktree)
        return True, str(p)
    return False, ""


def is_merging(root: str) -> bool:
    return Path(root, ".git", "MERGE_HEAD").exists()


def get_status(root: str) -> dict:
    rc, out, err = run_git(root, ["status", "--porcelain=v1", "-b",
                                  "--untracked-files=all"])
    if not ok(rc):
        return {"error": friendly(err or out)}
    staged, unstaged, untracked, conflicts = [], [], [], []
    branch, ahead, behind, upstream = "—", 0, 0, None
    for ln in out.splitlines():
        if ln.startswith("## "):
            rest = ln[3:]
            m0 = re.search(r"No commits yet on (\S+)", rest)
            if m0:                      # مخزن تازه‌ساز بدون هیچ نسخه
                branch = m0.group(1)
                continue
            m = re.match(r"([^.\s]+)(?:\.\.\.(\S+))?(?:\s+\[(?:ahead (\d+))?"
                         r"(?:,? ?behind (\d+))?\])?", rest)
            if m:
                branch = m.group(1)
                upstream = m.group(2)
                ahead = int(m.group(3) or 0)
                behind = int(m.group(4) or 0)
            continue
        if not ln.strip():
            continue
        x, y, path = ln[:2][0], ln[:2][1], ln[3:].strip()
        orig = None
        if " -> " in path:               # تغییر نام: «قدیمی -> جدید»
            orig, path = path.split(" -> ", 1)
        item = {"x": x, "y": y, "path": path, "orig": orig}
        if x == "?" and y == "?":
            untracked.append(item)
        elif x in "U" or y in "U" or (x == "A" and y == "A") or (x == "D" and y == "D"):
            conflicts.append(item)
        else:
            if x not in (" ", "?"):
                staged.append(item)
            if y != " " and y != "?":
                unstaged.append(item)
    return {"branch": branch, "upstream": upstream, "ahead": ahead,
            "behind": behind, "staged": staged, "unstaged": unstaged,
            "untracked": untracked, "conflicts": conflicts,
            "merging": is_merging(root)}


def get_log(root: str, limit: int = 60) -> list:
    rc, out, err = run_git(root, ["log", f"-n{limit}", "--date=iso-strict",
        "--pretty=format:%H\x1f%h\x1f%an\x1f%ad\x1f%s\x1f%P\x1e"])
    if not ok(rc):
        return []
    items = []
    for rec in out.split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        f = rec.split("\x1f")
        items.append({"hash": f[0], "short": f[1], "author": f[2],
                      "date": f[3], "subject": f[4],
                      "parents": f[5].split() if len(f) > 5 and f[5] else []})
    return items


def get_refs(root: str) -> dict:
    locals_, remotes, tags = [], [], []
    rc, out, _ = run_git(root, ["for-each-ref", "--format=%(refname)%09%(objectname:short)",
                                "refs/heads", "refs/remotes", "refs/tags"])
    if ok(rc):
        for ln in out.splitlines():
            parts = ln.split("\t")
            if len(parts) != 2:
                continue
            full, short = parts
            name = full.replace("refs/heads/", "").replace("refs/remotes/", "")
            rec = {"name": name, "short": short}
            if full.startswith("refs/heads/"):
                rec["kind"] = "local"
                locals_.append(rec)
            elif full.startswith("refs/remotes/"):
                if not name.endswith("/HEAD"):
                    rec["kind"] = "remote"
                    remotes.append(rec)
            else:
                rec["kind"] = "tag"
                tags.append(rec)
    current = None
    rc, out, _ = run_git(root, ["branch", "--show-current"])
    if ok(rc):
        current = out.strip() or None
    return {"local": locals_, "remote": remotes, "tags": tags, "current": current}


def numstat(root: str, spec: list) -> list:
    """خروجی --numstat به جدول (فایل، افزوده، حذف‌شده) تبدیل می‌شود."""
    rc, out, _ = run_git(root, ["diff", "--no-color", "--find-renames",
                                "--numstat"] + spec)
    if not ok(rc):
        return []
    rows = []
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3:
            add, dele, path = parts[0], parts[1], "\t".join(parts[2:])
            rows.append({"path": path,
                         "add": add if add == "-" else int(add),
                         "del": dele if dele == "-" else int(dele),
                         "binary": add == "-"})
    return rows


def diff_text(root: str, spec: list) -> str:
    rc, out, err = run_git(root, ["diff", "--no-color", "--find-renames"] + spec)
    return out if ok(rc) else f"[خطا] {friendly(err or out)}"


def list_untracked_content_diffs(root: str) -> dict:
    """برای فایل‌های جدیدِ هنوز ثبت‌نشده، تفاوت «از هیچ» ساخته می‌شود."""
    st = get_status(root)
    if st.get("error"):
        return {}
    result = {}
    for it in st.get("untracked", []):
        rc, out, _ = run_git(root, ["diff", "--no-color", "--no-index",
                                    "--", os.devnull, it["path"]], log=False)
        result[it["path"]] = out if ok(rc) or rc == 1 else ""
    return result


def remote_info(root: str) -> dict:
    rc, out, _ = run_git(root, ["remote", "-v"])
    url = None
    if ok(rc):
        for ln in out.splitlines():
            parts = ln.split()
            if len(parts) >= 2 and parts[-1] == "(fetch)":
                url = parts[1]
                break
    return {"url": url}


# ─────────────────────────────── عملیات API ───────────────────────────────

def api_env():
    return {
        "app": APP_NAME,
        "git": shutil.which("git") or None,
        "gitVersion": _git_version(),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "port": HANDLER.port,
        "defaultPath": str(Path(__file__).resolve().parent),
        "home": str(Path.home()),
        "inboxPath": _cfg.get("inboxPath") or None,
    }


def _git_version():
    exe = git_exe()
    if not exe:
        return None
    try:
        p = subprocess.run([exe, "--version"], capture_output=True, timeout=10)
        return decode(p.stdout).strip().replace("git version ", "")
    except Exception:
        return None


def api_repo_open(body: dict):
    path = (body.get("path") or "").strip()
    found, root = resolve_root(path)
    _repo["root"] = root if found else None
    if not found:
        p = Path(path)
        return {"isRepo": False,
                "dirExists": p.is_dir(),
                "note": "این پوشه مخزن گیت نیست. اگر همین پوشهٔ پروژه است، «ساخت مخزن» را بزنید."}
    return {"isRepo": True, **repo_summary(root)}


def repo_summary(root: str) -> dict:
    st = get_status(root)
    log = get_log(root, 1)
    rem = remote_info(root)
    return {"root": root, "status": st, "lastCommit": log[0] if log else None,
            "remote": rem["url"], "merging": is_merging(root)}


def api_repo_init(body: dict):
    path = (body.get("path") or "").strip()
    p = Path(path)
    if not p.is_dir():
        return {"error": "پوشهٔ پروژه پیدا نشد؛ مسیر را بررسی کنید."}
    found, root = resolve_root(path)
    if found:
        _repo["root"] = root
        return {"isRepo": True, "already": True, **repo_summary(root)}
    rc, out, err = run_git(path, ["init", "-b", "main"])
    if not ok(rc):
        rc2, _, err2 = run_git(path, ["init"])
        if not ok(rc2):
            return {"error": friendly(err2 or err)}
        run_git(path, ["symbolic-ref", "HEAD", "refs/heads/main"])
    found, root = resolve_root(path)
    _repo["root"] = root
    return {"isRepo": True, "created": True, **repo_summary(root)}


def api_identity(body: dict):
    """تنظیم user.name / user.email فقط برای همین مخزن (بدون دستور ترمینال)."""
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    name = (body.get("name") or "").strip()
    email = (body.get("email") or "").strip()
    if name:
        rc, _, err = run_git(root, ["config", "user.name", name])
        if not ok(rc):
            return {"error": friendly(err)}
    if email:
        rc, _, err = run_git(root, ["config", "user.email", email])
        if not ok(rc):
            return {"error": friendly(err)}
    _, out, _ = run_git(root, ["config", "user.name"], log=False)
    n = out.strip()
    _, out, _ = run_git(root, ["config", "user.email"], log=False)
    e = out.strip()
    return {"name": n, "email": e}


def api_stage(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    files = body.get("files") or []
    if body.get("all"):
        rc, _, err = run_git(root, ["add", "-A"])
    elif files:
        rc, _, err = run_git(root, ["add", "--", *files])
    else:
        return {"error": "فایلی انتخاب نشده است."}
    return {"ok": ok(rc)} if ok(rc) else {"error": friendly(err)}


def api_pick_folder(h, body):
    """پنجرهٔ بومی انتخاب پوشه (tkinter — جزو پایتون) روی همان رایانه‌ای که ابزار اجرا می‌شود.
    بدنهٔ اختیاری: {"title": ...، "initial": مسیر شروع} — برای هم پوشهٔ پروژه و هم پوشهٔ واسط."""
    dlg_title = (body.get("title") or "پوشهٔ پروژه را انتخاب کنید")
    initialdir = (body.get("initial") or _repo.get("root")
                  or _cfg.get("inboxPath") or os.getcwd())

    def _dialog(q):
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            root.update()
            path = filedialog.askdirectory(
                title=dlg_title,
                initialdir=initialdir if Path(initialdir).is_dir() else os.getcwd())
            try:
                root.destroy()
            except Exception:
                pass
            q.put(path or "")
        except Exception:
            q.put(None)
    q = queue.Queue()
    threading.Thread(target=_dialog, args=(q,), daemon=True).start()
    result = {"ok": False, "reason": "unsupported",
              "error": "پنجرهٔ انتخاب پوشه در این سیستم در دسترس نیست؛ مسیر را دستی وارد کنید."}
    try:
        path = q.get(timeout=600)  # حداکثر ۱۰ دقیقه منتظر انتخاب کاربر
        if path is None:
            pass
        elif path == "":
            result = {"ok": True, "path": "", "canceled": True}  # کاربر انصراف داد
        else:
            result = {"ok": True, "path": os.path.normpath(path)}
    except queue.Empty:
        result = {"ok": False, "reason": "timeout",
                  "error": "زمان انتظار برای انتخاب پوشه تمام شد؛ دوباره تلاش کنید."}
    return result


def api_unstage(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    files = body.get("files") or []
    if body.get("all"):
        rc, _, err = run_git(root, ["reset"])
    else:
        rc, _, err = run_git(root, ["reset", "--", *files])
    return {"ok": ok(rc)} if ok(rc) else {"error": friendly(err)}


def api_commit(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    msg = (body.get("message") or "").strip()
    if not msg:
        return {"error": "برای ثبت نسخه، یک توضیح بنویسید."}
    if is_merging(root):
        rc, _, err = run_git(root, ["commit", "-m", msg])
    else:
        rc, _, err = run_git(root, ["commit", "-m", msg])
    if not ok(rc):
        e = err or ""
        if "nothing to commit" in e.lower() or "nothing added to commit" in e.lower():
            return {"error": "تغییری برای ثبت وجود ندارد."}
        if "please tell me who you are" in e.lower():
            return {"error": friendly(e)}
        return {"error": friendly(e)}
    _, out, _ = run_git(root, ["rev-parse", "--short", "HEAD"], log=False)
    return {"ok": True, "short": out.strip()}


def api_diff(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    frm = (body.get("from") or "HEAD").strip() or "HEAD"
    to = (body.get("to") or "").strip()
    file = (body.get("file") or "").strip()
    want_numstat = body.get("numstat", False)
    spec = []
    if to and to != "WORK":
        spec += [frm, to]
    elif to == "WORK":
        spec += [frm]
    else:
        spec += [frm]
    if file:
        spec += ["--", file]
    if want_numstat:
        return {"rows": numstat(root, spec)}
    text = diff_text(root, spec)
    extra = ""
    if not to and frm in ("HEAD",) and not file:
        for path, d in list_untracked_content_diffs(root).items():
            extra += d
    return {"text": text + (extra if extra else "")}


def api_commit_files(body: dict):
    """فایل‌های تغییر یافتهٔ یک commit نسبت به والدش."""
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    ref = body.get("ref") or "HEAD"
    rc, out, err = run_git(root, ["show", "--numstat", "--format=",
                                  "--find-renames", ref])
    if not ok(rc):
        return {"error": friendly(err)}
    rows = []
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3:
            rows.append({"path": "\t".join(parts[2:]),
                         "add": parts[0], "del": parts[1]})
    return {"rows": rows}


def api_file_get(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    path = (body.get("path") or "").strip()
    ref = (body.get("ref") or "WORK").strip()
    target = (Path(root) / path).resolve()
    if not str(target).startswith(str(Path(root).resolve())):
        return {"error": "مسیر فایل نامعتبر است."}
    if ref == "WORK":
        if not target.is_file():
            return {"error": "فایل پیدا نشد."}
        raw = target.read_bytes()
    else:
        rc, out_b, err = run_git_bytes(root, ["show", f"{ref}:{path}"])
        if not ok(rc):
            return {"error": "این فایل در نسخهٔ انتخاب‌شده وجود ندارد."}
        raw = out_b
    if b"\x00" in raw[:8000]:
        return {"binary": True, "path": path}
    return {"path": path, "ref": ref, "content": decode(raw)}


def run_git_bytes(root: str, args: list):
    exe = git_exe()
    if not exe:
        return 127, b"", b"git not found"
    env = {**os.environ, "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0"}
    try:
        p = subprocess.run([exe, *args], cwd=str(root), capture_output=True,
                           timeout=60, env=env)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return 1, b"", str(e).encode()


def api_file_save(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    path = (body.get("path") or "").strip()
    target = (Path(root) / path).resolve()
    if not str(target).startswith(str(Path(root).resolve())):
        return {"error": "مسیر فایل نامعتبر است."}
    if "content" in body:                # نوشتن محتوا (برای حل تعارض)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((body.get("content") or "").encode("utf-8"))
    if body.get("stage"):                # علامت‌گذاری «حل شد»
        rc, _, err = run_git(root, ["add", "--", path])
        if not ok(rc):
            return {"error": friendly(err)}
    return {"ok": True}


def api_branch_create(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    name = (body.get("name") or "").strip()
    if not re.fullmatch(r"[\w./\-]+", name) or name.startswith("-"):
        return {"error": "نام شاخه فقط حروف/عدد/خط تیره/کَسری می‌تواند باشد."}
    rc, _, err = run_git(root, ["branch", name] + ([body["from"]] if body.get("from") else []))
    return {"ok": ok(rc)} if ok(rc) else {"error": friendly(err)}


def api_branch_switch(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    name = (body.get("name") or "").strip()
    rc, _, err = run_git(root, ["switch", name])
    if not ok(rc):
        if "would be overwritten" in err.lower() or "untracked working tree" in err.lower():
            return {"error": "تغییرات ذخیره‌نشده مانع جابه‌جایی است؛ اول commit کنید."}
        return {"error": friendly(err)}
    return {"ok": True}


def api_branch_delete(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    name = (body.get("name") or "").strip()
    rc, _, err = run_git(root, ["branch", "-D", name])
    return {"ok": ok(rc)} if ok(rc) else {"error": friendly(err)}


def api_merge(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    if is_merging(root):
        return {"error": "یک ادغام نیمه‌کاره باز است؛ اول آن را تمام یا لغو کنید.",
                "conflicts": get_status(root).get("conflicts", [])}
    branch = (body.get("branch") or "").strip()
    rc, out, err = run_git(root, ["merge", "--no-edit", branch], timeout=300)
    if ok(rc):
        return {"ok": True, "output": (out or err).strip()[-3000:]}
    st = get_status(root)
    if st.get("conflicts"):
        return {"conflict": True, "conflicts": st["conflicts"],
                "message": "ادغام خودکار کامل نشد؛ فایل‌های تعارض‌دار را در همین صفحه حل کنید."}
    return {"error": friendly(err or out)}


def api_merge_state():
    root = _repo.get("root")
    if not root or not is_merging(root):
        return {"merging": False}
    st = get_status(root)
    _, msg, _ = run_git(root, ["show", "-s", "--format=%s", "MERGE_HEAD"],
                        log=False)
    rc, other, _ = run_git(root, ["name-rev", "--name-only", "MERGE_HEAD"],
                           log=False)
    return {"merging": True, "conflicts": st.get("conflicts", []),
            "otherBranch": other.strip() if ok(rc) else "",
            "staged": st.get("staged", [])}


def api_backup():
    """پشتیبان‌گیری فوری: ثبت تغییرات + ارسال به سرور (اگر وصل باشد)."""
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    steps = []
    rc, _, err = run_git(root, ["add", "-A"])
    steps.append({"step": "آماده‌سازی فایل‌ها", "ok": ok(rc),
                  "detail": err.strip() if not ok(rc) else ""})
    st = get_status(root)
    if st.get("error"):
        return {"error": st["error"], "steps": steps}
    committed = False
    if st["staged"]:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        rc, _, err = run_git(root, ["commit", "-m",
                                    f"پشتیبان‌گیری خودکار — {stamp}"])
        committed = ok(rc)
        steps.append({"step": "ثبت نسخهٔ جدید", "ok": committed,
                      "detail": "" if committed else friendly(err)})
    else:
        steps.append({"step": "ثبت نسخهٔ جدید", "ok": True,
                      "detail": "تغییر تازه‌ای نبود."})
    rem = remote_info(root)
    pushed = False
    if rem["url"]:
        branch = get_status(root).get("branch") or "main"
        rc, _, err = run_git(root, ["push", "-u", "origin", branch],
                             timeout=300)
        pushed = ok(rc)
        steps.append({"step": "ارسال به گیت‌هاب", "ok": pushed,
                      "detail": "" if pushed else friendly(err)})
    else:
        steps.append({"step": "ارسال به گیت‌هاب", "ok": False,
                      "detail": "هنوز به مخزن اینترنتی وصل نشده‌اید (اختیاری)."})
    return {"ok": True, "steps": steps}


def api_remote_set(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    url = (body.get("url") or "").strip()
    if not re.match(r"^(https://|git@|ssh://|file:/|/)", url):
        return {"error": "آدرس مخزن معتبر نیست (مثال: https://github.com/user/repo.git)"}
    rc, _, err = run_git(root, ["remote", "remove", "origin"], log=False)
    rc, _, err = run_git(root, ["remote", "add", "origin", url])
    if not ok(rc):
        return {"error": friendly(err)}
    return {"ok": True, "url": url}


def api_push(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    token = (body.get("token") or _token.get("value") or "").strip() or None
    if body.get("token"):
        _token["value"] = token
    rem = remote_info(root)
    if not rem["url"]:
        return {"error": "هنوز آدرس مخزن اینترنتی تنظیم نشده است."}
    branch = get_status(root).get("branch") or "main"
    url = _apply_token(rem["url"], token)
    rc, out, err = run_git(root, ["push", "-u", url, branch], timeout=600)
    if ok(rc):
        return {"ok": True, "output": (out or err).strip()[-3000:]}
    e = (err or "").lower()
    if "could not read username" in e or "terminal prompts disabled" in e or "authentication" in e:
        return {"error": "گیت نتوانست وارد حساب گیت‌هاب شود. توکن دسترسی را در کادر پایین بگذارید و دوباره ارسال کنید.",
                "needAuth": True}
    return {"error": friendly(err or out)}


def api_pull(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    token = (body.get("token") or _token.get("value") or "").strip() or None
    if body.get("token"):
        _token["value"] = token
    rem = remote_info(root)
    if not rem["url"]:
        return {"error": "هنوز آدرس مخزن اینترنتی تنظیم نشده است."}
    rc, out, err = run_git(root, ["pull", "--no-edit",
                                  _apply_token(rem["url"], token)],
                           timeout=600)
    if ok(rc):
        return {"ok": True, "output": (out or err).strip()[-3000:]}
    st = get_status(root)
    if st.get("conflicts"):
        return {"conflict": True, "conflicts": st["conflicts"],
                "message": "دریافت با تعارض همراه بود؛ بخش «ادغام» را ببینید."}
    e = (err or "").lower()
    if "could not read username" in e or "terminal prompts disabled" in e or "authentication" in e:
        return {"error": "گیت نتوانست وارد حساب گیت‌هاب شود. توکن دسترسی را وارد کنید.",
                "needAuth": True}
    return {"error": friendly(err or out)}


def api_ignore(body: dict):
    root = _repo.get("root")
    if not root:
        return {"error": "اول یک مخزن باز کنید."}
    if body.get("action") == "save":
        (Path(root) / ".gitignore").write_text(body.get("content") or "",
                                               encoding="utf-8")
    p = Path(root) / ".gitignore"
    return {"exists": p.is_file(),
            "content": p.read_text(encoding="utf-8") if p.is_file() else ""}


def api_termlog():
    return {"items": list(_termlog)}


# ─────────────────────── صندوق فایل‌های نو (پوشهٔ واسط) ───────────────────────

def _inside(base: Path, target: Path) -> bool:
    """بررسی اینکه مسیر هدف واقعاً داخل پوشهٔ پایه است (ضد خروج از مسیر)."""
    try:
        return str(target.resolve()).startswith(str(base.resolve()) + os.sep)
    except Exception:
        return False


def _clean_rel(raw: str) -> str | None:
    """مسیر نسبی امن (با /) — در صورت مشکوک بودن None برمی‌گرداند."""
    rel = str(raw or "").strip().replace("\\", "/").lstrip("/")
    if not rel or rel.endswith("/"):
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or parts[0] == ".git":
        return None
    return rel


def _looks_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return b"\x00" in f.read(8000)
    except Exception:
        return True


def api_inbox_set(body: dict):
    """ثبت و به‌خاطرسپاری پوشهٔ واسط فایل‌های نو برای اجراهای بعدی."""
    p = (body.get("path") or "").strip()
    if not p or not Path(p).is_dir():
        return {"error": "این مسیر یک پوشهٔ معتبر نیست."}
    p = os.path.normpath(p)
    _cfg["inboxPath"] = p
    _save_cfg()
    return {"ok": True, "path": p}


INBOX_COMPARE_CAP = 30 * 1024 * 1024   # سقف مقایسهٔ متنی هر فایل
INBOX_MAX_FILES = 800                  # سقف تعداد فایل فهرست‌شده


def api_inbox_scan(body: dict):
    """فهرست فایل‌های پوشهٔ واسط + مقایسهٔ تک‌تک با نسخهٔ موجود در پروژه."""
    inbox = (body.get("path") or _cfg.get("inboxPath") or "").strip()
    if not inbox or not Path(inbox).is_dir():
        return {"error": "پوشهٔ فایل‌های نو معتبر نیست؛ آن را انتخاب کنید."}
    root = _repo.get("root")
    if not root:
        return {"error": "اول پوشهٔ پروژه را در «خانه» باز کنید."}
    base = Path(inbox).resolve()
    rroot = Path(root).resolve()
    files, total = [], 0
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(d for d in dns
                        if not d.startswith(".") and d != "__pycache__")
        for fn in sorted(fns):
            if fn.startswith("."):
                continue                      # فایل‌های مخفی سیستم جایی در پروژه ندارند
            fp = Path(dp) / fn
            try:
                rel = fp.relative_to(base).as_posix()
                st_info = fp.stat()
                size, mt = st_info.st_size, st_info.st_mtime
            except Exception:
                continue
            total += 1
            if total > INBOX_MAX_FILES:
                break
            rec = {"rel": rel, "size": size,
                   "mtime": datetime.fromtimestamp(mt).isoformat(timespec="seconds")}
            if size > INBOX_COMPARE_CAP:
                rec.update({"status": "big", "binary": True})
            else:
                dst = rroot.joinpath(*rel.split("/"))
                if not dst.is_file():
                    rec.update({"status": "new", "binary": _looks_binary(fp)})
                else:
                    try:
                        same = dst.read_bytes() == fp.read_bytes()
                    except Exception:
                        same = False
                    rec.update({"status": "same" if same else "changed",
                                "binary": _looks_binary(fp) or _looks_binary(dst)})
            files.append(rec)
        if total > INBOX_MAX_FILES:
            break
    order = {"changed": 0, "new": 1, "big": 2, "same": 3}
    files.sort(key=lambda f: (order.get(f["status"], 4), f["rel"]))
    return {"inbox": str(base), "root": root, "files": files,
            "truncated": total > INBOX_MAX_FILES}


def api_inbox_diff(body: dict):
    """تفاضل متنی یک فایل پوشهٔ واسط با نسخهٔ همان فایل در پروژه."""
    root = _repo.get("root")
    if not root:
        return {"error": "اول پوشهٔ پروژه را در «خانه» باز کنید."}
    inbox = _cfg.get("inboxPath") or ""
    if not inbox or not Path(inbox).is_dir():
        return {"error": "اول پوشهٔ فایل‌های نو را انتخاب کنید."}
    rel = _clean_rel(body.get("rel"))
    if not rel:
        return {"error": "مسیر فایل نامعتبر است."}
    base = Path(inbox).resolve()
    src = base.joinpath(*rel.split("/"))
    if not _inside(base, src) or not src.is_file():
        return {"error": "فایل در پوشهٔ فایل‌های نو پیدا نشد؛ «مقایسه با پروژه» را دوباره بزنید."}
    dst = Path(root).resolve().joinpath(*rel.split("/"))
    exists = dst.is_file() and _inside(Path(root).resolve(), dst)
    try:
        sb = src.read_bytes()
        db = dst.read_bytes() if exists else b""
    except Exception as e:
        return {"error": f"خواندن فایل ممکن نشد: {e}"}
    if b"\x00" in sb[:8000] or (exists and b"\x00" in db[:8000]):
        return {"binary": True, "projectExists": exists,
                "text": "",
                "note": "حداقل یکی از دو نسخه باینری است؛ مقایسهٔ متنی ممکن نیست. اگر مطمئنید نسخهٔ نو درست است، «انتقال» را بزنید."}
    a = decode(db).splitlines()
    b = decode(sb).splitlines()
    if exists and a == b:
        return {"same": True, "projectExists": True, "text": ""}
    diff = difflib.unified_diff(
        a, b,
        fromfile=(f"پروژه (فعلی) — {rel}" if exists
                  else f"(در پروژه موجود نیست) — {rel}"),
        tofile=f"فایل نو (پوشهٔ واسط) — {rel}", lineterm="")
    text = "\n".join(diff)
    if len(text) > 200_000:
        text = text[:200_000] + "\n… (تفاضل بسیار طولانی بود و کوتاه شد)"
    return {"text": text, "projectExists": exists, "same": False}


def api_inbox_transfer(body: dict):
    """کپی فایل‌های انتخابی از پوشهٔ واسط به پروژه (فایل موجود جایگزین می‌شود)."""
    root = _repo.get("root")
    if not root:
        return {"error": "اول پوشهٔ پروژه را در «خانه» باز کنید."}
    inbox = _cfg.get("inboxPath") or ""
    if not inbox or not Path(inbox).is_dir():
        return {"error": "اول پوشهٔ فایل‌های نو را انتخاب کنید."}
    files = body.get("files") or []
    if not files:
        return {"error": "فایلی انتخاب نشده است."}
    base = Path(inbox).resolve()
    rroot = Path(root).resolve()
    results, n = [], 0
    for raw in files:
        rel = _clean_rel(raw)
        if not rel:
            results.append({"rel": str(raw), "ok": False, "error": "مسیر نامعتبر است."})
            continue
        src = base.joinpath(*rel.split("/"))
        dst = rroot.joinpath(*rel.split("/"))
        if not _inside(base, src) or not src.is_file():
            results.append({"rel": rel, "ok": False,
                            "error": "در پوشهٔ واسط پیدا نشد."})
            continue
        if not _inside(rroot, dst):
            results.append({"rel": rel, "ok": False,
                            "error": "مقصد داخل پروژه نیست."})
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
            results.append({"rel": rel, "ok": True})
        except Exception as e:
            results.append({"rel": rel, "ok": False,
                            "error": "کپی نشد (فایل قفل باشد؟): " + str(e)})
    return {"ok": n > 0 and n == len(files), "copied": n, "results": results}


# ───────────────────────────── سرور HTTP ─────────────────────────────

ROUTES_GET = {
    "/api/env": lambda h, b: api_env(),
    "/api/summary": lambda h, b: ({"isRepo": bool(_repo.get("root")),
                                   "empty": True} if not _repo.get("root")
                                  else {"isRepo": True, **repo_summary(_repo["root"])}),
    "/api/refs": lambda h, b: get_refs(_repo["root"]) if _repo.get("root")
                              else {"error": "اول یک مخزن باز کنید."},
    "/api/log": lambda h, b: {"items": get_log(_repo["root"],
                                  int(parse_qs(urlparse(h.path).query)
                                      .get("limit", ["60"])[0]))}
                              if _repo.get("root") else {"error": "اول یک مخزن باز کنید."},
    "/api/merge/state": lambda h, b: api_merge_state(),
    "/api/ignore": lambda h, b: api_ignore({"action": "get"}),
    "/api/termlog": lambda h, b: api_termlog(),
}

ROUTES_POST = {
    "/api/repo/open": api_repo_open,
    "/api/pick-folder": api_pick_folder,
    "/api/repo/init": api_repo_init,
    "/api/identity": api_identity,
    "/api/stage": api_stage,
    "/api/unstage": api_unstage,
    "/api/commit": api_commit,
    "/api/diff": api_diff,
    "/api/commit/files": api_commit_files,
    "/api/file/get": api_file_get,
    "/api/file/save": api_file_save,
    "/api/branch/create": api_branch_create,
    "/api/branch/switch": api_branch_switch,
    "/api/branch/delete": api_branch_delete,
    "/api/merge": api_merge,
    "/api/merge/abort": lambda h, b: (lambda r:
        {"ok": ok(r[0])} if ok(r[0]) else {"error": friendly(r[2])})(
        run_git(_repo["root"], ["merge", "--abort"]) if _repo.get("root")
        else (1, "", "مخزنی باز نیست.")),
    "/api/backup": lambda h, b: api_backup(),
    "/api/remote/set": api_remote_set,
    "/api/remote/remove": lambda h, b: (lambda r:
        {"ok": ok(r[0])} if ok(r[0]) else {"error": friendly(r[2])})(
        run_git(_repo["root"], ["remote", "remove", "origin"], log=False)
        if _repo.get("root") else (1, "", "مخزنی باز نیست.")),
    "/api/push": api_push,
    "/api/pull": api_pull,
    "/api/ignore": lambda h, b: api_ignore(b),
    "/api/inbox/set": api_inbox_set,
    "/api/inbox/scan": api_inbox_scan,
    "/api/inbox/diff": api_inbox_diff,
    "/api/inbox/transfer": api_inbox_transfer,
}


class HANDLER(BaseHTTPRequestHandler):
    server_version = "BaleGitYar/1.0"
    protocol_version = "HTTP/1.1"
    port = DEFAULT_PORT

    def log_message(self, fmt, *args):
        pass  # لاگ پراکندهٔ پیش‌فرض خاموش است؛ ترمینال داخلی داریم

    # ---- پاسخ‌دهی ----
    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _static(self, name: str):
        if not name or name == "/":
            name = "/index.html"
        f = (_UI_DIR / name.lstrip("/")).resolve()
        if not str(f).startswith(str(_UI_DIR.resolve())) or not f.is_file():
            return self._json({"error": "not found"}, 404)
        self._send(200, f.read_bytes(), MIME.get(f.suffix, "application/octet-stream"))

    # ---- مسیریابی ----
    def do_GET(self):
        p = urlparse(self.path).path
        if p.startswith("/api/"):
            fn = ROUTES_GET.get(p)
            if not fn:
                return self._json({"error": "مسیر ناشناخته."}, 404)
            with _lock:
                try:
                    return self._json(fn(self, {}))
                except Exception as e:
                    return self._json({"error": f"خطای داخلی: {e}"}, 500)
        return self._static(unquote(p))

    def do_POST(self):
        p = urlparse(self.path).path
        if p.startswith("/api/"):
            fn = ROUTES_POST.get(p)
            if not fn:
                return self._json({"error": "مسیر ناشناخته."}, 404)
            with _lock:
                try:
                    body = jload(self)
                except Exception as e:
                    return self._json({"error": f"بدنهٔ نامعتبر: {e}"}, 400)
                try:
                    return self._json(fn(self, body) if fn.__code__.co_argcount > 1 else fn(body))
                except Exception as e:
                    return self._json({"error": f"خطای داخلی: {e}"}, 500)
        return self._json({"error": "not found"}, 404)


def main():
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--open-browser", choices=["0", "1"], default="1")
    args = ap.parse_args()
    if not git_exe():
        print("▌ گیت نصب نیست! از https://git-scm.com/download/win دانلود و نصب کنید.")
        print("▌ بعد از نصب، این پنجره را ببندید و دوباره START-GIT-UI.bat را اجرا کنید.")
    HANDLER.port = args.port
    srv = ThreadingHTTPServer((HOST, args.port), HANDLER)
    url = f"http://{HOST}:{args.port}"
    print(f"▌ {APP_NAME} فعال شد → {url}")
    print("▌ برای بستن، همین پنجره را ببندید (Ctrl+C).")
    if args.open_browser == "1":
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
