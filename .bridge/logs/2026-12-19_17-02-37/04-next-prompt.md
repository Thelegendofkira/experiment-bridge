<execution_report run_id="2026-12-19_17-02-37" repo_name="NaviAgent" repo_id="f91ab76f" rolled_back="true">
  <rollback_notice>
    One or more file operations failed. ALL file changes from this turn were atomically rolled back and all terminal commands were skipped.
    Reverted items:
    - REMOVED (was created): plans/02-speed-multitab-and-recovery.md
    - RESTORED: description.md
    - RESTORED: backend/.env.example
    - RESTORED: backend/agent.py
    - RESTORED: backend/test_stealth.py
    Please inspect the errors below and send a corrected patch.
  </rollback_notice>

  <applied_files>
    - CREATED -> ROLLED BACK: plans/02-speed-multitab-and-recovery.md
    - PATCHED -> ROLLED BACK: description.md
    - UPDATED -> ROLLED BACK: backend/.env.example
    - UPDATED -> ROLLED BACK: backend/agent.py
    - FAILED (Patch block #1 failed: SEARCH snippet not found in file.): backend/server.py
    - UPDATED -> ROLLED BACK: backend/test_stealth.py
  </applied_files>

  <command_results>
    <command cmd="python test_stealth.py" cwd="backend" status="skipped" exit_code="skipped" duration_ms="0">
      (skipped because file changes failed and were rolled back)
    </command>

    <command cmd="npm run lint" cwd="frontend" status="skipped" exit_code="skipped" duration_ms="0">
      (skipped because file changes failed and were rolled back)
    </command>

    <command cmd="npm run build" cwd="frontend" status="skipped" exit_code="skipped" duration_ms="0">
      (skipped because file changes failed and were rolled back)
    </command>
  </command_results>

  <requested_files>
    <file path="backend/server.py" lines="223">
import asyncio
import json
import sys
import uuid

# Playwright / Patchright needs ProactorEventLoop on Windows
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from agent import (
    PauseController,
    get_profile_dir,
    is_browser_busy,
    reset_browser_profile,
    run_agent,
)

app = FastAPI(title="NaviAgent API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

TASKS = {}  # task_id -> {"queue", "stop", "pause", "confirms", "runner"}


class TaskIn(BaseModel):
    task: str


class ConfirmIn(BaseModel):
    confirm_id: str
    approved: bool


class ResumeIn(BaseModel):
    action: str = "resume"


def translate(ev):
    """Convert agent.py events into the SSE frontend contract."""
    t = ev.get("type")
    if t == "screenshot":
        return [{"type": "screenshot", "step": ev["step"], "image": ev["image"]}]
    if t == "log":
        level = ev.get("level")
        if level == "data":
            return [{"type": "result", "data": ev.get("message")}]
        action, _, detail = str(ev.get("message", "")).partition(": ")
        return [{
            "type": "step",
            "step": ev.get("step"),
            "action": action,
            "detail": detail or action,
            "status": "failed" if level == "error" else "success",
        }]
    if t == "paused":
        return [{
            "type": "paused",
            "step": ev.get("step"),
            "reason": ev.get("reason", "Paused for human takeover."),
            "auto_blocked": bool(ev.get("auto_blocked")),
            "can_skip": bool(ev.get("can_skip")),
            "url": ev.get("url", ""),
        }]
    if t == "resumed":
        return [{"type": "resumed", "step": ev.get("step")}]
    if t == "done":
        return [{"type": "done", "summary": str(ev.get("result", ""))}]
    if t == "stopped":
        return [{"type": "done", "summary": "Stopped by user."}]
    if t == "error":
        return [{"type": "error", "message": ev.get("message", "Unknown error")}]
    return []


async def run_task(task_id, text):
    s = TASKS[task_id]
    q = s["queue"]

    async def emit(ev):
        for out in translate(ev):
            await q.put(out)

    async def confirm(question):
        cid = uuid.uuid4().hex[:8]
        fut = asyncio.get_running_loop().create_future()
        s["confirms"][cid] = fut
        await q.put({"type": "confirm_required", "confirm_id": cid, "message": question})
        try:
            return await fut
        finally:
            s["confirms"].pop(cid, None)

    try:
        await run_agent(text, emit, confirm, s["stop"], pause_ctrl=s["pause"])
    except Exception as e:
        await q.put({"type": "error", "message": f"Agent crashed: {e}"})
    finally:
        await q.put(None)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "browser_busy": is_browser_busy(),
        "profile_dir": get_profile_dir(),
    }


@app.post("/api/tasks")
async def create_task(body: TaskIn):
    if not body.task.strip():
        raise HTTPException(400, "Task is empty")
    if is_browser_busy():
        raise HTTPException(
            409,
            "Another browser session is still active (running or in handoff). Stop or close it first.",
        )
    task_id = uuid.uuid4().hex[:12]
    TASKS[task_id] = {
        "queue": asyncio.Queue(),
        "stop": asyncio.Event(),
        "pause": PauseController(),
        "confirms": {},
        "runner": None,
    }
    TASKS[task_id]["runner"] = asyncio.create_task(run_task(task_id, body.task))
    return {"task_id": task_id}


@app.get("/api/tasks/{task_id}/events")
async def events(task_id: str):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")

    async def stream():
        while True:
            try:
                ev = await asyncio.wait_for(s["queue"].get(), timeout=15)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            if ev is None:
                break
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/tasks/{task_id}/pause")
async def pause_task(task_id: str):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")
    reason = "Paused by you. Interact freely with the open Chrome window, then click Resume."
    s["pause"].request_pause(reason)
    if not s["pause"].waiting:
        await s["queue"].put({
            "type": "pause_pending",
            "reason": "Pausing safely before the next browser action…",
        })
    return {"ok": True}


@app.post("/api/tasks/{task_id}/resume")
async def resume_task(task_id: str, body: ResumeIn):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")
    if body.action not in ("resume", "skip_site"):
        raise HTTPException(400, "Invalid resume action")
    s["pause"].resume(body.action)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/confirm")
async def confirm_task(task_id: str, body: ConfirmIn):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")
    fut = s["confirms"].get(body.confirm_id)
    if not fut or fut.done():
        raise HTTPException(404, "Confirmation not found")
    fut.set_result(body.approved)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/stop")
async def stop_task(task_id: str):
    s = TASKS.get(task_id)
    if not s:
        raise HTTPException(404, "Task not found")
    s["stop"].set()
    s["pause"].resume("stop")
    for fut in s["confirms"].values():
        if not fut.done():
            fut.set_result(False)
    return {"ok": True}


@app.post("/api/profile/reset")
async def reset_profile():
    try:
        path = reset_browser_profile()
        return {"ok": True, "profile_dir": path}
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise HTTPException(500, f"Could not reset profile: {e}")
    </file>
  </requested_files>
</execution_report>
