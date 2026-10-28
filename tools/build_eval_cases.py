"""(اختیاری، برای توسعه‌دهنده/CI) خروجی گرفتن موردهای ارزیابیِ ساختگی به‌صورت JSON.

لازم نیست اجرا شود: ربات خودش موردها را از مستندات و FAQ فعلی می‌سازد و خودکار اجرا می‌کند؛ نتیجه در تب «ارزیابی» پنل است.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    from evalkit import make_app
    from backend.evaluation import build_cases
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    text = json.dumps(build_cases(make_app()), ensure_ascii=False, indent=1) + "\n"
    if out:
        out.write_text(text, encoding="utf-8")
        print(f"نوشته شد: {out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
