"""Shared helpers for the itasca-parametric-skill skill.

Runs on the HOST Python (the one the agent's shell uses), NOT the Itasca
engine. The per-case ``run.py`` that actually runs inside the engine is a
separate, stdlib-only file generated from ``templates/case_run.py.tpl``.

This module is imported by generate_cases.py / run_study.py / status.py /
collect_results.py / calibrate.py / plot.py. Keep it dependency-light:
pyyaml for config parsing (falls back to a tiny parser), stdlib otherwise.
"""

from __future__ import annotations

import ast
import csv
import json
import math
import os
import re
from itertools import product
from typing import Any

# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

try:
    import yaml  # type: ignore
    _HAVE_YAML = True
except Exception:  # pragma: no cover — pyyaml is present in the target env
    yaml = None  # type: ignore
    _HAVE_YAML = False


class StudyError(Exception):
    """A user-facing configuration or workflow error."""


def load_config(config_path: str) -> dict[str, Any]:
    """Load a YAML (or JSON) study config from disk."""
    if not os.path.isfile(config_path):
        raise StudyError(f"config file not found: {config_path}")
    with open(config_path, "r", encoding="utf-8") as f:
        text = f.read()
    ext = os.path.splitext(config_path)[1].lower()
    if ext == ".json":
        return json.loads(text)
    if _HAVE_YAML:
        return yaml.safe_load(text)  # type: ignore[union-attr]
    if ext in (".yaml", ".yml"):
        raise StudyError(
            "pyyaml is not installed in the host Python; install it "
            "(`pip install pyyaml`) or use a .json config."
        )
    return json.loads(text)


# ---------------------------------------------------------------------------
# Project layout
# ---------------------------------------------------------------------------

def project_root(config: dict[str, Any], config_path: str) -> str:
    """Resolve the project root directory.

    ``project.dir`` wins (absolute or relative to the CWD). Otherwise the
    project root is ``<cwd>/<project.name>``.
    """
    proj = config.get("project") or {}
    explicit = proj.get("dir")
    if explicit:
        return os.path.abspath(explicit)
    name = proj.get("name")
    if not name:
        raise StudyError("config is missing project.name")
    return os.path.abspath(os.path.join(os.getcwd(), name))


def cases_dir(root: str) -> str:
    return os.path.join(root, "cases")


def case_folder(root: str, case_id: str) -> str:
    return os.path.join(cases_dir(root), case_id)


def logs_dir(root: str) -> str:
    return os.path.join(root, "logs")


def plots_dir(root: str) -> str:
    return os.path.join(root, "plots")


def ensure_project_dirs(root: str) -> None:
    for d in (root, cases_dir(root), logs_dir(root), plots_dir(root)):
        os.makedirs(d, exist_ok=True)


def case_id_for(index: int) -> str:
    return f"case_{index + 1:04d}"


# ---------------------------------------------------------------------------
# Parameter-space expansion
# ---------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_SAFE_BUILTINS = {
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "round": round,
    "abs": abs,
    "min": min,
    "max": max,
    "len": len,
    "range": lambda *a: list(range(*a)),
}

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")


def _coerce_scalar(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip()
        if _INT_RE.match(s):
            try:
                return int(s)
            except ValueError:
                return v
        if _FLOAT_RE.match(s):
            try:
                return float(s)
            except ValueError:
                return v
    return v


def _eval_param_expr(expr: str, context: dict[str, Any]) -> Any:
    """Evaluate a parameter ``expr`` against the current combo context."""
    env: dict[str, Any] = {name: getattr(math, name) for name in dir(math) if not name.startswith("_")}
    env["math"] = math
    env.update(context)
    env["__builtins__"] = _SAFE_BUILTINS
    try:
        return eval(expr, env, {})  # noqa: S307 — user's own config, restricted env
    except Exception as exc:  # pragma: no cover — surfaced to the user
        raise StudyError(f"failed to evaluate parameter expression {expr!r}: {exc}") from exc


def _expand_one(defn: dict[str, Any]) -> list[Any]:
    """Expand a single parameter definition into its list of values."""
    if "values" in defn:
        vals = defn["values"]
        if not isinstance(vals, list):
            raise StudyError(f"parameter 'values' must be a list, got {type(vals).__name__}")
        return [_coerce_scalar(v) for v in vals]
    if "linspace" in defn:
        start, stop, n = defn["linspace"]
        n = int(n)
        if n <= 1:
            return [_coerce_scalar(start)]
        step = (float(stop) - float(start)) / (n - 1)
        return [_coerce_scalar(round(float(start) + step * i, 12)) for i in range(n)]
    if "range" in defn:
        rng = defn["range"]
        if len(rng) != 3:
            raise StudyError(
                f"parameter 'range' must be [start, stop, step] (3 numbers), got {rng}"
            )
        start, stop, step = rng
        vals: list[Any] = []
        if isinstance(start, int) and isinstance(step, int):
            v = start
            while v <= stop + 1e-9:
                vals.append(v)
                v += step
        else:
            v = float(start)
            fstop = float(stop)
            while v <= fstop + 1e-9:
                vals.append(round(v, 12))
                v += float(step)
        return vals
    if "expr" in defn:
        return []
    raise StudyError(
        "parameter definition must have one of: values, linspace, range, expr"
    )


def expand_parameters(param_defs: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand the full parameter space into a list of concrete combos."""
    if not isinstance(param_defs, dict) or not param_defs:
        raise StudyError("config 'parameters' is empty or missing")

    independent: list[str] = []
    dependent: list[str] = []
    grid: list[list[Any]] = []
    for name, defn in param_defs.items():
        if not isinstance(defn, dict):
            raise StudyError(f"parameter {name!r} must be a mapping, got {type(defn).__name__}")
        if "expr" in defn:
            dependent.append(name)
        else:
            independent.append(name)
            grid.append(_expand_one(defn))

    combos: list[dict[str, Any]] = []
    for tup in product(*grid) if grid else [()]:
        combo: dict[str, Any] = dict(zip(independent, tup))
        for name in dependent:
            expr = param_defs[name]["expr"]
            combo[name] = _eval_param_expr(expr, combo)
        combos.append(combo)
    return combos


def render_template(template_text: str, combo: dict[str, Any]) -> str:
    """Substitute ``{paramname}`` placeholders in a model template.
    Only replaces placeholders matching known param names, leaving stray braces alone.
    """

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in combo:
            return _format_value(combo[key])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_sub, template_text)


def _format_value(value: Any) -> str:
    """Render a parameter value for injection into an Itasca command script."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        r = round(value, 12)
        if r == int(r):
            return str(int(r))
        return repr(r)
    return str(value)


# ---------------------------------------------------------------------------
# Per-case artefact helpers
# ---------------------------------------------------------------------------

def read_result(case_dir: str) -> dict[str, Any] | None:
    """Return the parsed result.json for a case, or None if absent."""
    path = os.path.join(case_dir, "result.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"status": "corrupt", "error": "result.json could not be parsed"}


def case_status(case_dir: str) -> str:
    """Classify a case as 'done', 'failed', or 'pending' from its result.json."""
    res = read_result(case_dir)
    if res is None:
        return "pending"
    status = res.get("status")
    if status == "ok":
        return "done"
    if status in ("error", "corrupt"):
        return "failed"
    return "pending"


def list_case_dirs(root: str) -> list[str]:
    """Return sorted absolute paths of every case_XXXX folder."""
    cd = cases_dir(root)
    if not os.path.isdir(cd):
        return []
    out = []
    for name in sorted(os.listdir(cd)):
        full = os.path.join(cd, name)
        if os.path.isdir(full) and re.fullmatch(r"case_\d{4}", name):
            out.append(full)
    return out


def metric_columns(results: list[dict[str, Any]]) -> list[str]:
    """Collect the union of metric keys across results, preserving first-seen order."""
    cols: list[str] = []
    seen: set[str] = set()
    for r in results:
        for k in (r.get("metrics") or {}).keys():
            if k not in seen:
                seen.add(k)
                cols.append(k)
    return cols


def param_columns(results: list[dict[str, Any]]) -> list[str]:
    """Collect the union of parameter keys across results, first-seen order."""
    cols: list[str] = []
    seen: set[str] = set()
    for r in results:
        for k in (r.get("params") or {}).keys():
            if k not in seen:
                seen.add(k)
                cols.append(k)
    return cols


# ---------------------------------------------------------------------------
# Tiny CSV writer (stdlib only) used by collect_results
# ---------------------------------------------------------------------------

def write_csv(path: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in columns})


def flatten_result(res: dict[str, Any]) -> dict[str, Any]:
    """Flatten a result.json dict into one row: case_id + params + metrics + status."""
    row: dict[str, Any] = {"case_id": res.get("case_id")}
    for k, v in (res.get("params") or {}).items():
        row[k] = v
    for k, v in (res.get("metrics") or {}).items():
        row[k] = v
    row["status"] = res.get("status")
    if res.get("error"):
        row["error"] = res["error"]
    return row


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

def template_path(config: dict[str, Any], config_path: str) -> str:
    """Resolve the model template path (relative to the config file)."""
    rel = (config.get("model") or {}).get("template")
    if not rel:
        raise StudyError("config is missing model.template")
    if os.path.isabs(rel):
        return rel
    return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(config_path)), rel))


def bridge_url(config: dict[str, Any]) -> str:
    solver = config.get("solver") or {}
    return (
        solver.get("bridge_url")
        or os.environ.get("ITASCA_MCP_BRIDGE_URL")
        or "http://localhost:9001"
    )