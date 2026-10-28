"""دسترسی پنل مدیریت: آدرس شنود، پورت و رمز عبور.

مقدارها در admin_access.json کنار برنامه ذخیره می‌شوند (رمز فقط به‌صورت هش PBKDF2، نه متن ساده)
و از پنل (بخش «دسترسی ادمین») قابل تغییرند. اگر این فایل وجود داشته باشد، بر ADMIN_HOST / ADMIN_PORT /
ADMIN_PASSWORD در .env اولویت دارد. برای بازگشت به تنظیمات .env کافی است فایل را پاک کنید.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("support-bot.access")

DEFAULT_LOCAL_HOST = "127.0.0.2"
DEFAULT_PORT = 8766
MIN_PASSWORD, MAX_PASSWORD = 8, 128
PBKDF2_ROUNDS = 200_000


def is_loopback_host(host: str) -> bool:
    """آدرس فقط روی همین رایانه در دسترس است (localhost یا هر آدرس 127.x.x.x / ::1)."""
    host = (host or "").strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_password(stored: str, candidate: str) -> bool:
    try:
        scheme, rounds, salt_hex, digest_hex = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", candidate.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except (ValueError, TypeError):
        return False


def lan_addresses() -> List[str]:
    """آدرس‌های IPv4 این رایانه در شبکه (برای نمایش آدرسی که از سیستم دیگر باید باز شود)."""
    found: List[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))  # بسته‌ای ارسال نمی‌شود؛ فقط کارت شبکهٔ پیش‌فرض را پیدا می‌کند
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        found.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    out: List[str] = []
    for ip in found:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local or ip in out:
            continue
        out.append(ip)
    return out


def urls_for(host: str, port: int, scheme: str) -> List[str]:
    hosts = ["127.0.0.1", *lan_addresses()] if host in {"0.0.0.0", ""} else [host]
    return [f"{scheme}://{h}:{port}/" for h in hosts]


def load_stored_access(path: "str | Path") -> Dict[str, Any]:
    """فایل ذخیره‌شده را می‌خواند؛ فقط کلیدهای معتبر برمی‌گردند (فایل خراب باعث توقف برنامه نمی‌شود)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("فایل تنظیمات دسترسی پنل (%s) خوانده نشد و نادیده گرفته شد: %s", path, exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    host = raw.get("host")
    if isinstance(host, str) and host.strip():
        out["host"] = host.strip()
    port = raw.get("port")
    if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
        out["port"] = port
    password_hash = raw.get("password_hash")
    if isinstance(password_hash, str):
        out["password_hash"] = password_hash
    return out


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class AdminAccess:
    """وضعیت و تغییر دسترسی پنل؛ رمز بلافاصله اعمال می‌شود، آدرس و پورت با ری‌استارت."""

    def __init__(self, path: "str | Path", host: str, port: int, password_hash: str, password_source: str, tls: bool = False, note: str = "") -> None:
        self._lock = threading.RLock()
        self.path = Path(path)
        self.saved_host, self.saved_port = host, port
        self._hash = password_hash or ""
        self.password_source = password_source  # panel | env | none
        self.tls = tls
        self.note = note
        self.running_host: Optional[str] = None
        self.running_port: Optional[int] = None
        self.revoke_sessions: Callable[[], None] = lambda: None

    @classmethod
    def from_settings(cls, s: Any, note: str = "") -> "AdminAccess":
        host = getattr(s, "admin_host", DEFAULT_LOCAL_HOST)
        port = getattr(s, "admin_port", DEFAULT_PORT)
        stored_hash = getattr(s, "admin_password_hash", None)
        plain = getattr(s, "admin_password", "")
        plain = plain if isinstance(plain, str) else ""
        if isinstance(stored_hash, str):
            password_hash, source = stored_hash, ("panel" if stored_hash else "none")
        elif plain:
            password_hash, source = hash_password(plain), "env"
        else:
            password_hash, source = "", "none"
        path = getattr(s, "admin_access_file", "")
        return cls(path if isinstance(path, (str, Path)) and str(path) else "admin_access.json",
                   host if isinstance(host, str) else DEFAULT_LOCAL_HOST,
                   port if isinstance(port, int) else DEFAULT_PORT, password_hash, source, note=note if isinstance(note, str) else "")

    def mark_running(self, host: str, port: int) -> None:
        with self._lock:
            self.running_host, self.running_port = host, port

    def has_password(self) -> bool:
        return bool(self._hash)

    def check_password(self, candidate: str) -> bool:
        stored = self._hash
        return bool(stored) and verify_password(stored, candidate)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            run_host = self.running_host if self.running_host is not None else self.saved_host
            run_port = self.running_port if self.running_port is not None else self.saved_port
            scheme = "https" if self.tls else "http"
            restart = (self.saved_host, self.saved_port) != (run_host, run_port)
            return {
                "remote": not is_loopback_host(self.saved_host), "host": self.saved_host, "port": self.saved_port,
                "running_host": run_host, "running_port": run_port, "running_remote": not is_loopback_host(run_host),
                "restart_required": restart,
                "has_password": bool(self._hash), "password_source": self.password_source,
                "tls": self.tls, "scheme": scheme,
                "urls": urls_for(run_host, run_port, scheme),
                "urls_after_restart": urls_for(self.saved_host, self.saved_port, scheme) if restart else [],
                "min_password": MIN_PASSWORD, "config_file": str(self.path), "note": self.note,
            }

    def update(self, body: Any) -> Dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("درخواست نامعتبر است.")
        remote = bool(body.get("remote"))
        port_raw = body.get("port")
        if isinstance(port_raw, float) and port_raw.is_integer():
            port_raw = int(port_raw)
        if isinstance(port_raw, bool) or not isinstance(port_raw, int) or not 1 <= port_raw <= 65535:
            raise ValueError("پورت باید عددی بین ۱ تا ۶۵۵۳۵ باشد.")
        port = port_raw
        if remote:
            host = str(body.get("host") or "").strip() or "0.0.0.0"
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                raise ValueError("آدرس شنود باید یک IPv4 معتبر باشد؛ مثلاً 0.0.0.0 (همهٔ کارت‌های شبکه) یا IP همین رایانه.") from None
            if ip.version != 4:
                raise ValueError("فعلاً فقط آدرس IPv4 پشتیبانی می‌شود.")
            if ip.is_loopback:
                raise ValueError("برای دسترسی از شبکه آدرس نباید محلی (127.x.x.x) باشد.")
        else:
            host = self.saved_host if is_loopback_host(self.saved_host) else DEFAULT_LOCAL_HOST  # آدرس محلی فعلی بی‌دلیل عوض نشود

        new_pw, confirm, current = (body.get(k) or "" for k in ("new_password", "confirm_password", "current_password"))
        if not all(isinstance(v, str) for v in (new_pw, confirm, current)):
            raise ValueError("رمز باید متن باشد.")
        remove = bool(body.get("remove_password"))
        has = self.has_password()
        if new_pw and remove:
            raise ValueError("همزمان نمی‌شود رمز جدید گذاشت و رمز را حذف کرد.")
        if new_pw:
            if not MIN_PASSWORD <= len(new_pw) <= MAX_PASSWORD:
                raise ValueError(f"رمز باید بین {MIN_PASSWORD} تا {MAX_PASSWORD} نویسه باشد.")
            if new_pw != confirm:
                raise ValueError("تکرار رمز با رمز جدید یکی نیست.")
        if (new_pw or (remove and has)) and has and not self.check_password(current):
            time.sleep(0.8)  # کند کردن حدس زدن رمز فعلی
            raise ValueError("رمز فعلی نادرست است.")
        with self._lock:
            if remove and has and (remote or not is_loopback_host(self.running_host if self.running_host is not None else self.saved_host)):
                raise ValueError("وقتی پنل روی شبکه باز است نمی‌شود رمز را حذف کرد؛ اول دسترسی را روی «فقط همین رایانه» بگذارید و ری‌استارت کنید.")
            remove = remove and has
            final_has = bool(new_pw) or (has and not remove)
            if remote and not final_has:
                raise ValueError("برای دسترسی از شبکه باید رمز عبور تعیین شود.")
            if port != self.running_port or host != self.running_host:
                self._check_bindable(host, port)
            password_changed = bool(new_pw) or remove
            new_hash = hash_password(new_pw) if new_pw else ("" if remove else self._hash)
            stored: Dict[str, Any] = {"host": host, "port": port}
            if password_changed or self.password_source == "panel":
                stored["password_hash"] = new_hash
            _atomic_write(self.path, json.dumps(stored, ensure_ascii=False, indent=2))
            self.saved_host, self.saved_port = host, port
            if password_changed:
                self._hash = new_hash
                self.password_source = "panel" if new_hash else "none"
        if password_changed:
            self.revoke_sessions()  # همهٔ نشست‌های قبلی بسته می‌شوند؛ دوباره ورود لازم است
        return {**self.status(), "relogin": password_changed}

    def _check_bindable(self, host: str, port: int) -> None:
        """پیش از ذخیره مطمئن می‌شود پورت آزاد است (پورت اشغال‌شده بعد از ری‌استارت پنل را از دسترس خارج می‌کرد)."""
        if port == self.running_port:
            return  # همین برنامه آن را نگه داشته؛ بعد از ری‌استارت آزاد می‌شود
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((host, port))
        except OSError as exc:
            raise ValueError(f"پورت {port} روی {host} قابل استفاده نیست (احتمالاً برنامهٔ دیگری آن را گرفته): {exc.strerror or exc}") from None
        finally:
            probe.close()
