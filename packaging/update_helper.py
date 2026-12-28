from backend.updater import apply_pending
import ctypes
from pathlib import Path
import subprocess
import sys


def _message(text: str, title: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)


if len(sys.argv) > 1 and sys.argv[1]:
    raise SystemExit(apply_pending(sys.argv[1]))

app = Path(sys.executable).resolve().with_name("SupportBot.exe")
if not app.is_file():
    _message("فایل SupportBot.exe در این پوشه پیدا نشد.", "SupportBotUpdater")
    raise SystemExit(2)

_message("این فایل فقط ابزار داخلی بروزرسانی است.\n\nبرنامه از طریق SupportBot.exe اجرا می‌شود؛ لطفاً تا بازشدن پنل صبر کنید.", "SupportBot")
subprocess.Popen([str(app)], cwd=str(app.parent), close_fds=False)
