"""Rank completed cases by how well they match a calibration target.

Grid-mode calibration: you already swept the parameter space (run_study.py +
collect_results.py); this reads results.csv, scores each case by the
difference between its metric and the target value, and reports the best
match. If the best case is within ``tolerance`` (relative), the model is
considered calibrated.

For iterative refinement (proposing new parameters between runs), let the
agent drive the loop -- see the "Calibration" section of SKILL.md.

Config section:
    calibration:
      target:
        metric: crown_disp       # a key from extract:
        value: 0.05               # target value
        sense: match              # match | minimize | maximize
      tolerance: 0.02             # relative; best within tol => calibrated
      weight: 1.0                 # optional multiplier on this objective

Usage:
    python calibrate.py --config path/to/config.yaml
"""

from __future__ import annotations

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import load_config, project_root  # noqa: E402


def _score(value: float, target: float, sense: str) -> float:
    """Return a non-negative objective value (lower is better)."""
    if sense == "minimize":
        return value
    if sense == "maximize":
        return -value
    denom = abs(target) if abs(target) > 1e-30 else 1.0
    return abs(value - target) / denom


def main() -> int:
    ap = argparse.ArgumentParser(description="Rank cases by calibration objective")
    ap.add_argument("--config", required=True, help="study config path")
    ap.add_argument("--top", type=int, default=5, help="show top N best cases")
    args = ap.parse_args()

    config = load_config(args.config)
    cal = config.get("calibration")
    if not cal:
        print("[calibrate] config has no 'calibration' section; nothing to do.")
        return 0

    target = cal.get("target") or {}
    metric = target.get("metric")
    target_value = float(target.get("value"))
    sense = target.get("sense", "match")
    tolerance = float(cal.get("tolerance", 0.0))
    weight = float(cal.get("weight", 1.0))
    if not metric:
        print("[calibrate] calibration.target.metric is required", file=sys.stderr)
        return 2

    root = project_root(config, args.config)
    csv_path = os.path.join(root, "results.csv")
    if not os.path.isfile(csv_path):
        print("[calibrate] %s not found -- run collect_results.py first" % csv_path, file=sys.stderr)
        return 1

    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if metric not in reader.fieldnames:
            print("[calibrate] metric %r not in results.csv columns: %s" % (
                metric, reader.fieldnames), file=sys.stderr)
            return 2
        rows = list(reader)

    scored = []
    for r in rows:
        if r.get("status") not in ("ok", "partial", ""):
            continue
        raw = r.get(metric)
        if raw in (None, ""):
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        scored.append((r, _score(val, target_value, sense) * weight, val))

    scored.sort(key=lambda t: t[1])
    if not scored:
        print("[calibrate] no scored cases (check that %s was extracted)" % metric)
        return 1

    param_cols = [c for c in rows[0].keys() if c not in ("case_id", "status", "error", metric)]

    lines = ["calibration report",
             "target metric : %s" % metric,
             "target value  : %g" % target_value,
             "sense         : %s" % sense,
             "tolerance(rel): %g" % tolerance,
             ""]
    lines.append("top %d cases (best first):" % min(args.top, len(scored)))
    for r, score, val in scored[:args.top]:
        params = " ".join("%s=%s" % (k, r.get(k, "")) for k in param_cols)
        lines.append("  %-12s  %s=%-12g  error=%g  %s" % (
            r.get("case_id"), metric, val, score, params))
    lines.append("")

    best_r, best_score, best_val = scored[0]
    lines.append("BEST: %s  (%s=%g, objective=%g)" % (
        best_r.get("case_id"), metric, best_val, best_score))
    if sense == "match" and best_score <= tolerance:
        lines.append("VERDICT: CALIBRATED (within tolerance %g)" % tolerance)
    elif sense == "match":
        lines.append("VERDICT: not yet calibrated (best error %g > tol %g); "
                     "refine the parameter grid near the best case" % (best_score, tolerance))
    else:
        lines.append("VERDICT: optimum found (lower objective = better)")

    report_path = os.path.join(root, "calibration_report.txt")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    for line in lines:
        print(line)
    print("\n[calibrate] report: %s" % report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())