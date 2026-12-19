import asyncio
import json
import os
import sys
import tempfile
import time
import unittest

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import agent
from planner import PlannerStore, StallMonitor, compute_dom_hash, compute_text_hash


class PlannerExecutionHarnessTests(unittest.TestCase):
    def test_goal_immutability_narrow_executor_context_and_external_edit_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlannerStore(tmp)
            g1 = store.write_goal(
                "Find Goa stay under 8000 with pool",
                hard_constraints=["budget <= 8000", "pool required", "rating >= 4.7"],
                success_criteria="Top 3 matching stays saved and compared",
            )
            # Second write_goal call MUST NOT overwrite immutable goal.json
            g2 = store.write_goal("Tampered task", hard_constraints=["none"])
            self.assertEqual(g1["task"], g2["task"])
            self.assertEqual(g2["hard_constraints"], ["budget <= 8000", "pool required", "rating >= 4.7"])

            store.write_plan([
                {"id": 1, "goal": "Search Goa stays", "done_when": "Results visible"},
                {"id": 2, "goal": "Apply pool and price filters", "done_when": "Filtered list visible"},
                {"id": 3, "goal": "Save top 3 stays and summarize", "done_when": "3 stays saved"},
            ])

            # Narrow Executor context: shows ONLY Step 1 + hard constraints + Step 2 preview; hides Step 3
            ctx = store.get_executor_context()
            self.assertIn("budget <= 8000", ctx)
            self.assertIn("Search Goa stays", ctx)
            self.assertIn("Apply pool and price filters", ctx)
            self.assertNotIn("Save top 3 stays", ctx)
            self.assertTrue(store.has_pending_steps())

            # Simulate an external LLM editing plan.json on disk
            time.sleep(0.02)
            with open(store.plan_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            raw["steps"][0]["goal"] = "Search North Goa villas externally updated"
            with open(store.plan_path, "w", encoding="utf-8") as f:
                json.dump(raw, f)
            os.utime(store.plan_path, (time.time() + 2, time.time() + 2))

            self.assertTrue(store.sync_if_modified())
            self.assertEqual(store.get_active_step()["goal"], "Search North Goa villas externally updated")

            # Advance through all 3 steps cleanly
            nxt, done = store.advance_active_step()
            self.assertFalse(done)
            self.assertEqual(nxt["goal"], "Apply pool and price filters")
            nxt2, done2 = store.advance_active_step()
            self.assertFalse(done2)
            self.assertEqual(nxt2["goal"], "Save top 3 stays and summarize")
            self.assertFalse(store.has_pending_steps())
            nxt3, done3 = store.advance_active_step()
            self.assertIsNone(nxt3)
            self.assertTrue(done3)

    def test_replan_caps_per_milestone_and_per_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PlannerStore(tmp, max_task_replans=3, max_step_replans=1)
            store.write_goal("Complex form task")
            store.write_plan([
                {"id": 1, "goal": "Step 1", "done_when": "D1"},
                {"id": 2, "goal": "Step 2", "done_when": "D2"},
                {"id": 3, "goal": "Step 3", "done_when": "D3"},
                {"id": 4, "goal": "Step 4", "done_when": "D4"},
            ])

            # Step 1 allows 1 replan, then blocks a 2nd replan on the same milestone
            self.assertTrue(store.can_replan())
            store.apply_replan([
                {"goal": "Step 1 revised", "done_when": "D1"},
                {"goal": "Step 2", "done_when": "D2"},
                {"goal": "Step 3", "done_when": "D3"},
                {"goal": "Step 4", "done_when": "D4"},
            ])
            self.assertFalse(store.can_replan())

            # Advance to Step 2 -> replan allowed again (task replan #2)
            store.advance_active_step()
            self.assertTrue(store.can_replan())
            store.apply_replan([
                {"goal": "Step 2 revised", "done_when": "D2"},
                {"goal": "Step 3", "done_when": "D3"},
                {"goal": "Step 4", "done_when": "D4"},
            ])

            # Advance to Step 3 -> replan allowed (task replan #3)
            store.advance_active_step()
            self.assertTrue(store.can_replan())
            store.apply_replan([
                {"goal": "Step 3 revised", "done_when": "D3"},
                {"goal": "Step 4", "done_when": "D4"},
            ])

            # Advance to Step 4 -> task cap (3/3) reached, MUST NOT allow a 4th replan
            store.advance_active_step()
            self.assertFalse(store.can_replan())

    def test_all_six_stall_monitor_thresholds(self):
        els = [
            {"id": 1, "tag": "button", "label": "Send", "val": "", "text": "Send"},
            {"id": 2, "tag": "button", "label": "OK", "val": "", "text": "OK"},
        ]
        dom_a = compute_dom_hash("https://example.com", els, "Page A")
        dom_b = compute_dom_hash("https://example.com", els, "Page B")
        txt_a = compute_text_hash("Page A")
        txt_b = compute_text_hash("Page B")

        # 1. A -> A with CHANGED DOM is allowed; with UNCHANGED DOM trips on 2nd repeat
        sm = StallMonitor()
        self.assertIsNone(sm.record_step({"action": "click", "id": 1}, els, "example.com", dom_a, txt_a))
        self.assertIsNone(sm.record_step({"action": "click", "id": 1}, els, "example.com", dom_b, txt_b))
        reason = sm.record_step({"action": "click", "id": 1}, els, "example.com", dom_b, txt_b)
        self.assertIsNotNone(reason)
        self.assertIn("REPEAT_LOOP", reason)

        # 2. A -> B -> A -> B alternating cycle trips on 4th step
        sm.reset_milestone()
        self.assertIsNone(sm.record_step({"action": "click", "id": 1}, els, "example.com", dom_a, txt_a))
        self.assertIsNone(sm.record_step({"action": "click", "id": 2}, els, "example.com", dom_b, txt_b))
        self.assertIsNone(sm.record_step({"action": "click", "id": 1}, els, "example.com", dom_a, txt_a))
        cycle = sm.record_step({"action": "click", "id": 2}, els, "example.com", dom_b, txt_b)
        self.assertIsNotNone(cycle)
        self.assertIn("ALTERNATING_CYCLE", cycle)

        # 3a. Scroll spin: 2 unchanged scrolls trip immediately
        sm.reset_milestone()
        self.assertIsNone(sm.record_step({"action": "scroll", "direction": "down"}, els, "example.com", dom_a, txt_a))
        self.assertIsNone(sm.record_step({"action": "scroll", "direction": "down"}, els, "example.com", dom_a, txt_a))
        scroll_r = sm.record_step({"action": "scroll", "direction": "down"}, els, "example.com", dom_a, txt_a)
        self.assertIn("SCROLL_SPIN", scroll_r)

        # 3b. Scroll spin: 5 consecutive scrolls even with changing text trips at 5
        sm.reset_milestone()
        for i in range(4):
            self.assertIsNone(
                sm.record_step({"action": "scroll", "direction": "down"}, els, "example.com", f"d{i}", f"t{i}")
            )
        scroll5 = sm.record_step({"action": "scroll", "direction": "down"}, els, "example.com", "d5", "t5")
        self.assertIn("SCROLL_SPIN", scroll5)

        # 4. Wait spin: 3 consecutive waits
        sm.reset_milestone()
        self.assertIsNone(sm.record_step({"action": "wait"}, els, "example.com", dom_a, txt_a))
        self.assertIsNone(sm.record_step({"action": "wait"}, els, "example.com", dom_a, txt_a))
        wait3 = sm.record_step({"action": "wait"}, els, "example.com", dom_a, txt_a)
        self.assertIn("WAIT_SPIN", wait3)

        # 5. Aimless milestone drift: 8 distinct non-repeating steps on 1 milestone
        sm.reset_milestone()
        for i in range(7):
            self.assertIsNone(
                sm.record_step({"action": "click", "id": 100 + i}, els, "example.com", f"dom{i}", f"txt{i}")
            )
        drift = sm.record_step({"action": "click", "id": 107}, els, "example.com", "dom7", "txt7")
        self.assertIn("MILESTONE_DRIFT", drift)

        # 6. Action exceptions: 2 consecutive errors
        sm.reset_milestone()
        self.assertIsNone(sm.record_error("Element 99 not visible"))
        err2 = sm.record_error("Element 98 not visible")
        self.assertIn("ACTION_ERRORS", err2)

    def test_thinker_ollama_qwen_preserves_think_tokens(self):
        """Verify Thinker calls omit Ollama 'format: json' so Qwen3 can emit <think>...</think> before JSON."""
        async def run_mock():
            captured_payloads = []

            async def handle_ollama(reader, writer):
                try:
                    req_line = await asyncio.wait_for(reader.readline(), timeout=5)
                    content_len = 0
                    while True:
                        hdr = await asyncio.wait_for(reader.readline(), timeout=5)
                        if hdr in (b"\r\n", b"\n", b""):
                            break
                        low_h = hdr.decode("utf-8", errors="ignore").lower()
                        if low_h.startswith("content-length:"):
                            _k, v = low_h.split(":", 1)
                            content_len = int(v.strip())
                    body_raw = await reader.readexactly(content_len) if content_len else b""
                    req_json = json.loads(body_raw.decode("utf-8"))
                    captured_payloads.append(req_json)
                    reply = {
                        "message": {
                            "content": (
                                "<think>User wants 2 milestones with budget constraint.</think>\n"
                                '{"hard_constraints": ["under 5000"], "success_criteria": "Done", '
                                '"steps": [{"id": 1, "goal": "Search item", "done_when": "Results shown"}]}'
                            )
                        }
                    }
                    payload = json.dumps(reply).encode()
                    resp = (
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                        + payload
                    )
                    writer.write(resp)
                    await writer.drain()
                finally:
                    writer.close()

            srv = await asyncio.start_server(handle_ollama, "127.0.0.1", 0)
            _h, port = srv.sockets[0].getsockname()[:2]
            saved_env = {k: os.environ.get(k) for k in ("GEMINI_API_KEY", "LOCAL_LLM_ENABLED", "LOCAL_LLM_URL", "LOCAL_LLM_MODEL")}
            try:
                os.environ["GEMINI_API_KEY"] = "local"
                os.environ["LOCAL_LLM_ENABLED"] = "1"
                os.environ["LOCAL_LLM_URL"] = f"http://127.0.0.1:{port}"
                os.environ["LOCAL_LLM_MODEL"] = "qwen3:14b"

                plan_res = await agent.thinker_init_plan(
                    "find headphones under 5000 on amazon",
                    [("amazon.in", "https://www.amazon.in")],
                )
                self.assertEqual(plan_res["hard_constraints"], ["under 5000"])
                self.assertEqual(plan_res["steps"][0]["goal"], "Search item")
                # Crucial check: 'format' MUST NOT be forced to 'json' on Thinker calls
                self.assertNotIn("format", captured_payloads[0])
            finally:
                for k, v in saved_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                srv.close()
                await srv.wait_closed()

        asyncio.run(run_mock())


if __name__ == "__main__":
    unittest.main(verbosity=2)