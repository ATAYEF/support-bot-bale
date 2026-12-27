"""نقطهٔ شروع: بارگذاری، راه‌اندازی پنل، حلقهٔ دریافت پیام و توزیع روی رشته‌های کارگر."""

from __future__ import annotations

import logging
import os
import signal
import threading
import sys
import time
import webbrowser
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Any, Dict, List, Optional

from .admin import start_admin_server
from .bot import App
from .config import RESOURCE_DIR, is_loopback_host, load_settings
from .util import BridgeError
from . import syslog
from .bot import process_update

logger = logging.getLogger("support-bot")


def shard_for(update: Dict[str, Any], shards: int) -> int:
    """هر چت همیشه به یک رشته می‌رود تا ترتیب پیام‌های همان کاربر حفظ شود."""
    chat_id = ((update.get("message") or {}).get("chat") or {}).get("id")
    return (chat_id if isinstance(chat_id, int) else hash(str(chat_id))) % shards


def skip_pending_updates(app: App) -> Optional[int]:
    """همهٔ پیام‌های جمع‌شده در زمان خاموشی را نادیده می‌گیرد (SKIP_PENDING_ON_START=1) و offset بعدی را برمی‌گرداند."""
    offset: Optional[int] = None
    skipped = 0
    while True:
        result = app.bale.get_updates(offset, timeout=0)
        ids = [u.get("update_id") for u in result if isinstance(u, dict) and isinstance(u.get("update_id"), int)]
        if not ids:
            break
        offset = max(ids) + 1
        skipped += len(ids)
    logger.info("%s پیام قدیمی نادیده گرفته شد.", skipped)
    return offset


def is_stale(update: Dict[str, Any], max_age: int) -> bool:
    """پیام‌های قدیمی‌تر از max_age ثانیه (مثلاً از زمان خاموشی طولانی) دیگر پاسخ داده نمی‌شوند."""
    date = (update.get("message") or {}).get("date")
    return max_age > 0 and isinstance(date, int) and time.time() - date > max_age


SHUTDOWN_DRAIN_SECONDS = 15  # سقف انتظار برای پایان پیام‌های در حال پردازش هنگام خاموشی

_CLOSING = threading.Event()       # کنسول بسته می‌شود (Windows): بدون پرسش، فقط هشدار
_EXIT_CHECKED = threading.Event()  # بررسی پشتیبان هنگام خروج انجام شد
_CLOSE_HANDLER = None              # نگه‌داشتن مرجع تابع برای کنسول ویندوز


def _ask_in_terminal(prompt: str) -> str:
    """فقط وقتی ترمینال واقعی است می‌پرسیم؛ در سرویس یا بدون ترمینال هشدار کافی است."""
    if sys.stdin is None or not sys.stdin.isatty():
        return ""
    return input(prompt)


def _install_exit_hooks() -> None:
    """Ctrl+C و SIGTERM و Ctrl+Break مثل توقف عادی هستند تا بررسی پشتیبان اجرا شود؛ بستن پنجرهٔ کنسول ویندوز هم هشدار می‌دهد."""
    def _as_interrupt(signum, frame):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _as_interrupt)
            except (ValueError, OSError):
                pass
    if os.name != "nt":
        return
    global _CLOSE_HANDLER
    try:
        import ctypes
        import _thread

        HANDLER = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

        def _on_console_event(ctrl_type: int) -> bool:
            if ctrl_type in (2, 5, 6):  # CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN
                _CLOSING.set()
                _thread.interrupt_main()
                _EXIT_CHECKED.wait(4)  # ویندوز حدود ۵ ثانیه فرصت می‌دهد
                return True
            return False

        _CLOSE_HANDLER = HANDLER(_on_console_event)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_CLOSE_HANDLER, True)
    except Exception:
        logger.exception("ثبت هشدار بستن کنسول ویندوز انجام نشد")


def run() -> None:
    settings = load_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO), format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    syslog.install()  # همان رکوردهای کنسول را برای پنل «گزارش سیستم» نگه می‌دارد
    for level, message in getattr(settings, "relocation_notes", []):
        logger.log(level, message)
    settings.validate()
    app = App(settings)
    app.load()
    logger.info("محدودیت نرخ: %s | FAQهای فعال: %s | تشخیص جابه‌جایی یوزر/رمز: %s | پاسخ خودکار 401: %s",
                app.limiter.limits or "غیرفعال", len(app.knowledge.faqs),
                "فعال" if all(app.creds.pairs.values()) else "غیرفعال", "فعال" if app.creds.reply_401 else "غیرفعال")

    admin_server = None
    try:
        host, port = settings.admin_host, settings.admin_port
        try:
            admin_server, _ = start_admin_server(app, RESOURCE_DIR / "ui", host, port)
        except OSError as exc:
            # آدرس/پورتِ ذخیره‌شده از پنل اجرا نشد (مثلاً پورت اشغال است): با مقدار .env اجرا می‌کنیم تا پنل از دسترس خارج نشود
            if not settings.admin_access_from_file or (host, port) == (settings.admin_default_host, settings.admin_default_port):
                raise
            logger.error("پنل با آدرس ذخیره‌شده (%s:%s) اجرا نشد: %s؛ با آدرس پیش‌فرض (%s:%s) اجرا می‌شود.", host, port, exc, settings.admin_default_host, settings.admin_default_port)
            app.admin_startup_note = f"اجرای پنل با آدرس ذخیره‌شده ({host}:{port}) ممکن نشد ({exc}). پنل با آدرس پیش‌فرض اجرا شد؛ آدرس و پورت را از همین بخش دوباره تنظیم کنید."
            host, port = settings.admin_default_host, settings.admin_default_port
            admin_server, _ = start_admin_server(app, RESOURCE_DIR / "ui", host, port)
        scheme = "https" if (settings.admin_tls_cert and settings.admin_tls_key) else "http"
        shown_host = "127.0.0.1" if host in {"0.0.0.0", ""} else host
        url = f"{scheme}://{shown_host}:{port}/"
        if is_loopback_host(host):
            logger.info("پنل مدیریت محلی آماده است: %s", url)
        else:
            other = f"{scheme}://<آدرس-IP-این-سیستم>:{port}/" if host == "0.0.0.0" else url
            logger.info("پنل مدیریت با رمز عبور آماده است. روی همین سیستم: %s | از سیستم دیگر: %s", url, other)
            if scheme == "http":
                logger.warning("پنل با HTTP ساده در دسترس است و رمز عبور رمزنگاری‌شده نمی‌رود؛ فقط در شبکهٔ مطمئن/VPN استفاده کنید یا ADMIN_TLS_CERT و ADMIN_TLS_KEY را تنظیم کنید.")
        if settings.open_browser:
            timer = threading.Timer(1.0, webbrowser.open, args=(url,))
            timer.daemon = True
            timer.start()
    except (OSError, FileNotFoundError) as exc:
        logger.error("راه‌اندازی پنل مدیریت محلی ناموفق بود: %s", exc)
    app.start_background()

    offset: Optional[int] = None
    if settings.skip_pending_on_start:
        try:
            offset = skip_pending_updates(app)
        except BridgeError as exc:
            logger.warning("پاک‌سازی پیام‌های قدیمی انجام نشد: %s", exc)
    else:
        saved = app.store.meta_get("offset")
        offset = int(saved) if saved and saved.isdigit() else None
    executors: List[ThreadPoolExecutor] = [
        ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"bale{i}") for i in range(max(1, settings.workers))
    ]
    # پیام‌های سپرده‌شده به رشته‌ها و هنوز پردازش‌نشده؛ offset ذخیره‌شده هرگز از قدیمی‌ترین آن‌ها جلوتر نمی‌رود
    pending: Dict[int, Future] = {}
    pending_lock = threading.Lock()

    def committed_offset() -> Optional[int]:
        with pending_lock:
            return min(pending) if pending else offset

    def track(update_id: Any, future: Future) -> None:
        if not isinstance(update_id, int):
            return
        with pending_lock:
            pending[update_id] = future
        def _done(_f: Future, uid: int = update_id) -> None:
            with pending_lock:
                pending.pop(uid, None)
        future.add_done_callback(_done)

    logger.info("ربات آماده است. برای توقف Ctrl+C را فشار دهید.")
    try:
        while True:
            try:
                for update in app.bale.get_updates(offset):
                    update_id = update.get("update_id")
                    if isinstance(update_id, int):
                        offset = update_id + 1
                    if is_stale(update, settings.pending_max_age_seconds):
                        logger.info("پیام قدیمی (بیش از %s ثانیه) نادیده گرفته شد.", settings.pending_max_age_seconds)
                        continue
                    track(update_id, executors[shard_for(update, len(executors))].submit(process_update, app, update))
                saved_offset = committed_offset()
                if saved_offset is not None:
                    app.store.meta_set("offset", saved_offset)
                app.last_poll_ok = time.time()
            except BridgeError as exc:
                app.last_error = (time.time(), str(exc)[:300])
                logger.error("خطا: %s؛ تلاش مجدد پس از %s ثانیه", exc, settings.retry_delay)
                time.sleep(settings.retry_delay)
            except Exception:
                logger.exception("خطای پیش‌بینی‌نشده؛ تلاش مجدد پس از %s ثانیه", settings.retry_delay)
                time.sleep(settings.retry_delay)
    except KeyboardInterrupt:
        logger.info("برنامه متوقف شد.")
        # دریافت متوقف شده؛ تا سقف چند ثانیه به پیام‌های در حال پردازش فرصت پایان می‌دهیم و باقی‌مانده را برای اجرای بعد نگه می‌داریم
        with pending_lock:
            in_flight = list(pending.values())
        if in_flight:
            logger.info("انتظار برای پایان %s پیام در حال پردازش (حداکثر %s ثانیه)…", len(in_flight), SHUTDOWN_DRAIN_SECONDS)
            _done_set, not_done = wait(in_flight, timeout=SHUTDOWN_DRAIN_SECONDS)
            if not_done:
                logger.warning("%s پیام تا پایان مهلت پردازش نشد؛ در اجرای بعدی دوباره دریافت می‌شود.", len(not_done))
        final_offset = committed_offset()  # پیش از لغو صف: آیتم‌های لغوشده هم باید دوباره دریافت شوند
        for ex in executors:
            ex.shutdown(wait=False, cancel_futures=True)
        try:
            if final_offset is not None:
                app.store.meta_set("offset", final_offset)
        except Exception as exc:
            logger.warning("ذخیرهٔ offset هنگام خاموشی انجام نشد: %s", exc)
        app.check_backup_on_exit("توقف ربات", interactive=not _CLOSING.is_set(), ask=_ask_in_terminal)
        _EXIT_CHECKED.set()
        app.stop()
        if admin_server is not None:
            admin_server.shutdown()
            admin_server.server_close()
        return


def main() -> None:
    _install_exit_hooks()
    try:
        run()
    except BridgeError as exc:
        logger.error("برنامه اجرا نشد: %s", exc)
        sys.exit(1)
    except KeyboardInterrupt:
        logger.info("برنامه متوقف شد.")
