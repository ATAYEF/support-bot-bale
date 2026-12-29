from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "exe_build" / "build"
DIST = ROOT / "exe_build" / "dist"
PUBLISH = ROOT / "github_publish"
APP = "SupportBot"
PUBLISH_BAT = "github_publish.bat"
PRESERVED_DATA_FILES = {
    ".env", "bot_data.sqlite3", "bot_data.sqlite3-shm", "bot_data.sqlite3-wal",
    "admin_settings.json", "llm_tokens.json", "admin_access.json", "history_archive.csv",
}


def is_secret_env_file(path: Path) -> bool:
    name = path.name.lower()
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")


def reset_publish_dir() -> None:
    PUBLISH.mkdir(parents=True, exist_ok=True)
    package_dir = PUBLISH / APP
    if package_dir.is_dir():
        for child in package_dir.iterdir():
            if child.name in PRESERVED_DATA_FILES or child.name == "data":
                continue
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    for child in PUBLISH.iterdir():
        if child.name in {PUBLISH_BAT, APP}:
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def run(*args: str) -> None:
    subprocess.check_call([sys.executable, "-m", "PyInstaller", *args], cwd=ROOT)


def version() -> str:
    source = (ROOT / "backend" / "version.py").read_text(encoding="utf-8")
    marker = 'VERSION = "'
    return source.split(marker, 1)[1].split('"', 1)[0]


def version_file(path: Path, value: str) -> None:
    path.write_text(f'''VSVersionInfo(\n  ffi=FixedFileInfo(filevers=({value.replace('.', ',')}, 0), prodvers=({value.replace('.', ',')}, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n  kids=[StringFileInfo([StringTable('040904B0', [StringStruct('CompanyName', 'SupportBot'), StringStruct('FileDescription', 'SupportBot'), StringStruct('FileVersion', '{value}'), StringStruct('ProductName', 'SupportBot'), StringStruct('ProductVersion', '{value}')])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]\n)\n''', encoding="utf-8")


def runtime_files(package_dir: Path) -> dict[str, dict[str, int | str]]:
    files: dict[str, dict[str, int | str]] = {}
    for path in package_dir.rglob("*"):
        if not path.is_file() or is_secret_env_file(path):
            continue
        relative = path.relative_to(package_dir).as_posix()
        if relative == "SupportBotUpdater.exe" or "data" in relative.split("/") or relative.split("/", 1)[0] in PRESERVED_DATA_FILES:
            continue
        files[relative] = {"size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return files


def main() -> None:
    current = version()
    if BUILD.exists(): shutil.rmtree(BUILD)
    if DIST.exists(): shutil.rmtree(DIST)
    BUILD.mkdir(parents=True)
    DIST.mkdir(parents=True)
    vf = BUILD / "version_info.txt"
    version_file(vf, current)
    common = ["--noconfirm", "--clean", "--onedir", "--windowed", "--optimize", "2", "--paths", str(ROOT),
              "--add-data", f"{ROOT / 'ui'};ui", "--add-data", f"{ROOT / 'data'};data",
              "--add-data", f"{ROOT / 'packaging' / 'update_public_key.pem'};.", "--icon", str(ROOT / 'ui' / 'favicon.ico'),
              "--version-file", str(vf), "--exclude-module", "pytest", "--exclude-module", "tests",
              "--distpath", str(DIST), "--workpath", str(BUILD), "--specpath", str(BUILD)]
    run(*common, "--name", APP, str(ROOT / "main.py"))
    run(*common, "--name", f"{APP}Updater", str(ROOT / "packaging" / "update_helper.py"))
    app_dir = DIST / APP
    if not (app_dir / f"{APP}.exe").is_file() or not (app_dir / "_internal" / "ui" / "index.html").is_file():
        raise RuntimeError("بسته‌ی onedir ناقص است.")
    updater = DIST / f"{APP}Updater" / f"{APP}Updater.exe"
    shutil.copy2(updater, app_dir / updater.name)
    package_dir = PUBLISH / APP
    reset_publish_dir()
    if not (PUBLISH / PUBLISH_BAT).is_file():
        raise RuntimeError(f"فایل {PUBLISH_BAT} در github_publish پیدا نشد.")
    shutil.copytree(app_dir, package_dir, dirs_exist_ok=True, ignore=lambda _directory, names: [name for name in names if is_secret_env_file(Path(name))])
    zip_path = PUBLISH / f"{APP}-{current}-win64.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in package_dir.rglob("*"):
            if path.is_file() and not is_secret_env_file(path) and path.name not in PRESERVED_DATA_FILES and path.parent.name != "data":
                archive.write(path, Path(APP) / path.relative_to(package_dir))
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    manifest = {"schema": 2, "app": APP, "version": current, "min_updater_version": "2.0.0",
                "base_url": "", "files": runtime_files(package_dir), "release_notes": "", "signature": ""}
    PUBLISH.joinpath("manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Created {zip_path}")


if __name__ == "__main__":
    main()
