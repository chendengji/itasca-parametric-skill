# Study config reference (`config.yaml`)

A study config is a YAML (or JSON) file with the sections below. Only
`project.name`, `model.template`, and `parameters` are required; everything
else is optional. See `examples/` for working configs.

## project
```yaml
project:
  name: flac_tunnel_dip    # required. Project dir = <cwd>/<name>, unless 'dir' given.
  dir: null                 # optional. Absolute or relative-to-cwd project root.
```

## solver
```yaml
solver:
  software: flac            # pfc | flac | 3dec | mpoint | massflow
  version: "9.0"            # doc version the agent should pass to the doc tools
  bridge_url: http://localhost:9001
  reset_before_run: true   # run.py issues 'model new' before the case's commands
  large_strain: false       # if true, run.py issues 'model large-strain on' after reset
  poll_interval_s: 5        # run_study.py: seconds between status polls
  per_case_timeout_s: 1800  # run_study.py: wall budget per case; interrupts on exceed
  stop_on_error: false      # run_study.py: false = continue past a failed case
```

## model
```yaml
model:
  template: tunnel_template.dat   # path relative to the config file's directory (or absolute)
```
The template is a normal Itasca `.dat`/`.p3dat` script. Use `{paramname}`
placeholders for every swept parameter. The renderer only substitutes
placeholders whose name matches a swept parameter — everything else
(stray braces, FISH inline `[...]`) is left literal. Do **not** put
`program call '<other-file>.dat'` in the template (see `mcp_tools.md`).

## parameters
A mapping of parameter name → definition. Four definition shapes:

```yaml
parameters:
  sigma3:
    values: [10, 20, 30]            # explicit list
  dip:
    range: [30, 60, 15]             # start, stop, step  -> [30, 45, 60]
  fric:
    linspace: [0.0, 0.6, 7]         # start, stop, count -> 7 evenly-spaced points
  dip1:
    expr: "dip + 90"                # references 'dip' (declared above)
  savefile:
    expr: "'tunnel-{:03d}'.format(dip)"   # any Python expression over earlier params + math.*
```

- Independent parameters (`values` / `linspace` / `range`) combine via the
  Cartesian product **in config order**.
- `expr` parameters are evaluated per combination, **in config order**, and
  may reference any parameter already in scope (independents plus earlier
  `expr` params). Put a dependency before its dependent.
- The `expr` environment is restricted: `math.*` functions plus a small
  builtin whitelist (`int, float, str, round, abs, min, max, len, range`).
- Numeric strings (YAML's `5e7`) are auto-coerced to numbers; you don't need `5.0e7`.
- `linspace`/`range` floats are rounded to 12 digits to kill drift.

## extract
```yaml
extract:
  crown_disp: "gp.disp.z(gp.near(0.0, 0.0, 1.0))"
  unbalanced_ratio: "mech.unbalanced.ratio"
  ucs: "ucs()"              # a FISH function you 'fish define' in the template
```
A mapping of `metric_name: <FISH expression>`. Each is evaluated after
`model solve` in every case and stored in `result.json` → `results.csv`.
Surrounding `[...]` (FISH inline syntax) is stripped automatically. To
discover correct intrinsics for your engine+version, use the documentation
tools (`itasca_query_command`, `itasca_browse_reference`,
`itasca_query_python_api`) — don't guess.

## plots (optional)
A list of `{x, y, filename?, title?}`. One PNG per entry in `<project>/plots/`.
If omitted, `plot.py` makes a default plot (first parameter vs last metric).
```yaml
plots:
  - x: dip3
    y: crown_disp
    filename: crown_disp_vs_dip3.png
    title: Crown displacement vs joint dip
```

## regression (optional)
Compare extracted metrics against a reference CSV. If the reference file is
absent, `collect_results.py` writes a hint telling you to copy `results.csv`
there as a baseline — so the first run establishes the baseline.
```yaml
regression:
  reference_file: reference_values.csv   # path relative to the config file dir
  tolerance:                              # per-metric relative tolerance
    crown_disp: 1.0e-6
    unbalanced_ratio: 1.0e-9
```

## calibration (optional)
Grid-mode: rank the completed cases by closeness to a target. Best case
within `tolerance` (relative) → `VERDICT: CALIBRATED`. See `SKILL.md` for the
iterative-refinement alternative (agent drives runs between grid refinements).
```yaml
calibration:
  target:
    metric: ucs              # must be a key in extract:
    value: 65.0e6            # target value
    sense: match            # match (minimize |value - metric|) | minimize | maximize
  tolerance: 0.05           # relative; best within tol => calibrated
  weight: 1.0               # optional multiplier on the objective
```