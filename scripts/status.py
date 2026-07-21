"""Report case status (done / failed / pending) for resume support.

Classifies every case folder from filesystem truth (the presence and
contents of result.json), so it stays correct even if status.json is stale.

Usage:
    python status.py --config path/to/config.yaml
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import case_status, list_case_dirs, load_config, project_root  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Report Itasca study case status")
    ap.add_argument("--config", required=True, help="study config path")
    args = ap.parse_args()

    config = load_config(args.config)
    root = project_root(config, args.config)
    case_dirs = list_case_dirs(root)

    if not case_dirs:
        print("[status] no case folders under %s" % root)
        return 0

    counts = {"done": 0, "failed": 0, "pending": 0}
    pending, failed = [], []
    for cdir in case_dirs:
        cid = os.path.basename(cdir)
        st = case_status(cdir)
        counts[st] = counts.get(st, 0) + 1
        if st == "pending":
            pending.append(cid)
        elif st == "failed":
            failed.append(cid)

    total = len(case_dirs)
    print("[status] project: %s" % root)
    print("  total   : %d" % total)
    print("  done    : %d" % counts["done"])
    print("  failed  : %d" % counts["failed"])
    print("  pending : %d" % counts["pending"])
    if pending:
        print("  pending cases:")
        for cid in pending:
            print("    - %s" % cid)
    if failed:
        print("  failed cases (re-run after fixing the model/template):")
        for cid in failed:
            print("    - %s  (see <case>/result.json + <case>/task.log)" % cid)

    if counts["pending"] == 0 and counts["failed"] == 0:
        print("\n  all cases done -- run collect_results.py + plot.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())