"""نقطهٔ ورود SupportBot.exe.

exe فقط پوسته‌ی اجرایی و کتابخانه‌های استاندارد و requests را دارد. کد برنامه
(main.py و پوشهٔ backend) از کنار همان exe خوانده می‌شود، نه از داخل آن.
پس تغییر در backend یا main.py نیاز به ساخت دوباره ندارد؛ فایل‌ها را کپی کنید و ربات را ری‌استارت کنید.
ساخت دوباره فقط وقتی لازم است که نسخهٔ پایتون یا پکیج‌های بیرونی عوض شوند.
"""
import runpy
import sys
from pathlib import Path


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]  # packaging/launcher.py ← ریشهٔ پروژه


if __name__ == "__main__":
    base = base_dir()
    sys.path.insert(0, str(base))
    runpy.run_path(str(base / "main.py"), run_name="__main__")
