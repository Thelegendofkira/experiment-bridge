import asyncio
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
    #hiddenBtn {{ position: fixed; left: 30px; top: 390px; width: 180px; height: 36px; z-index: 1; }}
    #modalCover {{ position: fixed; left: 20px; top: 380px; width: 220px; height: 60px; z-index: 50; background: #222; color: #fff; }}
  </style>
  <script>
    window.addEventListener('DOMContentLoaded', () => {{
      const root = document.documentElement;
      const q = document.getElementById('q');
      const coupon = document.getElementById('coupon');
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
  <button id="hiddenBtn">Hidden Behind Modal</button>
  <div id="modalCover">Modal Cover</div>
</body>
</html>"""


class StealthAndCircuitBreakerTests(unittest.TestCase):
    def test_block_detector_matrix(self):
        # Normal page + invisible reCAPTCHA v3 badge + footer copy MUST NOT trigger block
        normal = agent.detect_block_from_signals(
            url="https://www.amazon.in/s?k=headphones",
            title="Amazon.in : headphones",
            body_text="Sony WH-1000XM5 Wireless Noise Cancelling Headphones Rs 26,990. Protected by reCAPTCHA.",
            visible_iframes=[
                {
                    "src": "https://www.google.com/recaptcha/api2/anchor?ar=1&size=invisible",
                    "w": 256,
                    "h": 60,
                },
                {"src": "https://challenges.cloudflare.com/pixel", "w": 1, "h": 1},
            ],
            nav_status=200,
            nav_headers={"server": "Server"},
        )
        self.assertIsNone(normal)

        # HTTP 429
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

        # Cloudflare HTTP 403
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

        # Visible Turnstile iframe
        turnstile = agent.detect_block_from_signals(
            url="https://www.cleartrip.com",
            title="Cleartrip",
            body_text="Please wait while we verify your session",
            visible_iframes=[
                {
                    "src": "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile",
                    "w": 300,
                    "h": 65,
                }
            ],
            nav_status=200,
            nav_headers={},
        )
        self.assertIsNotNone(turnstile)
        self.assertIn("CAPTCHA", turnstile)

        # Scoped body block text
        body_block = agent.detect_block_from_signals(
            url="https://www.amazon.in/errors/validateCaptcha",
            title="Amazon",
            body_text="Type the characters you see in this image: Enter the characters you see below",
            visible_iframes=[],
            nav_status=200,
            nav_headers={},
        )
        self.assertIsNotNone(body_block)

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
            self.assertTrue(os.path.isdir(prof))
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
            self.assertFalse(ctrl.manual_pause)
            self.assertFalse(ctrl.waiting)
            self.assertEqual(emitted[0]["type"], "paused")
            self.assertTrue(emitted[0]["auto_blocked"])
            self.assertEqual(emitted[-1]["type"], "resumed")

        asyncio.run(run_flow())

        try:
            import server
            from fastapi import HTTPException
        except ImportError:
            return

        # Single done event (no duplicate result)
        done_out = server.translate({"type": "done", "result": "Final summary"})
        self.assertEqual(done_out, [{"type": "done", "summary": "Final summary"}])

        # Route checks: pause_pending, invalid resume 400, busy lock 409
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
                        _method, path = parts[:2]
                    else:
                        path = "/"
                    if path.startswith("/ratelimit"):
                        state["ratelimit_hits"] += 1
                        resp = (
                            b"HTTP/1.1 429 Too Many Requests\r\n"
                            b"Content-Type: text/html; charset=utf-8\r\n"
                            + f"Content-Length: {len(rl_bytes)}\r\n".encode()
                            + b"Connection: close\r\n\r\n"
                            + rl_bytes
                        )
                    else:
                        resp = (
                            b"HTTP/1.1 200 OK\r\n"
                            b"Content-Type: text/html; charset=utf-8\r\n"
                            + f"Content-Length: {len(shop_bytes)}\r\n".encode()
                            + b"Connection: close\r\n\r\n"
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

                    # 1. Verify webdriver=false, zero DOM mutation, >75 elements, occlusion filter, and human input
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

                            elements, _text, _shot, _title, _iframes = await agent.perceive(page)
                            self.assertGreater(len(elements), 75)
                            tamper_log = await page.evaluate("() => document.documentElement.dataset.tamperLog")
                            self.assertEqual(
                                await page.evaluate("() => document.documentElement.dataset.domTampered"),
                                "0",
                                msg=f"Unexpected DOM mutation observed: {tamper_log}",
                            )
                            self.assertEqual(
                                await page.evaluate("() => document.querySelectorAll('[data-navi-id]').length"),
                                0,
                            )

                            texts = [e["text"] for e in elements]
                            self.assertIn("Apply Coupon", texts)
                            self.assertNotIn("Hidden Behind Modal", texts)

                            search_el = next(e for e in elements if "Search items" in e["text"])
                            coupon_el = next(e for e in elements if e["text"] == "Apply Coupon")
                            mouse_pos = {"x": 120.0, "y": 120.0}

                            await agent.human_type(page, mouse_pos, search_el, "sony", press_enter=False)
                            self.assertEqual(await page.evaluate("() => document.getElementById('q').value"), "sony")
                            key_count = int(
                                await page.evaluate("() => document.getElementById('q').dataset.keyCount") or "0"
                            )
                            self.assertGreaterEqual(key_count, 4)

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
                        finally:
                            await ctx.close()

                    # 2. Verify Zero-Retry Circuit Breaker freezes immediately on HTTP 429 with exactly 1 hit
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
                    self.assertTrue(paused_events[0]["auto_blocked"])
                    self.assertIn("429", paused_events[0]["reason"])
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