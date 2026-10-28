"""ابزار مشترک ارزیابی: ساخت App آزمایشی با دیتابیس موقت و مستندات پروژه (بدون شبکه و بدون مدل)."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def make_app():
    """App با مستندات و FAQهای data/؛ دیتابیس موقت است و به داده‌های واقعی دست نمی‌زند."""
    os.environ.setdefault("BALE_BOT_TOKEN", "1:eval")
    os.environ.setdefault("LLM_API_KEY", "eval")
    os.environ["DB_FILE"] = str(Path(tempfile.mkdtemp()) / "eval.sqlite3")
    import logging
    logging.disable(logging.WARNING)
    from backend.bot import App
    from backend.config import Settings
    app = App(Settings())
    app.knowledge.reload()
    return app
