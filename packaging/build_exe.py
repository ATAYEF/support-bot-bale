"""ساخت SupportBot.exe از launcher.py.

ماژول‌های استفاده‌شده در backend (با نام کامل، مثل http.server) به PyInstaller داده می‌شوند،
اما خود backend و main.py داخل exe قرار نمی‌گیرند؛ پس بعد از تغییر کد نیازی به ساخت دوباره نیست.
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # ریشهٔ پروژه؛ این فایل داخل packaging\ است
PKG = ROOT / "packaging"


def backend_modules() -> list[str]:
    mods: set[str] = set()
    for path in (ROOT / "backend").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods.add(node.module)
    mods = {m for m in mods if m.split(".")[0] not in {"backend", "__future__"}}
    return sorted(mods)


def main() -> int:
    try:
        import requests  # noqa: F401
    except ImportError:
        print("requests نصب نیست. اول `python -m pip install -r requirements.txt` را اجرا کنید.")
        return 1
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
        "--name", "SupportBot",
        "--distpath", str(PKG / "dist"), "--workpath", str(PKG / "build"), "--specpath", str(PKG / "build"),
    ]
    for mod in backend_modules():
        cmd += ["--hidden-import", mod]
    cmd.append(str(PKG / "launcher.py"))
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main())
