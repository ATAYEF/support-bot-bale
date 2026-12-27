from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "github_publish" / "manifest.json"

if not MANIFEST.is_file():
    raise SystemExit("github_publish/manifest.json پیدا نشد؛ ابتدا build_exe.bat را اجرا کنید.")
private = os.getenv("SUPPORTBOT_UPDATE_PRIVATE_KEY", "").strip()
if not private:
    raise SystemExit("متغیر SUPPORTBOT_UPDATE_PRIVATE_KEY باید مسیر کلید خصوصی Ed25519 باشد.")
key = serialization.load_pem_private_key(Path(private).read_bytes(), password=None)
data = json.loads(MANIFEST.read_text(encoding="utf-8"))
unsigned = {key: value for key, value in data.items() if key != "signature"}
message = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
data["signature"] = base64.b64encode(key.sign(message)).decode("ascii")
MANIFEST.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Signed {MANIFEST}")
