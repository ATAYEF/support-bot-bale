from backend.updater import apply_pending
import sys

raise SystemExit(apply_pending(sys.argv[1] if len(sys.argv) > 1 else ""))
