"""توابع کمکی تحلیل تصویر (بدون وابستگی به زنجیرهٔ پردازش): تشخیص قالب، انتخاب عکس از پیام و خواندن خروجی دروازهٔ مدل بینایی.

خودِ مسیر پردازش (handle_image) در bot.py می‌ماند، چون به Ctx/Outcome/مرحله‌ها وابسته است.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional, Tuple


def sniff_image_mime(data: bytes) -> Optional[str]:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def pick_image(message: Dict[str, Any], max_bytes: int) -> Tuple[Optional[str], bool]:
    """(file_id، بیش‌ازحد بزرگ؟) از عکس یا فایلِ تصویریِ JPG/PNG/WEBP؛ (None, False) یعنی پیام تصویر قابل‌تحلیل نیست."""
    photos = message.get("photo")
    if isinstance(photos, list) and photos:
        cands = [p for p in photos if isinstance(p, dict) and p.get("file_id")]
        if not cands:
            return None, False
        sized = [p for p in cands if isinstance(p.get("file_size"), int)]
        fits = [p for p in sized if p["file_size"] <= max_bytes]
        if fits:
            return max(fits, key=lambda p: p["file_size"])["file_id"], False
        if sized:
            return None, True
        return cands[-1]["file_id"], False
    doc = message.get("document")
    if isinstance(doc, dict) and doc.get("file_id"):
        mime, name = str(doc.get("mime_type") or "").lower(), str(doc.get("file_name") or "").lower()
        if mime in ("image/jpeg", "image/png", "image/webp") or name.endswith((".jpg", ".jpeg", ".png", ".webp")):
            if isinstance(doc.get("file_size"), int) and doc["file_size"] > max_bytes:
                return None, True
            return doc["file_id"], False
    return None, False


def parse_image_analysis(raw: str) -> Dict[str, Any]:
    """خروجی دروازهٔ تصویر: relevant فقط با true صریح پذیرفته می‌شود؛ هر چیز دیگر نامعتبر یا نامرتبط است."""
    cleaned = re.sub(r"```(?:json)?", "", raw).strip()
    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except ValueError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except ValueError:
                parsed = None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("relevant"), bool):
        return {"invalid": True, "relevant": False, "transcript": "", "kind": ""}
    transcript = parsed.get("transcript")
    transcript = transcript.strip() if isinstance(transcript, str) and parsed["relevant"] else ""
    kind = parsed.get("kind") if isinstance(parsed.get("kind"), str) else ""
    return {"invalid": False, "relevant": parsed["relevant"], "transcript": transcript, "kind": kind[:40]}


def add_usage(a: Tuple[Optional[int], Optional[int]], b: Tuple[Optional[int], Optional[int]]) -> Tuple[Optional[int], Optional[int]]:
    return tuple(None if x is None and y is None else (x or 0) + (y or 0) for x, y in zip(a, b))  # type: ignore[return-value]
