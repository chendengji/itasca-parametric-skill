"""Generate case folders for an Itasca parametric study.

Reads a study config (config.yaml), expands the parameter space, and writes
one folder per case under ``<project>/cases/case_NNNN/`` containing:

  - model.dat     : the template with {param} placeholders substituted
  - params.json   : this case's concrete parameter values
  - run.py        : the engine entry script (from templates/case_run.py.tpl)

Already-completed cases (result.json with status=ok) are left untouched so a
re-run after editing the template only regenerates pending/failed cases.

Usage:
    python generate_cases.py --config path/to/config.yaml
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import (  # noqa: E402
    StudyError,
    case_folder,
    case_id_for,
    cases_dir,
    ensure_project_dirs,
    expand_parameters,
    load_config,
    project_root,
    read_result,
    render_template,
    template_path,
)

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_TEMPLATE = os.path.join(SKILL_DIR, "templates", "case_run.py.tpl")


def _author_run_py(extract: dict, reset_before: bool, large_strain: bool,
                   auto_save_path: str) -> str:
    """Render the engine entry script from case_run.py.tpl with study-level values."""
    with open(RUN_TEMPLATE, "r", encoding="utf-8") as f:
        text = f.read()
    extract_literal = json.dumps(extract, indent=2, ensure_ascii=False)
    text = text.replace("__EXTRACT_JSON__", extract_literal)
    text = text.replace("__RESET_BEFORE__", "True" if reset_before else "False")
    text = text.replace("__LARGE_STRAIN__", "True" if large_strain else "False")
    text = text.replace("__AUTO_SAVE_PATH__", auto_save_path)
    return text


def _is_done(case_dir: str) -> bool:
    res = read_result(case_dir)
    return bool(res) and res.get("status") == "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate Itasca parametric study cases")
    ap.add_argument("--config", required=True, help="path to study config (yaml/json)")
    args = ap.parse_args()

    try:
        config = load_config(args.config)
        root = project_root(config, args.config)
        ensure_project_dirs(root)

        param_defs = config.get("parameters")
        if not param_defs:
            raise StudyError("config has no 'parameters' section")
        combos = expand_parameters(param_defs)

        tpl_path = template_path(config, args.config)
        if not os.path.isfile(tpl_path):
            raise StudyError(f"model template not found: {tpl_path}")
        with open(tpl_path, "r", encoding="utf-8") as f:
            template_text = f.read()

        extract = config.get("extract") or {}
        if not isinstance(extract, dict):
            raise StudyError("'extract' must be a mapping of metric -> FISH expression")
        reset_before = bool((config.get("solver") or {}).get("reset_before_run", True))
        large_strain = bool((config.get("solver") or {}).get("large_strain", False))
        auto_save = (config.get("model") or {}).get("auto_save", "")
        run_py_text = _author_run_py(extract, reset_before, large_strain, auto_save)

        generated = 0
        skipped_done = 0
        case_records = []
        for i, combo in enumerate(combos):
            case_id = case_id_for(i)
            cdir = case_folder(root, case_id)
            os.makedirs(cdir, exist_ok=True)

            if _is_done(cdir):
                skipped_done += 1
                case_records.append({"case_id": case_id, "params": combo, "status": "done"})
                continue

            model_text = render_template(template_text, combo)
            with open(os.path.join(cdir, "model.dat"), "w", encoding="utf-8") as f:
                f.write(model_text)
            with open(os.path.join(cdir, "params.json"), "w", encoding="utf-8") as f:
                json.dump(combo, f, indent=2, ensure_ascii=False)
            with open(os.path.join(cdir, "run.py"), "w", encoding="utf-8") as f:
                f.write(run_py_text)
            generated += 1
            case_records.append({"case_id": case_id, "params": combo, "status": "pending"})

        manifest = {
            "project": (config.get("project") or {}).get("name"),
            "project_root": root,
            "software": (config.get("solver") or {}).get("software"),
            "template": os.path.basename(tpl_path),
            "total_cases": len(combos),
            "generated": generated,
            "already_done": skipped_done,
            "pending": len(combos) - skipped_done,
            "cases": case_records,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
        with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

        print(
            f"[generate_cases] project: {root}\n"
            f"  total cases : {manifest['total_cases']}\n"
            f"  generated   : {generated}  (pending/failed, regenerated)\n"
            f"  already done: {skipped_done}  (left untouched)\n"
            f"  pending     : {manifest['pending']}"
        )
        print("  next: run_study.py (autonomous) or drive cases via MCP (see SKILL.md)")
        return 0
    except StudyError as exc:
        print(f"[generate_cases] ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover
        print(f"[generate_cases] unexpected error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())