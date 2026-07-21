"""Generate plots from results.csv.

Reads the ``plots`` section of the config (a list of {x, y, filename?} specs)
and writes one PNG per plot into <project>/plots/. If no plots are declared,
a sensible default (first swept parameter vs first metric) is generated.

Requires matplotlib. If it is not installed, prints an install hint and exits
without erroring the overall flow (results.csv still holds all the data).

Usage:
    python plot.py --config path/to/config.yaml
"""

from __future__ import annotations

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import load_config, plots_dir, project_root  # noqa: E402

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _HAVE_MPL = True
except Exception:  # pragma: no cover
    plt = None  # type: ignore
    _HAVE_MPL = False


def _read_csv(path: str) -> tuple[list[str], list[dict]]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


def _to_float(v: str):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _render(rows: list[dict], x: str, y: str, out_path: str, title: str) -> bool:
    xs = [_to_float(r.get(x)) for r in rows]
    ys = [_to_float(r.get(y)) for r in rows]
    pairs = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
    if not pairs:
        print("  [skip] %s vs %s: no plottable numeric pairs" % (x, y))
        return False
    pairs.sort()
    px, py = zip(*pairs)
    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    ax.plot(px, py, marker="o", linestyle="-")
    ax.set_xlabel(x)
    ax.set_ylabel(y)
    ax.set_title(title)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Plot Itasca study results")
    ap.add_argument("--config", required=True, help="study config path")
    args = ap.parse_args()

    if not _HAVE_MPL:
        print("[plot] matplotlib is not installed; skipping plots. "
              "Install it (`pip install matplotlib`) to enable plotting. "
              "All data remains available in results.csv.")
        return 0

    config = load_config(args.config)
    root = project_root(config, args.config)
    csv_path = os.path.join(root, "results.csv")
    if not os.path.isfile(csv_path):
        print("[plot] %s not found -- run collect_results.py first" % csv_path, file=sys.stderr)
        return 1

    fields, rows = _read_csv(csv_path)
    rows = [r for r in rows if r.get("status") in ("ok", "partial", "")]
    if not rows:
        print("[plot] no plottable rows in %s" % csv_path, file=sys.stderr)
        return 1

    out_dir = plots_dir(root)
    os.makedirs(out_dir, exist_ok=True)
    plots = config.get("plots") or []

    if not plots:
        param_cols = [c for c in fields if c not in ("case_id", "status", "error")]
        if len(param_cols) >= 2:
            x = param_cols[0]
            y = param_cols[-1]
            plots = [{"x": x, "y": y}]

    written = 0
    for spec in plots:
        x = spec.get("x")
        y = spec.get("y")
        if not x or not y:
            continue
        fname = spec.get("filename") or "%s_vs_%s.png" % (y, x)
        out_path = os.path.join(out_dir, fname)
        title = spec.get("title") or "%s vs %s" % (y, x)
        if _render(rows, x, y, out_path, title):
            written += 1
            print("  wrote %s" % out_path)

    print("[plot] %d plot(s) written to %s" % (written, out_dir))
    return 0 if written else 1


if __name__ == "__main__":
    raise SystemExit(main())