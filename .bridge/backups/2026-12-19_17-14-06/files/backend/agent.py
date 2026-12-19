import asyncio
import base64
import json
import ntpath
import os
import random
import re
import shutil
import sys
import time
import webbrowser
from datetime import date
from urllib.parse import quote, urlparse

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv():
        return False

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

try:
    from patchright.async_api import async_playwright
    HAS_PATCHRIGHT = True
except ImportError:
    async_playwright = None
    HAS_PATCHRIGHT = False

load_dotenv()

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
MODELS = [m.strip() for m in os.getenv("GEMINI_MODELS", MODEL).split(",") if m.strip()]

_GENAI_CLIENT = None
BROWSER_LOCK = asyncio.Lock()

# Words that make us ask the human before clicking
SENSITIVE = re.compile(r"submit|pay|buy|purchase|order|confirm|delete|checkout|book", re.I)

# Scoped challenge phrases on a page that indicate an active anti-bot block or CAPTCHA
BLOCKED_TEXT_RE = re.compile(
    r"enter the characters you see"
    r"|verify you are (a )?human"
    r"|unusual traffic from your computer"
    r"|automated access to this"
    r"|press and hold to confirm"
    r"|complete the security check"
    r"|access to this page has been denied"
    r"|sorry, you have been blocked"
    r"|checking if the site connection is secure"
    r"|enable javascript and cookies to continue",
    re.I,
)

BLOCKED_TITLE_RE = re.compile(
    r"^just a moment"
    r"|attention required"
    r"|access denied"
    r"|pardon our interruption"
    r"|robot or human"
    r"|security check"
    r"|verify you are human"
    r"|ddos-guard",
    re.I,
)

CHALLENGE_IFRAME_RE = re.compile(
    r"challenges\.cloudflare\.com"
    r"|turnstile"
    r"|captcha-delivery\.com"
    r"|datadome"
    r"|arkoselabs\.com"
    r"|funcaptcha"
    r"|hcaptcha\.com"
    r"|px-captcha"
    r"|perimeterx"
    r"|recaptcha/(api2|enterprise)/bframe",
    re.I,
)

CHECKBOX_CAPTCHA_IFRAME_RE = re.compile(
    r"recaptcha/(api2|enterprise)/anchor|hcaptcha\.com",
    re.I,
)

WAF_SERVER_RE = re.compile(
    r"cloudflare|akamai|cloudfront|datadome|imperva|incapsula|perimeterx",
    re.I,
)

# Fields the agent must never type into (it has no passwords, cards or OTPs)
PRIVATE_FIELD = re.compile(r"password|card|cvv|cvc|otp|expiry|\bpin\b|upi", re.I)

# Site names the user may type in a prompt -> where the agent should start
KNOWN_SITES = {
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "myntra": "https://www.myntra.com",
    "ajio": "https://www.ajio.com",
    "nykaa": "https://www.nykaa.com",
    "makemytrip": "https://www.makemytrip.com",
    "goibibo": "https://www.goibibo.com",
    "cleartrip": "https://www.cleartrip.com",
    "google flights": "https://www.google.com/travel/flights",
}
DEFAULT_START = "https://duckduckgo.com"

# Flight requests
FLIGHT_WORDS = re.compile(r"\bflights?\b|\bairfare\b|\bairlines?\b|\bair ticket", re.I)


def get_genai_client():
    global _GENAI_CLIENT
    if genai is None:
        raise RuntimeError("google-genai is not installed. Run: pip install -r requirements.txt")
    if _GENAI_CLIENT is None:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing in backend/.env")
        _GENAI_CLIENT = genai.Client(api_key=api_key)
    return _GENAI_CLIENT


def default_profile_dir_for_platform(platform_name=None, env=None):
    """Return Windows-first %LOCALAPPDATA%\\NaviAgent\\chrome-profile or ~/.naviagent-chrome-profile."""
    cfg = env if env is not None else os.environ
    plat = platform_name or sys.platform
    override = str(cfg.get("BROWSER_PROFILE_DIR", "") or "").strip()
    if override:
        expanded = os.path.expanduser(os.path.expandvars(override))
        if plat == "win32" and sys.platform != "win32":
            return ntpath.normpath(expanded)
        return os.path.abspath(expanded)

    if plat == "win32" and cfg.get("LOCALAPPDATA"):
        if sys.platform == "win32":
            return os.path.abspath(os.path.join(cfg["LOCALAPPDATA"], "NaviAgent", "chrome-profile"))
        return ntpath.normpath(ntpath.join(cfg["LOCALAPPDATA"], "NaviAgent", "chrome-profile"))

    return os.path.abspath(os.path.expanduser("~/.naviagent-chrome-profile"))


def get_profile_dir():
    return default_profile_dir_for_platform()


def validate_safe_profile_dir(target):
    """Ensure profile reset can never delete root, home, repo, or personal browser User Data."""
    if not target or not str(target).strip():
        raise ValueError("Refusing to delete empty profile path.")

    raw_str = str(target).strip()
    raw_low = raw_str.lower().replace("\\", "/")
    if "google/chrome/user data" in raw_low or "microsoft/edge/user data" in raw_low:
        raise ValueError(f"Refusing to touch personal browser User Data directory: {raw_str}")

    expanded = os.path.expanduser(os.path.expandvars(raw_str))
    norm = os.path.abspath(expanded)
    low = norm.lower().replace("\\", "/")

    if "google/chrome/user data" in low or "microsoft/edge/user data" in low:
        raise ValueError(f"Refusing to touch personal browser User Data directory: {norm}")

    forbidden = {
        "/",
        os.path.abspath("."),
        os.path.abspath(os.path.expanduser("~")),
    }
    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        forbidden.add(os.path.abspath(local_app_data))

    if len(norm) < 15 or norm in forbidden:
        raise ValueError(f"Refusing to delete unsafe profile path: {norm}")

    base = os.path.basename(low)
    if "profile" not in base and "naviagent" not in low:
        raise ValueError(f"Refusing to delete non-NaviAgent directory: {norm}")

    return norm


def is_browser_busy():
    return BROWSER_LOCK.locked()


def reset_browser_profile(profile_dir=None):
    """Wipe the quarantined NaviAgent Chrome profile when no browser session is active."""
    if BROWSER_LOCK.locked():
        raise RuntimeError("Cannot reset browser profile while a task is active.")
    target = validate_safe_profile_dir(profile_dir or get_profile_dir())
    if os.path.exists(target):
        shutil.rmtree(target)
    os.makedirs(target, exist_ok=True)
    return target


class PauseController:
    """Coordinates manual Pause/Takeover and automatic Zero-Retry Circuit Breaker pauses."""

    def __init__(self):
        self.manual_pause = False
        self.waiting = False
        self.reason = ""
        self.auto_blocked = False
        self._resume_fut = None

    def request_pause(self, reason="Paused by you. Interact freely with the Chrome window, then click Resume."):
        self.manual_pause = True
        self.reason = reason
        self.auto_blocked = False

    def resume(self, decision="resume"):
        self.manual_pause = False
        if self._resume_fut and not self._resume_fut.done():
            self._resume_fut.set_result(decision)

    async def wait_for_resume(self, emit, step, reason, auto_blocked=False, can_skip=False, url=""):
        self.waiting = True
        self.reason = reason
        self.auto_blocked = auto_blocked
        loop = asyncio.get_running_loop()
        self._resume_fut = loop.create_future()
        await emit({
            "type": "paused",
            "step": step,
            "reason": reason,
            "auto_blocked": auto_blocked,
            "can_skip": can_skip,
            "url": url,
        })
        try:
            decision = await self._resume_fut
            return decision
        finally:
            self._resume_fut = None
            self.waiting = False
            self.manual_pause = False
            self.auto_blocked = False
            await emit({"type": "resumed", "step": step})


def is_flight_task(task):
    return bool(FLIGHT_WORDS.search(task))


def flights_url(task):
    q = task if re.search(r"round|return", task, re.I) else task + " one way"
    return "https://www.google.com/travel/flights?q=" + quote(q)


def host_of(url):
    return urlparse(url).netloc.lower().replace("www.", "")


def plan_sites(task):
    """Find every website named in the prompt, in the order the user wrote them.
    Returns a list of (host, url). Falls back to DuckDuckGo if none are named."""
    found = []
    for m in re.finditer(r"https?://[^\s\"']+", task):
        found.append((m.start(), m.group(0)))
    for m in re.finditer(r"\b((?:[a-z0-9-]+\.)+(?:com|in|co\.in|org|net))\b", task.lower()):
        found.append((m.start(), "https://" + m.group(1)))
    hosts_so_far = " ".join(host_of(u) for _, u in found)
    low = task.lower()
    for name, url in KNOWN_SITES.items():
        i = low.find(name)
        if i != -1 and name.replace(" ", "") not in hosts_so_far:
            found.append((i, url))
    found.sort(key=lambda x: x[0])
    plan, seen = [], set()
    for _, url in found:
        h = host_of(url)
        if h and h not in seen:
            seen.add(h)
            plan.append((h, url))
    if not plan and is_flight_task(task):
        return [("google.com", flights_url(task))]
    return plan or [(host_of(DEFAULT_START), DEFAULT_START)]


def pick_start_url(task):
    _host, url = plan_sites(task)[0]
    return url


def parse_price(s):
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s))
    return float(m.group().replace(",", "")) if m else None


def build_comparison(saved):
    """Sort saved items by price (lowest first). Returns (table_text, cheapest_item_or_None)."""
    priced = [(parse_price(s["price"]), s) for s in saved]
    priced = [(p, s) for p, s in priced if p is not None]
    if not priced:
        return "", None
    priced.sort(key=lambda x: x[0])
    lines = ["Comparison (lowest price first):"]
    for i, (_, s) in enumerate(priced, 1):
        lines.append(f'{i}. {s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}')
    _cheapest_price, cheapest_item = priced[0]
    return "\n".join(lines), cheapest_item


def detect_block_from_signals(url, title, body_text, visible_iframes, nav_status=None, nav_headers=None):
    """Pure detector for CAPTCHA, WAF, or rate-limit blocks without false-positiving on invisible badges."""
    headers = {str(k).lower(): str(v) for k, v in (nav_headers or {}).items()}
    title_str = (title or "").strip()
    body_head = (body_text or "").strip()[:1800]

    if nav_status == 429:
        return "HTTP 429 rate limit detected. Agent froze immediately with zero retries to protect your IP."

    if nav_status in (403, 503):
        cf_mitigated = "challenge" in headers.get("cf-mitigated", "").lower()
        waf_srv = bool(WAF_SERVER_RE.search(headers.get("server", "") + " " + headers.get("via", "")))
        if cf_mitigated or waf_srv or len(body_head) < 400 or BLOCKED_TITLE_RE.search(title_str):
            return f"HTTP {nav_status} security challenge detected. Paused with zero retries so you can verify safely."

    if BLOCKED_TITLE_RE.search(title_str):
        return f'Security check page ("{title_str[:50]}") detected. Complete verification in Chrome, then click Resume.'

    for frame in visible_iframes or []:
        src = frame.get("src") or ""
        w = frame.get("w") or 0
        h = frame.get("h") or 0
        if w < 40 or h < 30:
            continue
        if "size=invisible" in src.lower():
            continue
        if CHALLENGE_IFRAME_RE.search(src):
            return "Active CAPTCHA / security challenge widget detected. Solve it in the open Chrome window, then click Resume."
        if CHECKBOX_CAPTCHA_IFRAME_RE.search(src) and (
            len(body_head) < 700 or re.search(r"verify|human|security|captcha", body_head, re.I)
        ):
            return "CAPTCHA checkbox detected on this page. Complete it in the open Chrome window, then click Resume."

    if BLOCKED_TEXT_RE.search(body_head):
        return "Anti-bot or human-verification prompt detected. Complete it in the open Chrome window, then click Resume."

    return None


SYSTEM = """You are NaviAgent, an AI that controls a web browser to complete the user's task.
Each turn you get: a screenshot, the current URL, a plan of websites to visit, the items already SAVED,
a numbered list of interactive elements, and page text.

Reply with exactly ONE JSON object, no extra text. Allowed actions:
{"thought": "...", "action": "goto", "url": "https://..."}
{"thought": "...", "action": "click", "id": 12}
{"thought": "...", "action": "type", "id": 5, "text": "hello", "enter": true}
{"thought": "...", "action": "scroll", "direction": "down"}
{"thought": "...", "action": "press", "key": "Enter"}
{"thought": "...", "action": "save", "site": "amazon.in", "product": "product name", "price": "Rs 499", "link": "https://..."}
{"thought": "...", "action": "extract", "data": "information you found on the page"}
{"thought": "...", "action": "ask_human", "question": "..."}
{"thought": "...", "action": "wait"}
{"thought": "...", "action": "handoff", "message": "what the user must finish by hand"}
{"thought": "...", "action": "done", "result": "final answer for the user"}

Rules:
- Use element ids only from the INTERACTIVE ELEMENTS list. Use 'enter': true when typing into a search box.
- Use "scroll" with "direction": "down" or "up" to inspect more items or return to earlier results.
- The browser is already open on the first website of the plan. Do not go back to a search engine
  if the right website is already open.
- Work through the PLAN in order. On each site: search for the product, then 'save' the number of items the
  user asked for (default 3), using the product name, price and link (use the href from the element list).
  Save each item once. Prefer normal results over ones marked 'Sponsored'.
- When a site is finished, use 'goto' with the next site's URL from the plan. Do not finish while
  sites in the plan are still NOT visited, unless the user explicitly chose to skip one.
- Share your steps fairly between the sites. Look at STEP and the limit so you do not run out of steps.
- In the final 'done' result: list what you found on each site and clearly name the best choice and why
  (price, rating, matching what the user asked). Only compare items that are similar.
- Never enter passwords, card numbers or OTPs. If login or payment is needed, use 'ask_human' or 'handoff'.
- Use 'done' as soon as the task is complete. Do not repeat the same failed action."""

FLIGHT_RULES = """
FLIGHT TASKS (extra rules):
- TODAY is given in the prompt. Turn words like 'tomorrow' or 'next Friday' into real dates.
- Use ONE-WAY unless the user asks for a round trip. Check the trip type on the page (it must say One way)
  and fix it if it says Round trip.
- If a page only says 'Loading' or is a redirect page, use 'wait' and look again. Only use 'handoff' when
  the page shows passenger details or a payment form, or after 3 waits if it never gets there.
- If the origin, destination or date is missing from the request, use 'ask_human' to ask for it.
- Search flights, then 'save' the 3 best options. In 'product' write: airline, departure-arrival times, stops.
  In 'price' write the fare. In 'link' use the current page URL.
- Pick the best option (cheapest unless the user asked for fastest or another preference) and say why.
- Then use 'ask_human' with a clear question like: "Best option: IndiGo 06:00-08:10 nonstop, Rs 5,400.
  Continue to the booking page? I will stop before payment and you finish it yourself."
- If the answer is NO, use 'done' with the list of options.
- If the answer is YES, select that flight and continue ONLY until you reach the passenger details or payment page.
  Do not type any passenger, contact, card, UPI or OTP details. Then use 'handoff' with a short message.
- Never click Pay, Confirm booking or similar final buttons.
"""

# Read-only JavaScript that locates visible interactive elements, iframes, and text WITHOUT mutating the DOM
JS_EXTRACT = """
() => {
  const sel = [
    'a[href]', 'button', 'input', 'textarea', 'select', 'summary',
    '[role="button"]', '[role="link"]', '[role="option"]', '[role="tab"]',
    '[role="menuitem"]', '[role="checkbox"]', '[role="radio"]', '[role="combobox"]',
    '[contenteditable="true"]'
  ].join(', ');
  const candidates = Array.from(document.querySelectorAll(sel));
  for (const el of document.querySelectorAll('div, span, li, td')) {
    if (candidates.length >= 450) break;
    const cs = getComputedStyle(el);
    if (cs.cursor === 'pointer' && el.children.length <= 2) {
      candidates.push(el);
    }
  }

  const seen = new Set();
  const elements = [];
  let id = 0;
  for (const el of candidates) {
    if (seen.has(el)) continue;
    seen.add(el);
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) continue;
    if (r.bottom <= 0 || r.right <= 0 || r.top >= window.innerHeight || r.left >= window.innerWidth) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none' || parseFloat(s.opacity || '1') < 0.05) continue;

    const cx = Math.round(Math.max(2, Math.min(window.innerWidth - 2, r.left + r.width / 2)));
    const cy = Math.round(Math.max(2, Math.min(window.innerHeight - 2, r.top + r.height / 2)));
    const topEl = document.elementFromPoint(cx, cy);
    if (topEl && !el.contains(topEl) && !topEl.contains(el)) continue;

    const tag = el.tagName.toLowerCase();
    const rawText = (
      el.innerText ||
      el.value ||
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      el.getAttribute('name') ||
      ''
    ).replace(/\\s+/g, ' ').trim();

    if (!rawText && !['input', 'textarea', 'select'].includes(tag)) continue;

    elements.push({
      id,
      tag,
      type: (el.getAttribute('type') || '').toLowerCase(),
      role: (el.getAttribute('role') || '').toLowerCase(),
      href: tag === 'a' ? (el.href || '').slice(0, 140) : '',
      text: rawText.slice(0, 75),
      x: cx,
      y: cy,
      w: Math.round(r.width),
      h: Math.round(r.height)
    });
    id++;
    if (id >= 120) break;
  }

  const iframes = [];
  for (const f of document.querySelectorAll('iframe')) {
    const r = f.getBoundingClientRect();
    const s = getComputedStyle(f);
    if (s.visibility === 'hidden' || s.display === 'none') continue;
    iframes.push({
      src: (f.getAttribute('src') || '').slice(0, 300),
      w: Math.round(r.width),
      h: Math.round(r.height)
    });
  }

  return {
    title: document.title || '',
    text: (document.body ? (document.body.innerText || '') : '').slice(0, 2500),
    elements,
    iframes
  };
}
"""


async def human_sleep(seconds, stop, pause_ctrl=None):
    """Sleep in small slices so Stop or Pause requests respond immediately."""
    end = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < end:
        if stop.is_set() or (pause_ctrl and pause_ctrl.manual_pause):
            return
        await asyncio.sleep(min(0.12, max(0.01, end - time.monotonic())))


async def human_move(page, mouse_pos, target_x, target_y, w=20, h=20):
    """Move the cursor along a gentle quadratic Bezier curve with micro-jitter instead of teleporting."""
    max_jx = min(8.0, max(1.0, w * 0.18))
    max_jy = min(6.0, max(1.0, h * 0.18))
    dest_x = target_x + random.uniform(-max_jx, max_jx)
    dest_y = target_y + random.uniform(-max_jy, max_jy)

    start_x, start_y = mouse_pos["x"], mouse_pos["y"]
    ctrl_x = (start_x + dest_x) / 2.0 + random.uniform(-45.0, 45.0)
    ctrl_y = (start_y + dest_y) / 2.0 + random.uniform(-35.0, 35.0)

    steps = random.randint(14, 24)
    for i in range(1, steps + 1):
        t = i / steps
        inv = 1.0 - t
        px = inv * inv * start_x + 2 * inv * t * ctrl_x + t * t * dest_x
        py = inv * inv * start_y + 2 * inv * t * ctrl_y + t * t * dest_y
        await page.mouse.move(px, py)
        await asyncio.sleep(random.uniform(0.004, 0.012))

    mouse_pos["x"] = dest_x
    mouse_pos["y"] = dest_y


async def human_click(page, mouse_pos, el):
    await human_move(page, mouse_pos, el["x"], el["y"], el.get("w", 20), el.get("h", 20))
    await asyncio.sleep(random.uniform(0.06, 0.15))
    await page.mouse.down()
    await asyncio.sleep(random.uniform(0.04, 0.10))
    await page.mouse.up()


async def human_type(page, mouse_pos, el, text, press_enter=False):
    await human_click(page, mouse_pos, el)
    await asyncio.sleep(random.uniform(0.10, 0.22))
    select_all = "Meta+A" if sys.platform == "darwin" else "Control+A"
    await page.keyboard.press(select_all)
    await asyncio.sleep(random.uniform(0.04, 0.09))
    await page.keyboard.press("Backspace")
    await asyncio.sleep(random.uniform(0.05, 0.12))

    for ch in str(text):
        await page.keyboard.type(ch)
        if ch == " ":
            await asyncio.sleep(random.uniform(0.085, 0.19))
        else:
            await asyncio.sleep(random.uniform(0.04, 0.105))

    if press_enter:
        await asyncio.sleep(random.uniform(0.16, 0.32))
        await page.keyboard.press("Enter")


async def decide(task, shot, url, elements, text, history, saved, plan_text, step_info):
    client = get_genai_client()
    el_lines = "\n".join(
        f'[{e["id"]}] <{e["tag"]}> {e["type"] or e.get("role", "")} "{e["text"]}"'.replace("  ", " ")
        + (f' href={e["href"]}' if e.get("href") else "")
        for e in elements
    )
    hist = "\n".join(history[-8:]) or "none"
    saved_lines = "\n".join(
        f'{i+1}. {s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}' for i, s in enumerate(saved)
    ) or "nothing saved yet"
    prompt = (
        f"TASK: {task}\nTODAY: {date.today().isoformat()}\n{step_info}\nCURRENT URL: {url}\n\n"
        f"PLAN (websites to visit):\n{plan_text}\n\n"
        f"SAVED ITEMS SO FAR:\n{saved_lines}\n\n"
        f"INTERACTIVE ELEMENTS:\n{el_lines}\n\n"
        f"PAGE TEXT (trimmed):\n{text}\n\nPREVIOUS STEPS:\n{hist}\n\nReply with ONE JSON action."
    )

    resp = None
    models = MODELS or [MODEL]
    for attempt in range(6):
        model_name = models[attempt % len(models)]
        try:
            print(f"   trying model: {model_name}")
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_name,
                    contents=[types.Part.from_bytes(data=shot, mime_type="image/png"), prompt],
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM + (FLIGHT_RULES if is_flight_task(task) else ""),
                        response_mime_type="application/json",
                        temperature=0.2,
                    ),
                ),
                timeout=45,
            )
            break
        except Exception as e:
            print(f"   {model_name} failed: {str(e)[:60]}")
            if attempt == 5:
                raise
            await asyncio.sleep(2)
    data = json.loads(resp.text)
    return data[0] if isinstance(data, list) else data


async def act(page, a, elements, mouse_pos, stop, pause_ctrl=None):
    t = a.get("action")
    if t == "goto":
        await page.goto(a["url"], wait_until="domcontentloaded", timeout=30000)
    elif t == "click":
        el = next((e for e in elements if e["id"] == a.get("id")), None)
        if not el:
            raise ValueError(f'Element id {a.get("id")} is not visible on screen')
        await human_click(page, mouse_pos, el)
    elif t == "type":
        el = next((e for e in elements if e["id"] == a.get("id")), None)
        if not el:
            raise ValueError(f'Input element id {a.get("id")} is not visible on screen')
        await human_type(page, mouse_pos, el, a.get("text", ""), press_enter=bool(a.get("enter")))
    elif t in ("scroll", "scroll_up"):
        direction = -1 if (t == "scroll_up" or str(a.get("direction", "down")).lower() == "up") else 1
        ticks = random.randint(3, 5)
        for _ in range(ticks):
            await page.mouse.wheel(0, direction * random.randint(130, 190))
            await asyncio.sleep(random.uniform(0.06, 0.14))
    elif t == "press":
        await page.keyboard.press(a["key"])
    elif t == "wait":
        await human_sleep(random.uniform(3.2, 4.6), stop, pause_ctrl)

    try:
        await page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    await human_sleep(random.uniform(1.5, 3.2), stop, pause_ctrl)


async def perceive(page):
    """Read the page (elements, text, title, iframes, screenshot) without mutating the DOM."""
    last = None
    for _ in range(3):
        try:
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=7000)
            except Exception:
                pass
            await page.wait_for_timeout(random.randint(900, 1400))
            snapshot = await page.evaluate(JS_EXTRACT)
            elements = snapshot.get("elements", [])
            title = snapshot.get("title", "")
            iframes = snapshot.get("iframes", [])
            text = snapshot.get("text", "")
            shot = await page.screenshot(caret="initial")
            return elements, text, shot, title, iframes
        except Exception as e:
            last = e
            await page.wait_for_timeout(1600)
    raise last


def attach_nav_monitor(page, nav_state):
    """Record main-frame HTTP status & headers so 429/403 rate limits trip the circuit breaker immediately."""
    def on_response(resp):
        try:
            if resp.frame == page.main_frame and resp.request.resource_type == "document":
                nav_state["status"] = resp.status
                nav_state["headers"] = dict(resp.headers)
                nav_state["url"] = resp.url
        except Exception:
            pass

    page.on("response", on_response)


async def check_page_blocked(page, text, title, iframes, nav_state):
    all_iframes = list(iframes or [])
    try:
        for fr in page.frames:
            if fr != page.main_frame and fr.url:
                if not any(fr.url in (x.get("src") or "") for x in all_iframes):
                    all_iframes.append({"src": fr.url, "w": 300, "h": 200})
    except Exception:
        pass

    status = nav_state.get("status") if nav_state else None
    headers = nav_state.get("headers") if nav_state else None
    return detect_block_from_signals(page.url, title, text, all_iframes, nav_status=status, nav_headers=headers)


async def run_agent(task, emit, confirm, stop, pause_ctrl=None, max_steps=45):
    """emit(event) sends updates to the UI. confirm(question) asks the human. stop is an asyncio.Event."""
    if pause_ctrl is None:
        pause_ctrl = PauseController()

    if not HAS_PATCHRIGHT and os.getenv("ALLOW_UNSAFE_PLAYWRIGHT") != "1":
        await emit({
            "type": "error",
            "message": "Patchright is not installed. Run 'pip install -r requirements.txt' in backend/ to launch stealth Chrome safely.",
        })
        return

    if BROWSER_LOCK.locked():
        await emit({
            "type": "error",
            "message": "Another browser session is already active. Finish or stop it before starting a new task.",
        })
        return

    async with BROWSER_LOCK:
        profile_dir = get_profile_dir()
        os.makedirs(profile_dir, exist_ok=True)
        channel = os.getenv("BROWSER_CHANNEL", "chrome").strip() or "chrome"

        async with async_playwright() as p:
            try:
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=profile_dir,
                    channel=channel,
                    headless=False,
                    no_viewport=True,
                )
            except Exception as e:
                await emit({
                    "type": "error",
                    "message": (
                        f"Could not launch real Google Chrome (channel='{channel}') with isolated profile: {str(e)[:140]}. "
                        "Install Google Chrome or set BROWSER_CHANNEL explicitly in backend/.env."
                    ),
                })
                return

            nav_state = {"status": None, "headers": {}, "url": ""}
            monitored_pages = set()

            def ensure_monitored(pg):
                if pg not in monitored_pages:
                    monitored_pages.add(pg)
                    attach_nav_monitor(pg, nav_state)

            page = context.pages[0] if context.pages else await context.new_page()
            ensure_monitored(page)

            new_pages = []

            def on_new_page(pg):
                ensure_monitored(pg)
                new_pages.append(pg)

            context.on("page", on_new_page)

            plan = plan_sites(task)
            if is_flight_task(task):
                max_steps = max(max_steps, 60)
            _start_host, start_url = plan[0]

            await emit({
                "type": "log",
                "step": 0,
                "level": "info",
                "message": f"plan: Sites to visit (isolated Chrome profile): {', '.join(h for h, _ in plan)}",
            })

            try:
                await page.goto(start_url, wait_until="domcontentloaded", timeout=30000)
                await emit({"type": "log", "step": 0, "level": "info", "message": f"goto: Opened start page {start_url}"})
            except Exception as e:
                await emit({
                    "type": "log",
                    "step": 0,
                    "level": "error",
                    "message": f"Initial load warning for {start_url}: {str(e)[:90]}",
                })

            history, errors = [], 0
            saved = []
            visited = set()
            skipped_hosts = set()
            nudges = 0
            booking_asked = False
            booking_approved = False
            booking_nudges = 0
            mouse_pos = {"x": random.uniform(220.0, 580.0), "y": random.uniform(160.0, 440.0)}

            try:
                for step in range(1, max_steps + 1):
                    if stop.is_set():
                        await emit({"type": "stopped"})
                        return

                    # Checkpoint 1: Manual Pause / Take Over before perceiving
                    if pause_ctrl.manual_pause:
                        try:
                            await page.bring_to_front()
                        except Exception:
                            pass
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "info",
                            "message": "pause: Paused for manual browser takeover",
                        })
                        decision = await pause_ctrl.wait_for_resume(
                            emit, step, pause_ctrl.reason, auto_blocked=False, can_skip=False, url=page.url
                        )
                        if decision == "stop" or stop.is_set():
                            await emit({"type": "stopped"})
                            return
                        nav_state["status"] = None
                        history.append(f"Step {step}: human took over manually and resumed on {page.url}")

                    # Follow the website if it opened a new tab
                    if new_pages:
                        page = new_pages[-1]
                        new_pages.clear()
                        ensure_monitored(page)
                        try:
                            await page.wait_for_load_state("domcontentloaded", timeout=10000)
                        except Exception:
                            pass
                        await page.bring_to_front()
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "info",
                            "message": "plan: The site opened a new tab, switched to it",
                        })
                    elif page.is_closed() and context.pages:
                        page = context.pages[-1]
                        ensure_monitored(page)

                    # 1. PERCEIVE
                    cur_host = host_of(page.url)
                    if cur_host:
                        visited.add(cur_host)
                    try:
                        elements, text, shot, title, iframes = await perceive(page)
                    except Exception as e:
                        errors += 1
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "error",
                            "message": f"Could not read the page: {str(e)[:80]}",
                        })
                        if errors >= 3:
                            await emit({"type": "error", "message": "Could not read the page. Stopping."})
                            return
                        continue

                    await emit({"type": "screenshot", "step": step, "image": base64.b64encode(shot).decode()})

                    def is_done_host(h):
                        if h in skipped_hosts:
                            return True
                        return any(h in v or v in h for v in visited if v)

                    pending = [(h, u) for h, u in plan if not is_done_host(h)]

                    # Checkpoint 2: ZERO-RETRY CIRCUIT BREAKER (Freeze immediately on CAPTCHA / 403 / 429)
                    block_reason = await check_page_blocked(page, text, title, iframes, nav_state)
                    site_skipped = False
                    while block_reason:
                        try:
                            await page.bring_to_front()
                        except Exception:
                            pass
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "error",
                            "message": f"shield: {block_reason}",
                        })
                        decision = await pause_ctrl.wait_for_resume(
                            emit,
                            step,
                            block_reason,
                            auto_blocked=True,
                            can_skip=len(pending) > 0,
                            url=page.url,
                        )
                        if decision == "stop" or stop.is_set():
                            await emit({"type": "stopped"})
                            return
                        if decision == "skip_site" and pending:
                            if cur_host:
                                skipped_hosts.add(cur_host)
                            next_host, next_url = pending[0]
                            history.append(f"Step {step}: human chose to skip blocked site {cur_host}; moving to {next_host}")
                            nav_state["status"] = None
                            await human_sleep(random.uniform(1.6, 2.8), stop, pause_ctrl)
                            await page.goto(next_url, wait_until="domcontentloaded", timeout=30000)
                            site_skipped = True
                            break

                        # Human clicked Resume -> reset stale HTTP status and re-verify before acting
                        nav_state["status"] = None
                        await human_sleep(1.0, stop, pause_ctrl)
                        try:
                            elements, text, shot, title, iframes = await perceive(page)
                            await emit({"type": "screenshot", "step": step, "image": base64.b64encode(shot).decode()})
                        except Exception:
                            pass
                        still_blocked = await check_page_blocked(page, text, title, iframes, nav_state)
                        if still_blocked:
                            block_reason = (
                                "Verification is still visible on this page. Finish completing it in the open Chrome window, "
                                "then click Resume."
                            )
                        else:
                            history.append(f"Step {step}: human completed verification on {page.url}")
                            block_reason = None

                    if site_skipped:
                        continue

                    pending = [(h, u) for h, u in plan if not is_done_host(h)]
                    plan_text = "\n".join(
                        f"{i+1}. {h} "
                        + (
                            "(skipped by user)"
                            if h in skipped_hosts
                            else "(visited)" if is_done_host(h) else f"(NOT visited yet, open with goto {u})"
                        )
                        for i, (h, u) in enumerate(plan)
                    )
                    step_info = f"STEP: {step} of {max_steps}"

                    # 2. DECIDE
                    try:
                        a = await decide(task, shot, page.url, elements, text, history, saved, plan_text, step_info)
                    except Exception as e:
                        errors += 1
                        await emit({"type": "log", "step": step, "level": "error", "message": f"LLM error: {e}"})
                        if errors >= 3:
                            await emit({"type": "error", "message": "Too many errors. Stopping."})
                            return
                        continue

                    # Checkpoint 3: If user clicked Pause while Gemini was thinking, withhold stale action and re-perceive
                    if pause_ctrl.manual_pause:
                        try:
                            await page.bring_to_front()
                        except Exception:
                            pass
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "info",
                            "message": "pause: Paused before executing next action so you can take over safely",
                        })
                        decision = await pause_ctrl.wait_for_resume(
                            emit, step, pause_ctrl.reason, auto_blocked=False, can_skip=False, url=page.url
                        )
                        if decision == "stop" or stop.is_set():
                            await emit({"type": "stopped"})
                            return
                        nav_state["status"] = None
                        history.append(f"Step {step}: human paused and resumed on {page.url}")
                        continue

                    await emit({
                        "type": "log",
                        "step": step,
                        "level": "info",
                        "message": f'{a.get("action")}: {a.get("thought", "")}',
                    })

                    # Finished?
                    if a.get("action") == "done":
                        if pending and nudges < 2:
                            nudges += 1
                            names = ", ".join(h for h, _ in pending)
                            history.append(
                                f"Step {step}: you tried to finish but these sites are NOT visited yet: "
                                f"{names}. Use goto to open the next one."
                            )
                            await emit({
                                "type": "log",
                                "step": step,
                                "level": "info",
                                "message": f"plan: Not finished, still need to visit {names}",
                            })
                            continue

                        if is_flight_task(task) and saved:
                            if not booking_asked:
                                booking_asked = True
                                _tbl, cheapest_saved = build_comparison(saved)
                                best = cheapest_saved or saved[0]
                                ok = await confirm(
                                    f'Best option: {best["product"]} at {best["price"]}. '
                                    "Continue to the booking page? I will stop before payment so you can finish it yourself."
                                )
                                if ok:
                                    booking_approved = True
                                    history.append(
                                        f'Step {step}: the human APPROVED. Now select this flight ({best["product"]}, '
                                        f'{best["price"]}), continue ONLY until the passenger details or payment page, '
                                        "then use 'handoff'. Do not use 'done'."
                                    )
                                    await emit({
                                        "type": "log",
                                        "step": step,
                                        "level": "info",
                                        "message": "plan: You approved. Moving to the booking page...",
                                    })
                                    continue
                                history.append(f"Step {step}: the human said NO to booking.")
                            elif booking_approved and booking_nudges < 3:
                                booking_nudges += 1
                                history.append(
                                    f"Step {step}: the human approved booking. Do NOT finish yet. Select the flight and "
                                    "continue until the passenger details or payment page, then use 'handoff'."
                                )
                                await emit({
                                    "type": "log",
                                    "step": step,
                                    "level": "info",
                                    "message": "plan: Still need to reach the booking page",
                                })
                                continue

                        result = a.get("result", "")
                        table, cheapest = build_comparison(saved)
                        if table:
                            await emit({"type": "log", "step": step, "level": "data", "message": table})
                            if cheapest:
                                result = (result + "\n\n" if result else "") + (
                                    f'Lowest price found: {cheapest["product"]} on {cheapest["site"]} '
                                    f'at {cheapest["price"]}.'
                                )
                        elif saved and not result:
                            result = "Saved items:\n" + "\n".join(
                                f'{s["site"]} | {s["product"]} | {s["price"]} | {s["link"]}' for s in saved
                            )
                        await emit({"type": "done", "result": result})
                        return

                    # Save an item
                    if a.get("action") == "save":
                        site = a.get("site") or host_of(page.url)
                        item = {
                            "site": str(site),
                            "product": str(a.get("product", "unknown")),
                            "price": str(a.get("price", "unknown")),
                            "link": str(a.get("link") or page.url),
                        }
                        saved.append(item)
                        history.append(f'Step {step}: saved -> {item["site"]} | {item["product"]} | {item["price"]}')
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "data",
                            "message": f'{item["site"]} | {item["product"]} | {item["price"]} | {item["link"]}',
                        })
                        errors = 0
                        continue

                    if a.get("action") == "extract":
                        history.append(f'Step {step}: extracted -> {a.get("data")}')
                        await emit({"type": "log", "step": step, "level": "data", "message": str(a.get("data"))})
                        continue

                    if a.get("action") == "ask_human":
                        ok = await confirm(a.get("question", "Continue?"))
                        history.append(f"Step {step}: asked human, answer={'yes' if ok else 'no'}")
                        if is_flight_task(task) and saved:
                            booking_asked = True
                            booking_approved = ok
                        continue

                    # Safety: never type into password, card, OTP or UPI fields
                    if a.get("action") == "type":
                        el = next((e for e in elements if e["id"] == a.get("id")), None)
                        if el and (el["type"] == "password" or PRIVATE_FIELD.search(el["text"])):
                            history.append(
                                f"Step {step}: BLOCKED typing into a private field ({el['text']}). "
                                "Use 'handoff' so the human enters it."
                            )
                            await emit({
                                "type": "log",
                                "step": step,
                                "level": "error",
                                "message": "Blocked: the agent never types passwords, cards or OTPs.",
                            })
                            continue

                    # Quarantined Handoff: stays inside the isolated real Chrome window by default
                    if a.get("action") == "handoff":
                        msg = a.get("message") or "Please complete the rest yourself."
                        try:
                            await page.wait_for_load_state("networkidle", timeout=8000)
                        except Exception:
                            pass
                        try:
                            await page.bring_to_front()
                        except Exception:
                            pass
                        stuck = ""
                        try:
                            body = await page.inner_text("body")
                            if re.search(r"\bloading\b", body[:600], re.I):
                                stuck = (
                                    "\n\nNote: the page was still showing 'Loading' when I handed over. "
                                    "Try refreshing (F5) inside the open NaviAgent Chrome window."
                                )
                        except Exception:
                            pass

                        opened = False
                        if os.getenv("OPEN_IN_DEFAULT_BROWSER", "0") == "1" and page.url.startswith("http"):
                            try:
                                opened = bool(webbrowser.open(page.url))
                            except Exception:
                                opened = False

                        if opened:
                            tail = (
                                "\n\nOpened this booking page in your default browser (OPEN_IN_DEFAULT_BROWSER=1). "
                                "Enter passenger details and complete payment there."
                            )
                        else:
                            tail = (
                                stuck
                                + "\n\nThe isolated NaviAgent Chrome window stays open in the foreground for you to finish "
                                "(up to 15 minutes, or until you close the window) so your session cookies stay intact "
                                "and your personal browser stays completely untouched."
                            )
                        await emit({"type": "done", "result": msg + tail + "\n\nPage link: " + page.url})
                        if opened:
                            return
                        deadline = time.time() + 900
                        while time.time() < deadline and not stop.is_set() and not page.is_closed():
                            await asyncio.sleep(1)
                        return

                    # Human-in-the-loop for sensitive clicks
                    if a.get("action") == "click":
                        el = next((e for e in elements if e["id"] == a.get("id")), None)
                        if el and SENSITIVE.search(el["text"]):
                            ok = await confirm(f'The agent wants to click "{el["text"]}". Allow?')
                            if not ok:
                                history.append(f"Step {step}: human DENIED click on {el['text']}")
                                continue

                    # 3. ACT (with human physics & pacing)
                    try:
                        await act(page, a, elements, mouse_pos, stop, pause_ctrl)
                        errors = 0
                        history.append(f"Step {step}: {a.get('action')} OK ({a.get('thought', '')})")
                    except Exception as e:
                        errors += 1
                        history.append(f"Step {step}: {a.get('action')} FAILED: {str(e)[:100]}")
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "error",
                            "message": f"Action failed: {str(e)[:100]}",
                        })
                        if errors >= 3:
                            await emit({"type": "error", "message": "3 failures in a row. Stopping."})
                            return

                table, _ = build_comparison(saved)
                if table:
                    await emit({"type": "log", "step": max_steps, "level": "data", "message": table})
                await emit({"type": "error", "message": "Reached the step limit. Partial results are shown above."})
            finally:
                try:
                    await context.close()
                except Exception:
                    pass


if __name__ == "__main__":
    async def cli_emit(ev):
        if ev["type"] != "screenshot":
            print(ev)

    async def cli_confirm(q):
        return input(q + " (y/n): ").lower() == "y"

    user_task = input("Task: ")
    asyncio.run(run_agent(user_task, cli_emit, cli_confirm, asyncio.Event()))