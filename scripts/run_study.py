"""Autonomous sweep runner for an Itasca parametric study.

Talks DIRECTLY to the itasca-mcp-bridge HTTP API (default
http://localhost:9001) using stdlib urllib only — it does not need the
itasca-mcp MCP server to be registered. The bridge must already be running
inside the Itasca engine GUI (``itasca_mcp_bridge.start()``).

For every pending case (no result.json with status=ok), this script:
  1. submits the case's run.py via POST /execute_task
  2. polls POST /check_task_status until the task reaches a terminal state
  3. writes the captured output to <case>/task.log
  4. reads <case>/result.json (written by run.py inside the engine) and
     records status in <project>/status.json
  5. continues to the next case (one failure does not abort the sweep)

Use this for "fire and forget" grid sweeps. For interactive control, live
inspection, or calibration with the agent reasoning between iterations, drive
the MCP tools directly instead (see SKILL.md).

Usage:
    python run_study.py --config path/to/config.yaml
    python run_study.py --config config.yaml --only case_0003,case_0007
    python run_study.py --config config.yaml --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import (  # noqa: E402
    StudyError,
    bridge_url,
    case_folder,
    case_status,
    cases_dir,
    list_case_dirs,
    load_config,
    logs_dir,
    project_root,
    read_result,
)

TERMINAL = {"completed", "failed", "interrupted", "not_found"}
REQUEST_TIMEOUT = 30


def _post(url: str, payload: dict) -> dict:
    """POST JSON to the bridge and return the parsed response envelope."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.URLError as exc:
        raise ConnectionError(
            "cannot reach itasca-mcp-bridge at %s (%s). "
            "The itasca-mcp-bridge is a SEPARATE dependency (yusong652/itasca-mcp).\n"
            "  - First-time setup: https://raw.githubusercontent.com/yusong652/itasca-mcp/main/docs/agentic/itasca-mcp-bootstrap.md\n"
            "  - Already installed? Start it in the engine GUI:\n"
            "      import itasca_mcp_bridge; itasca_mcp_bridge.start()" % (url, exc)
        ) from exc


def submit_task(base_url: str, script_path: str, description: str) -> str:
    """Submit a case's run.py; return the task_id on success."""
    task_id = uuid.uuid4().hex[:6]
    resp = _post(
        base_url + "/execute_task",
        {
            "type": "execute_task",
            "task_id": task_id,
            "script_path": os.path.abspath(script_path),
            "description": description[:200],
            "source": "agent",
        },
    )
    status = resp.get("status")
    if status != "pending":
        raise RuntimeError(
            "task submission rejected (status=%s): %s"
            % (status, resp.get("message", ""))
        )
    return task_id


def poll_once(base_url: str, task_id: str, limit: int = 200) -> dict:
    """Return the bridge's check_task_status response for a task."""
    return _post(
        base_url + "/check_task_status",
        {
            "type": "check_task_status",
            "task_id": task_id,
            "skip_newest": 0,
            "limit": limit,
        },
    )


def run_one_case(base_url: str, case_dir: str, case_id: str,
                 poll_interval: float, per_case_timeout: float,
                 logger) -> dict:
    """Run a single case to terminal state; return a status record."""
    run_py = os.path.join(case_dir, "run.py")
    if not os.path.isfile(run_py):
        logger("  [skip] %s has no run.py (generate cases first)" % case_id)
        return {"case_id": case_id, "status": "missing", "error": "no run.py"}

    started = time.time()
    desc = "parametric study case %s" % case_id
    try:
        task_id = submit_task(base_url, run_py, desc)
    except (ConnectionError, RuntimeError) as exc:
        logger("  [submit-failed] %s: %s" % (case_id, exc))
        return {"case_id": case_id, "status": "submit_failed", "error": str(exc)}

    logger("  [submitted] %s task_id=%s" % (case_id, task_id))

    last_output = ""
    final_status = "unknown"
    while True:
        if time.time() - started > per_case_timeout:
            logger("  [timeout] %s exceeded %ss; interrupting" % (case_id, per_case_timeout))
            try:
                _post(base_url + "/interrupt_task",
                      {"type": "interrupt_task", "task_id": task_id})
            except Exception:
                pass
            final_status = "timeout"
            break

        time.sleep(poll_interval)
        try:
            resp = poll_once(base_url, task_id)
        except ConnectionError as exc:
            logger("  [poll-error] %s: %s (will retry)" % (case_id, exc))
            continue

        status = resp.get("status", "unknown")
        data = resp.get("data") or {}
        last_output = data.get("output") or last_output
        if status in TERMINAL:
            final_status = status
            break

    # Persist the captured task log regardless of outcome.
    try:
        with open(os.path.join(case_dir, "task.log"), "w", encoding="utf-8") as f:
            f.write(last_output or "(no output captured)")
    except Exception:
        pass

    res = read_result(case_dir) or {}
    case_state = res.get("status", "unknown") if res else "no_result"
    error = res.get("error") if res else None
    if not error and final_status == "failed":
        error = "engine task failed (see task.log)"

    record = {
        "case_id": case_id,
        "task_id": task_id,
        "task_status": final_status,
        "result_status": case_state,
        "status": "done" if case_state == "ok" else "failed",
        "elapsed_s": round(time.time() - started, 1),
    }
    if error:
        record["error"] = error
    return record


def main() -> int:
    ap = argparse.ArgumentParser(description="Run an Itasca parametric sweep autonomously")
    ap.add_argument("--config", required=True, help="study config path")
    ap.add_argument("--only", default=None,
                    help="comma-separated case ids to run (e.g. case_0001,case_0003)")
    ap.add_argument("--dry-run", action="store_true",
                    help="list the cases that would run and exit")
    args = ap.parse_args()

    def log(msg: str) -> None:
        print(msg, flush=True)

    try:
        config = load_config(args.config)
        root = project_root(config, args.config)
        base_url = bridge_url(config)
        solver = config.get("solver") or {}
        poll_interval = float(solver.get("poll_interval_s", 5))
        per_case_timeout = float(solver.get("per_case_timeout_s", 3600))
        stop_on_error = bool(solver.get("stop_on_error", False))
    except StudyError as exc:
        print("[run_study] ERROR: %s" % exc, file=sys.stderr)
        return 2

    only_ids = None
    if args.only:
        only_ids = {c.strip() for c in args.only.split(",") if c.strip()}

    case_dirs = list_case_dirs(root)
    if not case_dirs:
        print("[run_study] no case folders found under %s -- run generate_cases.py first" % cases_dir(root))
        return 1

    pending = []
    for cdir in case_dirs:
        cid = os.path.basename(cdir)
        if only_ids and cid not in only_ids:
            continue
        st = case_status(cdir)
        if st == "done":
            continue
        pending.append((cid, cdir))

    print("[run_study] bridge   : %s" % base_url)
    print("[run_study] project  : %s" % root)
    print("[run_study] cases    : %d total, %d pending" % (len(case_dirs), len(pending)))
    if args.dry_run:
        for cid, _ in pending:
            print("  would run: %s" % cid)
        return 0
    if not pending:
        print("[run_study] nothing pending -- all cases already done.")
        return 0

    # Connectivity pre-flight (fail fast with a clear message).
    try:
        _post(base_url + "/list_tasks", {"type": "list_tasks", "offset": 0, "limit": 1})
    except ConnectionError as exc:
        print("[run_study] %s" % exc, file=sys.stderr)
        return 3

    log_path = os.path.join(logs_dir(root), "study.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log_file = open(log_path, "a", encoding="utf-8")  # noqa: SIM115

    def flog(msg: str) -> None:
        line = "[%s] %s" % (datetime.now().isoformat(timespec="seconds"), msg)
        log(msg)
        log_file.write(line + "\n")
        log_file.flush()

    status_records = []
    completed = failed = 0
    for idx, (cid, cdir) in enumerate(pending, 1):
        flog("== [%d/%d] %s ==" % (idx, len(pending), cid))
        rec = run_one_case(base_url, cdir, cid, poll_interval, per_case_timeout, flog)
        status_records.append(rec)
        if rec["status"] == "done":
            completed += 1
            flog("  -> done (%.1fs)" % rec.get("elapsed_s", 0))
        else:
            failed += 1
            flog("  -> FAILED: %s" % rec.get("error", rec.get("result_status")))
            if stop_on_error:
                flog("  stop_on_error is set -- aborting sweep")
                break

    status_path = os.path.join(root, "status.json")
    existing = {}
    if os.path.isfile(status_path):
        try:
            with open(status_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            existing = {}
    existing.setdefault("runs", []).append({
        "started": datetime.now().isoformat(timespec="seconds"),
        "completed": completed,
        "failed": failed,
        "cases": status_records,
    })
    with open(status_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2, ensure_ascii=False)
    log_file.close()

    print("\n[run_study] done. completed=%d failed=%d" % (completed, failed))
    print("  status : %s" % status_path)
    print("  next   : python collect_results.py --config %s" % args.config)
    print("           python plot.py --config %s" % args.config)
    return 0 if failed == 0 else 4


if __name__ == "__main__":
    raise SystemExit(main())