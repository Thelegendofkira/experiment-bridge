import hashlib
import json
import os
from datetime import datetime, timezone

PLANNER_INIT_SYSTEM = """You are NaviAgent's Thinker (Planner).
Given a user task and the planned websites, produce a concise, high-level milestone plan BEFORE the browser acts.
Reply with ONE JSON object only:
{
  "hard_constraints": ["budget <= Rs 8000", "rating >= 4.7", "dates Dec 25-28"],
  "success_criteria": "One clear sentence defining when the entire task is truly complete.",
  "steps": [
    {"id": 1, "goal": "Search for the requested item on site 1", "done_when": "Search results for the query are visible"},
    {"id": 2, "goal": "Apply filters and save top 3 matching options with notes", "done_when": "3 matching options are saved"}
  ]
}

Rules:
- Write 2 to 6 outcome-level milestones ONLY.
- NEVER write micro-steps with button IDs, CSS selectors, or pixel coordinates (you haven't seen the DOM yet).
- Keep hard_constraints short (max 5 short items, <= 30 words total) covering exact numbers, dates, recipients, filters, or limits from the task.
- Every step MUST have an observable "done_when" condition visible on a webpage or in SAVED ITEMS."""

PLANNER_REPLAN_SYSTEM = """You are NaviAgent's Thinker (Re-Planner).
The fast Executor hit a loop, stall, or repeated error.
You receive: the immutable GOAL (goal.json), the current PLAN (plan.json), the failure/stall reason, recent history, and the live screenshot + INTERACTIVE ELEMENTS.

Reply with ONE JSON object only:
{
  "diagnosis": "1 sentence explaining why the Executor got stuck",
  "remaining_steps": [
    {"id": 1, "goal": "Updated active milestone", "done_when": "Observable completion condition"}
  ],
  "next_action": {"thought": "...", "action": "click", "id": 12, "step_done": false}
}

Rules:
- Rewrite ONLY the remaining (active + pending) milestones to get unstuck cleanly. Do not repeat already completed milestones.
- "next_action" MUST be a valid single browser action using an id from INTERACTIVE ELEMENTS (or goto/scroll/go_back/close_tab/press/save/ask_human/handoff/done).
- Do NOT repeat the exact failing action that caused the stall."""


def compute_dom_hash(url, elements, text):
    """Fast MD5 fingerprint of visible page state for stall/scroll-spin detection."""
    parts = [str(url or "")]
    for e in (elements or [])[:60]:
        parts.append(f'{e.get("tag")}|{e.get("label")}|{e.get("val")}|{e.get("text")}')
    parts.append(str(text or "")[:600])
    return hashlib.md5("\n".join(parts).encode("utf-8", errors="ignore")).hexdigest()


def compute_text_hash(text):
    return hashlib.md5(str(text or "")[:1200].encode("utf-8", errors="ignore")).hexdigest()


def build_fallback_plan(task, site_plan):
    """Deterministic milestone fallback if Step 0 Thinker LLM fails or times out."""
    steps = []
    for idx, (host, _url) in enumerate(site_plan or [("site", "")], 1):
        steps.append({
            "id": idx,
            "goal": f"Complete the requested search/actions on {host}",
            "done_when": f"Required items or action on {host} are completed",
        })
    steps.append({
        "id": len(steps) + 1,
        "goal": "Verify all requirements are met and summarize the final result",
        "done_when": "Final answer is ready to report via done",
    })
    return {
        "hard_constraints": [],
        "success_criteria": f"Fulfill user task: {str(task)[:140]}",
        "steps": steps,
    }


def _atomic_write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)


class PlannerStore:
    """Manages immutable goal.json and mutable, mtime-watched plan.json for a single task run."""

    def __init__(self, run_dir, max_task_replans=3, max_step_replans=1):
        self.run_dir = os.path.abspath(run_dir)
        self.goal_path = os.path.join(self.run_dir, "goal.json")
        self.plan_path = os.path.join(self.run_dir, "plan.json")
        self.max_task_replans = max_task_replans
        self.max_step_replans = max_step_replans
        self.goal = None
        self.plan = None
        self._last_plan_mtime = 0.0

    def write_goal(self, task, hard_constraints=None, success_criteria=""):
        """Write immutable goal.json once; never overwrite an existing goal file."""
        if os.path.exists(self.goal_path):
            with open(self.goal_path, "r", encoding="utf-8") as f:
                self.goal = json.load(f)
            return self.goal

        constraints = [str(c).strip() for c in (hard_constraints or []) if str(c).strip()][:5]
        self.goal = {
            "task": str(task),
            "hard_constraints": constraints,
            "success_criteria": str(success_criteria or task).strip(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "immutable": True,
        }
        _atomic_write_json(self.goal_path, self.goal)
        return self.goal

    def _normalize_steps(self, raw_steps):
        normalized = []
        for idx, st in enumerate(raw_steps or [], 1):
            if not isinstance(st, dict):
                continue
            status = str(st.get("status", "pending")).lower()
            if status not in ("done", "active", "pending"):
                status = "pending"
            normalized.append({
                "id": idx,
                "goal": str(st.get("goal") or f"Step {idx}").strip(),
                "done_when": str(st.get("done_when") or "Milestone goal is visibly satisfied").strip(),
                "status": status,
                "attempts": int(st.get("attempts", 0)),
                "replans": int(st.get("replans", 0)),
            })
        if not normalized:
            normalized.append({
                "id": 1,
                "goal": "Complete the user task",
                "done_when": "User task is finished",
                "status": "active",
                "attempts": 0,
                "replans": 0,
            })
        # Guarantee exactly one active step (first non-done step)
        active_assigned = False
        for st in normalized:
            if st["status"] == "done":
                continue
            if not active_assigned:
                st["status"] = "active"
                active_assigned = True
            else:
                st["status"] = "pending"
        return normalized

    def write_plan(self, steps, replan_count=0, version=1):
        self.plan = {
            "version": int(version),
            "replan_count": int(replan_count),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "steps": self._normalize_steps(steps),
        }
        _atomic_write_json(self.plan_path, self.plan)
        self._last_plan_mtime = os.path.getmtime(self.plan_path)
        return self.plan

    def sync_if_modified(self):
        """Hot-reload plan.json if another LLM or external script updated it (< 0.1 ms stat check)."""
        if not os.path.exists(self.plan_path):
            return False
        mtime = os.path.getmtime(self.plan_path)
        if mtime != self._last_plan_mtime:
            try:
                with open(self.plan_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                loaded["steps"] = self._normalize_steps(loaded.get("steps", []))
                self.plan = loaded
                self._last_plan_mtime = mtime
                return True
            except Exception:
                return False
        return False

    def get_active_step(self):
        self.sync_if_modified()
        if not self.plan:
            return None
        for st in self.plan["steps"]:
            if st["status"] == "active":
                return st
        return None

    def get_next_pending_step(self):
        if not self.plan:
            return None
        for st in self.plan["steps"]:
            if st["status"] == "pending":
                return st
        return None

    def has_pending_steps(self):
        return self.get_next_pending_step() is not None

    def increment_active_attempts(self):
        st = self.get_active_step()
        if not st:
            return 0
        st["attempts"] += 1
        _atomic_write_json(self.plan_path, self.plan)
        self._last_plan_mtime = os.path.getmtime(self.plan_path)
        return st["attempts"]

    def advance_active_step(self):
        """Mark active milestone done and activate the next pending milestone.
        Returns (advanced_to_step_or_None, all_done_bool)."""
        self.sync_if_modified()
        if not self.plan:
            return None, True
        active = self.get_active_step()
        if active:
            active["status"] = "done"
        nxt = self.get_next_pending_step()
        if nxt:
            nxt["status"] = "active"
            self.plan["updated_at"] = datetime.now(timezone.utc).isoformat()
            _atomic_write_json(self.plan_path, self.plan)
            self._last_plan_mtime = os.path.getmtime(self.plan_path)
            return nxt, False
        self.plan["updated_at"] = datetime.now(timezone.utc).isoformat()
        _atomic_write_json(self.plan_path, self.plan)
        self._last_plan_mtime = os.path.getmtime(self.plan_path)
        return None, True

    def can_replan(self):
        """Enforce hard cap: max_task_replans per task AND max_step_replans on the active milestone."""
        self.sync_if_modified()
        if not self.plan:
            return False
        if int(self.plan.get("replan_count", 0)) >= self.max_task_replans:
            return False
        active = self.get_active_step()
        if active and int(active.get("replans", 0)) >= self.max_step_replans:
            return False
        return True

    def apply_replan(self, new_remaining_steps):
        """Preserve completed milestones, replace remaining milestones, and bump replan counters."""
        self.sync_if_modified()
        done_steps = [st for st in (self.plan or {}).get("steps", []) if st.get("status") == "done"]
        active = self.get_active_step()
        prev_step_replans = int(active.get("replans", 0)) if active else 0

        merged = list(done_steps)
        for idx, raw in enumerate(new_remaining_steps or []):
            if not isinstance(raw, dict):
                continue
            merged.append({
                "goal": str(raw.get("goal") or "Continue task").strip(),
                "done_when": str(raw.get("done_when") or "Milestone completed").strip(),
                "status": "active" if idx == 0 else "pending",
                "attempts": 0,
                "replans": prev_step_replans + 1 if idx == 0 else 0,
            })

        if len(merged) == len(done_steps):
            # Thinker returned empty list -> keep a single clean wrap-up milestone
            merged.append({
                "goal": "Finish remaining task requirements and report final result",
                "done_when": "Task result is ready",
                "status": "active",
                "attempts": 0,
                "replans": prev_step_replans + 1,
            })

        new_replan_count = int((self.plan or {}).get("replan_count", 0)) + 1
        new_version = int((self.plan or {}).get("version", 1)) + 1
        return self.write_plan(merged, replan_count=new_replan_count, version=new_version)

    def get_executor_context(self):
        """Build narrow context for the fast Executor: ONLY active milestone + pinned hard_constraints + 1-line next preview."""
        self.sync_if_modified()
        active = self.get_active_step()
        nxt = self.get_next_pending_step()
        steps = (self.plan or {}).get("steps", [])
        done_count = sum(1 for s in steps if s["status"] == "done")
        constraints = (self.goal or {}).get("hard_constraints", [])

        lines = []
        if constraints:
            lines.append("HARD CONSTRAINTS: " + " | ".join(constraints))
        if active:
            lines.append(
                f"ACTIVE STEP ({done_count + 1} of {len(steps)}): {active['goal']}\n"
                f"DONE WHEN: {active['done_when']} (set \"step_done\": true on your action once satisfied)"
            )
        else:
            lines.append("ACTIVE STEP: All milestones complete — return final answer with \"action\": \"done\".")

        if nxt:
            lines.append(f"NEXT STEP PREVIEW (do not execute yet): {nxt['goal']}")
        else:
            lines.append("NEXT STEP PREVIEW: None (final milestone)")

        return "\n".join(lines)


class StallMonitor:
    """State-aware loop & stall monitor with 6 exact thresholds before waking the Thinker."""

    def __init__(
        self,
        max_same_repeat=2,
        max_scrolls=5,
        max_unchanged_scrolls=2,
        max_waits=3,
        max_steps_per_milestone=8,
        max_consecutive_errors=2,
    ):
        self.max_same_repeat = max_same_repeat
        self.max_scrolls = max_scrolls
        self.max_unchanged_scrolls = max_unchanged_scrolls
        self.max_waits = max_waits
        self.max_steps_per_milestone = max_steps_per_milestone
        self.max_consecutive_errors = max_consecutive_errors
        self.reset_milestone()

    def reset_milestone(self):
        self.sigs = []
        self.dom_hashes = []
        self.text_hashes = []
        self.scroll_streak = 0
        self.unchanged_scroll_streak = 0
        self.wait_streak = 0
        self.milestone_steps = 0
        self.error_streak = 0

    def _signature(self, action_obj, elements, url_host):
        act_type = str(action_obj.get("action", ""))
        el_id = action_obj.get("id")
        target = ""
        if el_id is not None:
            el = next((e for e in (elements or []) if e["id"] == el_id), None)
            if el:
                target = f'{el.get("tag")}:{el.get("label") or el.get("text", "")[:30]}'
            else:
                target = f"id:{el_id}"
        elif act_type == "goto":
            target = str(action_obj.get("url", ""))
        elif act_type in ("scroll", "scroll_up"):
            target = str(action_obj.get("direction", "down"))
        elif act_type == "press":
            target = str(action_obj.get("key", ""))
        return (act_type, target, url_host)

    def record_error(self, err_msg):
        self.error_streak += 1
        if self.error_streak >= self.max_consecutive_errors:
            return f"ACTION_ERRORS ({self.error_streak} consecutive): {str(err_msg)[:90]}"
        return None

    def record_step(self, action_obj, elements, url_host, dom_hash, text_hash):
        """Record an executed step and return a stall reason string if any threshold is breached, else None."""
        self.error_streak = 0
        self.milestone_steps += 1
        act_type = str(action_obj.get("action", ""))

        if act_type in ("save", "extract", "ask_human", "done", "handoff"):
            self.scroll_streak = 0
            self.unchanged_scroll_streak = 0
            self.wait_streak = 0
            return None

        prev_dom = self.dom_hashes[-1] if self.dom_hashes else None
        prev_txt = self.text_hashes[-1] if self.text_hashes else None
        sig = self._signature(action_obj, elements, url_host)

        self.sigs.append(sig)
        self.dom_hashes.append(dom_hash)
        self.text_hashes.append(text_hash)
        if len(self.sigs) > 10:
            self.sigs.pop(0)
            self.dom_hashes.pop(0)
            self.text_hashes.pop(0)

        # 1. Scroll spin check (5 consecutive scrolls OR 2 scrolls with unchanged text)
        if act_type in ("scroll", "scroll_up"):
            self.scroll_streak += 1
            if prev_txt is not None and text_hash == prev_txt:
                self.unchanged_scroll_streak += 1
            else:
                self.unchanged_scroll_streak = 0
            self.wait_streak = 0
            if self.unchanged_scroll_streak >= self.max_unchanged_scrolls:
                return f"SCROLL_SPIN: Scrolled {self.unchanged_scroll_streak + 1}x with no new page text."
            if self.scroll_streak >= self.max_scrolls:
                return f"SCROLL_SPIN: Scrolled {self.scroll_streak} times consecutively without finding target."
        else:
            self.scroll_streak = 0
            self.unchanged_scroll_streak = 0

        # 2. Wait spin check (3 consecutive waits)
        if act_type == "wait":
            self.wait_streak += 1
            if self.wait_streak >= self.max_waits:
                return f"WAIT_SPIN: Waited {self.wait_streak} consecutive turns with no progress."
        else:
            self.wait_streak = 0

        # 3. Same-action repeat (A -> A with unchanged DOM)
        if act_type not in ("scroll", "scroll_up", "wait") and len(self.sigs) >= self.max_same_repeat:
            tail = self.sigs[-self.max_same_repeat:]
            if all(s == tail[0] for s in tail) and prev_dom is not None and dom_hash == prev_dom:
                return f"REPEAT_LOOP: Repeated {sig[0]}({sig}) {self.max_same_repeat}x with unchanged DOM."

        # 4. Alternating 2-step cycle (A -> B -> A -> B)
        if len(self.sigs) >= 4 and self.sigs[-4:-2] == self.sigs[-2:] and self.sigs[-1] != self.sigs[-2]:
            act_a, target_a, _ha = self.sigs[-2]
            act_b, target_b, _hb = self.sigs[-1]
            return f"ALTERNATING_CYCLE: Alternating {act_a}({target_a}) <-> {act_b}({target_b}) without progress."

        # 5. Aimless milestone drift (8 steps on same milestone without advancing)
        if self.milestone_steps >= self.max_steps_per_milestone:
            return f"MILESTONE_DRIFT: Spent {self.milestone_steps} steps on the active milestone without completing it."

        return None