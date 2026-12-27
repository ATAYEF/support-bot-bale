import sys

if "--apply-update" in sys.argv:
    from backend.updater import apply_pending

    index = sys.argv.index("--apply-update")
    raise SystemExit(apply_pending(sys.argv[index + 1] if len(sys.argv) > index + 1 else ""))

from backend.runner import main

if __name__ == "__main__":
    main()
