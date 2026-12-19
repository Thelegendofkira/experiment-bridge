# Plan 03: Thinker -> Executor -> Re-Planner Harness (`goal.json` + `plan.json`)

## Goal
Introduce a two-file Planner-Execution architecture (`backend/runs/<task_id>/goal.json` and `plan.json`) so complex multi-step web tasks stay anchored to an immutable goal, execute fast routine steps on `gemini-3.1-flash-lite` (`thinking_budget=0`) with narrow active-step context, and automatically escalate to Thinking Mode (`thinking_budget=2048`) to rewrite the remaining plan whenever calculated loop/stall thresholds are breached.

## Use Cases
- [ ] UC-1: **Immutable `goal.json` + Mutable `plan.json` (`backend/planner.py`)** — Each task writes a read-only `goal.json` (original task, `hard_constraints`, `success_criteria`) and an atomically updated `plan.json` (3–6 outcome milestones with `goal`, `done_when`, `status`, `attempts`, `replans`) inside `backend/runs/<task_id>/`, hot-reloading `plan.json` via `os.path.getmtime()` whenever edited externally.
- [ ] UC-2: **Zero-Latency Parallel Step 0 Planning** — `thinker_init_plan()` runs concurrently via `asyncio.gather()` while Chrome launches and opens `start_url`, producing outcome milestones (never brittle button IDs or pixel coordinates) with ~0s net startup overhead.
- [ ] UC-3: **Narrow Executor Context & Zero-Waste Step Transitions** — Fast Executor turns (`thinking_budget=0`) receive only `ACTIVE STEP` (`goal` + `done_when`), pinned `HARD CONSTRAINTS` from `goal.json`, and a 1-line `NEXT STEP PREVIEW`—never the full plan—and advance steps inline via `"step_done": true` with 0 extra bookkeeping turns.
- [ ] UC-4: **Calculated Stall Thresholds (`StallMonitor` with DOM Hash)** — Tracks URL + visible DOM hash and trips Thinker re-planning on: (a) 2x identical `A->A` with unchanged DOM, (b) 2 full `A->B->A->B` cycles, (c) 5 consecutive scrolls or 2 scrolls with unchanged page text, (d) 3 consecutive `wait` turns, (e) 8 steps on one milestone without advancing, or (f) 2 consecutive `act()` errors.
- [ ] UC-5: **Single-Call Thinker Re-Planner + Cap** — On threshold breach, Thinker reads `goal.json` + `plan.json` + failure trace + live screenshot/DOM and returns both rewritten remaining milestones and an immediate corrective action in one call, capped at max 3 re-plans per task and 1 per milestone before escalating to human confirmation/pause.

## Edge Cases Covered
- [ ] EC-1: **No micro-step fragility** — Step 0 Thinker is constrained strictly to outcome milestones (`goal` + `done_when`), with deterministic fallback if the initial LLM call fails or times out.
- [ ] EC-2: **No bookkeeping turn tax** — Inline `"step_done": true` advances `plan.json` on normal actions without burning an extra turn.
- [ ] EC-3: **Constraint amnesia guard** — `hard_constraints` from `goal.json` stay pinned to every Executor turn even while future steps are hidden.
- [ ] EC-4: **Premature `"done"` guard** — If Executor emits `"action": "done"` while `plan.json` has `pending` steps, Python blocks `"done"`, advances to the next step, and reuses `cached_snapshot` (0 ms screenshot cost).
- [ ] EC-5: **Pause / Take Over & external plan edit sync** — Resuming from Pause invalidates `cached_snapshot` and calls `sync_if_modified()` so manual user progress or external `plan.json` edits take effect immediately.
- [ ] EC-6: **Infinite re-plan cap** — Hard cap of `max_task_replans=3` and `max_step_replans=1` prevents runaway Thinker loops and hands control to the user cleanly.
- [ ] EC-7: **Local Qwen 14B `<think>` preservation** — Thinker fallback calls to Ollama omit `"format": "json"` so `qwen3:14b` emits full `<think>...</think>` reasoning before `extract_json_object()` parses the trailing JSON.

## Verification Tests
- [ ] TEST-1: Run `python test_planner.py` in `backend/` — verifies `goal.json` immutability, `plan.json` atomic writes & `mtime` hot-reload, narrow Executor prompt construction, all 6 `StallMonitor` thresholds, premature `"done"` guard, re-plan cap enforcement, and Thinker Ollama `<think>`-preserving fallback.
- [ ] TEST-2: Run `python test_stealth.py` in `backend/` — verifies all Plan 01 & Plan 02 stealth, Shadow DOM, form semantics, multi-tab, and circuit-breaker tests continue to pass.

## Status
- Verified Live: [ ]