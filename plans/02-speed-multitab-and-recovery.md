# Plan 02: Low-Latency Loop, Multi-Tab Navigation, Form Semantics & 3-Tier Model Recovery

## Goal
Cut per-step latency by ~50–65% without compromising anti-bot stealth, unlock multi-tab and Web Component workflows (`close_tab`, `go_back`, Open Shadow DOM, batch `save` with `notes`), fix rich-form blind spots exposed on Gmail (`contenteditable` body + separate `label` vs `val` reporting + `@domain` ignore in `plan_sites`), and implement a zero-bloat 3-tier model router: `gemini-3.1-flash-lite` for fast steps, automatic Python `StuckDetector` escalation (`A->A` and `A->B->A->B` cycles) to `gemini-helium`, and automatic fallback to local **Qwen 14B** (`Ollama` / OpenAI-compatible endpoint) when cloud Gemini errors or hits quota.

## Use Cases
- [x] UC-1: **Fast JPEG Perception & Zero Double-Sleep** — `perceive()` captures compressed JPEG screenshots (`type="jpeg", quality=65, caret="initial"`) with zero DOM mutations and eliminates the redundant `900–1400ms` pre-snapshot sleep, while `act()` uses action-aware pacing (`goto`/navigating `click` vs fast `scroll`/`close_tab`/`go_back`).
- [x] UC-2: **Batch `save` with `notes` & Cached Perception** — The agent can save multiple items in one turn (`{"action": "save", "items": [...]}` or single-item `save`) including an optional `notes` field (ratings, taxes, cancellation, delivery), and non-mutating turns (`save`, `extract`, `ask_human`) reuse the current perception snapshot instead of re-screenshotting an unchanged page.
- [x] UC-3: **Multi-Tab & History Escape (`close_tab`, `go_back`)** — When a site opens detail listings in new tabs or navigates into a product page, the agent can execute `close_tab` or `go_back` to return cleanly to search results.
- [x] UC-4: **Rich Form & Open Shadow DOM Visibility** — `JS_EXTRACT` pierces open `shadowRoot` trees without mutating the DOM, preserves empty `[contenteditable="true"]` / `[role="textbox"]` editors, and reports field `label` separately from current `val`; `"send"` clicks require human confirmation and `@domain` email addresses in prompts are ignored uniformly across all sites.
- [x] UC-5: **Cycle-Aware Stuck-Loop Escalation (`FAST` -> `SMART`)** — Routine steps run on `GEMINI_FAST_MODEL` (`gemini-3.1-flash-lite`) with zero prompt bloat; if `act()` errors, repeats `A -> A`, or alternates in a 2-step cycle (`A -> B -> A -> B`), Python injects a general loop-break warning and escalates the next 2 turns to `GEMINI_SMART_MODEL` (`gemini-helium`) before returning to fast mode.
- [x] UC-6: **Local Qwen 14B Backup (`LOCAL_LLM_URL`)** — If all configured cloud Gemini models fail (e.g., HTTP `429` quota exhaustion or network error) or `GEMINI_API_KEY=local`, `decide()` automatically falls back to the user's local Qwen 14B instance (supporting both Ollama `/api/chat` with `/api/tags` auto-discovery and OpenAI-compatible `/v1/chat/completions`), strips `<think>` blocks, and continues the task seamlessly.

## Edge Cases
- [x] EC-1: **2-step alternating dialog loops (`A -> B -> A -> B`)** — Alternating between clicking an action button and dismissing a validation dialog is caught by `StuckDetector` even though consecutive actions differ.
- [x] EC-2: **Empty `[contenteditable="true"]` & filled `<input>` label loss** — Typing into a labeled `<input>` preserves its `label="..."` alongside `val="..."`, and empty `contenteditable` editors remain visible in `INTERACTIVE ELEMENTS`.
- [x] EC-3: **`close_tab` on the last remaining tab** — Calling `close_tab` when only 1 browser tab is open safely falls back to `go_back()` without closing the browser context.
- [x] EC-4: **Local Qwen tag mismatch & `<think>` output** — Queries `/api/tags` on `404` to pick the installed `qwen` tag and strips `<think>...</think>` wrappers before parsing JSON.
- [x] EC-5: **Cache invalidation on Pause / Take Over** — Resuming from Pause / Take Over invalidates `cached_snapshot` and captures a fresh screenshot.

## Verification Tests (Required Before Checking Off)
- [x] TEST-1: Run `python test_stealth.py` in `backend/` — all 5 unit + live Patchright Chrome tests pass (`OK` in 6.96s).
- [x] TEST-2: Run `npm run lint` and `npm run build` in `frontend/` — exits with code `0`.

## Status
- Verified Live: [x]