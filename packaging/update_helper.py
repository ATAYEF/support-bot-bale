from backend.updater import apply_pending
import ctypes
from pathlib import Path
import subprocess
import sys


def _message(text: str, title: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)


if len(sys.argv) > 1 and sys.argv[1]:
    result = apply_pending(sys.argv[1])
    if result:
        _message(f"بروزرسانی نصب نشد (کد خطا: {result}). ربات با نسخهٔ قبلی باقی ماند.", "SupportBotUpdater")
    raise SystemExit(result)

app = Path(sys.executable).resolve().with_name("SupportBot.exe")
if not app.is_file():
    _message("فایل SupportBot.exe در این پوشه پیدا نشد.", "SupportBotUpdater")
    raise SystemExit(2)

subprocess.Popen([str(app)], cwd=str(app.parent), close_fds=False)
