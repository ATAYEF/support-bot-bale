"""Publish the built SupportBot package as a GitHub Release.

Uploads github_publish/SupportBot-<version>-win64.zip and a freshly prepared
manifest.json (package_url, size, sha256, and Ed25519 signature when the private
key is available) to the release with tag SUPPORTBOT_RELEASE_TAG (default:
release) in GITHUB_REPO (default: ATAYEF/support-bot-bale).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ROOT / "github_publish"
APP = "SupportBot"
DEFAULT_REPO = "ATAYEF/support-bot-bale"
DEFAULT_TAG = "release"
DEFAULT_BRANCH = "claude-ui"
DEFAULT_UPDATE_DIR = "updates"
DEFAULT_API = "https://api.github.com"
DEFAULT_UPLOADS = "https://uploads.github.com"
TIMEOUT = 180


def version() -> str:
    source = (ROOT / "backend" / "version.py").read_text(encoding="utf-8")
    marker = 'VERSION = "'
    return source.split(marker, 1)[1].split('"', 1)[0]


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _api_root() -> str:
    return _env("GITHUB_API_URL", DEFAULT_API).rstrip("/")


def _uploads_root() -> str:
    explicit = _env("GITHUB_UPLOADS_URL")
    if explicit:
        return explicit.rstrip("/")
    api = _api_root()
    return DEFAULT_UPLOADS if api == DEFAULT_API else api


def _private_key() -> Optional[Path]:
    configured = _env("SUPPORTBOT_UPDATE_PRIVATE_KEY")
    if configured:
        return Path(configured)
    default = ROOT / "exe_build" / "update_private_key.pem"
    return default if default.is_file() else None


def _assert_zip_has_no_secrets(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        leaked = []
        for name in archive.namelist():
            filename = Path(name).name.lower()
            if filename == ".env" or (filename.startswith(".env.") and filename != ".env.example"):
                leaked.append(name)
    if leaked:
        raise SystemExit("Refusing to publish ZIP containing secret environment file(s): " + ", ".join(leaked))


def prepare_manifest(current: str, repo: str, tag: str, notes: str, write: bool, package_url: str = "") -> Tuple[Path, Path, Dict[str, Any]]:
    zip_path = PUBLISH / f"{APP}-{current}-win64.zip"
    manifest_path = PUBLISH / "manifest.json"
    if not zip_path.is_file():
        raise SystemExit(f"Package not found: {zip_path}\nRun exe_build\\build_exe.bat first.")
    _assert_zip_has_no_secrets(zip_path)
    if not manifest_path.is_file():
        raise SystemExit("github_publish/manifest.json not found. Run exe_build\\build_exe.bat first.")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if str(data.get("version")) != current:
        raise SystemExit(f"manifest.json is for version {data.get('version')}, expected {current}. Run exe_build\\build_exe.bat again.")
    data["package_url"] = package_url or f"https://github.com/{repo}/releases/download/{tag}/{zip_path.name}"
    data["package_size"] = zip_path.stat().st_size
    data["package_sha256"] = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    if notes:
        data["release_notes"] = notes
    data["signature"] = ""
    key_file = _private_key()
    if key_file is not None:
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
    if write:
        manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return zip_path, manifest_path, data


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


def publish(repo: str, tag: str, token: str, zip_path: Path, manifest_path: Path, notes: str, title: str) -> None:
    base = f"{_api_root()}/repos/{repo}"
    manifest_url = f"https://github.com/{repo}/releases/download/{urllib.parse.quote(tag)}/manifest.json"
    status, release = api("GET", f"{base}/releases/tags/{urllib.parse.quote(tag)}", token)
    if status == 404:
        payload = {"tag_name": tag, "name": title, "body": notes or f"{title} standalone package (Windows x64).", "draft": False, "prerelease": False}
        status, release = api("POST", f"{base}/releases", token, payload)
        if status not in (200, 201):
            _fail(status, release, "creating release")
        print(f"Created release: {release.get('html_url')}")
    elif status == 200:
        patch: Dict[str, Any] = {"name": title}
        if notes:
            patch["body"] = notes
        status, updated = api("PATCH", f"{base}/releases/{release['id']}", token, patch)
        if status != 200:
            _fail(status, updated, "updating release")
        release = updated
        print(f"Using existing release: {release.get('html_url')}")
    else:
        _fail(status, release, "loading release")

    release_id = release["id"]
    wanted = {zip_path.name, manifest_path.name}
    for asset in release.get("assets") or []:
        if asset.get("name") in wanted:
            status, body = api("DELETE", f"{base}/releases/assets/{asset['id']}", token)
            if status not in (204, 404):
                _fail(status, body, f"removing old asset {asset['name']}")
            print(f"Removed old asset: {asset['name']}")

    for path, content_type in ((zip_path, "application/zip"), (manifest_path, "application/json")):
        url = f"{_uploads_root()}/repos/{repo}/releases/{release_id}/assets?name={urllib.parse.quote(path.name)}"
        status, asset = api("POST", url, token, path.read_bytes(), content_type)
        if status not in (200, 201):
            _fail(status, asset, f"uploading {path.name}")
        print(f"Uploaded: {asset.get('browser_download_url')}")
    print(f"Manifest URL: {manifest_url}")


def _contents_file(repo: str, branch: str, path: str, token: str) -> Optional[Dict[str, Any]]:
    url = f"{_api_root()}/repos/{repo}/contents/{urllib.parse.quote(path, safe='/')}?ref={urllib.parse.quote(branch)}"
    status, body = api("GET", url, token)
    if status == 404:
        return None
    if status != 200:
        _fail(status, body, f"loading {path}")
    return body


def publish_contents(repo: str, branch: str, directory: str, token: str, zip_path: Path, manifest_path: Path) -> None:
    raw_root = f"https://raw.githubusercontent.com/{repo}/{urllib.parse.quote(branch)}/{directory.strip('/')}/"
    for path, content_type in ((zip_path, "application/zip"), (manifest_path, "application/json")):
        remote = f"{directory.strip('/')}/{path.name}"
        existing = _contents_file(repo, branch, remote, token)
        payload: Dict[str, Any] = {
            "message": f"Publish SupportBot {version()} update assets",
            "content": base64.b64encode(path.read_bytes()).decode("ascii"),
            "branch": branch,
        }
        if existing and existing.get("sha"):
            payload["sha"] = existing["sha"]
        url = f"{_api_root()}/repos/{repo}/contents/{urllib.parse.quote(remote, safe='/')}"
        status, result = api("PUT", url, token, payload)
        if status not in (200, 201):
            _fail(status, result, f"publishing {remote}")
        print(f"Published: {raw_root}{path.name}")
    print(f"Manifest URL: {raw_root}{manifest_path.name}")


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    git_mode = "--git" in argv
    repo = _env("GITHUB_REPO", DEFAULT_REPO)
    tag = _env("SUPPORTBOT_RELEASE_TAG", DEFAULT_TAG)
    notes = _env("SUPPORTBOT_RELEASE_NOTES")
    branch = _env("GITHUB_UPDATE_BRANCH", DEFAULT_BRANCH)
    directory = _env("SUPPORTBOT_UPDATE_DIR", DEFAULT_UPDATE_DIR).strip("/")
    mode = _env("SUPPORTBOT_PUBLISH_MODE", "contents").lower()
    token = _env("GITHUB_TOKEN") or _env("GH_TOKEN")
    current = version()
    contents_package_url = f"https://raw.githubusercontent.com/{repo}/{urllib.parse.quote(branch)}/{directory}/{APP}-{current}-win64.zip"
    zip_path, manifest_path, data = prepare_manifest(current, repo, tag, notes, write=(not dry_run or git_mode),
                                                     package_url=contents_package_url if mode == "contents" else "")
    signed = bool(data.get("signature"))
    title = f"{APP} {current}"
    manifest_url = (f"https://raw.githubusercontent.com/{repo}/{urllib.parse.quote(branch)}/{directory}/manifest.json"
                    if mode == "contents" else f"https://github.com/{repo}/releases/download/{urllib.parse.quote(tag)}/manifest.json")
    print(f"Version: {current}")
    print(f"Repository: {repo}")
    print(f"Release tag: {tag}")
    print(f"Package: {zip_path.name} ({data['package_size']} bytes, sha256 {data['package_sha256']})")
    print(f"Package URL: {data['package_url']}")
    print(f"Manifest signature: {'signed' if signed else 'EMPTY (no private key found)'}")
    if not signed:
        print("Warning: SupportBotUpdater rejects unsigned manifests. Set SUPPORTBOT_UPDATE_PRIVATE_KEY to sign.")
    if dry_run:
        target = f"branch '{branch}' folder '{directory}'" if mode == "contents" else f"release '{tag}'"
        print(f"[dry-run] would upload {zip_path.name} and {manifest_path.name} to {repo} {target}")
        print(f"[dry-run] SUPPORTBOT_UPDATE_MANIFEST_URL={manifest_url}")
        return 0
    if git_mode:
        print(f"[git] prepared {manifest_path.name} and {zip_path.name} for repository commit")
        return 0
    if not token:
        raise SystemExit("GITHUB_TOKEN is not set.")
    if mode == "contents":
        publish_contents(repo, branch, directory, token, zip_path, manifest_path)
    else:
        publish(repo, tag, token, zip_path, manifest_path, notes, title)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
