---
name: itasca-parametric-skill
description: Plan, run, and analyse parameterised Itasca numerical simulation studies (FLAC3D, PFC3D, 3DEC, UDEC, MassFlow, MPoint) — automated parameter sweeps, result extraction, regression checks, and grid-mode calibration against a target, executed through the itasca-mcp-bridge. Use when the user wants to batch-run simulations across a parameter space, calibrate model parameters to a lab/test target, or standardise a recurring parametric study workflow.
---

# Itasca Parametric Study Skill

This skill turns a recurring research chore — "run this model across a parameter space, collect the outputs, see how the response changes" — into a standardised, resumable workflow. It does **not** re-implement Itasca control; simulation execution goes through the existing **itasca-mcp-bridge** (the bridge already owns the engine connection, license, and stdout capture). This skill is the *orchestration layer above the bridge*: config, case generation, logs, result aggregation, regression, plotting, and calibration ranking.

## When to use

- "Sweep parameter X over these values and tell me how Y changes."
- "Calibrate the model so this metric hits the lab value."
- "Run the tunnel model for dip = 0…180 and plot displacement."
- Any request to run the same model repeatedly with different parameters and collect results.

Do **not** use this skill for a single one-off simulation — just call `itasca_execute_task` directly. This skill pays off when there is a parameter space (≥2 cases) and outputs to collect and compare.

## The two execution modes — pick one

| Mode | What runs the cases | Best for |
|------|---------------------|----------|
| **Autonomous sweep** | `scripts/run_study.py` talks to the bridge directly over HTTP (no MCP server needed) | "fire and forget" grid sweeps, many cases, run while you sleep |
| **Interactive / MCP-driven** | You call `itasca_execute_task` / `check_task_status` per case as the agent | calibration loops where you reason between iterations, live inspection, mid-run tuning |

Both modes consume the **same generated case folders** (`cases/case_0001/run.py` etc.), so you can start a study autonomous and switch to interactive for the last few cases without regenerating. Case generation is the shared prerequisite for both.

## Prerequisites — 先安装外部依赖

本技能**不包含** itasca-mcp 和 itasca-mcp-bridge，它们是 [yusong652](https://github.com/yusong652/itasca-mcp) 的独立项目，需要单独安装。

1. **itasca-mcp-bridge 运行在 Itasca 引擎 GUI 中。** 在引擎的 IPython console 里：
   ```python
   import itasca_mcp_bridge
   itasca_mcp_bridge.start()
   ```
   首次安装（引擎 + bridge + MCP 客户端）：完整照着做一遍
   `https://raw.githubusercontent.com/yusong652/itasca-mcp/main/docs/agentic/itasca-mcp-bootstrap.md`
   验证：用 `itasca_execute_code` 跑 `print('hello from ITASCA')`，返回 `ok:true` 即接入成功。

2. **Host Python**（你的终端 `python`）是 3.10+，装了 `pyyaml`、`pandas`、`matplotlib`：
   ```bash
   pip install -r requirements.txt
   ```
   这些是技能脚本的宿主依赖。引擎内跑的 `run.py` 是 stdlib-only，不需要它们。

## Workflow — the canonical five steps

```
config.yaml + template.dat
        │  (1) generate_cases.py   → cases/case_*/{model.dat, params.json, run.py}
        ▼
   (2) run_study.py  (autonomous)   OR   agent drives itasca_execute_task per case (interactive)
        │
        ▼
   (3) collect_results.py  → results.csv, results.json, regression_report.txt
        │
        ▼
   (4) calibrate.py  (if a target is defined)   →   calibration_report.txt
        │
        ▼
   (5) plot.py  → plots/*.png
```

Run all scripts from the host shell (`python scripts/<name>.py --config <path>`). The `--config` path is the only required argument for every step.

> **Path & output semantics.** `scripts/`, `templates/`, `examples/`, `references/` are all relative to this skill's own directory — invoke the scripts by their path under this skill (the project does not live inside the skill). The generated study project, by contrast, is created in the **user's current working directory** (`<cwd>/<project.name>/`), or at `project.dir` if set. So: skill scripts have a fixed home; each study's output lands wherever the user is working.

### 1. Write the config + template

Create a study directory with a `config.yaml` and a model template. Copy `examples/flac3d_tunnel_sigma3/` or `examples/pfc3d_ucs_fric/` as a starting point — they are working, commented references. Full config reference is in `references/config.md`.

Key points when authoring:
- **Parameters**: each gets `values: [...]`, `linspace: [start, stop, n]`, `range: [start, stop, step]`, or `expr:` (a Python expression that may reference earlier parameters, e.g. `dip + 90`). Independent params combine via the Cartesian product in config order. Numeric strings like `5e7` are auto-coerced to numbers (you don't need `5.0e7`).
- **Template**: a standard `.dat`/`.p3dat` script with `{paramname}` placeholders for every swept parameter. Leave everything else literal — the substitution only replaces placeholders whose name matches a swept parameter, so stray `{`/`}` and FISH inline `[...]` are safe.
- **`extract:`**: a mapping of `metric_name: <FISH expression>`. These are evaluated after `model solve` in each case. To find correct FISH intrinsics for the engine+version, call `itasca_query_command` / `itasca_browse_reference` (e.g. `software=flac`, `version=9.0`) — do not guess.

### 2. Generate cases

```bash
python scripts/generate_cases.py --config path/to/config.yaml
```
Writes one folder per parameter combination under `<project>/cases/case_0001/…`. Re-running is safe and **idempotent**: cases whose `result.json` already says `ok` are left untouched, so you only regenerate pending/failed cases after editing the template.

### 3a. Run — autonomous sweep

```bash
python scripts/run_study.py --config path/to/config.yaml
python scripts/run_study.py --config path/to/config.yaml --only case_0003,case_0007   # subset
python scripts/run_study.py --config path/to/config.yaml --dry-run                     # list, don't run
```
Submits each pending case's `run.py` to the bridge, polls to terminal state, saves each case's output to `<case>/task.log` and the engine's `result.json`, then writes `<project>/status.json`. **One case failing does not abort the sweep** (set `solver.stop_on_error: true` to abort). Resume by re-running — completed cases are skipped.

### 3b. Run — interactive / MCP-driven

For each pending case, submit its `run.py` (the path must be **absolute**):

- `itasca_execute_task(entry_script="<abs path>/cases/case_0001/run.py", description="parametric case_0001")` → returns `task_id`
- `itasca_check_task_status(task_id=...)` → poll until `task_status` is `completed`/`failed`/`interrupted`
- `itasca_execute_code(code="...")` → live-inspect or tune state **while** a task cycles (same `__main__` namespace)
- `itasca_interrupt_task(task_id=...)` → cancel a stuck case

MCP tool signatures and the response envelope are in `references/mcp_tools.md`. After a case finishes, read its `result.json` (the engine-side `run.py` writes it). Use this mode for **calibration** (below), where you decide the next parameters between runs.

### 4. Collect results

```bash
python scripts/collect_results.py --config path/to/config.yaml
```
Flattens every case's `params` + `metrics` into `results.csv` (one row per case) and `results.json`. If `regression:` is configured, writes `regression_report.txt` comparing each metric to a reference CSV within tolerance; if no reference exists yet, the report tells you to copy `results.csv` there as a baseline.

### 5. Calibrate (grid mode) and plot

```bash
python scripts/calibrate.py --config path/to/config.yaml --top 5   # rank cases vs target
python scripts/plot.py    --config path/to/config.yaml              # plots/*.png from the plots: section
```

`calibrate.py` reads `results.csv` and ranks completed cases by closeness to `calibration.target`. If the best case is within `tolerance` (relative), it reports `VERDICT: CALIBRATED`; otherwise it points you to refine the grid near the best case.

**Calibration that needs iteration** (not just ranking a fixed grid): drive it interactively. Look at the best case's parameters, pick a narrower grid around them, regenerate cases (`generate_cases.py` only touches pending ones, so keep your done cases), run the new ones, re-collect, re-rank. Repeat until within tolerance. The skill deliberately does *not* ship a closed-loop optimizer in v1 — the agent reasoning between iterations is more reliable for the small parameter counts typical of geomechanics calibration, and it keeps you in control of every model change. (A `scipy.optimize`-backed closed loop is a documented future extension, not v1 scope.)

## Rules

- **Never modify model physics without stating what you changed.** Substituting a swept parameter is the intended mutation; anything beyond that (changing constitutive model, boundary conditions, solve criteria) must be surfaced to the user before running.
- **Never change a case's parameters after it has run.** If the model/template logic changes, treat it as a new study (new `project.name`) so historical results stay reproducible.
- **Each case is independent.** `run.py` issues `model new` first (toggle with `solver.reset_before_run`), so a previous case's state cannot leak into the next one. Each `model new` is followed by `model deterministic on` to keep results repeatable.
- **Always save config + logs.** Every case keeps its `model.dat`, `params.json`, `run.py`, `task.log`, `result.json`. The study keeps `manifest.json`, `status.json`, `results.csv`, `results.json`.
- **Do not put `program call '<file>.dat'` inside a template.** On engine 6/7 and 9.0–9.6 that command blocks the bridge for the script's whole duration, leaving it unreachable. The generated `run.py` already reads `model.dat` and replays its commands via `itasca.command(...)` — this is version-safe across 6/7/9 and keeps per-command output and error locality. Put model *commands* in the template, not a `program call` of another file.
- **Use forward slashes in `{savefile}` paths.** FISH inline variables (`[savefile]`) cannot handle backslashes. The `run.py` generated by this skill handles this automatically.

## FISH extraction — getting it right

The `extract:` expressions run as FISH. Itasca 9's `itasca.fish` module has `get`/`set`/`call_function` but **no `eval`**, so `run.py` wraps each expression as a throwaway `fish define` function and calls it — any valid FISH intrinsic works (e.g. `gp.disp.z(gp.near(0,0,1))`, `mech.unbalanced.ratio`, `crack.num`, or a user FISH function like `ucs()` that you `fish define` in the template). When unsure of an intrinsic name, query the docs rather than guessing:

- `itasca_query_command(query="unbalanced", software="flac", version="9.0")`
- `itasca_browse_reference(software="pfc", reference="fish-intrinsics")` (then drill into the returned path)
- `itasca_query_python_api(query="gp disp", software="flac")`

## Resume and re-run

The skill is built to be interrupted and resumed:
- `status.py` reports done/failed/pending from filesystem truth (`result.json`), so it is correct even after a crash.
- `generate_cases.py` skips cases already `ok`, so editing the template then re-generating only refreshes pending/failed cases.
- `run_study.py` skips `ok` cases and continues past failures.
- To force a case to re-run, delete its `result.json` (or the whole case folder) and regenerate.

```bash
python scripts/status.py --config path/to/config.yaml   # where are we?
```

## Output layout

```
<project>/
├── manifest.json          # cases + counts from generation
├── status.json            # run history (per-run completed/failed)
├── results.csv            # params + metrics, one row per case
├── results.json           # full per-case results
├── regression_report.txt  # if regression: configured
├── calibration_report.txt # if calibration: configured
├── logs/study.log         # autonomous-run narration
├── plots/*.png            # from the plots: section
└── cases/case_0001/
    ├── model.dat          # rendered template for this combo
    ├── params.json        # this combo's parameter values
    ├── run.py             # engine entry script (shared, generated)
    ├── task.log           # captured Itasca console output
    └── result.json        # status + metrics (written by run.py in the engine)
```

## Files in this skill

- `scripts/lib.py` — shared config/parameter/template helpers (host Python)
- `scripts/generate_cases.py` — expand the parameter space, render case folders
- `scripts/run_study.py` — autonomous sweep runner (talks to the bridge over HTTP)
- `scripts/status.py` — resume-aware status report
- `scripts/collect_results.py` — aggregate to CSV + regression
- `scripts/calibrate.py` — rank cases against a target
- `scripts/plot.py` — render plots
- `templates/case_run.py.tpl` — the engine entry script (stdlib-only, runs inside the engine)
- `examples/flac3d_tunnel_sigma3/`, `examples/pfc3d_ucs_fric/` — working reference studies
- `references/mcp_tools.md` — MCP tool signatures + response envelope (for interactive mode)
- `references/config.md` — full config reference