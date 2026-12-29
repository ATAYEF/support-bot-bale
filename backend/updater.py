"""Incremental, signed updater for the frozen SupportBot application."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict

from .config import BASE_DIR, IS_FROZEN, RESOURCE_DIR, USER_DATA_DIR
from .release import info as release_info

APP_NAME = "SupportBot"
UPDATER_VERSION = "2.0.0"
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 800 * 1024 * 1024
MAX_TOTAL_BYTES = 800 * 1024 * 1024
PENDING_FILE = USER_DATA_DIR / "pending_update.json"
HISTORY_FILE = USER_DATA_DIR / "update_history.json"
PRESERVED_INSTALL_NAMES = frozenset({
    "data", "updates", ".env", "bot_data.sqlite3", "bot_data.sqlite3-shm", "bot_data.sqlite3-wal",
    "admin_settings.json", "llm_tokens.json", "admin_access.json", "history_archive.csv",
})

INSTALL_SCRIPT = r'''
$ErrorActionPreference = "Stop"
$app = [IO.Path]::GetFullPath($env:SUPPORTBOT_UPDATE_APP)
$stage = [IO.Path]::GetFullPath($env:SUPPORTBOT_UPDATE_STAGE)
$parentPid = 0
[int]::TryParse($env:SUPPORTBOT_UPDATE_PID, [ref]$parentPid) | Out-Null
$incoming = Join-Path $stage "incoming"
$previous = Join-Path $stage "previous"
$appExe = Join-Path $app "SupportBot.exe"
$movedTargets = @()

function Start-App {
    if (Test-Path -LiteralPath $appExe) {
        Start-Process -FilePath $appExe -WorkingDirectory $app
    }
}

try {
    if ($parentPid -gt 0) {
        $parent = Get-Process -Id $parentPid -ErrorAction SilentlyContinue
        if ($null -ne $parent) { $parent.WaitForExit(120000) | Out-Null }
    }
    if (-not (Test-Path -LiteralPath $incoming)) { throw "Update staging directory was not found." }

    $files = @(Get-ChildItem -LiteralPath $incoming -File -Recurse)
    if ($files.Count -eq 0) { throw "The update contains no files." }
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($incoming.Length).TrimStart('\', '/')
        $target = Join-Path $app $relative
        $backup = Join-Path $previous $relative
        $targetParent = Split-Path -Parent $target
        $backupParent = Split-Path -Parent $backup
        New-Item -ItemType Directory -Force -Path $targetParent, $backupParent | Out-Null
        if (Test-Path -LiteralPath $target) { Move-Item -LiteralPath $target -Destination $backup -Force }
        Move-Item -LiteralPath $file.FullName -Destination $target -Force
        $movedTargets += $target
    }
    Start-App
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}
catch {
    $errorPath = Join-Path $app "update-error.log"
    try { $_ | Out-File -LiteralPath $errorPath -Encoding utf8 } catch {}
    foreach ($target in $movedTargets) {
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue }
    }
    if (Test-Path -LiteralPath $previous) {
        foreach ($saved in @(Get-ChildItem -LiteralPath $previous -File -Recurse)) {
            $relative = $saved.FullName.Substring($previous.Length).TrimStart('\', '/')
            $target = Join-Path $app $relative
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
            if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue }
            Move-Item -LiteralPath $saved.FullName -Destination $target -Force -ErrorAction SilentlyContinue
        }
    }
    Start-App
}
'''


def _version(value: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in value.split("."))
    except (AttributeError, ValueError):
        return (0,)


def _read_json(url: str) -> Dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{release_info()['version']}"})
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = response.read(MAX_MANIFEST_BYTES + 1)
    if len(payload) > MAX_MANIFEST_BYTES:
        raise ValueError("manifest is too large.")
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest is invalid.")
    return data


def _safe_relative(value: Any) -> str:
    raw = str(value or "").replace("\\", "/")
    path = PurePosixPath(raw)
    if not raw or path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise ValueError("manifest contains an invalid file path.")
    return path.as_posix()


def _verify_manifest(data: Dict[str, Any]) -> None:
    required = ("schema", "app", "version", "min_updater_version", "signature")
    if any(key not in data for key in required) or data.get("schema") != 2 or data.get("app") != APP_NAME:
        raise ValueError("manifest is incomplete or belongs to another application.")
    if not _version(str(data.get("version") or "")):
        raise ValueError("manifest version is invalid.")
    if _version(str(data.get("min_updater_version") or "0")) > _version(UPDATER_VERSION):
        raise ValueError("installed updater is too old for this update.")
    files = data.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("manifest does not contain update files.")
    total = 0
    for relative, entry in files.items():
        _safe_relative(relative)
        if not isinstance(entry, dict):
            raise ValueError("manifest file metadata is invalid.")
        digest = str(entry.get("sha256") or "").lower()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("manifest contains an invalid SHA-256.")
        size = int(entry.get("size", 0))
        if size < 0 or size > MAX_FILE_BYTES:
            raise ValueError("manifest file size is outside the allowed range.")
        total += size
    if total > MAX_TOTAL_BYTES:
        raise ValueError("total update size is outside the allowed range.")
    base_url = str(data.get("base_url") or "")
    if not base_url.lower().startswith("https://"):
        raise ValueError("manifest base URL must use HTTPS.")
    public_key = os.getenv("SUPPORTBOT_UPDATE_PUBLIC_KEY")
    key_path = RESOURCE_DIR / "update_public_key.pem"
    if not public_key and key_path.is_file():
        public_key = key_path.read_text(encoding="utf-8")
    if not public_key:
        raise ValueError("update public key is not installed.")
    signed = {key: value for key, value in data.items() if key != "signature"}
    message = json.dumps(signed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = serialization.load_pem_public_key(public_key.encode("utf-8"))
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("public key must be Ed25519.")
        key.verify(base64.b64decode(str(data["signature"])), message)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("manifest signature is invalid.") from exc


def _manifest_url() -> str:
    return os.getenv(
        "SUPPORTBOT_UPDATE_MANIFEST_URL",
        "https://raw.githubusercontent.com/ATAYEF/support-bot-bale/claude-ui/updates/manifest.json",
    ).strip()


def check_update() -> Dict[str, Any]:
    current = release_info()["version"]
    if not IS_FROZEN:
        return {"supported": False, "current_version": current, "message": "automatic updates are available only in the packaged app."}
    url = _manifest_url()
    if not url:
        return {"supported": False, "current_version": current, "message": "update manifest URL is not configured."}
    data = _read_json(url)
    _verify_manifest(data)
    available = str(data["version"])
    changed = _changed_files(data, BASE_DIR)
    return {
        "supported": True,
        "current_version": current,
        "available_version": available,
        "update_available": _version(available) > _version(current),
        "package_size": sum(int(entry["size"]) for entry in changed.values()),
        "changed_files": len(changed),
        "release_notes": str(data.get("release_notes") or ""),
        "manifest": data,
    }


def _save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _changed_files(manifest: Dict[str, Any], install_dir: Path = BASE_DIR) -> Dict[str, Dict[str, Any]]:
    changed: Dict[str, Dict[str, Any]] = {}
    for relative, entry in manifest["files"].items():
        relative = _safe_relative(relative)
        local = install_dir.joinpath(*relative.split("/"))
        if not local.is_file() or local.stat().st_size != int(entry["size"]) or _sha256(local) != str(entry["sha256"]).lower():
            changed[relative] = entry
    return changed


def _file_url(manifest: Dict[str, Any], relative: str) -> str:
    base = str(manifest["base_url"]).rstrip("/") + "/"
    return urllib.parse.urljoin(base, urllib.parse.quote(relative, safe="/"))


def _download_incremental(manifest: Dict[str, Any], changed: Dict[str, Dict[str, Any]], incoming: Path, current_version: str) -> int:
    total = 0
    for relative, entry in changed.items():
        destination = incoming.joinpath(*relative.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(_file_url(manifest, relative), headers={"User-Agent": f"{APP_NAME}/{current_version}"})
        with urllib.request.urlopen(request, timeout=120) as response, destination.open("wb") as output:
            downloaded = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                downloaded += len(chunk)
                total += len(chunk)
                if downloaded > int(entry["size"]) or total > MAX_TOTAL_BYTES:
                    raise ValueError("downloaded update is larger than declared.")
                output.write(chunk)
        if destination.stat().st_size != int(entry["size"]) or _sha256(destination) != str(entry["sha256"]).lower():
            raise ValueError(f"download verification failed for {relative}.")
    return total


def _powershell_command(script: str) -> list[str]:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    executable = "powershell.exe" if os.name == "nt" else "pwsh"
    return [executable, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-EncodedCommand", encoded]


def stage_update() -> Dict[str, Any]:
    result = check_update()
    if not result.get("supported") or not result.get("update_available"):
        return result
    manifest = result["manifest"]
    changed = _changed_files(manifest, BASE_DIR)
    stage = Path(tempfile.mkdtemp(prefix=f".supportbot-update-{manifest['version']}-", dir=str(USER_DATA_DIR)))
    incoming = stage / "incoming"
    try:
        downloaded = _download_incremental(manifest, changed, incoming, result["current_version"])
        _save_json(stage / "manifest.json", manifest)
        return {**result, "staged": True, "stage": str(stage), "changed_files": len(changed), "downloaded_bytes": downloaded}
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def schedule_update() -> Dict[str, Any]:
    staged = stage_update()
    if not staged.get("staged"):
        return staged
    stage = Path(staged["stage"])
    environment = os.environ.copy()
    environment.update({
        "SUPPORTBOT_UPDATE_APP": str(BASE_DIR),
        "SUPPORTBOT_UPDATE_STAGE": str(stage),
        "SUPPORTBOT_UPDATE_PID": str(os.getpid()),
    })
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(_powershell_command(INSTALL_SCRIPT), cwd=str(BASE_DIR), env=environment, close_fds=False, creationflags=flags)
    return {"ok": True, "restarting": True, "version": staged["available_version"], "changed_files": staged["changed_files"], "downloaded_bytes": staged["downloaded_bytes"]}


def _wait_for_process_exit(pid: int, timeout: float = 30.0) -> None:
    if os.name != "nt" or pid <= 0 or pid == os.getpid():
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x00100000, False, pid)
        if not handle:
            return
        try:
            kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        time.sleep(min(timeout, 1.0))


def _copy2_retry(source: Path, target: Path, attempts: int = 30) -> None:
    for attempt in range(attempts):
        try:
            shutil.copy2(source, target)
            return
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if os.name != "nt" or winerror not in {32, 33} or attempt == attempts - 1:
                raise
            time.sleep(0.5)


def apply_pending(path: str) -> int:
    """Compatibility path for the updater helper shipped before v2."""
    state_path = Path(path or PENDING_FILE)
    if not state_path.is_file():
        return 2
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        package = Path(state["package"])
        install_dir = Path(state["install_dir"]).resolve()
        if not package.is_file() or not install_dir.is_dir():
            return 3
        _wait_for_process_exit(int(state.get("parent_pid") or 0))
        staging = Path(tempfile.mkdtemp(prefix="supportbot-legacy-update-", dir=str(USER_DATA_DIR)))
        try:
            with zipfile.ZipFile(package) as archive:
                for member in archive.infolist():
                    target = (staging / member.filename).resolve()
                    if staging.resolve() not in target.parents:
                        return 3
                archive.extractall(staging)
            roots = [item for item in staging.iterdir() if item.is_dir()]
            source = roots[0] if len(roots) == 1 else staging
            for source_item in source.rglob("*"):
                relative = source_item.relative_to(source)
                if relative.parts == ("SupportBotUpdater.exe",) or relative.parts[0] in PRESERVED_INSTALL_NAMES:
                    continue
                target = install_dir / relative
                if source_item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    _copy2_retry(source_item, target)
            state_path.unlink(missing_ok=True)
            subprocess.Popen([str(install_dir / "SupportBot.exe")], cwd=str(install_dir), close_fds=False)
            return 0
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    except Exception:
        return 4
