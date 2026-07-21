"""Collect every case's result.json into results.csv (+ optional regression).

Reads <project>/cases/case_*/result.json, flattens params + metrics into one
row per case, writes results.csv and results.json, and (if the config
declares a ``regression`` section) compares each metric against a reference
CSV within tolerance and writes regression_report.txt.

Usage:
    python collect_results.py --config path/to/config.yaml
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import (  # noqa: E402
    flatten_result,
    list_case_dirs,
    load_config,
    metric_columns,
    param_columns,
    project_root,
    read_result,
)


def _resolve_rel(path: str, base: str) -> str:
    return path if os.path.isabs(path) else os.path.normpath(os.path.join(base, path))


def _run_regression(config: dict, config_path: str, results: list[dict],
                    out_path: str) -> None:
    reg = config.get("regression")
    if not reg:
        return
    ref_file = reg.get("reference_file")
    if not ref_file:
        return
    ref_path = _resolve_rel(ref_file, os.path.dirname(os.path.abspath(config_path)))
    if not os.path.isfile(ref_path):
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("regression: reference file %s not found.\n" % ref_path)
            f.write("Tip: the current results.csv can serve as a new baseline -- "
                    "copy it to %s\n" % os.path.basename(ref_path))
        return

    with open(ref_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        ref_rows = list(reader)
    ref_param_cols = [c for c in (reader.fieldnames or [])
                      if c not in ("case_id", "status", "error")]
    params_here = param_columns(results)
    ref_key_cols = [c for c in ref_param_cols if c in params_here]
    if not ref_key_cols:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("regression: no shared parameter columns between results "
                    "and %s; skipped.\n" % ref_path)
        return
    ref_map = {}
    for r in ref_rows:
        key = tuple(r.get(c, "") for c in ref_key_cols)
        ref_map[key] = r

    tolerances = reg.get("tolerance") or {}
    lines = ["regression report  %s" % datetime.now().isoformat(timespec="seconds"),
             "reference: %s" % ref_path,
             "key columns: %s" % ", ".join(ref_key_cols),
             ""]
    overall_ok = True
    for res in results:
        if res.get("status") != "ok":
            continue
        key = tuple(str(flatten_result(res).get(c, "")) for c in ref_key_cols)
        ref = ref_map.get(key)
        if not ref:
            continue
        for metric, tol in tolerances.items():
            got = res.get("metrics", {}).get(metric)
            ref_val = ref.get(metric)
            if got is None or ref_val in (None, ""):
                continue
            try:
                got_f = float(got)
                ref_f = float(ref_val)
            except (TypeError, ValueError):
                continue
            denom = abs(ref_f) if abs(ref_f) > 1e-30 else 1.0
            rel = abs(got_f - ref_f) / denom
            ok = rel <= float(tol)
            if not ok:
                overall_ok = False
            lines.append("%s  %s: got=%g ref=%g rel_err=%g tol=%g  %s" % (
                res.get("case_id"), metric, got_f, ref_f, rel, float(tol),
                "OK" if ok else "FAIL"))
    lines.append("")
    lines.append("RESULT: %s" % ("ALL PASS" if overall_ok else "FAILURES DETECTED"))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("[collect_results] regression: %s -> %s" % (
        "ALL PASS" if overall_ok else "FAILURES", out_path))


def main() -> int:
    ap = argparse.ArgumentParser(description="Aggregate Itasca case results into CSV")
    ap.add_argument("--config", required=True, help="study config path")
    args = ap.parse_args()

    config = load_config(args.config)
    root = project_root(config, args.config)

    case_dirs = list_case_dirs(root)
    results = []
    missing = []
    for cdir in case_dirs:
        res = read_result(cdir)
        if res is None:
            missing.append(os.path.basename(cdir))
            continue
        results.append(res)

    if not results:
        print("[collect_results] no result.json files found under %s" % root)
        return 1

    rows = [flatten_result(r) for r in results]
    params = param_columns(results)
    metrics = metric_columns(results)
    columns = ["case_id"] + params + metrics + (["error"] if any("error" in r for r in rows) else []) + ["status"]

    csv_path = os.path.join(root, "results.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in columns})

    json_path = os.path.join(root, "results.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"cases": results, "collected_at":
                   datetime.now().isoformat(timespec="seconds")}, f, indent=2, ensure_ascii=False)

    reg_path = os.path.join(root, "regression_report.txt")
    _run_regression(config, args.config, results, reg_path)

    done = sum(1 for r in results if r.get("status") == "ok")
    failed = sum(1 for r in results if r.get("status") in ("error", "corrupt"))
    partial = sum(1 for r in results if r.get("status") == "partial")
    print("[collect_results] project: %s" % root)
    print("  cases collected: %d  (ok=%d partial=%d failed=%d)" % (
        len(results), done, partial, failed))
    if missing:
        print("  cases with no result.json: %s" % ", ".join(missing))
    print("  results.csv      : %s" % csv_path)
    print("  results.json     : %s" % json_path)
    if os.path.isfile(reg_path):
        print("  regression_report : %s" % reg_path)
    print("  next: python plot.py --config %s" % args.config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())