"""(اختیاری، برای توسعه‌دهنده/CI) همان ارزیابیِ تب «ارزیابی» پنل را در ترمینال چاپ می‌کند.

لازم نیست اجرا شود: ربات ارزیابی را خودکار اجرا می‌کند و نتیجه را در پنل نشان می‌دهد.
--sweep 1,2,3 مقایسهٔ آستانه‌های CHUNK_MIN_SCORE؛ --strict با هر شکست کد خروج ۱ می‌دهد.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", help="فهرست آستانه‌های CHUNK_MIN_SCORE، مثل 1,2,3,4")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()
    from evalkit import make_app
    from backend.evaluation import build_cases
    app = make_app()
    if args.sweep:
        pool = [c for c in build_cases(app) if c.get("must") and "model.answer" in c["routes"]]
        print("CHUNK_MIN_SCORE | بخش لازم در متن مدل | کل مستندات | میانگین متن")
        original = app.s.chunk_min_score
        for value in [float(x) for x in args.sweep.split(",")]:
            app.s.chunk_min_score = value
            hit = full = size = 0
            for c in pool:
                sel = app.knowledge.select(c["q"])
                ctx = sel.text if sel.text is not None else app.knowledge.text
                hit += c["must"] in ctx
                full += sel.text is None
                size += len(ctx)
            print(f"{value:15.1f} | {hit}/{len(pool)} | {full}/{len(pool)} | {size // max(1, len(pool))}")
        app.s.chunk_min_score = original
        return 0
    report = app.evaluator.run()
    print(f"{'نوع':28}| {'مورد':>4} | مسیر درست | FAQ درست | بازیابی | میانگین متن")
    for a in report["kinds"]:
        print(f"{a['title']:28}| {a['n']:4d} | {a['route_ok']:4d}/{a['n']:<4d} | {a['faq_ok']}/{a['faq_n']} | {a['hit']}/{a['ret_n']} | {a['avg_chars'] if a['ret_n'] else '—'}")
    print(f"\nجمع: مسیر درست {report['route_ok']}/{report['total']} | بازیابی {report['hit']}/{report['ret_n']} | "
          f"میانگین متن مدل {report['avg_chars']} از {report['full_len']} نویسه")
    for f in report["failures"]:
        print("✗", f"[{f['kind']}]", f["q"][:70], "←", f["why"])
    return 1 if (args.strict and (report["failures"] or report["hit"] < report["ret_n"])) else 0


if __name__ == "__main__":
    sys.exit(main())
