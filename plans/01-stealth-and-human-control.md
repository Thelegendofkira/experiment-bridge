# Plan 01: Stealth Chrome Engine, Anti-Ban Circuit Breaker & Human Pause/Resume

## Goal
Upgrade NaviAgent from stock Playwright to **Patchright driving real installed Google Chrome** inside a **Windows-hardened quarantined persistent profile**, eliminate all DOM mutations and robotic input timing, enforce a **Zero-Retry Circuit Breaker** on HTTP/iframe/text bot walls so the user's IP and personal browser are never risked, and add **Pause / Take Over / Resume + Reset Profile** controls across backend and frontend.

## Use Cases
- [x] UC-1: When a task runs, NaviAgent launches real installed Google Chrome (`channel="chrome"`, `headless=False`, `no_viewport=True`) via Patchright using an isolated persistent profile (`%LOCALAPPDATA%\NaviAgent\chrome-profile` on Windows, `~/.naviagent-chrome-profile` elsewhere) so session cookies and passed checks persist across runs without touching personal Chrome.
- [x] UC-2: On every step, NaviAgent discovers up to 120 visible, uncovered interactive elements (including custom `cursor: pointer` divs and ARIA options) and interacts via curved mouse paths, sequential keystrokes, and `1.5s–3.2s` randomized delays with **zero** `data-navi-id` DOM attribute mutations.
- [x] UC-3: If a site returns HTTP `429` or a WAF `403`/`503`, displays a visible Turnstile/reCAPTCHA/hCaptcha/DataDome/Arkose iframe, or renders a bot-check title/page, NaviAgent freezes **immediately with zero retries**, brings Chrome to the front, shows an amber Circuit Breaker banner in the React UI, and lets the user either solve the check and click **Resume Agent** or click **Skip Blocked Site** (when additional planned sites remain).
- [x] UC-4: At any moment during a running task, the user can click **Pause / Take Over** in the UI to safely pause the agent before its next browser action, interact manually with the Chrome window (log in, scroll, dismiss popups), and click **Resume Agent** to continue from a fresh screenshot.
- [x] UC-5: When no task is active, the user can click **Reset Profile** in the UI header to wipe and recreate the quarantined NaviAgent Chrome profile cleanly without affecting their personal browser.
- [x] UC-6: When `handoff` runs (e.g., reaching passenger details or payment on a flight task), NaviAgent keeps the isolated NaviAgent Chrome window open in the foreground (`OPEN_IN_DEFAULT_BROWSER=0` by default) so session cookies remain intact and flagged/checkout URLs never leak into the user's personal browser.

## Edge Cases
- [x] EC-1: **Invisible reCAPTCHA v3 badge false-positive prevention** — Pages containing `size=invisible` reCAPTCHA iframes, tiny (`< 40x30`) tracking frames, or footer text like `"Protected by reCAPTCHA"` must NOT trip the circuit breaker.
- [x] EC-2: **Premature Resume while challenge is still on screen** — If the user clicks **Resume Agent** after an auto-block pause before finishing the CAPTCHA in Chrome, NaviAgent re-perceives the page first and, if still blocked, stays paused without calling Gemini or clicking anything.
- [x] EC-3: **Manual Pause clicked while Gemini is mid-request (2–5s latency)** — If the user clicks **Pause / Take Over** while `decide()` is awaiting Gemini, the agent must emit `pause_pending` immediately, withhold executing the stale action returned by `decide()`, pause cleanly, and re-perceive a fresh screenshot upon resume.
- [x] EC-4: **Concurrent browser launch & profile lock collision** — Starting a second task (`POST /api/tasks`) or calling `POST /api/profile/reset` while `BROWSER_LOCK` is held must return `HTTP 409 Conflict` rather than crashing Chrome's `SingletonLock` or creating parallel traffic from the user's IP.
- [x] EC-5: **Fail-closed real Chrome requirement & unsafe path deletion guard** — If real Google Chrome cannot launch when `BROWSER_CHANNEL=chrome`, fail closed with a clear error (do not silently fall back to bundled Chromium); `reset_browser_profile()` must raise `ValueError` if pointed at `/`, home root, repo root, `%LOCALAPPDATA%` root, or any path containing `Google\Chrome\User Data` or `Microsoft\Edge\User Data`.
- [x] EC-6: **Stop clicked while paused or awaiting confirmation** — `POST /api/tasks/{task_id}/stop` must release both `PauseController` futures and `confirm` futures immediately so the browser context closes cleanly without hanging tasks.

## Verification Tests (Required Before Checking Off)
- [x] TEST-1: Run `python test_stealth.py` in `backend/` — all unit tests pass (block signal matrix, invisible v3 badge exclusion, Windows `%LOCALAPPDATA%` profile path & unsafe-delete guard, `BROWSER_LOCK` contention, `PauseController` resume/skip/stop transitions, post-resume re-verification, and FastAPI `/pause`, `/resume`, `/stop`, `/api/profile/reset`, and single-`done` SSE translation).
- [x] TEST-2: Run live local-server Patchright integration tests inside `python test_stealth.py` in `backend/` — launches real Chrome via Patchright against a local `127.0.0.1` test server and proves: (a) `navigator.webdriver === false`, (b) a page `MutationObserver` trap records **zero** DOM attribute/node mutations during `perceive()`, (c) > 75 elements + `cursor: pointer` divs are extracted while covered modal targets are excluded, (d) `human_type` dispatches sequential keystrokes with non-zero delays, and (e) hitting a local `/ratelimit` `429` route triggers an immediate `auto_blocked` pause with **exactly 1** HTTP request (zero retries).
- [x] TEST-3: Run `npm run lint` in `frontend/` — exits with code `0` and zero ESLint errors or warnings.
- [x] TEST-4: Run `npm run build` in `frontend/` — Vite production build succeeds cleanly.

## Status
- Verified Live: [x]

---

## Detailed Implementation Blueprint (Step-by-Step Guide for Feature Agents)

Follow every instruction below **verbatim**. Do not invent extra abstractions, do not skip safety checks, and do not mark checkboxes `[x]` during implementation.

### Step 1: Repository Ignore & Environment Files

#### 1.1 Update `.gitignore`
Ensure `.gitignore` contains:
- `.env`
- `venv/`
- `__pycache__/`
- `node_modules/`
- `*.png`
- `.naviagent-chrome-profile/`

#### 1.2 Update `backend/requirements.txt`
Replace `playwright` with `patchright` so the exact 5 packages are:
- `fastapi`
- `uvicorn[standard]`
- `patchright`
- `google-genai`
- `python-dotenv`

*(Note: When running commands in `backend/`, ensure `patchright` is installed via `pip install -r requirements.txt` if missing in the local Python environment.)*

#### 1.3 Update `backend/.env.example`
Include all supported configuration keys with safe defaults:
- `GEMINI_API_KEY=your_key_here`
- `GEMINI_MODEL=gemini-3.5-flash`
- `GEMINI_MODELS=gemini-3.5-flash,gemini-3.5-flash-lite`
- `BROWSER_CHANNEL=chrome`
- `BROWSER_PROFILE_DIR=` *(blank by default so `get_profile_dir()` auto-selects `%LOCALAPPDATA%\NaviAgent\chrome-profile` on Windows or `~/.naviagent-chrome-profile` on macOS/Linux)*
- `OPEN_IN_DEFAULT_BROWSER=0`

---

### Step 2: Backend Core Engine (`backend/agent.py` & `backend/test_pw.py`)

#### 2.1 Windows Event Loop & Lazy Client Initialization
1. At the top of `backend/agent.py`, `backend/test_pw.py`, and `backend/test_stealth.py`, enforce Windows Proactor loop before asyncio runs:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
2. Import `async_playwright` from `patchright.async_api` (`HAS_PATCHRIGHT = True`, or `False` on `ImportError` — **never** import stock `playwright` as a silent fallback unless `os.getenv("ALLOW_UNSAFE_PLAYWRIGHT") == "1"`).
3. Initialize the Gemini `genai.Client` lazily inside `get_genai_client()` instead of at module import time so `import agent` works cleanly inside offline unit tests even when `GEMINI_API_KEY` is unset.

#### 2.2 Windows-First Quarantined Profile Management
1. Define module-level `BROWSER_LOCK = asyncio.Lock()` and `is_browser_busy() -> bool` returning `BROWSER_LOCK.locked()`.
2. Implement `default_profile_dir_for_platform(platform_name=None, env=None) -> str`:
   - Read `cfg = (env if env is not None else os.environ)`.
   - If `cfg.get("BROWSER_PROFILE_DIR", "").strip()` is non-empty, expand `%VARS%` and `~` (`os.path.expanduser(os.path.expandvars(...))`) and return `os.path.abspath(...)`.
   - Otherwise, if `(platform_name or sys.platform) == "win32"` and `cfg.get("LOCALAPPDATA")`:
     return `os.path.abspath(os.path.join(cfg["LOCALAPPDATA"], "NaviAgent", "chrome-profile"))`.
   - Otherwise, return `os.path.abspath(os.path.expanduser("~/.naviagent-chrome-profile"))`.
3. Implement `get_profile_dir() -> str` calling `default_profile_dir_for_platform()`.
4. Implement `validate_safe_profile_dir(target: str) -> str`:
   - Normalize `norm = os.path.abspath(os.path.expanduser(os.path.expandvars(target)))`.
   - Normalize lowercase slash-unified string `low = norm.lower().replace("\\", "/")`.
   - Raise `ValueError` if ANY of the following hold:
     - `len(norm) < 15`
     - `norm` equals `/`, `os.path.abspath(".")`, `os.path.abspath(os.path.expanduser("~"))`, or `os.path.abspath(os.getenv("LOCALAPPDATA", "") or "/")`
     - `"google/chrome/user data"` in `low` or `"microsoft/edge/user data"` in `low` (hard guard so personal browser profiles can NEVER be wiped even by misconfiguration).
     - `"profile"` not in `os.path.basename(low)` and `"naviagent"` not in `low`.
   - Return `norm`.
5. Implement `reset_browser_profile(profile_dir=None) -> str`:
   - If `BROWSER_LOCK.locked()`, raise `RuntimeError("Cannot reset browser profile while a task is active.")`.
   - Validate path via `target = validate_safe_profile_dir(profile_dir or get_profile_dir())`.
   - If `os.path.exists(target)`, remove with `shutil.rmtree(target)`.
   - Recreate with `os.makedirs(target, exist_ok=True)` and return `target`.

#### 2.3 Zero-DOM-Mutation `JS_EXTRACT` (Read-Only Coordinate Discovery)
Replace `JS_EXTRACT` with a **strictly read-only** JavaScript function that **never** calls `setAttribute` or `removeAttribute`:
1. Query standard interactive selectors:
   `a[href], button, input, textarea, select, summary, [role="button"], [role="link"], [role="option"], [role="tab"], [role="menuitem"], [role="checkbox"], [role="radio"], [role="combobox"], [contenteditable="true"]`
2. Also scan `div, span, li, td` (up to 450 total candidates) and append elements where `getComputedStyle(el).cursor === 'pointer'` and `el.children.length <= 2` (captures custom React flight date cells and airport autocomplete items).
3. Deduplicate via `Set`. For each element:
   - Skip if `rect.width < 6 || rect.height < 6` or completely outside viewport (`rect.bottom <= 0 || rect.right <= 0 || rect.top >= window.innerHeight || rect.left >= window.innerWidth`).
   - Skip if `visibility === 'hidden'`, `display === 'none'`, or `parseFloat(opacity) < 0.05`.
   - Compute viewport-clamped center `(cx, cy)`:
     `cx = Math.round(Math.max(2, Math.min(window.innerWidth - 2, rect.left + rect.width / 2)))`
     `cy = Math.round(Math.max(2, Math.min(window.innerHeight - 2, rect.top + rect.height / 2)))`
   - Run hit-target occlusion check:
     `const topEl = document.elementFromPoint(cx, cy);`
     `if (topEl && !el.contains(topEl) && !topEl.contains(el)) continue;`
     *(Excludes links hidden behind modals, sticky headers, or cookie walls.)*
   - Extract cleaned label text from `innerText || value || aria-label || placeholder || title || name` (collapsed whitespace, sliced to 75 chars). Skip non-form elements (`!['input', 'textarea', 'select'].includes(tag)`) that have empty label text.
   - Push `{ id, tag, type, role, href, text, x: cx, y: cy, w: Math.round(rect.width), h: Math.round(rect.height) }`.
   - Stop at **`id >= 120`** (doubled from 60 so heavy e-commerce headers cannot starve search results).
4. Also collect visible `<iframe>` metadata (`{ src, w, h }`) and `document.title`, returning `{ title, elements, iframes }`.

#### 2.4 Human Mouse, Keyboard & Pacing Physics
Use a dictionary `mouse_pos = {"x": 360.0, "y": 260.0}` per task run:
1. **`human_sleep(seconds, stop, pause_ctrl=None)`**:
   - Loops in `0.12s` slices until `seconds` elapses, returning early immediately if `stop.is_set()` or `(pause_ctrl and pause_ctrl.manual_pause)` becomes `True`.
2. **`human_move(page, mouse_pos, target_x, target_y, w=20, h=20)`**:
   - Adds bounded target jitter (`±min(8, max(1, w * 0.18))` on X, `±min(6, max(1, h * 0.18))` on Y).
   - Computes a quadratic Bezier curve from `(mouse_pos["x"], mouse_pos["y"])` to `(dest_x, dest_y)` using a randomized midpoint control offset (`±45px` X, `±35px` Y) over `random.randint(14, 24)` steps, calling `await page.mouse.move(px, py)` with `4–12ms` per step, then updating `mouse_pos["x"] = dest_x` and `mouse_pos["y"] = dest_y`.
3. **`human_click(page, mouse_pos, el)`**:
   - Calls `human_move`, waits `60–150ms`, calls `page.mouse.down()`, holds `40–100ms`, calls `page.mouse.up()`.
4. **`human_type(page, mouse_pos, el, text, press_enter=False)`**:
   - Calls `human_click` on `el`, waits `100–220ms`, presses `"Meta+A"` on `darwin` else `"Control+A"`, presses `"Backspace"`, waits `50–120ms`.
   - Iterates character-by-character over `str(text)` calling `await page.keyboard.type(ch)` with `85–190ms` delay after spaces and `40–105ms` delay after other characters.
   - If `press_enter` is truthy, waits `160–320ms` and presses `"Enter"`.
5. **`act(page, a, elements, mouse_pos, stop, pause_ctrl=None)`**:
   - Supports `"goto"`, `"click"` (by looking up `el` in `elements` matching `a["id"]`), `"type"`, `"scroll"` (with `"direction": "down" | "up"`, firing `3–5` wheel ticks of `130–190px` each), `"press"`, and `"wait"`.
   - Ends with `human_sleep(random.uniform(1.5, 3.2), stop, pause_ctrl)` so request pacing matches a single human user.

#### 2.5 Multi-Signal Zero-Retry Circuit Breaker & `PauseController`
1. Implement pure function `detect_block_from_signals(url, title, body_text, visible_iframes, nav_status=None, nav_headers=None) -> str | None`:
   - **Rule A (`429`):** If `nav_status == 429`, return a clear message explaining HTTP 429 rate limit was detected and frozen with zero retries.
   - **Rule B (`403` / `503`):** If `nav_status in (403, 503)` AND (`"challenge"` in `cf-mitigated` header OR `server`/`via` matches `cloudflare|akamai|cloudfront|datadome|imperva|incapsula|perimeterx` OR `len(body_text.strip()) < 400` OR `BLOCKED_TITLE_RE` matches `title`), return an HTTP challenge message.
   - **Rule C (Challenge Title):** Match `title` against `^just a moment|attention required|access denied|pardon our interruption|robot or human|security check|verify you are human|ddos-guard`.
   - **Rule D (Visible Challenge Iframes, Ignoring Invisible v3):** For each frame in `visible_iframes` where `w >= 40 and h >= 30` and `"size=invisible"` is NOT in `src.lower()`:
     - Trip immediately if `src` matches `challenges\.cloudflare\.com|turnstile|captcha-delivery\.com|datadome|arkoselabs\.com|funcaptcha|hcaptcha\.com|px-captcha|perimeterx|recaptcha/(api2|enterprise)/bframe`.
     - Trip on `recaptcha/(api2|enterprise)/anchor` only when `len(body_text.strip()) < 700` or `body_text` mentions verification/security/human.
   - **Rule E (Scoped Body Challenge Copy):** Match `body_text[:1800]` against `enter the characters you see|verify you are (a )?human|unusual traffic from your computer|automated access to this|press and hold to confirm|complete the security check|access to this page has been denied|sorry, you have been blocked|checking if the site connection is secure`. *(Do NOT match the bare single word `"captcha"` in long normal pages so `"Protected by reCAPTCHA"` footers never false-positive.)*
2. Implement `attach_nav_monitor(page, nav_state)`:
   - Listens to `page.on("response", ...)` for `resp.frame == page.main_frame and resp.request.resource_type == "document"`, storing `nav_state["status"]`, `nav_state["headers"]`, and `nav_state["url"]`.
3. Implement `PauseController`:
   - Attributes: `manual_pause = False`, `waiting = False`, `reason = ""`, `auto_blocked = False`, `_resume_fut = None`.
   - `request_pause(reason)` sets `manual_pause = True` and stores `reason`.
   - `resume(decision="resume")` clears `manual_pause` and resolves `_resume_fut` with `decision` (`"resume"`, `"skip_site"`, or `"stop"`).
   - `async wait_for_resume(emit, step, reason, auto_blocked=False, can_skip=False, url="")`: emits `{"type": "paused", "step": step, "reason": reason, "auto_blocked": auto_blocked, "can_skip": can_skip, "url": url}`, awaits `_resume_fut`, and in `finally` resets flags and emits `{"type": "resumed", "step": step}`.
4. Wire checkpoints inside `run_agent(task, emit, confirm, stop, pause_ctrl=None, max_steps=45)`:
   - Fail closed if `not HAS_PATCHRIGHT` (unless `ALLOW_UNSAFE_PLAYWRIGHT=1`).
   - Fail closed with an emitted `error` if `BROWSER_LOCK.locked()`, otherwise acquire `async with BROWSER_LOCK:`.
   - Launch `await p.chromium.launch_persistent_context(user_data_dir=profile_dir, channel=channel, headless=False, no_viewport=True)`. Reuse `context.pages[0]` if already open. If launch fails, fail closed with an emitted `error` (never downgrade silently to Chromium).
   - **Tuple unpacking note:** `plan = plan_sites(task)` returns `[(host, url), ...]`. Always unpack `start_url = plan[0]`, `pick_start_url` returns `plan_sites(task)[0]`, and `table, cheapest = build_comparison(saved)` (`build_comparison` returns `(table_str, cheapest_dict_or_None)`).
   - **Checkpoint 1 (Top of step loop):** If `pause_ctrl.manual_pause`, bring Chrome to front and `await pause_ctrl.wait_for_resume(...)`.
   - **Checkpoint 2 (Immediately after `perceive()`, BEFORE `decide()`):** Run `check_page_blocked(...)`. While blocked:
     - Do NOT retry, reload, click, or call Gemini.
     - Bring Chrome to front, emit `shield:` error log, and `await pause_ctrl.wait_for_resume(..., auto_blocked=True, can_skip=len(pending) > 0)`.
     - If decision is `"skip_site"` and `pending` is non-empty, mark `cur_host` in `skipped_hosts`, `human_sleep`, `page.goto(next_url)`, and `continue` to next step.
     - If decision is `"resume"`, clear `nav_state["status"] = None`, wait `1.0s`, re-run `perceive()`, emit updated screenshot, and re-run `check_page_blocked(...)`. Only exit the `while` loop once `check_page_blocked` returns `None`.
   - **Checkpoint 3 (Immediately after `decide()`, BEFORE `act()`):** If `pause_ctrl.manual_pause` was clicked while Gemini was thinking, discard the pending action, `await pause_ctrl.wait_for_resume(...)`, and `continue` to re-perceive from scratch.
   - **Quarantined Handoff:** Check `os.getenv("OPEN_IN_DEFAULT_BROWSER", "0") == "1"` (off by default). Keep the isolated NaviAgent Chrome window open in the foreground for up to 15 minutes (or until closed / stopped) without launching the user's personal browser.

---

### Step 3: FastAPI & SSE Contract (`backend/server.py`)

1. Store `"pause": PauseController()` inside `TASKS[task_id]` and pass `pause_ctrl=s["pause"]` to `run_agent(...)`.
2. In `POST /api/tasks`: if `is_browser_busy()`, raise `HTTPException(409, "Another browser session is already active. Stop or close it first.")`.
3. Update `GET /health` to return `{"status": "ok", "browser_busy": is_browser_busy(), "profile_dir": get_profile_dir()}`.
4. Fix `translate(ev)`:
   - On `t == "done"`, return **only** `[{"type": "done", "summary": str(ev.get("result", ""))}]` (eliminating duplicate summary output in `ResultPanel`).
   - Pass through `t == "paused"` (`type`, `step`, `reason`, `auto_blocked`, `can_skip`, `url`) and `t == "resumed"` (`type`, `step`).
5. Add endpoints:
   - `POST /api/tasks/{task_id}/pause`: Calls `s["pause"].request_pause(...)`. If `not s["pause"].waiting`, pushes `{"type": "pause_pending", "reason": "Pausing safely before the next browser action…"}` onto `s["queue"]`. Returns `{"ok": True}`.
   - `POST /api/tasks/{task_id}/resume`: Accepts JSON `{"action": "resume" | "skip_site"}` (default `"resume"`, raise `HTTP 400` otherwise). Calls `s["pause"].resume(body.action)`. Returns `{"ok": True}`.
   - `POST /api/profile/reset`: Calls `reset_browser_profile()`, returning `{"ok": True, "profile_dir": path}` or `HTTP 409` if `RuntimeError` (busy).
6. Update `POST /api/tasks/{task_id}/stop`: Call `s["stop"].set()`, `s["pause"].resume("stop")`, and resolve all pending `confirms` futures to `False`.

---

### Step 4: React Frontend Updates (`frontend/src/`)

1. **`frontend/src/api.js`**:
   - Export `pauseTask(taskId)`, `resumeTask(taskId, action = 'resume')`, and `resetProfile()`.
2. **`frontend/src/useTask.js`**:
   - Add `paused: null` (`null | { status: 'pending' | 'paused', step, reason, autoBlocked, canSkip, url }`) and `notice: null` to initial state.
   - Fix step-log overwriting bug: on `case 'step'`, append `{ ...ev, id: `${ev.step}-${state.steps.length}` }` instead of replacing existing steps with the same step number.
   - Handle `pause_pending`, `paused`, and `resumed` SSE events.
   - Expose `pause()`, `resume(action = 'resume')`, and `clearProfile()` functions.
3. **`frontend/src/components/Header.jsx`**:
   - Accept `{ online, running, onResetProfile }`. Render a `↺ Reset Profile` button (disabled when `!online || running`) with a `window.confirm(...)` dialog clarifying that only NaviAgent's isolated Chrome profile is reset and personal Chrome is untouched.
4. **`frontend/src/components/TaskForm.jsx`**:
   - Accept `{ running, paused, disabled, onRun, onPause, onResume, onStop }`.
   - When `running`: show `▶ Resume` if `paused?.status === 'paused'`, else `⏸ Pause / Take Over` (showing `⏳ Pausing…` disabled when `paused?.status === 'pending'`), alongside `■ Stop`.
5. **`frontend/src/components/PauseBanner.jsx` (New File)**:
   - Render nothing when `!paused`.
   - Render a prominent amber banner (`shield`) when `paused.autoBlocked` is true, or blue takeover banner (`takeover`) for manual pauses, explaining why the agent paused, reassuring that zero retries were sent, and providing `⏭ Skip Blocked Site` (when `paused.canSkip`), `▶ Resume Agent`, and `■ Stop` buttons.
6. **`frontend/src/components/ActionLog.jsx`**, **`frontend/src/App.jsx`**, and **`frontend/src/index.css`**:
   - Use `key={s.id ?? s.step}` in `ActionLog.jsx`.
   - Wire `Header`, `TaskForm`, `PauseBanner`, and `t.notice` banner in `App.jsx`.
   - Add clean styles for `.header-right`, `.form-actions`, `.btn.ok`, `.btn.warn`, `.banner.info`, and `.pause-banner` (`.shield` / `.takeover`) in `index.css`.

---

### Step 5: Foolproof Automated Test Suite (`backend/test_stealth.py`)

Create `backend/test_stealth.py` using Python's built-in `unittest` + `asyncio` (zero extra test runner dependencies required, runnable via `python test_stealth.py`) covering **both unit logic and real local Patchright Chrome integration**:

1. **`test_block_detector_matrix`**:
   - Verifies HTTP `429`, Cloudflare/Akamai `403`/`503`, `"Just a moment..."` title, Turnstile/DataDome visible iframes, and blocked body text all return non-empty reasons.
   - Verifies normal e-commerce HTML containing an invisible reCAPTCHA v3 iframe (`size=invisible`), tiny `1x1` iframe, and `"Protected by reCAPTCHA"` text returns `None`.
2. **`test_windows_profile_quarantine_and_guards`**:
   - Verifies `default_profile_dir_for_platform("win32", {"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"})` resolves to `C:\Users\Test\AppData\Local\NaviAgent\chrome-profile`.
   - Verifies `validate_safe_profile_dir` raises `ValueError` on `C:\Users\Test\AppData\Local\Google\Chrome\User Data`, `C:\Users\Test\AppData\Local\Microsoft\Edge\User Data`, `~`, `.`, and `/`.
   - Verifies `reset_browser_profile` deletes mock `Cookies` files inside a temp `naviagent-test-profile` dir and raises `RuntimeError` while `BROWSER_LOCK` is acquired.
3. **`test_pause_controller_and_api_routes`**:
   - Verifies `PauseController` transitions (`resume`, `skip_site`, `stop`).
   - Calls `server.py` handlers/translations directly to confirm single `done` event emission, `pause_pending` queueing, `HTTP 400` on invalid resume action, and `HTTP 409` when `BROWSER_LOCK` is held.
4. **`test_live_patchright_local_server_stealth_and_zero_retry`**:
   - Starts a local `127.0.0.1` HTTP server on an ephemeral port using `asyncio.start_server` with two routes:
     - `GET /shop`: Renders an HTML page containing a `MutationObserver` on `document.documentElement` (`attributes: true, childList: true, subtree: true`) that sets `window.__domTampered = true` if any attribute/node is mutated; 75 dummy header links; a modal covering a hidden button; a visible `<input id="q" placeholder="Search items">`; and a custom `<div style="cursor:pointer" onclick="window.__clicked=true">Apply Coupon</div>`.
     - `GET /ratelimit`: Increments `hit_count` and responds `HTTP/1.1 429 Too Many Requests` with body `"Rate limit exceeded"`.
   - Launches Patchright persistent Chrome (`channel="chrome"`, `headless=False`, `no_viewport=True`) in a temporary `naviagent-e2e-profile` directory and asserts:
     - `await page.evaluate("() => navigator.webdriver")` is `False`.
     - Calling `perceive(page)` on `/shop` returns `> 75` elements (proving the 120 cap prevents header starvation), includes `"Apply Coupon"` (`cursor: pointer`), excludes the modal-covered button (`elementFromPoint`), and leaves `await page.evaluate("() => window.__domTampered")` equal to `False` and `document.querySelectorAll('[data-navi-id]').length == 0`.
     - Calling `human_type` on `"Search items"` types the exact string with sequential key events, and `human_click` on `"Apply Coupon"` sets `window.__clicked === true`.
     - Running `run_agent` pointed at `http://127.0.0.1:<port>/ratelimit` trips the circuit breaker immediately, emits `paused` with `auto_blocked=True`, records `hit_count == 1` (**zero retries**), and exits cleanly when stopped.