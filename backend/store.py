"""ذخیره‌سازی در SQLite (حالت WAL): لاگ گفتگو، سقف نرخ، اطلاعیه‌ها، گفتگوها، ارجاع‌ها، FAQ، صف اعلان و نسخه‌های پایگاه دانش."""

from __future__ import annotations

import csv
import functools
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .routes import ROUTES, STATUS_REFERRAL, label, route_from_status

logger = logging.getLogger("support-bot.store")

WRITE_LOCK_ATTEMPTS = 4  # تلاش برای نوشتنی که قفل موقت دارد (با مکث ۰٫۵ تا ۲ ثانیه)

HISTORY_COLUMNS = [
    "شناسه گفتگو", "تاریخ و زمان", "ای دی کاربر بله", "نام کاربر", "نام لاتین بله",
    "سوال/پیام کاربر", "پاسخ ارائه شده", "نیاز به ارجاع؟", "وضعیت", "توکن ورودی", "توکن خروجی",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, message_id TEXT, user_id TEXT, user_name TEXT,
  username TEXT, question TEXT, answer TEXT, referral INTEGER NOT NULL DEFAULT 0, status TEXT,
  tok_in INTEGER, tok_out INTEGER, route TEXT, media_file_id TEXT);
CREATE INDEX IF NOT EXISTS ix_history_ts ON history(ts);
CREATE INDEX IF NOT EXISTS ix_history_user ON history(user_id, id);
CREATE INDEX IF NOT EXISTS ix_history_status ON history(status);
CREATE TABLE IF NOT EXISTS referral_notices(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, staff_chat TEXT NOT NULL,
  message_id TEXT NOT NULL, created REAL NOT NULL, text TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_notice_user ON referral_notices(user_id);
CREATE TABLE IF NOT EXISTS support_users(
  chat_id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', since REAL NOT NULL, source TEXT NOT NULL DEFAULT 'manual');
CREATE TABLE IF NOT EXISTS faq_hits(question TEXT PRIMARY KEY, direct INTEGER NOT NULL DEFAULT 0, model INTEGER NOT NULL DEFAULT 0, last REAL);
CREATE TABLE IF NOT EXISTS user_blocks(chat_id TEXT PRIMARY KEY, until REAL, reason TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS rate_hits(key TEXT NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rate ON rate_hits(key, ts);
CREATE TABLE IF NOT EXISTS announcements(
  id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, keywords TEXT NOT NULL DEFAULT '[]', expires REAL);
CREATE TABLE IF NOT EXISTS conversations(chat_id TEXT PRIMARY KEY, messages TEXT NOT NULL, last_active REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, user_name TEXT, username TEXT,
  status TEXT NOT NULL DEFAULT 'open',          -- open | answered | dismissed
  created REAL NOT NULL, updated REAL NOT NULL, closed_at REAL, closed_via TEXT,
  thread TEXT NOT NULL DEFAULT '[]');             -- [{who: user|ai|expert|note, text, ts, via?}]
CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_open ON tickets(chat_id) WHERE status='open';
CREATE INDEX IF NOT EXISTS ix_ticket_status ON tickets(status, updated);
CREATE TABLE IF NOT EXISTS suggestions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS faqs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, answer TEXT NOT NULL,
  aliases TEXT NOT NULL DEFAULT '[]', updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS irrelevant(
  id INTEGER PRIMARY KEY AUTOINCREMENT, phrase TEXT NOT NULL, norm TEXT NOT NULL UNIQUE, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, text TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL, created REAL NOT NULL, idem TEXT);
CREATE INDEX IF NOT EXISTS ix_outbox_due ON outbox(next_try, id);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS eval_cases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, q TEXT NOT NULL UNIQUE, routes TEXT NOT NULL, not_routes TEXT NOT NULL DEFAULT '[]',
  must TEXT NOT NULL DEFAULT '', faq TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS kb_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, sha TEXT NOT NULL, chars INTEGER NOT NULL,
  note TEXT, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents(name TEXT PRIMARY KEY, text TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS answer_memory(id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, ts REAL NOT NULL, q TEXT NOT NULL DEFAULT '', raw TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS answer_memory_ts ON answer_memory(ts);
CREATE TABLE IF NOT EXISTS satisfaction(chat_id TEXT PRIMARY KEY, rating INTEGER NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chat_notes(chat_id TEXT PRIMARY KEY, note TEXT NOT NULL, updated REAL NOT NULL);
"""


def _atomic(fn):
    """عملیات چندمرحله‌ای را یک‌جا انجام می‌دهد: ابتدا قفل نخ (تا ترتیب قفل‌ها ثابت بماند)، سپس تراکنش پایگاه داده."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._tlock, self.transaction():
            return fn(self, *args, **kwargs)
    return wrapper


def _json_list(raw: Any) -> list:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []



def _not_in(col: str, exclude: Any) -> Tuple[str, list]:
    """شرط «ستون NOT IN (…)» برای یک یا چند شناسه؛ شناسهٔ خالی نادیده گرفته می‌شود."""
    items = exclude if isinstance(exclude, (list, tuple, set)) else [exclude]
    ids = [str(x) for x in items if str(x).strip()]
    if not ids:
        return "1=1", []
    return f"{col} NOT IN ({','.join('?' * len(ids))})", ids


class Store:
    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._shared: Optional[sqlite3.Connection] = None
        if path == ":memory:":  # برای تست: یک اتصال مشترک
            self._shared = sqlite3.connect(":memory:", check_same_thread=False)
            self._shared.row_factory = sqlite3.Row
        self._mem_lock = threading.RLock()
        self._tlock = threading.RLock()
        self.conn().executescript(SCHEMA)
        self._migrate_outbox()
        self._migrate_suggestions_and_memory()
        self._migrate_referrals()
        self.normalize_statuses()
        self._migrate_history_route()
        self._migrate_history_answered()
        self._migrate_notice_text()
        self._migrate_announcement_exclusive()
        self._migrate_history_media()

    def _migrate_suggestions_and_memory(self) -> None:
        """گروه پیشنهادهای مشابه (suggestions.group_id) و بردار پرسش در حافظهٔ پاسخ (answer_memory.vec) را به نسخه‌های قدیمی اضافه می‌کند."""
        cols = {r["name"] for r in self._all("PRAGMA table_info(suggestions)")}
        if "group_id" not in cols:
            self._run("ALTER TABLE suggestions ADD COLUMN group_id INTEGER")
        self._run("CREATE INDEX IF NOT EXISTS ix_suggestions_status ON suggestions(status, id)")
        cols = {r["name"] for r in self._all("PRAGMA table_info(answer_memory)")}
        if "vec" not in cols:
            self._run("ALTER TABLE answer_memory ADD COLUMN vec TEXT")

    def _migrate_outbox(self) -> None:
        """ستون idem (کلید یکتایی ارسال) را به صف‌های نسخهٔ قدیمی اضافه می‌کند؛ ارسال تکراری با همان کلید نادیده گرفته می‌شود."""
        cols = {r["name"] for r in self._all("PRAGMA table_info(outbox)")}
        if "idem" not in cols:
            self._run("ALTER TABLE outbox ADD COLUMN idem TEXT")
        self._run("CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_idem ON outbox(idem)")

    # ── حالت پشتیبان: پیام این کاربران فقط به پشتیبان‌ها می‌رود (manual = دستی، auto = پس از ارجاع) ──
    # ── بلاک کاربر: until خالی = بلاک دائم؛ بلاک موقت پس از انقضا خودکار برداشته می‌شود ──
    def block_set(self, chat_id: Any, minutes: Optional[int], reason: str = "") -> None:
        until = None if minutes is None else time.time() + minutes * 60
        self._run(
            "INSERT INTO user_blocks(chat_id,until,reason,created) VALUES(?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET"
            " until=excluded.until, reason=excluded.reason, created=excluded.created",
            (str(chat_id), until, reason or "", time.time()),
        )

    def block_get(self, chat_id: Any) -> Optional[dict]:
        rows = self._all("SELECT * FROM user_blocks WHERE chat_id=?", (str(chat_id),))
        if not rows:
            return None
        row = dict(rows[0])
        if row["until"] is not None and row["until"] <= time.time():
            self._run("DELETE FROM user_blocks WHERE chat_id=?", (str(chat_id),))
            return None
        return row

    def block_list(self) -> List[dict]:
        self._run("DELETE FROM user_blocks WHERE until IS NOT NULL AND until <= ?", (time.time(),))
        return [dict(r) for r in self._all("SELECT * FROM user_blocks ORDER BY created DESC")]

    def block_remove(self, chat_id: Any) -> bool:
        return self._run("DELETE FROM user_blocks WHERE chat_id=?", (str(chat_id),)).rowcount > 0

    def faq_hit(self, question: str, kind: str) -> None:
        """یک بار استفاده از پرسش متداول: kind = «direct» (پاسخ مستقیم) یا «model» (در متن مدل)."""
        d, m = (1, 0) if kind == "direct" else (0, 1)
        self._run(
            "INSERT INTO faq_hits(question,direct,model,last) VALUES(?,?,?,?) ON CONFLICT(question) DO UPDATE SET"
            " direct=direct+excluded.direct, model=model+excluded.model, last=excluded.last",
            (question, d, m, time.time()),
        )

    def faq_hit_counts(self) -> Dict[str, Dict[str, int]]:
        return {r["question"]: {"direct": r["direct"], "model": r["model"]}
                for r in self._all("SELECT question, direct, model FROM faq_hits")}

    def support_user_add(self, chat_id: Any, name: str, source: str) -> bool:
        cur = self._run(
            "INSERT OR IGNORE INTO support_users(chat_id,name,since,source) VALUES(?,?,?,?)",
            (str(chat_id), name or "", time.time(), source),
        )
        return cur.rowcount > 0

    def support_user_get(self, chat_id: Any) -> Optional[dict]:
        rows = self._all("SELECT * FROM support_users WHERE chat_id=?", (str(chat_id),))
        return dict(rows[0]) if rows else None

    def satisfaction_set(self, chat_id: Any, rating: int) -> bool:
        """ثبت امتیاز رضایت یک کاربر؛ فقط یک‌بار برای هر chat_id (INSERT OR IGNORE، اتمیک)."""
        cur = self._run(
            "INSERT OR IGNORE INTO satisfaction(chat_id,rating,ts) VALUES(?,?,?)",
            (str(chat_id), rating, time.time()),
        )
        return cur.rowcount > 0

    def satisfaction_stats(self, since_ts: float) -> dict:
        """آمار امتیازهای /rate از زمان since_ts؛ dist فهرست ۵ تایی تعداد امتیاز ۱ تا ۵ است."""
        dist = [0, 0, 0, 0, 0]
        for r in self._all("SELECT rating, COUNT(*) AS n FROM satisfaction WHERE ts>=? GROUP BY rating", (since_ts,)):
            if 1 <= r["rating"] <= 5:
                dist[r["rating"] - 1] = r["n"]
        total = sum(dist)
        average = round(sum((i + 1) * n for i, n in enumerate(dist)) / total, 2) if total else None
        return {"total": total, "average": average, "dist": dist}

    def satisfaction_get(self, chat_id: Any) -> Optional[dict]:
        rows = self._all("SELECT * FROM satisfaction WHERE chat_id=?", (str(chat_id),))
        return dict(rows[0]) if rows else None

    def note_get(self, chat_id: Any) -> Optional[dict]:
        """یادداشت داخلی پشتیبان دربارهٔ یک کاربر (نام ستون‌ها: note، updated به‌صورت epoch)."""
        rows = self._all("SELECT note, updated FROM chat_notes WHERE chat_id=?", (str(chat_id),))
        return dict(rows[0]) if rows else None

    def note_set(self, chat_id: Any, text: str) -> None:
        """ثبت یا به‌روزرسانی یادداشت؛ متن خالی یعنی حذف یادداشت."""
        if not text.strip():
            self._run("DELETE FROM chat_notes WHERE chat_id=?", (str(chat_id),))
            return
        self._run(
            "INSERT INTO chat_notes(chat_id,note,updated) VALUES(?,?,?) ON CONFLICT(chat_id) DO UPDATE SET"
            " note=excluded.note, updated=excluded.updated",
            (str(chat_id), text, time.time()),
        )

    def support_user_list(self) -> List[dict]:
        return [dict(r) for r in self._all("SELECT * FROM support_users ORDER BY since")]

    def support_user_remove(self, chat_id: Any) -> bool:
        return self._run("DELETE FROM support_users WHERE chat_id=?", (str(chat_id),)).rowcount > 0

    def support_user_remove_auto(self, chat_id: Any) -> bool:
        """بعد از پاسخ کارشناس، کاربرِ «خودکار» از حالت پشتیبان خارج می‌شود؛ کاربرِ دستی می‌ماند."""
        return self._run("DELETE FROM support_users WHERE chat_id=? AND source='auto'", (str(chat_id),)).rowcount > 0

    def support_auto_enabled(self) -> bool:
        return self.meta_get("support:auto_after_referral") == "1"

    def support_auto_set(self, enabled: bool) -> None:
        self.meta_set("support:auto_after_referral", "1" if enabled else "0")

    def _migrate_history_answered(self) -> None:
        """ستون answered_by (نام پشتیبانی که ارجاع را پاسخ داده) به لاگ؛ بی‌خطر برای اجرای چندباره."""
        cols = {r["name"] for r in self._all("PRAGMA table_info(history)")}
        if "answered_by" not in cols:
            self._run("ALTER TABLE history ADD COLUMN answered_by TEXT")

    def _migrate_announcement_exclusive(self) -> None:
        """ستون «فقط اطلاعیه» (حالت انحصاری) برای اطلاعیه‌های عمومی؛ نصب‌های قبلی بدون تغییر، مقدار پیش‌فرض ۰ می‌گیرند."""
        cols = {r["name"] for r in self._all("PRAGMA table_info(announcements)")}
        if "exclusive" not in cols:
            self._run("ALTER TABLE announcements ADD COLUMN exclusive INTEGER NOT NULL DEFAULT 0")

    def _migrate_notice_text(self) -> None:
        """ستون text (متن اصلی ارجاع) به جدول پیام‌های ارجاع؛ بی‌خطر برای اجرای چندباره."""
        cols = {r["name"] for r in self._all("PRAGMA table_info(referral_notices)")}
        if "text" not in cols:
            self._run("ALTER TABLE referral_notices ADD COLUMN text TEXT NOT NULL DEFAULT ''")

    def notice_add(self, user_id: str, staff_chat: str, message_id: str, text: str = "") -> None:
        """پیام ارجاع فرستاده‌شده به یک پشتیبان را با متن اصلی‌اش نگه می‌دارد تا بعد از پاسخ، کاربر و پرسش معلوم بماند."""
        self._run(
            "INSERT INTO referral_notices(user_id,staff_chat,message_id,created,text) VALUES(?,?,?,?,?)",
            (str(user_id), str(staff_chat), str(message_id), time.time(), text or ""),
        )

    def notice_list(self, user_id: str) -> List[dict]:
        return [dict(r) for r in self._all("SELECT * FROM referral_notices WHERE user_id=? ORDER BY id", (str(user_id),))]

    def notice_clear(self, user_id: str) -> None:
        self._run("DELETE FROM referral_notices WHERE user_id=?", (str(user_id),))

    def referral_mark_answered(self, user_id: str, answered_by: str) -> int:
        """ردیف‌های ارجاعِ بازِ این کاربر را «پاسخ داده شده» می‌کند و نام پاسخ‌دهنده را ثبت می‌کند."""
        from .routes import STATUS_REFERRAL, codes_for_category  # import محلی: جلوگیری از وابستگی چرخشی
        codes = codes_for_category(STATUS_REFERRAL)
        marks = ",".join("?" * len(codes))
        # تشخیص با کد پایدار مسیر؛ فقط ردیف‌های قدیمیِ بدون کد از متن فارسی وضعیت شناخته می‌شوند
        return self._run(
            "UPDATE history SET status='پاسخ داده شده', answered_by=? WHERE user_id=? AND referral=1"
            f" AND (route IN ({marks}) OR ((route IS NULL OR route='') AND status LIKE 'ارجاع به کارشناس%'))",
            (answered_by, str(user_id), *codes),
        ).rowcount

    def _migrate_history_route(self) -> int:
        """ستون route (کد پایدار مسیر) را به لاگ نسخهٔ قدیمی اضافه می‌کند و ردیف‌های بدون کد را از متن وضعیت پر می‌کند.

        status فارسی دست‌نخورده می‌ماند (برای نمایش و CSV)؛ بی‌خطر برای اجرای چندباره.
        """
        cols = {r["name"] for r in self._all("PRAGMA table_info(history)")}
        if "route" not in cols:
            self._run("ALTER TABLE history ADD COLUMN route TEXT")
        self._run("CREATE INDEX IF NOT EXISTS ix_history_route ON history(route)")
        changed = 0
        for r in self._all("SELECT DISTINCT status FROM history WHERE (route IS NULL OR route='') AND status<>''"):
            code = route_from_status(r["status"])
            if code:
                changed += self._run(
                    "UPDATE history SET route=? WHERE status=? AND (route IS NULL OR route='')", (code, r["status"])
                ).rowcount
        return changed

    # ── اتصال ──
    def conn(self) -> sqlite3.Connection:
        if self._shared is not None:
            return self._shared
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=8000")
            self._local.conn = c
        return c

    # ── تراکنش: چند نوشتهٔ مرتبط یا همه کامیت می‌شوند یا هیچ‌کدام ──
    def _in_tx(self) -> bool:
        return getattr(self._local, "tx_depth", 0) > 0

    def _begin(self, conn: sqlite3.Connection) -> None:
        """قفل نوشتن را از اول می‌گیرد (BEGIN IMMEDIATE)؛ اگر قفل مشغول باشد، فقط همین شروع تکرار می‌شود."""
        if conn.in_transaction:
            return
        for attempt in range(1, WRITE_LOCK_ATTEMPTS + 1):
            try:
                conn.execute("BEGIN IMMEDIATE")
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == WRITE_LOCK_ATTEMPTS:
                    raise
                time.sleep(0.5 * attempt)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """بلوک را در یک تراکنش اجرا می‌کند: کامیت فقط در پایان بلوک بیرونی، و در خطا rollback.
        بلوک‌های تودرتو به همان تراکنش می‌پیوندند."""
        if self._in_tx():
            self._local.tx_depth += 1
            try:
                yield
            finally:
                self._local.tx_depth -= 1
            return
        mem_lock = self._mem_lock if self._shared is not None else None
        if mem_lock is not None:
            mem_lock.acquire()
        try:
            conn = self._shared if self._shared is not None else self.conn()
            self._begin(conn)
            self._local.tx_depth = 1
            try:
                yield
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                self._local.tx_depth = 0
        finally:
            if mem_lock is not None:
                mem_lock.release()

    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        if self._shared is not None:
            with self._mem_lock:
                cur = self._shared.execute(sql, args)
                if not self._in_tx():
                    self._shared.commit()
                return cur
        c = self.conn()
        if self._in_tx():  # بخشی از تراکنش جاری: کامیت و تلاش مجدد در سطح تراکنش بیرونی انجام می‌شود
            return c.execute(sql, args)
        for attempt in range(1, WRITE_LOCK_ATTEMPTS + 1):
            try:
                cur = c.execute(sql, args)
                c.commit()
                return cur
            except sqlite3.OperationalError as exc:
                # «database is locked» یعنی یک فرایند دیگر (نمونهٔ دوم برنامه، برنامهٔ جانبی یا آنتی‌ویروس)
                # همان لحظه قفل نوشتن را نگه داشته. هیچ تغییری ثبت نشده، پس با کمی مکث دوباره امتحان می‌کنیم.
                if "locked" not in str(exc).lower() or attempt == WRITE_LOCK_ATTEMPTS:
                    raise
                c.rollback()
                logger.warning("پایگاه داده قفل بود؛ تلاش مجدد %s از %s: %s", attempt, WRITE_LOCK_ATTEMPTS, sql[:60])
                time.sleep(0.5 * attempt)

    def _all(self, sql: str, args: tuple = ()) -> List[sqlite3.Row]:
        if self._shared is not None:
            with self._mem_lock:
                return self._shared.execute(sql, args).fetchall()
        return self.conn().execute(sql, args).fetchall()

    def _one(self, sql: str, args: tuple = ()) -> Optional[sqlite3.Row]:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ── مهر زمانی پایدار (مثلاً آخرین پاسخ خودکار) ──
    def stamp_get(self, key: str) -> Optional[float]:
        row = self._one("SELECT value FROM meta WHERE key=?", ("stamp:" + key,))
        try:
            return float(row["value"]) if row else None
        except (TypeError, ValueError):
            return None

    def stamp_set(self, key: str, ts: float) -> None:
        self._run("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("stamp:" + key, str(ts)))

    def stamp_sweep(self, prefix: str, before: float) -> int:
        return self._run(
            "DELETE FROM meta WHERE key LIKE ? AND CAST(value AS REAL)<?", ("stamp:" + prefix + "%", before)
        ).rowcount

    # ── meta ──
    # ── متن فایل‌های قابل‌ویرایش (مستندات، مترادف‌ها، عبارت‌های مشابه) ──
    def doc_exists(self, name: str) -> bool:
        return self._one("SELECT 1 AS x FROM documents WHERE name=?", (name,)) is not None

    def doc_get(self, name: str) -> Optional[str]:
        row = self._one("SELECT text FROM documents WHERE name=?", (name,))
        return row["text"] if row else None

    def doc_set(self, name: str, text: str) -> None:
        self._run("INSERT INTO documents(name,text,updated) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET text=excluded.text, updated=excluded.updated",
                  (name, text, time.time()))

    def meta_get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return row["value"] if row else default

    def meta_keys_with_prefix(self, prefix: str) -> List[Tuple[str, str]]:
        """(کلید، مقدار) همهٔ ردیف‌های meta با پیشوند داده‌شده؛ برای پاک‌سازی کش‌ها."""
        return [(r["key"], r["value"]) for r in self._all("SELECT key, value FROM meta WHERE key LIKE ?", (prefix + "%",))]

    def meta_delete(self, key: str) -> None:
        self._run("DELETE FROM meta WHERE key = ?", (key,))

    def meta_set(self, key: str, value: Any) -> None:
        self._run("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    # ── لاگ گفتگو ──
    @_atomic
    def history_purge(self, before_iso: str, archive_path: Optional[str] = None) -> int:
        """ردیف‌های قدیمی‌تر از before_iso را حذف می‌کند؛ اگر archive_path داده شود، پیش از حذف به CSV اضافه می‌شوند."""
        rows = self._all("SELECT * FROM history WHERE ts<? ORDER BY id", (before_iso,))
        if not rows:
            return 0
        if archive_path:
            path = Path(archive_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            new_file = not path.exists()
            with path.open("a", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                if new_file:
                    writer.writerow(rows[0].keys())
                for r in rows:
                    writer.writerow([r[k] for k in r.keys()])
        return self._run("DELETE FROM history WHERE ts<?", (before_iso,)).rowcount

    def add_history(self, row: Dict[str, Any]) -> None:
        """route (کد مسیر) و status (برچسب نمایشی) هر کدام کافی است؛ دیگری از آن ساخته می‌شود."""
        route = row.get("route") or route_from_status(row.get("status", ""))
        status = row.get("status") or (label(route) if route in ROUTES else "")
        self._run(
            "INSERT INTO history(ts,message_id,user_id,user_name,username,question,answer,referral,status,tok_in,tok_out,route,media_file_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                row.get("ts") or datetime.now().isoformat(timespec="seconds"), str(row.get("message_id", "")),
                str(row.get("user_id", "")), row.get("user_name", ""), row.get("username", ""),
                row.get("question", ""), row.get("answer", ""), 1 if row.get("referral") else 0,
                status, row.get("tok_in"), row.get("tok_out"), route, row.get("media_file_id", ""),
            ),
        )

    def _migrate_history_media(self) -> None:
        cols = {r["name"] for r in self._all("PRAGMA table_info(history)")}
        if "media_file_id" not in cols:
            self._run("ALTER TABLE history ADD COLUMN media_file_id TEXT")

    def history_media(self, chat_id: str, history_id: int) -> Optional[dict]:
        row = self._one("SELECT id, media_file_id FROM history WHERE id=? AND user_id=?", (int(history_id), str(chat_id)))
        return dict(row) if row and row["media_file_id"] else None

    @staticmethod
    def _log_where(filters: Dict[str, str], alias: str = "") -> Tuple[str, list]:
        """ساخت عبارت WHERE از فیلترهای لاگ. با دادن alias (مثلاً "h" یا "n")، ستون‌ها به‌صورت alias.column نوشته می‌شوند
        تا همین فیلترها در کوئری‌های گروه‌بندی‌شده (مثل users_query) هم قابل استفاده باشند."""
        p = (alias + ".") if alias else ""
        where, args = [], []
        q = filters.get("q", "").strip()
        if q:
            like = f"%{q}%"
            where.append(f"({p}question LIKE ? OR {p}answer LIKE ? OR {p}user_name LIKE ? OR {p}username LIKE ? OR {p}user_id LIKE ?)")
            args += [like] * 5
        if filters.get("chat_id", "").strip():
            where.append(f"{p}user_id LIKE ?")
            args.append(f"%{filters['chat_id'].strip()}%")
        if filters.get("status", "").strip():
            where.append(f"{p}status LIKE ?")
            args.append(f"%{filters['status'].strip()}%")
        if filters.get("date_from", "").strip():
            where.append(f"{p}ts >= ?")
            args.append(filters["date_from"].strip())
        if filters.get("date_to", "").strip():
            where.append(f"{p}ts <= ?")
            args.append(filters["date_to"].strip() + "T23:59:59")
        return (" WHERE " + " AND ".join(where)) if where else "", args

    def query_history(self, filters: Dict[str, str], limit: int, offset: int) -> Tuple[List[dict], int]:
        clause, args = self._log_where(filters)
        total = self._one("SELECT COUNT(*) AS n FROM history" + clause, tuple(args))["n"]
        rows = self._all(
            "SELECT * FROM history" + clause + " ORDER BY id DESC LIMIT ? OFFSET ?", tuple(args) + (limit, offset)
        )
        return [dict(r) for r in rows], total

    def export_history(self, filters: Dict[str, str], limit: int = 100000, support_only: bool = False) -> List[dict]:
        clause, args = self._log_where(filters)
        if support_only:
            extra = "user_id IN (SELECT chat_id FROM support_users)"
            clause = (clause + " AND " + extra) if clause else " WHERE " + extra
        rows = self._all("SELECT * FROM history" + clause + " ORDER BY id DESC LIMIT ?", tuple(args) + (limit,))
        return [dict(r) for r in rows]

    def history_for_chat(self, chat_id: str, limit: int = 200) -> List[dict]:
        rows = self._all("SELECT * FROM history WHERE user_id=? ORDER BY id DESC LIMIT ?", (str(chat_id), limit))
        return [dict(r) for r in reversed(rows)]

    def normalize_statuses(self) -> int:
        """نام‌های قدیمی مسیر در لاگ را به شش مسیر جدید برمی‌گرداند (بی‌خطر برای اجرای چندباره)."""
        exact = {
            "اطلاعیه (هدفمند)": "پاسخ از FAQ | اطلاعیه هدفمند",
            "پاسخ خودکار خطای 401": "پاسخ از FAQ | خطای 401",
            "راهنمای جابه\u200cجایی یوزر/رمز": "پاسخ از FAQ | جابه\u200cجایی یوزر/رمز",
            "پیام بلند": "محدودیت نرخ | پیام بلند",
            "پیام غیرمتنی": "بی\u200cربط | پیام غیرمتنی",
            "خطای سرویس": "پاسخ از مدل | خطای سرویس",
            "پاسخ کارشناس": "ارجاع به کارشناس | پاسخ کارشناس",
            "فایل کارشناس": "ارجاع به کارشناس | فایل کارشناس",
        }
        drop_rest = {"پاسخ مستقیم": "پاسخ از FAQ", "بی\u200cربط (فیلتر)": "بی\u200cربط"}
        keep_rest = {"پاسخ داده شد": "پاسخ از مدل", "در انتظار کارشناس": "ارجاع به کارشناس"}
        changed = 0
        for old, new in exact.items():
            changed += self._run("UPDATE history SET status=? WHERE status=?", (new, old)).rowcount
        for old, new in drop_rest.items():
            changed += self._run("UPDATE history SET status=? WHERE status LIKE ?", (new, old + "%")).rowcount
        for old, new in keep_rest.items():
            changed += self._run(
                "UPDATE history SET status=? || substr(status, ?) WHERE status=? OR status LIKE ?",
                (new, len(old) + 1, old, old + " | %"),
            ).rowcount
        return changed

    def history_statuses(self) -> List[str]:
        rows = self._all(
            "SELECT DISTINCT CASE WHEN instr(status,' | ')>0 THEN substr(status,1,instr(status,' | ')-1) ELSE status END AS s"
            " FROM history WHERE status<>'' ORDER BY s"
        )
        return [r["s"] for r in rows]

    @staticmethod
    def _category(route: str, status_prefix: str) -> str:
        """دستهٔ ردیف: از کد؛ و برای ردیف بدون کد (وضعیت ناشناخته) از پیشوند وضعیت."""
        if route in ROUTES:
            return ROUTES[route].category
        return status_prefix or "—"

    def stats(self, since_iso: str) -> Dict[str, Any]:
        rows = self._all(
            f"SELECT COALESCE(route,'') AS r, {self._PREFIX_SQL} AS s,"
            " COUNT(*) AS n, SUM(tok_in) AS ti, SUM(tok_out) AS to_, COUNT(tok_in) AS with_tok,"
            " SUM(CASE WHEN status LIKE '%کل مستندات%' THEN 1 ELSE 0 END) AS full_kb"  # سطح بازیابی در توضیح پویای وضعیت است
            " FROM history WHERE ts>=? GROUP BY r, s",
            (since_iso,),
        )
        by_route: Dict[str, int] = {}
        by_status: Dict[str, int] = {}
        for r in rows:
            if r["r"]:
                by_route[r["r"]] = by_route.get(r["r"], 0) + r["n"]
            cat = self._category(r["r"], r["s"])
            by_status[cat] = by_status.get(cat, 0) + r["n"]
        llm_rows = [r for r in rows if r["with_tok"]]
        calls = sum(r["with_tok"] for r in llm_rows)
        return {
            "total": sum(by_status.values()),
            "by_status": by_status,   # به تفکیک دسته (یکی از شش مسیر)
            "by_route": by_route,     # به تفکیک کد مسیر
            "llm_calls": calls,
            "avg_in": round(sum(r["ti"] or 0 for r in llm_rows) / calls) if calls else 0,
            "avg_out": round(sum(r["to_"] or 0 for r in llm_rows) / calls) if calls else 0,
            "full_kb": sum(r["full_kb"] or 0 for r in llm_rows),
            "expert_rows": by_route.get("referral.expert_reply", 0) + by_route.get("referral.expert_file", 0),  # ارجاع محسوب نمی‌شود
            "error_rows": by_route.get("model.error", 0),  # خطای سرویس: پاسخ مدل محسوب نمی‌شود
        }

    def user_route_stats(self, chat_id: str) -> Dict[str, int]:
        """آمار پاسخ‌های یک کاربر به تفکیک دسته (برای پنل پروفایل در صفحهٔ گفتگوها)؛ «ارجاع به کارشناس» و «پاسخ از
        کارشناس» مثل آمار کلی پنل، جدا شمرده می‌شوند (رفتار «stats»)."""
        rows = self._all(
            f"SELECT COALESCE(route,'') AS r, {self._PREFIX_SQL} AS s, COUNT(*) AS n"
            " FROM history WHERE user_id=? GROUP BY r, s",
            (chat_id,),
        )
        by_route: Dict[str, int] = {}
        cat_totals: Dict[str, int] = {}
        for r in rows:
            if r["r"]:
                by_route[r["r"]] = by_route.get(r["r"], 0) + r["n"]
            cat = self._category(r["r"], r["s"])
            cat_totals[cat] = cat_totals.get(cat, 0) + r["n"]
        expert_rows = by_route.get("referral.expert_reply", 0) + by_route.get("referral.expert_file", 0)
        out = {k: v for k, v in cat_totals.items() if k != STATUS_REFERRAL}
        referral_rows = cat_totals.get(STATUS_REFERRAL, 0) - expert_rows
        if referral_rows:
            out[STATUS_REFERRAL] = referral_rows
        if expert_rows:
            out["پاسخ از کارشناس"] = expert_rows
        return out

    _PREFIX_SQL = "CASE WHEN instr(status,' | ')>0 THEN substr(status,1,instr(status,' | ')-1) ELSE status END"
    def usage_by_day(self, since_iso: str) -> List[dict]:
        """مصرف توکن به تفکیک روز و مسیر (فقط ردیف‌هایی که فراخوانی مدل داشته‌اند توکن دارند)."""
        rows = self._all(
            f"SELECT substr(ts,1,10) AS d, COALESCE(route,'') AS r, {self._PREFIX_SQL} AS s, COUNT(*) AS n, COUNT(tok_in) AS calls,"
            " COALESCE(SUM(tok_in),0) AS ti, COALESCE(SUM(tok_out),0) AS to_"
            " FROM history WHERE ts>=? GROUP BY d, r, s ORDER BY d",
            (since_iso,),
        )
        return [
            {"day": r["d"], "status": self._category(r["r"], r["s"]), "route": r["r"], "n": r["n"], "calls": r["calls"],
             "tok_in": r["ti"], "tok_out": r["to_"]}
            for r in rows
        ]

    def usage_by_level(self, since_iso: str) -> List[dict]:
        """فراخوانی‌های مدل به تفکیک سطح اطمینان بازیابی (از توضیح مسیر در ستون وضعیت)."""
        rows = self._all(
            "SELECT CASE"
            " WHEN status LIKE '%کل مستندات%' THEN 'full'"
            " WHEN status LIKE '%اطمینان پایین%' THEN 'low'"
            " WHEN status LIKE '%چانک (اطمینان متوسط)%' THEN 'medium'"
            " WHEN status LIKE '%چانک%' THEN 'high' ELSE 'unknown' END AS lvl,"
            " COUNT(*) AS calls, COALESCE(SUM(tok_in),0) AS ti, COALESCE(SUM(tok_out),0) AS to_"
            " FROM history WHERE ts>=? AND tok_in IS NOT NULL GROUP BY lvl",
            (since_iso,),
        )
        return [{"level": r["lvl"], "calls": r["calls"], "tok_in": r["ti"], "tok_out": r["to_"]} for r in rows]

    def unanswered_rows(self, since_iso: str, limit: int = 5000) -> List[dict]:
        """پیام‌هایی که به پاسخ قطعی نرسیدند: درخواست جزئیات بیشتر، ارجاع به کارشناس، و پاسخ مدل با اطمینان پایین."""
        rows = self._all(
            "SELECT id, ts, user_id, question, status, route FROM history WHERE ts>=? AND question IS NOT NULL AND question<>''"
            " AND status NOT LIKE 'پاسخ داده شده%'"
            " AND (route IN ('referral.model','referral.invalid_output','faq.low_confidence')"
            " OR (route='model.answer' AND status LIKE 'پاسخ از مدل | اطمینان پایین%'))"
            " ORDER BY id DESC LIMIT ?",
            (since_iso, limit),
        )
        return [dict(r) for r in rows]

    # ── سقف نرخ ──
    def rate_stamps(self, key: str, since: float) -> List[float]:
        return [r["ts"] for r in self._all("SELECT ts FROM rate_hits WHERE key=? AND ts>? ORDER BY ts", (key, since))]

    def rate_add(self, key: str, ts: float) -> None:
        self._run("INSERT INTO rate_hits(key,ts) VALUES(?,?)", (key, ts))

    def rate_refund(self, key: str) -> None:
        self._run(
            "DELETE FROM rate_hits WHERE rowid=(SELECT rowid FROM rate_hits WHERE key=? ORDER BY ts DESC LIMIT 1)", (key,)
        )

    def rate_purge(self, before: float) -> int:
        return self._run("DELETE FROM rate_hits WHERE ts<=?", (before,)).rowcount

    # ── اطلاعیه‌ها ──
    @staticmethod
    def _ann(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "text": row["text"], "keywords": _json_list(row["keywords"]), "expires": row["expires"], "exclusive": bool(row["exclusive"])}

    def ann_list(self) -> List[dict]:
        return [self._ann(r) for r in self._all("SELECT * FROM announcements ORDER BY id")]

    def ann_add(self, text: str, keywords: list, expires: Optional[float], exclusive: bool = False) -> dict:
        cur = self._run(
            "INSERT INTO announcements(text,keywords,expires,exclusive) VALUES(?,?,?,?)",
            (text, json.dumps(keywords, ensure_ascii=False), expires, 1 if exclusive else 0),
        )
        return {"id": cur.lastrowid, "text": text, "keywords": list(keywords), "expires": expires, "exclusive": bool(exclusive)}

    def ann_update(self, ann_id: int, text: str, keywords: list, expires: Optional[float], exclusive: bool = False) -> Optional[dict]:
        cur = self._run(
            "UPDATE announcements SET text=?, keywords=?, expires=?, exclusive=? WHERE id=?",
            (text, json.dumps(keywords, ensure_ascii=False), expires, 1 if exclusive else 0, ann_id),
        )
        return {"id": ann_id, "text": text, "keywords": list(keywords), "expires": expires, "exclusive": bool(exclusive)} if cur.rowcount else None

    def ann_delete(self, ann_id: int) -> bool:
        return self._run("DELETE FROM announcements WHERE id=?", (ann_id,)).rowcount > 0

    def ann_clear(self) -> int:
        return self._run("DELETE FROM announcements").rowcount

    def ann_active(self, now: float) -> List[dict]:
        """اطلاعیه‌های فعال در لحظهٔ now. منقضی‌ها فقط در خواندن کنار می‌روند؛ حذف فیزیکی با نگه‌داری دوره‌ای انجام می‌شود."""
        return [self._ann(r) for r in self._all(
            "SELECT * FROM announcements WHERE expires IS NULL OR expires>? ORDER BY id", (now,))]

    def ann_purge_expired(self, now: float) -> int:
        return self._run("DELETE FROM announcements WHERE expires IS NOT NULL AND expires<=?", (now,)).rowcount

    # ── گفتگوها ──
    def conv_get(self, chat_id: str) -> Tuple[list, Optional[float]]:
        row = self._one("SELECT messages,last_active FROM conversations WHERE chat_id=?", (chat_id,))
        return (_json_list(row["messages"]), row["last_active"]) if row else ([], None)

    def conv_set(self, chat_id: str, messages: list, last_active: float) -> None:
        self._run(
            "INSERT INTO conversations(chat_id,messages,last_active) VALUES(?,?,?)"
            " ON CONFLICT(chat_id) DO UPDATE SET messages=excluded.messages, last_active=excluded.last_active",
            (chat_id, json.dumps(messages, ensure_ascii=False), last_active),
        )

    def conv_delete(self, chat_id: str) -> None:
        self._run("DELETE FROM conversations WHERE chat_id=?", (chat_id,))

    def conv_purge(self, before: float) -> int:
        return self._run("DELETE FROM conversations WHERE last_active<?", (before,)).rowcount

    # ── ارجاع‌ها (تیکت): صندوق باز + آرشیو ──
    @staticmethod
    def _ticket(row: sqlite3.Row) -> dict:
        thread = _json_list(row["thread"])
        users = [m for m in thread if m.get("who") == "user"]
        experts = [m for m in thread if m.get("who") == "expert"]
        return {
            "id": row["id"], "chat_id": row["chat_id"], "user_name": row["user_name"] or "", "username": row["username"] or "",
            "status": row["status"], "created": row["created"], "updated": row["updated"], "closed_at": row["closed_at"],
            "closed_via": row["closed_via"], "thread": thread,
            "question": users[-1]["text"] if users else "", "answer": experts[-1]["text"] if experts else "",
        }

    def _ticket_open_row(self, chat_id: str) -> Optional[sqlite3.Row]:
        return self._one("SELECT * FROM tickets WHERE chat_id=? AND status='open'", (str(chat_id),))

    def ticket_open_for_chat(self, chat_id: str) -> Optional[dict]:
        row = self._ticket_open_row(chat_id)
        return self._ticket(row) if row else None

    def ticket_get(self, tid: int) -> Optional[dict]:
        row = self._one("SELECT * FROM tickets WHERE id=?", (tid,))
        return self._ticket(row) if row else None

    @_atomic
    def ticket_notify(self, chat_id: str, user_name: str, username: str, question: str, analysis: str) -> Tuple[dict, bool]:
        """پیام ارجاعی کاربر را ثبت می‌کند: اگر ارجاع باز دارد به همان اضافه می‌شود، وگرنه ارجاع تازه. (ارجاع، پیگیری‌بودن)"""
        with self._tlock:
            now = time.time()
            entries = [{"who": "user", "text": question, "ts": now}] + ([{"who": "ai", "text": analysis, "ts": now}] if analysis else [])
            row = self._ticket_open_row(chat_id)
            if row:
                thread = _json_list(row["thread"]) + entries
                self._run(
                    "UPDATE tickets SET thread=?, updated=?, user_name=?, username=? WHERE id=?",
                    (json.dumps(thread, ensure_ascii=False), now, user_name, username, row["id"]),
                )
                return self.ticket_get(row["id"]), True
            tid = self._run(
                "INSERT INTO tickets(chat_id,user_name,username,status,created,updated,thread) VALUES(?,?,?,?,?,?,?)",
                (str(chat_id), user_name, username, "open", now, now, json.dumps(entries, ensure_ascii=False)),
            ).lastrowid
            return self.ticket_get(tid), False

    @_atomic
    def ticket_resolve(self, tid: int, status: str, text: str = "", via: str = "panel") -> Optional[dict]:
        """ارجاع باز را می‌بندد: answered (با پاسخ) یا dismissed (بدون پاسخ). اگر دیگر باز نباشد None."""
        with self._tlock:
            row = self._one("SELECT * FROM tickets WHERE id=? AND status='open'", (tid,))
            if not row:
                return None
            now = time.time()
            thread = _json_list(row["thread"])
            if text:
                thread.append({"who": "expert", "text": text, "ts": now, "via": via})
            self._run(
                "UPDATE tickets SET status=?, thread=?, updated=?, closed_at=?, closed_via=? WHERE id=?",
                (status, json.dumps(thread, ensure_ascii=False), now, now, via, tid),
            )
            return self.ticket_get(tid)

    @_atomic
    def ticket_archive_answer(self, chat_id: str, text: str, via: str) -> Tuple[dict, Optional[dict]]:
        """پاسخ کارشناس به یک کاربر: ارجاع بازش بسته می‌شود؛ اگر ارجاع بازی نبود یک مورد آرشیوی ساخته می‌شود.
        (ارجاع آرشیوشده، پرسش آخر کاربر یا None)"""
        with self._tlock:
            row = self._ticket_open_row(chat_id)
            if row:
                before = self._ticket(row)
                return self.ticket_resolve(row["id"], "answered", text, via), before["question"] or None
            now = time.time()
            thread = [{"who": "note", "text": "پاسخ کارشناس بدون ارجاع باز ثبت شد.", "ts": now}, {"who": "expert", "text": text, "ts": now, "via": via}]
            tid = self._run(
                "INSERT INTO tickets(chat_id,status,created,updated,closed_at,closed_via,thread) VALUES(?,?,?,?,?,?,?)",
                (str(chat_id), "answered", now, now, now, via, json.dumps(thread, ensure_ascii=False)),
            ).lastrowid
            return self.ticket_get(tid), None

    @_atomic
    def ticket_reopen(self, tid: int) -> Optional[dict]:
        with self._tlock:
            row = self._one("SELECT * FROM tickets WHERE id=? AND status<>'open'", (tid,))
            if not row:
                return None
            if self._ticket_open_row(row["chat_id"]):
                raise ValueError("این کاربر هم‌اکنون یک ارجاع باز دارد؛ ابتدا آن را ببندید.")
            thread = _json_list(row["thread"]) + [{"who": "note", "text": "ارجاع دوباره باز شد.", "ts": time.time()}]
            self._run(
                "UPDATE tickets SET status='open', closed_at=NULL, closed_via=NULL, updated=?, thread=? WHERE id=?",
                (time.time(), json.dumps(thread, ensure_ascii=False), tid),
            )
            return self.ticket_get(tid)

    @staticmethod
    def _ticket_filter(status: str, q: str, chat_id: str = "") -> Tuple[List[str], list]:
        where, args = [], []
        if status in {"open", "answered", "dismissed"}:
            where.append("status=?")
            args.append(status)
        if q.strip():
            like = f"%{q.strip()}%"
            where.append("(chat_id LIKE ? OR user_name LIKE ? OR username LIKE ? OR thread LIKE ?)")
            args += [like] * 4
        if chat_id.strip():
            where.append("chat_id=?")
            args.append(chat_id.strip())
        return where, args

    def open_queue(self, q: str) -> List[dict]:
        """صف ارجاع‌های باز به ترتیب انتظار (قدیمی‌ترین اول): فقط خلاصه برای تب‌های کاربران، بدون کل گفتگو."""
        where, args = self._ticket_filter("open", q)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        out = []
        for r in self._all("SELECT * FROM tickets" + clause + " ORDER BY created ASC", tuple(args)):
            t = self._ticket(r)
            out.append({
                "id": t["id"], "chat_id": t["chat_id"], "user_name": t["user_name"], "username": t["username"],
                "created": t["created"], "messages": sum(1 for m in t["thread"] if m.get("who") == "user"),
                "last_question": (t["question"] or "")[:120],
            })
        return out

    def ticket_query(self, status: str, q: str, limit: int, offset: int, chat_id: str = "") -> Tuple[List[dict], int]:
        where, args = self._ticket_filter(status, q, chat_id)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        total = self._one("SELECT COUNT(*) AS n FROM tickets" + clause, tuple(args))["n"]
        order = "created ASC" if status == "open" else "COALESCE(closed_at, updated) DESC"
        rows = self._all("SELECT * FROM tickets" + clause + f" ORDER BY {order} LIMIT ? OFFSET ?", tuple(args) + (limit, offset))
        return [self._ticket(r) for r in rows], total

    def ticket_counts(self) -> Dict[str, int]:
        counts = {"open": 0, "answered": 0, "dismissed": 0}
        for r in self._all("SELECT status, COUNT(*) AS n FROM tickets GROUP BY status"):
            counts[r["status"]] = r["n"]
        return counts

    def ticket_purge_archived(self, before: float) -> int:
        return self._run("DELETE FROM tickets WHERE status<>'open' AND closed_at IS NOT NULL AND closed_at<?", (before,)).rowcount

    def _migrate_referrals(self) -> None:
        """نسخه‌های قبلی همین پروژه ارجاع باز را در جدول referrals نگه می‌داشتند؛ آن‌ها به ارجاع باز تبدیل می‌شوند."""
        if not self._one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='referrals'"):
            return
        for r in self._all("SELECT * FROM referrals"):
            if self._ticket_open_row(r["chat_id"]):
                continue
            thread = [{"who": "user", "text": r["question"] or "", "ts": r["ts"]}]
            if r["analysis"]:
                thread.append({"who": "ai", "text": r["analysis"], "ts": r["ts"]})
            self._run(
                "INSERT INTO tickets(chat_id,user_name,username,status,created,updated,thread) VALUES(?,?,?,?,?,?,?)",
                (r["chat_id"], r["user_name"], r["username"], "open", r["ts"], r["ts"], json.dumps(thread, ensure_ascii=False)),
            )
        self._run("DROP TABLE referrals")

    # ── پرسش‌های پیشنهادی از پاسخ کارشناس ──
    def suggestion_add(self, question: str, answer: str, group_id: Optional[int] = None) -> int:
        return self._run("INSERT INTO suggestions(ts,question,answer,group_id) VALUES(?,?,?,?)",
                         (time.time(), question, answer, group_id)).lastrowid

    def suggestion_set_group(self, sid: int, group_id: int) -> None:
        self._run("UPDATE suggestions SET group_id=? WHERE id=?", (group_id, sid))

    def suggestion_list(self, status: str = "pending") -> List[dict]:
        return [dict(r) for r in self._all("SELECT * FROM suggestions WHERE status=? ORDER BY id DESC", (status,))]

    def suggestion_get(self, sid: int) -> Optional[dict]:
        row = self._one("SELECT * FROM suggestions WHERE id=?", (sid,))
        return dict(row) if row else None

    def suggestion_set_status(self, sid: int, status: str) -> bool:
        return self._run("UPDATE suggestions SET status=? WHERE id=?", (status, sid)).rowcount > 0

    # ── FAQهای مدیریتی ──
    @staticmethod
    def _faq(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "question": row["question"], "answer": row["answer"], "aliases": _json_list(row["aliases"])}

    def faq_list(self) -> List[dict]:
        return [self._faq(r) for r in self._all("SELECT * FROM faqs ORDER BY id")]

    # ── موردهای ارزیابی (افزودهٔ ادمین؛ موردهای ساختگی هر بار از مستندات فعلی ساخته می‌شوند و ذخیره نمی‌شوند) ──
    @staticmethod
    def _eval_row(r: Any) -> dict:
        return {"id": r["id"], "q": r["q"], "routes": json.loads(r["routes"]), "not": json.loads(r["not_routes"]),
                "must": r["must"], "faq": r["faq"], "note": r["note"], "active": bool(r["active"]), "kind": "custom"}

    def eval_case_list(self, active_only: bool = False) -> List[dict]:
        rows = self._all("SELECT * FROM eval_cases" + (" WHERE active=1" if active_only else "") + " ORDER BY id")
        return [self._eval_row(r) for r in rows]

    def eval_case_add(self, q: str, routes: list, not_routes: list, must: str, faq: str, note: str) -> dict:
        try:
            cur = self._run(
                "INSERT INTO eval_cases(q,routes,not_routes,must,faq,note,created) VALUES(?,?,?,?,?,?,?)",
                (q, json.dumps(routes), json.dumps(not_routes), must, faq, note, time.time()),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("این پرسش قبلاً به موردهای ارزیابی اضافه شده است.") from exc
        return self._eval_row(self._one("SELECT * FROM eval_cases WHERE id=?", (cur.lastrowid,)))

    def eval_case_set_active(self, case_id: int, active: bool) -> Optional[dict]:
        cur = self._run("UPDATE eval_cases SET active=? WHERE id=?", (1 if active else 0, case_id))
        return self._eval_row(self._one("SELECT * FROM eval_cases WHERE id=?", (case_id,))) if cur.rowcount else None

    def eval_case_delete(self, case_id: int) -> bool:
        return bool(self._run("DELETE FROM eval_cases WHERE id=?", (case_id,)).rowcount)

    def faq_add(self, question: str, answer: str, aliases: list) -> dict:
        cur = self._run(
            "INSERT INTO faqs(question,answer,aliases,updated) VALUES(?,?,?,?)",
            (question, answer, json.dumps(aliases, ensure_ascii=False), time.time()),
        )
        return {"id": cur.lastrowid, "question": question, "answer": answer, "aliases": aliases}

    def faq_update(self, faq_id: int, question: str, answer: str, aliases: list) -> Optional[dict]:
        cur = self._run(
            "UPDATE faqs SET question=?, answer=?, aliases=?, updated=? WHERE id=?",
            (question, answer, json.dumps(aliases, ensure_ascii=False), time.time(), faq_id),
        )
        return {"id": faq_id, "question": question, "answer": answer, "aliases": aliases} if cur.rowcount else None

    def faq_delete(self, faq_id: int) -> bool:
        return self._run("DELETE FROM faqs WHERE id=?", (faq_id,)).rowcount > 0

    # ── پایگاه بی‌ربط (واژه/جمله‌هایی که بدون مدل «بی‌ربط» حساب می‌شوند) ──
    @staticmethod
    def _irrelevant(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "phrase": row["phrase"], "norm": row["norm"], "updated": row["updated"]}

    def irrelevant_list(self) -> List[dict]:
        return [self._irrelevant(r) for r in self._all("SELECT * FROM irrelevant ORDER BY id")]

    def irrelevant_add(self, phrase: str, norm: str) -> dict:
        """sqlite3.IntegrityError اگر همین عبارت (پس از نرمال‌سازی) قبلاً ثبت شده باشد."""
        cur = self._run("INSERT INTO irrelevant(phrase,norm,updated) VALUES(?,?,?)", (phrase, norm, time.time()))
        return {"id": cur.lastrowid, "phrase": phrase, "norm": norm}

    def irrelevant_update(self, item_id: int, phrase: str, norm: str) -> Optional[dict]:
        cur = self._run("UPDATE irrelevant SET phrase=?, norm=?, updated=? WHERE id=?", (phrase, norm, time.time(), item_id))
        return {"id": item_id, "phrase": phrase, "norm": norm} if cur.rowcount else None

    def irrelevant_delete(self, item_id: int) -> bool:
        return self._run("DELETE FROM irrelevant WHERE id=?", (item_id,)).rowcount > 0

    def irrelevant_add_missing(self, defaults: List[Tuple[str, str]]) -> int:
        """عبارت‌های پیش‌فرضی را که در جدول نیستند اضافه می‌کند؛ تعداد افزوده‌شده را برمی‌گرداند."""
        added = 0
        for phrase, norm in defaults:
            added += self._run("INSERT OR IGNORE INTO irrelevant(phrase,norm,updated) VALUES(?,?,?)", (phrase, norm, time.time())).rowcount
        return added

    def irrelevant_seed(self, defaults: List[Tuple[str, str]]) -> int:
        """فقط بار اول: فهرست پیش‌فرض را در جدول می‌ریزد (عبارتی که بعداً حذف شود دوباره برنمی‌گردد)."""
        if self.meta_get("irrelevant_seeded"):
            return 0
        added = self.irrelevant_add_missing(defaults)
        self.meta_set("irrelevant_seeded", "1")
        return added

    # ── صف اعلان‌های اپراتور (تلاش مجدد در خطای شبکه) ──
    def outbox_add(self, chat_id: str, text: str, idem: Optional[str] = None) -> bool:
        """در صف می‌گذارد؛ اگر کلید idem قبلاً در صف باشد چیزی اضافه نمی‌شود (False)."""
        now = time.time()
        cur = self._run(
            "INSERT OR IGNORE INTO outbox(chat_id,text,attempts,next_try,created,idem) VALUES(?,?,0,?,?,?)",
            (str(chat_id), text, now, now, idem),
        )
        return cur.rowcount > 0

    def outbox_due(self, now: float, limit: int = 20) -> List[dict]:
        return [dict(r) for r in self._all("SELECT * FROM outbox WHERE next_try<=? ORDER BY id LIMIT ?", (now, limit))]

    def outbox_done(self, oid: int) -> None:
        self._run("DELETE FROM outbox WHERE id=?", (oid,))

    def outbox_fail(self, oid: int, attempts: int, next_try: float) -> None:
        self._run("UPDATE outbox SET attempts=?, next_try=? WHERE id=?", (attempts, next_try, oid))

    def outbox_count(self) -> int:
        return self._one("SELECT COUNT(*) AS n FROM outbox")["n"]

    # ── کاربران (بر پایهٔ لاگ گفتگو؛ فقط کسانی که حداقل یک پیام فرستاده‌اند) ──
    def user_ids(self, exclude: Any = "") -> List[str]:
        excl_sql, excl_args = _not_in("user_id", exclude)
        rows = self._all(
            "SELECT DISTINCT user_id FROM history WHERE COALESCE(question,'')<>'' AND COALESCE(user_id,'')<>''"
            f" AND {excl_sql} ORDER BY user_id",
            tuple(excl_args),
        )
        return [r["user_id"] for r in rows]

    def users_query(self, filters: Dict[str, str], exclude: str, limit: int, offset: int, support_only: bool = False) -> Tuple[List[dict], int, int]:
        """فهرست گفتگوها/کاربران، گروه‌بندی‌شده بر اساس user_id و مرتب بر پایهٔ آخرین پیام.
        filters همان دیکشنری فیلترهای صفحهٔ لاگ (q, status, date_from, date_to) است و روی پیام‌های هر
        کاربر اعمال می‌شود. خروجی سوم، تعداد کل پیام‌های مطابق فیلتر (بدون گروه‌بندی) برای نمایش در نوار بالای فهرست است.
        escalated فقط وقتی ۱ است که آخرین پیامِ دارای پرچم ارجاع (referral=1) جدیدتر از آخرین پاسخ
        کارشناس (expert_reply/expert_file) باشد؛ یعنی نشان نارنجی با پاسخ اپراتور خاموش می‌شود و
        مثل گذشته تا همیشه روشن نمی‌ماند."""
        excl_sql, excl_args = _not_in("h.user_id", exclude)
        base_clause, base_args = self._log_where(filters, "h")
        where = "COALESCE(h.question,'')<>'' AND COALESCE(h.user_id,'')<>'' AND " + excl_sql
        args: list = list(excl_args)
        if base_clause:
            where += " AND " + base_clause[len(" WHERE "):]
            args += base_args
        if support_only:  # فقط کاربرانی که الان در «حالت پشتیبان» هستند (منتظر کارشناس/اپراتور)
            where += " AND h.user_id IN (SELECT chat_id FROM support_users)"
        totals = self._one(f"SELECT COUNT(DISTINCT h.user_id) AS users, COUNT(*) AS messages FROM history h WHERE {where}", tuple(args))
        total_users, total_messages = int(totals["users"]), int(totals["messages"])
        n_clause, n_args = self._log_where(filters, "n")
        n_scope = (" AND " + n_clause[len(" WHERE "):]) if n_clause else ""
        # ابتدا فقط کاربران همین صفحه انتخاب و مرتب می‌شوند؛ زیرپرس‌های «آخرین …» و ارجاع فقط برای همان چند ردیف اجرا می‌شوند
        # (پیش از این برای همهٔ کاربران فیلترشده اجرا می‌شد و صفحه‌بندی هزینه را کم نمی‌کرد)
        rows = self._all(
            "SELECT g.chat_id, g.conversations, g.tokens, g.last_ts,"
            " (SELECT n.user_name FROM history n WHERE n.user_id=g.chat_id AND COALESCE(n.user_name,'')<>'' ORDER BY n.id DESC LIMIT 1) AS user_name,"
            " (SELECT n.username FROM history n WHERE n.user_id=g.chat_id AND COALESCE(n.username,'')<>'' ORDER BY n.id DESC LIMIT 1) AS username,"
            # escalated باید مستقل از فیلترهای پایه (question<>'' و بازهٔ تاریخ) محاسبه شود؛ پاسخ کارشناس row بدون question است.
            # ملاک تازگی id است: آخرین پیامِ دارای پرچم ارجاع بعد از آخرین پاسخ کارشناس باشد → ارجاع باز است.
            " CASE WHEN COALESCE((SELECT MAX(n.id) FROM history n WHERE n.user_id=g.chat_id AND n.referral=1),0)"
            " > COALESCE((SELECT MAX(n.id) FROM history n WHERE n.user_id=g.chat_id AND n.route IN ('referral.expert_reply','referral.expert_file')),0)"
            " THEN 1 ELSE 0 END AS escalated,"
            f" (SELECT n.question FROM history n WHERE n.user_id=g.chat_id{n_scope} ORDER BY n.id DESC LIMIT 1) AS last_question,"
            f" (SELECT n.answer FROM history n WHERE n.user_id=g.chat_id{n_scope} ORDER BY n.id DESC LIMIT 1) AS last_answer"
            " FROM (SELECT h.user_id AS chat_id, COUNT(*) AS conversations,"
            " COALESCE(SUM(h.tok_in),0)+COALESCE(SUM(h.tok_out),0) AS tokens, MAX(h.ts) AS last_ts"
            f" FROM history h WHERE {where} GROUP BY h.user_id ORDER BY last_ts DESC LIMIT ? OFFSET ?) g"
            " ORDER BY g.last_ts DESC",
            tuple(n_args) + tuple(n_args) + tuple(args) + (limit, offset),
        )
        return [dict(r) for r in rows], total_users, total_messages

    # ── حافظهٔ پاسخ‌ها (پاسخ مدل برای پرسش‌های تکراری) ──
    def am_get(self, key: str) -> Optional[dict]:
        row = self._one("SELECT ts, q, raw FROM answer_memory WHERE key=?", (key,))
        return dict(row) if row else None

    def am_put(self, entry_id: str, key: str, ts: float, q: str, raw: str, keep: int, vec: Optional[str] = None) -> None:
        self._run("INSERT INTO answer_memory(id,key,ts,q,raw,vec) VALUES(?,?,?,?,?,?) "
                  "ON CONFLICT(key) DO UPDATE SET id=excluded.id, ts=excluded.ts, q=excluded.q, raw=excluded.raw, vec=excluded.vec",
                  (entry_id, key, ts, q, raw, vec))
        keep = max(1, keep)
        n = self._one("SELECT COUNT(*) AS n FROM answer_memory")["n"]
        if n > keep:  # سقف تعداد: قدیمی‌ترین‌ها حذف می‌شوند
            self._run("DELETE FROM answer_memory WHERE id IN (SELECT id FROM answer_memory ORDER BY ts ASC LIMIT ?)", (n - keep,))

    def am_prune(self, before_ts: float) -> int:
        return self._run("DELETE FROM answer_memory WHERE ts < ?", (before_ts,)).rowcount

    def am_delete(self, ids: List[str]) -> int:
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        return self._run(f"DELETE FROM answer_memory WHERE id IN ({marks})", tuple(ids)).rowcount

    def am_clear(self) -> int:
        return self._run("DELETE FROM answer_memory").rowcount

    def am_bounds(self, min_ts: float) -> dict:
        row = self._one("SELECT COUNT(*) AS n, MIN(ts) AS lo, MAX(ts) AS hi FROM answer_memory WHERE ts >= ?", (min_ts,))
        return dict(row)

    def am_query(self, scope: str, needle: str, min_ts: float, limit: int, offset: int) -> Tuple[List[dict], int]:
        where, args = ["ts >= ?"], [min_ts]
        if scope == "global":
            where.append("key LIKE 'g|%'")
        elif scope == "user":
            where.append("key LIKE 'u:%'")
        if needle:
            esc = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(q LIKE ? ESCAPE '\\' OR raw LIKE ? ESCAPE '\\')")
            args += [f"%{esc}%", f"%{esc}%"]
        w = " AND ".join(where)
        total = self._one(f"SELECT COUNT(*) AS n FROM answer_memory WHERE {w}", tuple(args))["n"]
        rows = self._all(f"SELECT id, key, ts, q, raw FROM answer_memory WHERE {w} ORDER BY ts DESC LIMIT ? OFFSET ?",
                         tuple(args) + (limit, offset))
        return [dict(r) for r in rows], total

    def am_recent_vectors(self, min_ts: float, limit: int) -> List[dict]:
        """جدیدترین پاسخ‌های معتبر که بردار پرسششان ذخیره شده است (برای حافظهٔ معنایی؛ سقف تعداد تا هزینهٔ مقایسه محدود بماند)."""
        return [dict(r) for r in self._all(
            "SELECT key, raw, vec FROM answer_memory WHERE ts >= ? AND vec IS NOT NULL ORDER BY ts DESC LIMIT ?", (min_ts, limit))]

    def am_rows(self, min_ts: float) -> List[dict]:
        return [dict(r) for r in self._all("SELECT id, key, ts, q, raw FROM answer_memory WHERE ts >= ? ORDER BY ts DESC", (min_ts,))]

    # ── نسخه‌های پایگاه دانش ──
    def kb_version_add(self, sha: str, text: str, note: str, keep: int) -> int:
        vid = self._run(
            "INSERT INTO kb_versions(ts,sha,chars,note,text) VALUES(?,?,?,?,?)", (time.time(), sha, len(text), note, text)
        ).lastrowid
        self._run("DELETE FROM kb_versions WHERE id NOT IN (SELECT id FROM kb_versions ORDER BY id DESC LIMIT ?)", (max(1, keep),))
        return vid

    def kb_versions(self) -> List[dict]:
        return [dict(r) for r in self._all("SELECT id,ts,sha,chars,note FROM kb_versions ORDER BY id DESC")]

    def kb_version_get(self, vid: int) -> Optional[dict]:
        row = self._one("SELECT * FROM kb_versions WHERE id=?", (vid,))
        return dict(row) if row else None

    def kb_version_latest_sha(self) -> Optional[str]:
        row = self._one("SELECT sha FROM kb_versions ORDER BY id DESC LIMIT 1")
        return row["sha"] if row else None


# ── انتقال یک‌باره‌ی فایل‌های نسخه‌ی قبلی (CSV/JSON) به پایگاه داده ──
def migrate_legacy(store: Store, settings: Any) -> Dict[str, int]:
    if store.meta_get("legacy_migrated"):
        return {}
    done: Dict[str, int] = {}
    path = Path(settings.legacy_history_file)
    if path.is_file():
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            for r in rows:
                def num(name: str) -> Optional[int]:
                    v = (r.get(name) or "").strip()
                    return int(v) if v.isdigit() else None

                store.add_history({
                    "ts": r.get(HISTORY_COLUMNS[1], ""), "message_id": r.get(HISTORY_COLUMNS[0], ""),
                    "user_id": r.get(HISTORY_COLUMNS[2], ""), "user_name": r.get(HISTORY_COLUMNS[3], ""),
                    "username": r.get(HISTORY_COLUMNS[4], ""), "question": r.get(HISTORY_COLUMNS[5], ""),
                    "answer": r.get(HISTORY_COLUMNS[6], ""), "referral": (r.get(HISTORY_COLUMNS[7]) or "") == "بله",
                    "status": r.get(HISTORY_COLUMNS[8], ""), "tok_in": num(HISTORY_COLUMNS[9]), "tok_out": num(HISTORY_COLUMNS[10]),
                })
            done["history"] = len(rows)
        except (OSError, csv.Error, ValueError) as exc:
            logger.warning("انتقال chat_history.csv انجام نشد: %s", exc)
    for name, attr in (("announcements", "legacy_announcements_file"), ("faqs", "legacy_faqs_file")):
        try:
            data = json.loads(Path(getattr(settings, attr)).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, list):
            continue
        count = 0
        for item in data:
            if not isinstance(item, dict):
                continue
            if name == "announcements" and isinstance(item.get("text"), str):
                store.ann_add(item["text"], list(item.get("keywords") or []), item.get("expires"))
                count += 1
            elif name == "faqs" and item.get("question") and item.get("answer"):
                store.faq_add(str(item["question"]), str(item["answer"]), [str(a) for a in item.get("aliases") or []])
                count += 1
        done[name] = count
    try:
        raw = Path(settings.legacy_suggested_faq_file).read_text(encoding="utf-8")
        count = 0
        for q, a in re.findall(r"^پرسش متداول:\s*(.+)\nپاسخ:\s*(.+)$", raw, re.M):
            store.suggestion_add(q.strip(), a.strip())
            count += 1
        if count:
            done["suggestions"] = count
    except OSError:
        pass
    try:
        hits = json.loads(Path(settings.legacy_rate_limits_file).read_text(encoding="utf-8"))
        if isinstance(hits, dict):
            count = 0
            for key, stamps in hits.items():
                for ts in stamps if isinstance(stamps, list) else []:
                    if isinstance(ts, (int, float)):
                        store.rate_add(str(key), float(ts))
                        count += 1
            done["rate_hits"] = count
    except (OSError, ValueError):
        pass
    store.meta_set("legacy_migrated", int(time.time()))
    return done
