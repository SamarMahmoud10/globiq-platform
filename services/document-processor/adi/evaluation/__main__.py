"""python -m adi.evaluation [--write REPORT.md] [--json METRICS.json]   (run from services/document-processor). Mocked model; no network, no key, no file outside the paths you name."""
import argparse
import json
import sys

from .runner import evaluate, markdown


def main(argv=None):
    ap = argparse.ArgumentParser(prog="adi.evaluation", description="ADI-03 reflection evaluation with a scripted model (never contacts a provider)")
    ap.add_argument("--write", help="write the Markdown report here")
    ap.add_argument("--json", help="write the metrics here")
    args = ap.parse_args(argv)
    results, m = evaluate()
    text = markdown(results, m)
    print(text)
    if args.write:
        with open(args.write, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(m, f, indent=2)
    unmet = [r.case.id for r in results if r.problems]
    return 0 if not unmet and m["privacy_violations"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
