"""Prepare and publish the incremental SupportBot update tree."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from build_exe import runtime_files

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ROOT / "github_publish"
APP_DIR = PUBLISH / "SupportBot"
APP = "SupportBot"
DEFAULT_REPO = "ATAYEF/support-bot-bale"
DEFAULT_TAG = "release"
DEFAULT_BRANCH = "claude-ui"
DEFAULT_UPDATE_DIR = "updates"
DEFAULT_API = "https://api.github.com"
TIMEOUT = 180


def version() -> str:
    source = (ROOT / "backend" / "version.py").read_text(encoding="utf-8")
    return source.split('VERSION = "', 1)[1].split('"', 1)[0]


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _private_key() -> Optional[Path]:
    configured = _env("SUPPORTBOT_UPDATE_PRIVATE_KEY")
    if configured:
        return Path(configured)
    default = ROOT / "exe_build" / "update_private_key.pem"
    return default if default.is_file() else None


def _runtime_files() -> Dict[str, Dict[str, Any]]:
    if not APP_DIR.is_dir():
        raise SystemExit(f"Runtime tree not found: {APP_DIR}\nRun exe_build\\build_exe.bat first.")
    files = runtime_files(APP_DIR)
    if not files:
        raise SystemExit("No runtime files were found to publish.")
    return files


def _sign(data: Dict[str, Any]) -> None:
    key_file = _private_key()
    if key_file is None:
        raise SystemExit("Update manifest signing key was not found. Set SUPPORTBOT_UPDATE_PRIVATE_KEY.")
    if not key_file.is_file():
        raise SystemExit(f"Private key not found: {key_file}")
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError as exc:
        raise SystemExit("cryptography is required for signing: py -3 -m pip install cryptography") from exc
    key = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    unsigned = {name: value for name, value in data.items() if name != "signature"}
    message = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    data["signature"] = base64.b64encode(key.sign(message)).decode("ascii")


def prepare_manifest(current: str, repo: str, branch: str, directory: str, notes: str, write: bool) -> Tuple[Path, Dict[str, Any]]:
    manifest_path = PUBLISH / "manifest.json"
    base_url = f"https://raw.githubusercontent.com/{repo}/{urllib.parse.quote(branch)}/{directory.strip('/')}/"
    data: Dict[str, Any] = {
        "schema": 2,
        "app": APP,
        "version": current,
        "min_updater_version": "2.0.0",
        "base_url": base_url,
        "files": _runtime_files(),
        "release_notes": notes,
        "signature": "",
    }
    _sign(data)
    if write:
        manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path, data


def api(method: str, url: str, token: str, payload: Any = None, content_type: str = "application/json") -> Tuple[int, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{APP}-publisher",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    body: Optional[bytes] = None
    if payload is not None:
        body = payload if isinstance(payload, (bytes, bytearray)) else json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def _fail(status: int, body: Any, action: str) -> None:
    detail = body.get("message") if isinstance(body, dict) else body
    raise SystemExit(f"GitHub API error {status} while {action}: {detail}")


def _contents_file(repo: str, branch: str, path: str, token: str) -> Optional[Dict[str, Any]]:
    url = f"{_env('GITHUB_API_URL', DEFAULT_API).rstrip('/')}/repos/{repo}/contents/{urllib.parse.quote(path, safe='/')}?ref={urllib.parse.quote(branch)}"
    status, body = api("GET", url, token)
    if status == 404:
        return None
    if status != 200:
        _fail(status, body, f"loading {path}")
    return body


def publish_contents(repo: str, branch: str, directory: str, token: str, manifest_path: Path, manifest: Dict[str, Any]) -> None:
    api_root = _env("GITHUB_API_URL", DEFAULT_API).rstrip("/")
    files = [(APP_DIR.joinpath(*relative.split("/")), relative) for relative in manifest["files"]]
    files.append((manifest_path, "manifest.json"))
    for local, relative in files:
        remote = f"{directory.strip('/')}/{relative}"
        existing = _contents_file(repo, branch, remote, token)
        payload: Dict[str, Any] = {
            "message": f"Publish SupportBot {version()} incremental update",
            "content": base64.b64encode(local.read_bytes()).decode("ascii"),
            "branch": branch,
        }
        if existing and existing.get("sha"):
            payload["sha"] = existing["sha"]
        url = f"{api_root}/repos/{repo}/contents/{urllib.parse.quote(remote, safe='/')}"
        status, result = api("PUT", url, token, payload)
        if status not in (200, 201):
            _fail(status, result, f"publishing {remote}")
        print(f"Published: {remote}")
    print(f"Manifest URL: https://raw.githubusercontent.com/{repo}/{branch}/{directory.strip('/')}/manifest.json")


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    git_mode = "--git" in argv
    repo = _env("GITHUB_REPO", DEFAULT_REPO)
    branch = _env("GITHUB_UPDATE_BRANCH", DEFAULT_BRANCH)
    directory = _env("SUPPORTBOT_UPDATE_DIR", DEFAULT_UPDATE_DIR).strip("/")
    notes = _env("SUPPORTBOT_RELEASE_NOTES")
    token = _env("GITHUB_TOKEN") or _env("GH_TOKEN")
    current = version()
    manifest_path, data = prepare_manifest(current, repo, branch, directory, notes, write=(not dry_run or git_mode))
    total = sum(int(entry["size"]) for entry in data["files"].values())
    print(f"Version: {current}")
    print(f"Runtime files: {len(data['files'])} ({total} bytes)")
    print(f"Manifest signature: signed")
    if dry_run:
        print(f"[dry-run] would publish {len(data['files'])} files and manifest.json to {repo}/{branch}/{directory}")
        return 0
    if git_mode:
        print(f"[git] prepared {manifest_path.name} and runtime tree for repository commit")
        return 0
    if not token:
        raise SystemExit("GITHUB_TOKEN is not set.")
    publish_contents(repo, branch, directory, token, manifest_path, data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
