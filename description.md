# NaviAgent — Living Vision, Security Architecture & Roadmap

## 1. Vision & Core Purpose
**NaviAgent** is a single-user, local desktop AI browser assistant powered by Gemini Vision. A user describes a web task in plain English—such as comparing product prices across e-commerce sites, researching flights and preparing bookings, or navigating multi-step web workflows—and NaviAgent drives a real, visible Google Chrome window on the user's machine while streaming live screenshots, action logs, and human-in-the-loop controls to a React dashboard.

Its primary engineering constraint is **maximum website compatibility with near-zero risk of account flags or home-IP bans**, ensuring the user's personal daily browser is never affected.

## 2. Target Platform & Security Posture (Windows-First + Cross-Platform Fallback)
NaviAgent is architected **Windows-first** (`win32`) with clean cross-platform support for macOS/Linux:
- **Why Windows-First Maximizes Stealth & Security:**
  1. **Crowd-Blended Browser Fingerprint:** Desktop Google Chrome on Windows 10/11 represents the largest real consumer traffic segment globally and on Indian e-commerce/airline WAFs (Cloudflare, Akamai, DataDome), yielding the lowest TLS/JA4, HTTP/2, and Direct3D11/ANGLE anomaly scores compared to Linux/headless browsers.
  2. **Windows `%LOCALAPPDATA%` Quarantine:** On Windows, NaviAgent stores its persistent Chrome profile at `%LOCALAPPDATA%\NaviAgent\chrome-profile` (falling back to `~/.naviagent-chrome-profile` on macOS/Linux). `%LOCALAPPDATA%` enforces per-user Windows NTFS ACLs, is **never synced to OneDrive** (avoiding SQLite `Cookies`/`SingletonLock` corruption and cloud leakage), and is 100% isolated from personal Chrome (`%LOCALAPPDATA%\Google\Chrome\User Data`).
  3. **Fail-Closed Real Chrome:** Defaults to `BROWSER_CHANNEL=chrome` via **Patchright** (which patches Playwright's `Runtime.enable` CDP leak and `navigator.webdriver`). If real Google Chrome cannot launch, NaviAgent **fails closed** with an actionable error instead of silently downgrading to bundled testing Chromium.
  4. **Consistent Windows Async Subprocess Handling:** Enforces `asyncio.WindowsProactorEventLoopPolicy()` across `server.py`, `agent.py` CLI, and test runners on `win32`.

## 3. Hard Non-Goals (Explicit Exclusions)
Feature agents MUST NEVER implement any of the following:
- **No automated CAPTCHA bypassing or 3rd-party solver APIs:** All CAPTCHAs/security checks must freeze immediately and defer to the human in the visible Chrome window.
- **No automated entry of secrets or payment credentials:** The agent must never type passwords, credit/debit card numbers, CVV/CVC, expiry dates, PINs, UPI IDs, or OTPs.
- **No headless background scraping or parallel multi-tab blitzing:** Always run single-session (`BROWSER_LOCK`), visible (`headless=False`, `no_viewport=True`), human-paced browsing.
- **No remote/cloud/Docker multi-tenant hosting:** Strictly a local desktop single-user tool running on residential/office network IPs alongside the user.
- **No touching the user's personal browser:** Never read/write personal Chrome `User Data`, and default `OPEN_IN_DEFAULT_BROWSER=0` so handoffs stay inside the quarantined NaviAgent Chrome window.

## 4. Architecture Overview

### Backend (`backend/`)
- **Runtime:** Python 3.10+, FastAPI, Uvicorn, Server-Sent Events (SSE), `patchright`, `google-genai`, `python-dotenv`.
- **`agent.py`:**
  - Site planner (`plan_sites`) for multi-site product comparisons, Google Flights, and general search.
  - Quarantined persistent Chrome launcher (`launch_persistent_context`) guarded by single-session `BROWSER_LOCK` and `reset_browser_profile()`.
  - Read-only `JS_EXTRACT` computing viewport `(x, y, w, h)` coordinates in memory (zero `data-navi-id` DOM mutations) for up to 120 uncovered (`elementFromPoint`) interactive elements.
  - Human physics engine: quadratic Bezier mouse trajectories with micro-jitter, sequential keystroke delays, stepped wheel scrolling (`up`/`down`), and `1.5s–3.2s` randomized pacing.
  - Multi-signal Zero-Retry Circuit Breaker (`detect_block_from_signals` + `check_page_blocked`) monitoring HTTP `429`/`403`/`503` responses, visible challenge iframes, challenge page titles, and block text, wired into `PauseController`.
- **`server.py`:**
  - REST + SSE endpoints: `GET /health`, `POST /api/tasks`, `GET /api/tasks/{task_id}/events`, `POST /api/tasks/{task_id}/pause`, `POST /api/tasks/{task_id}/resume`, `POST /api/tasks/{task_id}/confirm`, `POST /api/tasks/{task_id}/stop`, and `POST /api/profile/reset`.

### Frontend (`frontend/`)
- **Runtime:** React 19, Vite, plain CSS dark UI.
- **Components:** `Header.jsx` (health status + 1-click **Reset Profile**), `TaskForm.jsx` (Run / Pause / Resume / Stop), `PauseBanner.jsx` (Circuit Breaker & Manual Takeover banner with **Resume Agent** and **Skip Blocked Site**), `ActionLog.jsx`, `ScreenshotViewer.jsx`, `ConfirmModal.jsx`, and `ResultPanel.jsx`.

## 5. Current State & Living Roadmap
- **Completed — Plan 01 (`plans/01-stealth-and-human-control.md`):** Verified live on Windows. Patchright + fail-closed real Google Chrome persistent quarantined profile (`%LOCALAPPDATA%\NaviAgent\chrome-profile`), zero-DOM-mutation perception & `caret="initial"` screenshots, Bezier human mouse/typing/scroll physics, multi-signal Zero-Retry Circuit Breaker, manual/auto Pause & Resume UI, 1-click Reset Profile, and passing unit + live local-server Patchright verification suite (`test_stealth.py`, `npm run lint`, `npm run build`).
- **Completed — Plan 02 (`plans/02-speed-multitab-and-recovery.md`):** Verified live on Windows. JPEG perception compression, double-sleep removal, batch `save` with `notes` & snapshot caching, `close_tab`/`go_back`, Open Shadow DOM + rich form (`label`/`val` + `contenteditable`) extraction, cycle-aware Python stuck-loop escalation (`gemini-3.1-flash-lite` -> `gemini-helium`), and Local Qwen 14B backup with auto-tag discovery.
- **Active Milestone — Plan 03 (`plans/03-planner-execution-harness.md`):** Thinker -> Executor -> Re-Planner harness on `planner-execution` branch with immutable `goal.json`, mutable `mtime`-watched `plan.json`, parallel Step 0 planning, narrow active-step Executor context, inline `step_done`, DOM-hash `StallMonitor`, and capped Thinking Mode re-planning.