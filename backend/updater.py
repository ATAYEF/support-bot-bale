"""امنیت و چرخه‌ی بروزرسانی بسته‌ی مستقل SupportBot."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict

from .config import BASE_DIR, IS_FROZEN, RESOURCE_DIR, USER_DATA_DIR
from .release import info as release_info

APP_NAME = "SupportBot"
UPDATER_VERSION = "1.0.0"
MAX_PACKAGE_BYTES = 800 * 1024 * 1024
PENDING_FILE = USER_DATA_DIR / "pending_update.json"
HISTORY_FILE = USER_DATA_DIR / "update_history.json"
PRESERVED_INSTALL_NAMES = frozenset({
    "data", "updates", "SupportBotUpdater.exe", ".env",
    "bot_data.sqlite3", "bot_data.sqlite3-shm", "bot_data.sqlite3-wal",
    "admin_settings.json", "llm_tokens.json", "admin_access.json", "history_archive.csv",
})


def _version(value: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in value.split("."))
    except (AttributeError, ValueError):
        return (0,)


def _read_json(url: str) -> Dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{release_info()['version']}"})
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = response.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("manifest بیش از حد بزرگ است.")
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest نامعتبر است.")
    return data


def _verify_manifest(data: Dict[str, Any]) -> None:
    required = ("schema", "app", "version", "package_url", "package_sha256", "package_size", "signature")
    if any(key not in data for key in required) or data.get("schema") != 1 or data.get("app") != APP_NAME:
        raise ValueError("manifest ناقص یا مربوط به برنامه‌ی دیگری است.")
    digest = str(data.get("package_sha256", "")).lower()
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise ValueError("SHA-256 بسته نامعتبر است.")
    size = int(data.get("package_size", 0))
    if size <= 0 or size > MAX_PACKAGE_BYTES:
        raise ValueError("اندازه‌ی بسته خارج از محدوده است.")
    package_url = str(data.get("package_url") or "")
    if not package_url.lower().startswith("https://"):
        raise ValueError("آدرس بسته باید HTTPS باشد.")
    if _version(str(data.get("min_updater_version") or "0")) > _version(UPDATER_VERSION):
        raise ValueError("نسخه‌ی بروزرسان نصب‌شده قدیمی است.")
    public_key = os.getenv("SUPPORTBOT_UPDATE_PUBLIC_KEY")
    key_path = RESOURCE_DIR / "update_public_key.pem"
    if not public_key and key_path.is_file():
        public_key = key_path.read_text(encoding="utf-8")
    if not public_key:
        raise ValueError("کلید عمومی بروزرسانی نصب نشده است.")
    signed = {key: value for key, value in data.items() if key != "signature"}
    message = json.dumps(signed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = serialization.load_pem_public_key(public_key.encode("utf-8"))
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("کلید عمومی باید Ed25519 باشد.")
        key.verify(base64.b64decode(str(data["signature"])), message)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("امضای manifest معتبر نیست.") from exc


def _manifest_url() -> str:
    return os.getenv(
        "SUPPORTBOT_UPDATE_MANIFEST_URL",
        "https://raw.githubusercontent.com/ATAYEF/support-bot-bale/claude-ui/updates/manifest.json",
    ).strip()


def check_update() -> Dict[str, Any]:
    current = release_info()["version"]
    if not IS_FROZEN:
        return {"supported": False, "current_version": current, "message": "بروزرسانی خودکار فقط در نسخه‌ی مستقل فعال است."}
    url = _manifest_url()
    if not url:
        return {"supported": False, "current_version": current, "message": "آدرس manifest تنظیم نشده است."}
    data = _read_json(url)
    _verify_manifest(data)
    available = str(data["version"])
    return {
        "supported": True,
        "current_version": current,
        "available_version": available,
        "update_available": _version(available) > _version(current),
        "package_size": int(data["package_size"]),
        "release_notes": str(data.get("release_notes") or ""),
        "manifest": data,
    }


def _save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def stage_update() -> Dict[str, Any]:
    result = check_update()
    if not result.get("supported") or not result.get("update_available"):
        return result
    manifest = result["manifest"]
    update_dir = USER_DATA_DIR / "updates" / str(manifest["version"])
    update_dir.mkdir(parents=True, exist_ok=True)
    package = update_dir / "package.zip"
    request = urllib.request.Request(str(manifest["package_url"]), headers={"User-Agent": f"{APP_NAME}/{result['current_version']}"})
    with urllib.request.urlopen(request, timeout=60) as response, package.open("wb") as output:
        total = 0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PACKAGE_BYTES:
                raise ValueError("بسته بزرگ‌تر از حد مجاز است.")
            output.write(chunk)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    if digest.lower() != str(manifest["package_sha256"]).lower() or package.stat().st_size != int(manifest["package_size"]):
        package.unlink(missing_ok=True)
        raise ValueError("صحت بسته‌ی دریافتی تأیید نشد.")
    pending = {"version": manifest["version"], "package": str(package), "install_dir": str(BASE_DIR), "created_at": time.time()}
    _save_json(PENDING_FILE, pending)
    return {**result, "staged": True, "pending": pending}


def schedule_update() -> Dict[str, Any]:
    staged = stage_update()
    if not staged.get("staged"):
        return staged
    helper = BASE_DIR / "SupportBotUpdater.exe"
    if not helper.is_file():
        raise RuntimeError("فایل بروزرسان مستقل در بسته وجود ندارد.")
    subprocess.Popen([str(helper), str(PENDING_FILE)], cwd=str(BASE_DIR), close_fds=False, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    return {"ok": True, "restarting": True, "version": staged["available_version"]}


def apply_pending(path: str) -> int:
    state_path = Path(path or PENDING_FILE)
    if not state_path.is_file():
        return 2
    state = json.loads(state_path.read_text(encoding="utf-8"))
    package = Path(state["package"])
    install_dir = Path(state["install_dir"]).resolve()
    if not package.is_file() or not install_dir.is_dir():
        return 3
    time.sleep(1.2)
    backup = USER_DATA_DIR / "updates" / "backups" / f"{state['version']}-{int(time.time())}"
    backup.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="supportbot-update-", dir=str(USER_DATA_DIR / "updates")))
    try:
        with zipfile.ZipFile(package) as archive:
            for member in archive.infolist():
                target = (staging / member.filename).resolve()
                if staging.resolve() not in target.parents:
                    raise ValueError("مسیر فایل داخل بسته نامعتبر است.")
            archive.extractall(staging)
        roots = [p for p in staging.iterdir() if p.is_dir()]
        source = roots[0] if len(roots) == 1 else staging
        for path_item in install_dir.iterdir():
            if path_item.name in PRESERVED_INSTALL_NAMES:
                continue
            target = backup / path_item.name
            if path_item.is_dir():
                shutil.copytree(path_item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(path_item, target)
        for source_item in source.rglob("*"):
            relative = source_item.relative_to(source)
            if relative.parts == ("SupportBotUpdater.exe",):
                continue
            target = install_dir / relative
            if source_item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_item, target)
        history = json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.is_file() else []
        history.append({"version": state["version"], "installed_at": time.time(), "backup": str(backup), "ok": True})
        _save_json(HISTORY_FILE, history[-20:])
        state_path.unlink(missing_ok=True)
        subprocess.Popen([str(install_dir / "SupportBot.exe")], cwd=str(install_dir), close_fds=False)
        return 0
    except Exception:
        for path_item in install_dir.iterdir():
            if path_item.name in PRESERVED_INSTALL_NAMES:
                continue
            try:
                shutil.rmtree(path_item) if path_item.is_dir() else path_item.unlink()
            except OSError:
                pass
        if backup.is_dir():
            for saved in backup.rglob("*"):
                relative = saved.relative_to(backup)
                target = install_dir / relative
                if saved.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(saved, target)
        history = json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.is_file() else []
        history.append({"version": state.get("version"), "installed_at": time.time(), "ok": False})
        _save_json(HISTORY_FILE, history[-20:])
        return 4
    finally:
        shutil.rmtree(staging, ignore_errors=True)
