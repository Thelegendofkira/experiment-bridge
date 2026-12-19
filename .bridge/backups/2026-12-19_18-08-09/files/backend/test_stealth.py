import asyncio
import json
import os
import sys
import tempfile
import unittest

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import agent


def build_shop_html():
    links = "".join(
        f'<a href="#item-{i}" style="display:inline-block;margin:1px 3px;font-size:10px;line-height:12px">L{i}</a>'
        for i in range(75)
    )
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Local Mock Shop</title>
  <style>
    body {{ margin: 0; font-family: sans-serif; }}
    #hdr {{ padding: 6px; max-height: 220px; overflow: hidden; }}
    #q {{ position: fixed; left: 20px; top: 320px; width: 240px; height: 32px; }}
    #coupon {{ position: fixed; left: 290px; top: 320px; width: 150px; height: 32px; line-height: 32px; text-align: center; background: #eee; cursor: pointer; }}
    #subj {{ position: fixed; left: 460px; top: 320px; width: 160px; height: 30px; }}
    #mailBody {{ position: fixed; left: 460px; top: 365px; width: 160px; height: 45px; border: 1px solid #ccc; }}
    #shadowHost {{ position: fixed; left: 290px; top: 370px; width: 150px; height: 36px; }}
    #hiddenBtn {{ position: fixed; left: 30px; top: 390px; width: 180px; height: 36px; z-index: 1; }}
    #modalCover {{ position: fixed; left: 20px; top: 380px; width: 220px; height: 60px; z-index: 50; background: #222; color: #fff; }}
  </style>
  <script>
    window.addEventListener('DOMContentLoaded', () => {{
      const root = document.documentElement;
      const q = document.getElementById('q');
      const coupon = document.getElementById('coupon');
      const shadowHost = document.getElementById('shadowHost');
      const sr = shadowHost.attachShadow({{ mode: 'open' }});
      sr.innerHTML = '<button id="shadowBtn" style="width:140px;height:32px">Shadow Deal</button>';

      root.dataset.domTampered = '0';
      root.dataset.tamperLog = '';
      q.dataset.keyCount = '0';
      coupon.dataset.clicked = '0';

      const obs = new MutationObserver((mutations) => {{
        const entries = [];
        for (const m of mutations) {{
          if (m.target === root && (m.attributeName === 'data-dom-tampered' || m.attributeName === 'data-tamper-log')) continue;
          if (m.target === q && m.attributeName === 'data-key-count') continue;
          if (m.target === coupon && m.attributeName === 'data-clicked') continue;
          entries.push(`${{m.type}}:${{m.target.nodeName}}:${{m.attributeName || ''}}`);
        }}
        if (entries.length) {{
          root.dataset.domTampered = '1';
          root.dataset.tamperLog = (root.dataset.tamperLog + ' ' + entries.join(',')).trim();
        }}
      }});
      obs.observe(root, {{ attributes: true, childList: true, subtree: true }});

      q.addEventListener('keydown', () => {{
        q.dataset.keyCount = String(Number(q.dataset.keyCount || '0') + 1);
      }});
      coupon.addEventListener('click', () => {{
        coupon.dataset.clicked = '1';
      }});
    }});
  </script>
</head>
<body>
  <div id="hdr">{links}</div>
  <input id="q" type="text" placeholder="Search items" />
  <div id="coupon">Apply Coupon</div>
  <input id="subj" type="text" aria-label="Subject" value="WronglyMashedText" />
  <div id="mailBody" contenteditable="true" aria-label="Message Body"></div>
  <div id="shadowHost"></div>
  <button id="hiddenBtn">Hidden Behind Modal</button>
  <div id="modalCover">Modal Cover</div>
</body>
</html>"""


class StealthAndCircuitBreakerTests(unittest.TestCase):
    def test_block_detector_matrix(self):
        normal = agent.detect_block_from_signals(
            url="https://www.amazon.in/s?k=headphones",
            title="Amazon.in : headphones",
            body_text="Sony WH-1000XM5 Wireless Noise Cancelling Headphones Rs 26,990. Protected by reCAPTCHA.",
            visible_iframes=[
                {"src": "https://www.google.com/recaptcha/api2/anchor?ar=1&size=invisible", "w": 256, "h": 60},
                {"src": "https://challenges.cloudflare.com/pixel", "w": 1, "h": 1},
            ],
            nav_status=200,
            nav_headers={"server": "Server"},
        )
        self.assertIsNone(normal)

        r429 = agent.detect_block_from_signals(
            url="https://www.makemytrip.com/flights",
            title="Flights",
            body_text="Too many requests",
            visible_iframes=[],
            nav_status=429,
            nav_headers={},
        )
        self.assertIsNotNone(r429)
        self.assertIn("429", r429)

        r403 = agent.detect_block_from_signals(
            url="https://example.com",
            title="Just a moment...",
            body_text="Checking your browser",
            visible_iframes=[],
            nav_status=403,
            nav_headers={"cf-mitigated": "challenge", "server": "cloudflare"},
        )
        self.assertIsNotNone(r403)
        self.assertIn("403", r403)

    def test_plan02_stuck_detector_batch_save_and_qwen_backup(self):
        # 1. Email addresses in prompts must NOT become fake websites in plan_sites()
        sites = agent.plan_sites("open gmail and send email to user@amazon.com subject Intro")
        self.assertEqual(sites, [("mail.google.com", "https://mail.google.com")])

        # 2. Batch save + notes formatting
        items = agent.normalize_saved_items(
            {
                "action": "save",
                "items": [
                    {"product": "Villa A", "price": "Rs 7,500", "notes": "4.8*, free cancel"},
                    {"product": "Villa B", "price": "Rs 6,900", "notes": "4.9*, pool"},
                ],
            },
            default_site="airbnb.co.in",
            default_url="https://airbnb.co.in/rooms/1",
        )
        self.assertEqual(len(items), 2)
        table, cheapest = agent.build_comparison(items)
        self.assertEqual(cheapest["product"], "Villa B")
        self.assertIn("4.9*, pool", table)

        # 3. StuckDetector catches both A->A and A->B->A->B modal cycles
        det = agent.StuckDetector()
        els = [
            {"id": 10, "tag": "button", "label": "Submit", "text": "Submit"},
            {"id": 11, "tag": "button", "label": "OK", "text": "OK"},
        ]
        self.assertFalse(det.record_action({"action": "click", "id": 10}, els, "https://example.com"))
        self.assertFalse(det.record_action({"action": "click", "id": 11}, els, "https://example.com"))
        self.assertFalse(det.record_action({"action": "click", "id": 10}, els, "https://example.com"))
        self.assertTrue(det.record_action({"action": "click", "id": 11}, els, "https://example.com"))
        self.assertIn("CYCLE DETECTED", det.warning)

        m1, esc1 = det.consume_model_choice("gemini-3.1-flash-lite", "gemini-helium")
        m2, esc2 = det.consume_model_choice("gemini-3.1-flash-lite", "gemini-helium")
        m3, esc3 = det.consume_model_choice("gemini-3.1-flash-lite", "gemini-helium")
        self.assertEqual((m1, esc1), ("gemini-helium", True))
        self.assertEqual((m2, esc2), ("gemini-helium", True))
        self.assertEqual((m3, esc3), ("gemini-3.1-flash-lite", False))

        # 4. Local Qwen 14B Backup test (mock Ollama server with 404 tag auto-discovery + <think> stripping)
        async def test_qwen_fallback():
            seen_models = []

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
                            _hdr_k, hdr_v = low_h.split(":", 1)
                            content_len = int(hdr_v.strip())
                    body_raw = await reader.readexactly(content_len) if content_len else b""
                    parts = req_line.decode("utf-8", errors="ignore").split()
                    if len(parts) >= 2:
                        _method, path, *_rest = parts
                    else:
                        path = "/"

                    if path == "/api/tags":
                        payload = json.dumps({"models": [{"name": "qwen2.5:14b-instruct"}]}).encode()
                        resp = (
                            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                            + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                            + payload
                        )
                    elif path == "/api/chat":
                        req_json = json.loads(body_raw.decode("utf-8"))
                        m_req = req_json.get("model")
                        seen_models.append(m_req)
                        if m_req != "qwen2.5:14b-instruct":
                            err_b = b'{"error":"model not found"}'
                            resp = (
                                b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\n"
                                + f"Content-Length: {len(err_b)}\r\nConnection: close\r\n\r\n".encode()
                                + err_b
                            )
                        else:
                            reply = {
                                "message": {
                                    "content": '<think>Checking page</think>{"thought": "qwen14b backup ok", "action": "scroll", "direction": "down"}'
                                }
                            }
                            payload = json.dumps(reply).encode()
                            resp = (
                                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                                + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                                + payload
                            )
                    else:
                        resp = b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n"
                    writer.write(resp)
                    await writer.drain()
                finally:
                    writer.close()

            srv = await asyncio.start_server(handle_ollama, "127.0.0.1", 0)
            _host, port = srv.sockets[0].getsockname()[:2]
            saved_env = {k: os.environ.get(k) for k in ("GEMINI_API_KEY", "LOCAL_LLM_ENABLED", "LOCAL_LLM_URL", "LOCAL_LLM_MODEL")}
            agent._DISCOVERED_LOCAL_MODEL = None
            notes = []
            try:
                os.environ["GEMINI_API_KEY"] = "local"
                os.environ["LOCAL_LLM_ENABLED"] = "1"
                os.environ["LOCAL_LLM_URL"] = f"http://127.0.0.1:{port}"
                os.environ["LOCAL_LLM_MODEL"] = "qwen2.5:14b"

                async def record_note(m):
                    notes.append(m)

                act_res = await agent.decide(
                    task="scroll down",
                    shot=b"\xff\xd8\xff",
                    url="https://example.com",
                    elements=[],
                    text="Sample",
                    history=[],
                    saved=[],
                    plan_text="1. example.com (visited)",
                    step_info="STEP: 1 of 10",
                    on_model_note=record_note,
                )
                self.assertEqual(act_res["action"], "scroll")
                self.assertEqual(act_res["thought"], "qwen14b backup ok")
                self.assertEqual(seen_models, ["qwen2.5:14b", "qwen2.5:14b-instruct"])
                self.assertTrue(any("qwen2.5:14b-instruct" in n for n in notes))
            finally:
                agent._DISCOVERED_LOCAL_MODEL = None
                for k, v in saved_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                srv.close()
                await srv.wait_closed()

        asyncio.run(test_qwen_fallback())

    def test_windows_profile_quarantine_and_guards(self):
        win_path = agent.default_profile_dir_for_platform(
            platform_name="win32",
            env={"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"},
        )
        self.assertEqual(
            win_path.lower().replace("/", "\\"),
            r"c:\users\test\appdata\local\naviagent\chrome-profile",
        )
        for unsafe in (
            r"C:\Users\Test\AppData\Local\Google\Chrome\User Data",
            r"C:\Users\Test\AppData\Local\Microsoft\Edge\User Data",
            "/",
            ".",
            "~",
        ):
            with self.assertRaises(ValueError):
                agent.validate_safe_profile_dir(unsafe)

        with tempfile.TemporaryDirectory() as parent:
            prof = os.path.join(parent, "naviagent-test-profile")
            os.makedirs(prof, exist_ok=True)
            cookie_file = os.path.join(prof, "Cookies")
            with open(cookie_file, "w", encoding="utf-8") as f:
                f.write("stale_cookie")
            cleaned = agent.reset_browser_profile(prof)
            self.assertEqual(cleaned, os.path.abspath(prof))
            self.assertFalse(os.path.exists(cookie_file))

            async def check_locked():
                async with agent.BROWSER_LOCK:
                    with self.assertRaises(RuntimeError):
                        agent.reset_browser_profile(prof)

            asyncio.run(check_locked())

    def test_pause_controller_and_api_routes(self):
        async def run_flow():
            emitted = []

            async def emit(ev):
                emitted.append(ev)

            ctrl = agent.PauseController()
            ctrl.request_pause("User clicked pause")
            self.assertTrue(ctrl.manual_pause)

            async def trigger_resume():
                await asyncio.sleep(0.03)
                ctrl.resume("skip_site")

            asyncio.create_task(trigger_resume())
            decision = await ctrl.wait_for_resume(
                emit, step=3, reason="Blocked on site", auto_blocked=True, can_skip=True, url="https://amazon.in"
            )
            self.assertEqual(decision, "skip_site")
            self.assertEqual(emitted[0]["type"], "paused")
            self.assertEqual(emitted[-1]["type"], "resumed")

        asyncio.run(run_flow())

        try:
            import server
            from fastapi import HTTPException
        except ImportError:
            return

        done_out = server.translate({"type": "done", "result": "Final summary"})
        self.assertEqual(done_out, [{"type": "done", "summary": "Final summary"}])

        async def check_routes():
            tid = "unit-test-task"
            server.TASKS[tid] = {
                "queue": asyncio.Queue(),
                "stop": asyncio.Event(),
                "pause": agent.PauseController(),
                "confirms": {},
                "runner": None,
            }
            try:
                await server.pause_task(tid)
                ev = await asyncio.wait_for(server.TASKS[tid]["queue"].get(), timeout=1)
                self.assertEqual(ev["type"], "pause_pending")

                with self.assertRaises(HTTPException) as ctx:
                    await server.resume_task(tid, server.ResumeIn(action="invalid"))
                self.assertEqual(ctx.exception.status_code, 400)

                async with agent.BROWSER_LOCK:
                    with self.assertRaises(HTTPException) as busy_ctx:
                        await server.create_task(server.TaskIn(task="check amazon"))
                    self.assertEqual(busy_ctx.exception.status_code, 409)

                    with self.assertRaises(HTTPException) as reset_ctx:
                        await server.reset_profile()
                    self.assertEqual(reset_ctx.exception.status_code, 409)
            finally:
                server.TASKS.pop(tid, None)

        asyncio.run(check_routes())

    def test_live_patchright_local_server_stealth_and_zero_retry(self):
        if not agent.HAS_PATCHRIGHT:
            self.fail("Patchright is not installed. Run: pip install -r requirements.txt")

        async def run_e2e():
            state = {"ratelimit_hits": 0}
            shop_bytes = build_shop_html().encode("utf-8")
            page2_bytes = b"<html><head><title>Detail Page</title></head><body><a href='/shop'>Back</a></body></html>"
            rl_bytes = b"<html><head><title>Rate Limited</title></head><body>Rate limit exceeded</body></html>"

            async def handle_http(reader, writer):
                try:
                    req_line = await asyncio.wait_for(reader.readline(), timeout=5)
                    while True:
                        hdr = await asyncio.wait_for(reader.readline(), timeout=5)
                        if hdr in (b"\r\n", b"\n", b""):
                            break
                    parts = req_line.decode("utf-8", errors="ignore").split()
                    if len(parts) >= 2:
                        _method, path, *_rest = parts
                    else:
                        path = "/"
                    if path.startswith("/ratelimit"):
                        state["ratelimit_hits"] += 1
                        resp = (
                            b"HTTP/1.1 429 Too Many Requests\r\nContent-Type: text/html; charset=utf-8\r\n"
                            + f"Content-Length: {len(rl_bytes)}\r\nConnection: close\r\n\r\n".encode()
                            + rl_bytes
                        )
                    elif path.startswith("/detail"):
                        resp = (
                            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                            + f"Content-Length: {len(page2_bytes)}\r\nConnection: close\r\n\r\n".encode()
                            + page2_bytes
                        )
                    else:
                        resp = (
                            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                            + f"Content-Length: {len(shop_bytes)}\r\nConnection: close\r\n\r\n".encode()
                            + shop_bytes
                        )
                    writer.write(resp)
                    await writer.drain()
                finally:
                    writer.close()

            srv = await asyncio.start_server(handle_http, "127.0.0.1", 0)
            _bind_host, port = srv.sockets[0].getsockname()[:2]

            prev_profile = os.environ.get("BROWSER_PROFILE_DIR")
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    prof = os.path.join(tmp, "naviagent-e2e-profile")
                    os.makedirs(prof, exist_ok=True)
                    os.environ["BROWSER_PROFILE_DIR"] = prof
                    channel = os.getenv("BROWSER_CHANNEL", "chrome").strip() or "chrome"

                    async with agent.async_playwright() as p:
                        ctx = await p.chromium.launch_persistent_context(
                            user_data_dir=prof,
                            channel=channel,
                            headless=False,
                            no_viewport=True,
                        )
                        try:
                            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                            await page.goto(f"http://127.0.0.1:{port}/shop", wait_until="domcontentloaded")
                            self.assertFalse(await page.evaluate("() => navigator.webdriver"))

                            elements, _text, shot, _title, _iframes = await agent.perceive(page)
                            # Verify JPEG magic bytes (FF D8 FF)
                            self.assertEqual(shot[:3], b"\xff\xd8\xff")
                            self.assertGreater(len(elements), 75)

                            tamper_log = await page.evaluate("() => document.documentElement.dataset.tamperLog")
                            self.assertEqual(
                                await page.evaluate("() => document.documentElement.dataset.domTampered"),
                                "0",
                                msg=f"Unexpected DOM mutation observed: {tamper_log}",
                            )

                            # Verify Open Shadow DOM button, modal occlusion, Subject label vs val, and empty contenteditable Body
                            texts = [e["text"] for e in elements]
                            self.assertIn("Shadow Deal", texts)
                            self.assertNotIn("Hidden Behind Modal", texts)

                            subj_el = next(e for e in elements if e.get("label") == "Subject")
                            self.assertEqual(subj_el["val"], "WronglyMashedText")
                            subj_line = agent.format_element_line(subj_el)
                            self.assertIn('label="Subject"', subj_line)
                            self.assertIn('val="WronglyMashedText"', subj_line)

                            body_el = next(e for e in elements if e.get("label") == "Message Body")
                            self.assertEqual(body_el["val"], "")

                            # Verify human_type on empty input AND replacement on pre-filled Subject input
                            search_el = next(e for e in elements if "Search items" in e["text"])
                            coupon_el = next(e for e in elements if e["text"] == "Apply Coupon")
                            mouse_pos = {"x": 120.0, "y": 120.0}

                            await agent.human_type(page, mouse_pos, search_el, "sony", press_enter=False)
                            self.assertEqual(await page.evaluate("() => document.getElementById('q').value"), "sony")
                            key_count = int(
                                await page.evaluate("() => document.getElementById('q').dataset.keyCount") or "0"
                            )
                            self.assertGreaterEqual(key_count, 4)

                            await agent.human_type(page, mouse_pos, subj_el, "Intro", press_enter=False)
                            self.assertEqual(await page.evaluate("() => document.getElementById('subj').value"), "Intro")

                            await agent.human_click(page, mouse_pos, coupon_el)
                            self.assertEqual(
                                await page.evaluate("() => document.getElementById('coupon').dataset.clicked"),
                                "1",
                            )
                            tamper_log_after = await page.evaluate("() => document.documentElement.dataset.tamperLog")
                            self.assertEqual(
                                await page.evaluate("() => document.documentElement.dataset.domTampered"),
                                "0",
                                msg=f"Unexpected DOM mutation after interaction: {tamper_log_after}",
                            )

                            # Verify multi-tab close_tab returns cleanly to /shop
                            stop_ev = asyncio.Event()
                            tab2 = await ctx.new_page()
                            await tab2.goto(f"http://127.0.0.1:{port}/detail", wait_until="domcontentloaded")
                            active_pg = await agent.act(tab2, ctx, {"action": "close_tab"}, elements, mouse_pos, stop_ev)
                            self.assertIn("/shop", active_pg.url)
                        finally:
                            await ctx.close()

                    # Verify Zero-Retry Circuit Breaker freezes immediately on HTTP 429 with 1 hit
                    stop_ev = asyncio.Event()
                    pause_ctrl = agent.PauseController()
                    paused_events = []

                    async def emit(ev):
                        if ev.get("type") == "paused":
                            paused_events.append(ev)
                            stop_ev.set()
                            pause_ctrl.resume("stop")

                    async def confirm(_q):
                        return False

                    await agent.run_agent(
                        f"open http://127.0.0.1:{port}/ratelimit",
                        emit,
                        confirm,
                        stop_ev,
                        pause_ctrl=pause_ctrl,
                        max_steps=5,
                    )
                    self.assertEqual(len(paused_events), 1)
                    self.assertEqual(state["ratelimit_hits"], 1)
            finally:
                if prev_profile is None:
                    os.environ.pop("BROWSER_PROFILE_DIR", None)
                else:
                    os.environ["BROWSER_PROFILE_DIR"] = prev_profile
                srv.close()
                await srv.wait_closed()

        asyncio.run(run_e2e())


if __name__ == "__main__":
    unittest.main(verbosity=2)