# itasca-mcp tools — quick reference for the parametric study skill

This is the subset of the itasca-mcp tool surface the skill relies on for
**interactive mode**. Use it alongside the main `SKILL.md`. The autonomous
runner (`scripts/run_study.py`) hits the same bridge endpoints over HTTP and
does not need these MCP tools.

All execution tools return the unified envelope:
```json
{ "ok": true,  "data": { ... } }                 // success
{ "ok": false, "error": { "code": "...", "message": "...", "details": {...} } }  // failure
```
`ok:true` never includes `error`; `ok:false` always does. Treat `ok:false`
as a business error — do not parse the message for control flow; use the
stable `error.code`.

## Execution tools (need the bridge running)

### itasca_execute_task
Submit a Python script for **async background** execution; returns a
`task_id` immediately.

| param | type | notes |
|-------|------|-------|
| `entry_script` | str | **absolute** path to a `.py` file in the engine workspace. For this skill: `<abs>/cases/case_NNNN/run.py`. |
| `description` | str | ≤200 chars, e.g. `"parametric case_0001"`. |

Returns `data: { task_id, entry_script, description, task_status: "pending" }`.
Submit does not lock parameters; tune them live with `execute_code` while it cycles.

**Critical version rule.** Do **not** have the submitted script emit
`program call '<file>.dat'` (or `.p3dat`/`.p2dat`). On engine 6/7 and on
9.0–9.6 the command-script interpreter blocks the bridge for the script's
entire duration — a `model cycle` inside the file leaves the bridge
unreachable until the engine is killed manually. Treat unknown/unverified
versions the same way. (9.7+ is safe, but the skill's `run.py` deliberately
reads the `.dat` and replays it via `itasca.command(...)` instead, which is
version-safe across the board *and* keeps per-command output and error
locality. Do not change this.)

### itasca_check_task_status
Poll a submitted task's status and paginated output.

| param | type | default | notes |
|-------|------|---------|-------|
| `task_id` | str | — | from `execute_task` |
| `wait_seconds` | float | 1 | wait this long for a status-change push before re-polling |
| `limit` | int | 64 | newest N output lines (1–200) |
| `skip_newest` | int | 0 | skip N newest lines before pagination |
| `filter` | str\|None | None | keep only lines containing this text |

`task_status` ∈ `pending | running | completed | failed | interrupted | not_found`.
Terminal states: `completed | failed | interrupted | not_found`.
Returns `data: { task_id, task_status, output, pagination:{total_lines,line_range}, result?, error? }`.

### itasca_execute_code
Run Python **synchronously** in the engine's main thread, sharing `__main__`
with any running task. Stays responsive **while a task cycles** (interleaves at
cycle gaps) — use it as a live REPL. Default timeout 120s, max 600s.
Not tracked by `list_tasks`, not interruptible mid-execution.

| param | type | default | notes |
|-------|------|---------|-------|
| `code` | str | — | Python to run in the engine's embedded interpreter |
| `timeout` | int | 120 | seconds (1–600) |

Returns `data: { output, result? }`. Same `program call` version rule applies.

### itasca_interrupt_task
Request graceful interruption of a running task.

| param | type | notes |
|-------|------|-------|
| `task_id` | str | from `execute_task` |

### itasca_list_tasks
Browse task history with pagination.

| param | type | default |
|-------|------|---------|
| `skip_newest` | int | 0 |
| `limit` | int | 32 (1–100) |

## Documentation tools (no bridge needed — for authoring templates/extract)

All take a **required** `software` arg: `pfc | flac | 3dec | mpoint | massflow`.
For a 9.0 engine, pass `version="9.0"` explicitly so commands resolve.

### itasca_browse_commands(software, command?, version?)
Navigate the command tree like glob+cat. `command` levels:
- none / `""` → all categories
- `"ball"` → commands in that category
- `"ball create"` → full docs for that command

### itasca_query_command(query, software, limit=10, version?)
Keyword search over commands (like grep). Use when the exact command path is unknown.

### itasca_browse_reference(software, reference?, version?)
Browse reference docs (e.g. `"contact-models linear"`, `"fish-intrinsics"`).

### itasca_query_python_api(query, software, limit=10)
Keyword search over the Python SDK (`itasca.fish.get`, `itasca.zone`, …).

## How the skill's autonomous runner maps to these

`scripts/run_study.py` does **not** use the MCP tools — it POSTs directly to the
bridge's HTTP endpoints (`/execute_task`, `/check_task_status`,
`/interrupt_task`, `/list_tasks`) over stdlib `urllib`. The payloads and
response shapes are identical to the MCP tool inputs above, minus the MCP
envelope wrapper (the bridge returns `{status, data, ...}` directly). So
`run_study.py` works even if no MCP client is configured — it only needs the
bridge running in the engine.