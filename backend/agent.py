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
import uuid
import webbrowser
from datetime import date
from urllib import error as urlerror
from urllib import request as urlrequest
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

from planner import (
    PLANNER_INIT_SYSTEM,
    PLANNER_REPLAN_SYSTEM,
    PlannerStore,
    StallMonitor,
    build_fallback_plan,
    compute_dom_hash,
    compute_text_hash,
)

load_dotenv()

MODEL = (os.getenv("GEMINI_MODEL") or os.getenv("GEMINI_FAST_MODEL") or "gemini-3.1-flash-lite").strip()
MODELS = [
    m.strip()
    for m in os.getenv("GEMINI_MODELS", f"{MODEL},gemini-3.5-flash-lite").split(",")
    if m.strip()
]
THINKING_BUDGET = int(os.getenv("GEMINI_THINKING_BUDGET", "1024"))
PLANNER_THINKING_BUDGET = int(os.getenv("GEMINI_PLANNER_THINKING_BUDGET", "2048"))
RUNS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")

_GENAI_CLIENT = None
_DISCOVERED_LOCAL_MODEL = None
BROWSER_LOCK = asyncio.Lock()

# Words that make us ask the human before clicking (includes 'send' for emails/messages)
SENSITIVE = re.compile(r"\b(submit|pay|buy|purchase|order|confirm|delete|checkout|book|send)\b", re.I)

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
    "gmail": "https://mail.google.com",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "myntra": "https://www.myntra.com",
    "ajio": "https://www.ajio.com",
    "nykaa": "https://www.nykaa.com",
    "airbnb": "https://www.airbnb.co.in",
    "makemytrip": "https://www.makemytrip.com",
    "goibibo": "https://www.goibibo.com",
    "cleartrip": "https://www.cleartrip.com",
    "google flights": "https://www.google.com/travel/flights",
}
DEFAULT_START = "https://duckduckgo.com"

# Flight requests
FLIGHT_WORDS = re.compile(r"\bflights?\b|\bairfare\b|\bairlines?\b|\bair ticket", re.I)


def get_local_llm_info():
    return {
        "enabled": os.getenv("LOCAL_LLM_ENABLED", "1").strip() == "1",
        "url": os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:11434").strip(),
        "model": os.getenv("LOCAL_LLM_MODEL", "qwen2.5:14b").strip(),
    }


def get_genai_client():
    global _GENAI_CLIENT
    if genai is None:
        raise RuntimeError("google-genai is not installed. Run: pip install -r requirements.txt")
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key.lower() == "local":
        raise RuntimeError("GEMINI_API_KEY is missing or set to 'local'")
    if _GENAI_CLIENT is None:
        _GENAI_CLIENT = genai.Client(api_key=api_key)
    return _GENAI_CLIENT


def extract_json_object(raw_text):
    """Parse JSON action reliably even if wrapped in <think>...</think> or markdown fences."""
    txt = str(raw_text or "").strip()
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S | re.I).strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I).strip()
    try:
        data = json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, flags=re.S)
        if not m:
            raise
        data = json.loads(m.group(0))
    return data[0] if isinstance(data, list) else data


def _http_json(url, payload=None, timeout=30):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urlrequest.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urlrequest.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _discover_ollama_qwen_tag(base_url, fallback_model):
    """Query Ollama /api/tags to find the exact installed Qwen 14B tag if default 404s."""
    global _DISCOVERED_LOCAL_MODEL
    if _DISCOVERED_LOCAL_MODEL:
        return _DISCOVERED_LOCAL_MODEL
    try:
        tags_resp = _http_json(f"{base_url.rstrip('/')}/api/tags", payload=None, timeout=5)
        names = [str(m.get("name", "")) for m in tags_resp.get("models", []) if m.get("name")]
        for candidate in names:
            low = candidate.lower()
            if "qwen" in low and "14" in low:
                _DISCOVERED_LOCAL_MODEL = candidate
                return candidate
        for candidate in names:
            if "qwen" in candidate.lower():
                _DISCOVERED_LOCAL_MODEL = candidate
                return candidate
        if names:
            _DISCOVERED_LOCAL_MODEL = names[0]
            return names[0]
    except Exception:
        pass
    return fallback_model


def _call_local_qwen_sync(system_text, user_prompt, preserve_think=False):
    """Call local Ollama or OpenAI-compatible Qwen 14B.
    When preserve_think=True (Thinker/Re-Planner), omits Ollama's 'format: json' so Qwen3 emits <think> reasoning."""
    info = get_local_llm_info()
    base_url = info["url"].rstrip("/")
    model_name = info["model"] or "qwen2.5:14b"

    if "/v1" in base_url or base_url.endswith("/chat/completions"):
        endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
        body = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_text},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 900 if preserve_think else 380,
        }
        if not preserve_think:
            body["response_format"] = {"type": "json_object"}
        res = _http_json(endpoint, payload=body, timeout=45 if preserve_think else 35)
        content = res["choices"][0]["message"]["content"]
        return extract_json_object(content), model_name

    endpoint = f"{base_url}/api/chat"

    def build_ollama_payload(m_name):
        payload = {
            "model": m_name,
            "messages": [
                {"role": "system", "content": system_text},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {"temperature": 0.1, "num_predict": 1000 if preserve_think else 450},
        }
        if not preserve_think:
            payload["format"] = "json"
        return payload

    timeout_s = 45 if preserve_think else 35
    try:
        res = _http_json(endpoint, payload=build_ollama_payload(model_name), timeout=timeout_s)
        used_model = model_name
    except urlerror.HTTPError as he:
        if he.code != 404:
            raise
        discovered = _discover_ollama_qwen_tag(base_url, model_name)
        res = _http_json(endpoint, payload=build_ollama_payload(discovered), timeout=timeout_s)
        used_model = discovered

    content = (res.get("message") or {}).get("content", "")
    return extract_json_object(content), used_model


async def call_local_qwen_fallback(system_text, user_prompt, preserve_think=False):
    return await asyncio.to_thread(_call_local_qwen_sync, system_text, user_prompt, preserve_think)


async def invoke_llm_json(
    system_text,
    user_prompt,
    shot=None,
    shot_mime="image/jpeg",
    thinking_budget=0,
    timeout_s=None,
    on_model_note=None,
    preserve_local_think=False,
):
    """Unified Cloud Gemini -> Local Qwen 14B JSON caller shared by Executor and Thinker."""
    models = [
        m.strip()
        for m in os.getenv("GEMINI_MODELS", ",".join(MODELS or [MODEL])).split(",")
        if m.strip()
    ] or [MODEL]

    local_info = get_local_llm_info()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    last_cloud_err = None
    req_timeout = timeout_s or (45 if thinking_budget > 0 else 30)

    if api_key and api_key.lower() != "local" and genai is not None:
        try:
            client = get_genai_client()
            contents = [types.Part.from_bytes(data=shot, mime_type=shot_mime), user_prompt] if shot else [user_prompt]
            for model_name in models:
                try:
                    cfg_kwargs = dict(
                        system_instruction=system_text,
                        response_mime_type="application/json",
                        temperature=0.2,
                    )
                    if hasattr(types, "ThinkingConfig"):
                        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=int(thinking_budget))

                    resp = await asyncio.wait_for(
                        client.aio.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=types.GenerateContentConfig(**cfg_kwargs),
                        ),
                        timeout=req_timeout,
                    )
                    return extract_json_object(resp.text)
                except Exception as e:
                    if "thinking" in str(e).lower():
                        try:
                            resp = await asyncio.wait_for(
                                client.aio.models.generate_content(
                                    model=model_name,
                                    contents=contents,
                                    config=types.GenerateContentConfig(
                                        system_instruction=system_text,
                                        response_mime_type="application/json",
                                        temperature=0.2,
                                    ),
                                ),
                                timeout=req_timeout,
                            )
                            return extract_json_object(resp.text)
                        except Exception as inner_e:
                            e = inner_e
                    last_cloud_err = e
                    print(f"   {model_name} failed: {str(e)[:70]}")
                    await asyncio.sleep(0.3)
        except Exception as client_err:
            last_cloud_err = client_err

    if local_info["enabled"]:
        try:
            action_obj, used_local = await call_local_qwen_fallback(
                system_text, user_prompt, preserve_think=preserve_local_think
            )
            if on_model_note:
                await on_model_note(f"model: Cloud Gemini unavailable; used local backup ({used_local})")
            return action_obj
        except Exception as local_err:
            if last_cloud_err is not None:
                raise RuntimeError(
                    f"Cloud Gemini failed ({str(last_cloud_err)[:80]}) and Local Qwen backup failed ({str(local_err)[:80]})"
                ) from local_err
            raise

    if last_cloud_err is not None:
        raise last_cloud_err
    get_genai_client()
    raise RuntimeError("No LLM configured")


async def thinker_init_plan(task, site_plan, on_model_note=None):
    """Run Step 0 Thinker in parallel with Chrome startup to build goal.json + outcome milestones."""
    sites_str = ", ".join(f"{h} ({u})" for h, u in site_plan)
    prompt = f"TODAY: {date.today().isoformat()}\nTASK: {task}\nPLANNED SITES: {sites_str}\n\nOutput the JSON milestone plan."
    budget = int(os.getenv("GEMINI_PLANNER_THINKING_BUDGET", str(PLANNER_THINKING_BUDGET)))
    try:
        res = await invoke_llm_json(
            PLANNER_INIT_SYSTEM,
            prompt,
            shot=None,
            thinking_budget=budget,
            timeout_s=15,
            on_model_note=on_model_note,
            preserve_local_think=True,
        )
        if isinstance(res, dict) and isinstance(res.get("steps"), list) and res["steps"]:
            return res
    except Exception as e:
        print(f"   Step 0 Thinker fallback ({str(e)[:70]})")
    return build_fallback_plan(task, site_plan)


async def thinker_replan(store, shot, url, elements, text, history, saved, stall_reason, on_model_note=None):
    """Wake Thinker on stall/loop threshold: reads full goal.json + plan.json + live screen and rewrites plan + next_action."""
    el_lines = "\n".join(format_element_line(e) for e in elements)
    hist = "\n".join(history[-12:]) or "none"
    saved_lines = "\n".join(f"{i+1}. {format_saved_item(s)}" for i, s in enumerate(saved)) or "none"
    prompt = (
        f"STALL REASON: {stall_reason}\n"
        f"TODAY: {date.today().isoformat()}\n"
        f"CURRENT URL: {url}\n\n"
        f"IMMUTABLE GOAL (goal.json):\n{json.dumps(store.goal, indent=2)}\n\n"
        f"CURRENT PLAN (plan.json):\n{json.dumps(store.plan, indent=2)}\n\n"
        f"SAVED ITEMS:\n{saved_lines}\n\n"
        f"INTERACTIVE ELEMENTS:\n{el_lines}\n\n"
        f"PAGE TEXT:\n{text[:1800]}\n\n"
        f"RECENT STEPS:\n{hist}\n\n"
        "Diagnose why it stalled, rewrite remaining_steps, and return the immediate corrective next_action JSON."
    )
    budget = int(os.getenv("GEMINI_PLANNER_THINKING_BUDGET", str(PLANNER_THINKING_BUDGET)))
    return await invoke_llm_json(
        PLANNER_REPLAN_SYSTEM,
        prompt,
        shot=shot,
        shot_mime="image/jpeg",
        thinking_budget=budget,
        timeout_s=45,
        on_model_note=on_model_note,
        preserve_local_think=True,
    )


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


class StuckDetector:
    """Kept for backward compatibility with Plan 02 tests; triggers Thinking Mode on A->A or A->B->A->B cycles."""

    def __init__(self):
        self.sigs = []
        self.thinking_turns_left = 0
        self.warning = ""

    def record_action(self, action_obj, elements, url):
        act_type = str(action_obj.get("action", ""))
        if act_type in ("save", "extract", "ask_human", "done", "handoff"):
            self.warning = ""
            return False

        el_id = action_obj.get("id")
        target_key = ""
        if el_id is not None:
            el = next((e for e in elements if e["id"] == el_id), None)
            if el:
                target_key = f'{el.get("tag")}:{el.get("label") or el.get("text", "")[:30]}'
            else:
                target_key = f"id:{el_id}"
        elif act_type == "goto":
            target_key = str(action_obj.get("url", ""))
        elif act_type in ("scroll", "scroll_up"):
            target_key = str(action_obj.get("direction", "down"))
        elif act_type == "press":
            target_key = str(action_obj.get("key", ""))

        sig = (act_type, target_key, host_of(url))
        self.sigs.append(sig)
        if len(self.sigs) > 8:
            self.sigs.pop(0)

        if act_type not in ("scroll", "scroll_up") and len(self.sigs) >= 2 and self.sigs[-1] == self.sigs[-2]:
            self.thinking_turns_left = 2
            self.warning = (
                f"LOOP DETECTED: You repeated {act_type} on '{target_key}' with no progress. "
                "Inspect field labels vs val carefully and try a different element."
            )
            return True

        if len(self.sigs) >= 4 and self.sigs[-4:-2] == self.sigs[-2:]:
            self.thinking_turns_left = 2
            act_a, target_a, _host_a = self.sigs[-2]
            act_b, target_b, _host_b = self.sigs[-1]
            self.warning = (
                f"CYCLE DETECTED: You are alternating between {act_a}({target_a}) and {act_b}({target_b}). "
                "Stop repeating this cycle! Check the screen for a validation error, empty/uncommitted field, "
                "or blocking modal, and try a different element."
            )
            return True

        self.warning = ""
        return False

    def record_error(self, err_msg):
        self.thinking_turns_left = 2
        self.warning = f"PREVIOUS ACTION ERROR: {str(err_msg)[:90]}. Pick a different visible element or approach."

    def consume_thinking_budget(self, recovery_budget=1024):
        if self.thinking_turns_left > 0 and recovery_budget > 0:
            self.thinking_turns_left -= 1
            return recovery_budget, True
        return 0, False


def is_flight_task(task):
    return bool(FLIGHT_WORDS.search(task))


def flights_url(task):
    q = task if re.search(r"round|return", task, re.I) else task + " one way"
    return "https://www.google.com/travel/flights?q=" + quote(q)


def host_of(url):
    return urlparse(url).netloc.lower().replace("www.", "")


def plan_sites(task):
    """Find every website named in the prompt, in the order the user wrote them.
    Ignores email domains (preceded by '@'). Falls back to DuckDuckGo if none are named."""
    found = []
    for m in re.finditer(r"https?://[^\s\"']+", task):
        found.append((m.start(), m.group(0)))
    for m in re.finditer(r"(?<![@\w.-])\b((?:[a-z0-9-]+\.)+(?:com|in|co\.in|org|net))\b", task.lower()):
        found.append((m.start(), "https://" + m.group(1)))
    hosts_so_far = " ".join(host_of(u) for _, u in found)
    low = task.lower()
    for name, url in KNOWN_SITES.items():
        match = re.search(rf"(?<!@)\b{re.escape(name)}\b", low)
        if match and name.replace(" ", "") not in hosts_so_far:
            found.append((match.start(), url))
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


def format_saved_item(s):
    base = f'{s["site"]} | {s["product"]} | {s["price"]}'
    if s.get("notes"):
        base += f' ({s["notes"]})'
    base += f' | {s["link"]}'
    return base


def normalize_saved_items(action_obj, default_site, default_url):
    """Accept either batch {'items': [...]} or single-item save fields."""
    raw_items = action_obj.get("items")
    if isinstance(raw_items, list) and raw_items:
        source = [x for x in raw_items if isinstance(x, dict)]
    else:
        source = [action_obj]

    normalized = []
    for entry in source:
        normalized.append({
            "site": str(entry.get("site") or action_obj.get("site") or default_site),
            "product": str(entry.get("product", "unknown")),
            "price": str(entry.get("price", "unknown")),
            "notes": str(entry.get("notes", "") or "").strip(),
            "link": str(entry.get("link") or default_url),
        })
    return normalized


def build_comparison(saved):
    """Sort saved items by price (lowest first). Returns (table_text, cheapest_item_or_None)."""
    priced = [(parse_price(s["price"]), s) for s in saved]
    priced = [(p, s) for p, s in priced if p is not None]
    if not priced:
        return "", None
    priced.sort(key=lambda x: x[0])
    lines = ["Comparison (lowest price first):"]
    for i, (_, s) in enumerate(priced, 1):
        lines.append(f"{i}. {format_saved_item(s)}")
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


SYSTEM = """You are NaviAgent, a fast browser Executor working through ONE active milestone at a time.
Reply with ONE JSON object only (include "step_done": true on your action whenever the ACTIVE STEP's DONE WHEN condition is now satisfied):
{"thought": "...", "action": "goto", "url": "https://...", "step_done": false}
{"thought": "...", "action": "click", "id": 12, "step_done": false}
{"thought": "...", "action": "type", "id": 5, "text": "hello", "enter": true, "step_done": false}
{"thought": "...", "action": "scroll", "direction": "down", "step_done": false}
{"thought": "...", "action": "press", "key": "Enter", "step_done": false}
{"thought": "...", "action": "go_back", "step_done": false}
{"thought": "...", "action": "close_tab", "step_done": false}
{"thought": "...", "action": "save", "items": [{"site": "amazon.in", "product": "...", "price": "Rs 499", "notes": "4.5*, free delivery", "link": "https://..."}], "step_done": true}
{"thought": "...", "action": "extract", "data": "...", "step_done": false}
{"thought": "...", "action": "ask_human", "question": "..."}
{"thought": "...", "action": "wait", "step_done": false}
{"thought": "...", "action": "handoff", "message": "..."}
{"thought": "...", "action": "done", "result": "..."}

Rules:
- Focus strictly on the ACTIVE STEP and obey all HARD CONSTRAINTS. Do not jump ahead to NEXT STEP PREVIEW.
- Pick element ids strictly from INTERACTIVE ELEMENTS. Read label="..." vs val="..." carefully.
- Fill each distinct form field by its own id; set "enter": true for search boxes or tag/chip inputs that commit on Enter.
- Batch save all items from a results page in ONE "save" call using "items": [...]. Put ratings/taxes/cancellation in "notes".
- Use "close_tab" after inspecting a detail tab, or "go_back" to return to results.
- Never enter passwords, cards, or OTPs—use "handoff" when login or payment is required. Never repeat a failed click."""

FLIGHT_RULES = """
FLIGHT TASKS (extra rules):
- Convert relative dates using TODAY. Default to ONE-WAY unless round trip was requested.
- Use "wait" on Loading/redirect screens (up to 3 times).
- Save the 3 best flights in one "save" action (airline, times, stops in "product", fare in "price"), then use "ask_human" before proceeding to booking.
- If approved, advance ONLY to passenger details or payment, then use "handoff". Never click final Pay."""

# Read-only JavaScript: pierces open Shadow DOM, preserves label vs val, and captures empty contenteditable boxes WITHOUT mutating DOM
JS_EXTRACT = r"""
() => {
  const sel = [
    'a[href]', 'button', 'input', 'textarea', 'select', 'summary',
    '[role="button"]', '[role="link"]', '[role="option"]', '[role="tab"]',
    '[role="menuitem"]', '[role="checkbox"]', '[role="radio"]', '[role="combobox"]',
    '[role="textbox"]', '[contenteditable="true"]', '[contenteditable=""]'
  ].join(', ');

  const candidates = [];
  const collect = (root) => {
    if (!root || candidates.length >= 480) return;
    for (const el of root.querySelectorAll(sel)) {
      candidates.push(el);
      if (candidates.length >= 480) break;
    }
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) collect(el.shadowRoot);
      if (candidates.length >= 480) return;
    }
    if (root === document) {
      for (const el of root.querySelectorAll('div, span, li, td')) {
        if (candidates.length >= 480) break;
        const cs = getComputedStyle(el);
        if (cs.cursor === 'pointer' && el.children.length <= 2) {
          candidates.push(el);
        }
      }
    }
  };
  collect(document);

  const deepElementFromPoint = (x, y) => {
    let cur = document.elementFromPoint(x, y);
    while (cur && cur.shadowRoot && cur.shadowRoot.elementFromPoint) {
      const inner = cur.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === cur) break;
      cur = inner;
    }
    return cur;
  };

  const isRelated = (a, b) => {
    if (!a || !b) return false;
    let n = b;
    while (n) {
      if (n === a) return true;
      n = n.parentNode || n.host || null;
    }
    n = a;
    while (n) {
      if (n === b) return true;
      n = n.parentNode || n.host || null;
    }
    return false;
  };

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
    const topEl = deepElementFromPoint(cx, cy);
    if (topEl && !isRelated(el, topEl)) continue;

    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const ceAttr = el.getAttribute('contenteditable');
    const isEditable = ceAttr === 'true' || ceAttr === '' || el.isContentEditable;
    const isField = ['input', 'textarea', 'select'].includes(tag) || isEditable || role === 'textbox' || role === 'combobox';

    let label = (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('name') ||
      el.getAttribute('title') ||
      ''
    ).replace(/\s+/g, ' ').trim();
    if (!label && el.id) {
      const lblEl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lblEl) label = (lblEl.innerText || '').replace(/\s+/g, ' ').trim();
    }

    const val = (
      ['input', 'textarea', 'select'].includes(tag)
        ? (el.value || '')
        : isEditable
          ? (el.innerText || '')
          : ''
    ).replace(/\s+/g, ' ').trim();

    const inner = (el.innerText || '').replace(/\s+/g, ' ').trim();
    const rawText = (isField ? (label || val || inner) : (inner || label || val)).slice(0, 75);

    if (!rawText && !isField) continue;

    elements.push({
      id,
      tag: isEditable && tag === 'div' ? 'editable' : tag,
      type: (el.getAttribute('type') || (isEditable ? 'contenteditable' : '')).toLowerCase(),
      role,
      href: tag === 'a' ? (el.href || '').slice(0, 140) : '',
      label: label.slice(0, 50),
      val: isField ? val.slice(0, 60) : '',
      text: rawText,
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

    steps = random.randint(12, 20)
    for i in range(1, steps + 1):
        t = i / steps
        inv = 1.0 - t
        px = inv * inv * start_x + 2 * inv * t * ctrl_x + t * t * dest_x
        py = inv * inv * start_y + 2 * inv * t * ctrl_y + t * t * dest_y
        await page.mouse.move(px, py)
        await asyncio.sleep(random.uniform(0.003, 0.009))

    mouse_pos["x"] = dest_x
    mouse_pos["y"] = dest_y


async def human_click(page, mouse_pos, el):
    await human_move(page, mouse_pos, el["x"], el["y"], el.get("w", 20), el.get("h", 20))
    await asyncio.sleep(random.uniform(0.05, 0.12))
    await page.mouse.down()
    await asyncio.sleep(random.uniform(0.035, 0.085))
    await page.mouse.up()


async def human_type(page, mouse_pos, el, text, press_enter=False, clear_first=True):
    await human_click(page, mouse_pos, el)
    await asyncio.sleep(random.uniform(0.08, 0.16))
    if clear_first and el.get("val") and el.get("tag") in ("input", "textarea", "editable"):
        select_all = "Meta+A" if sys.platform == "darwin" else "Control+A"
        await page.keyboard.press(select_all)
        await asyncio.sleep(random.uniform(0.03, 0.07))
        await page.keyboard.press("Backspace")
        await asyncio.sleep(random.uniform(0.04, 0.09))

    for ch in str(text):
        await page.keyboard.type(ch)
        if ch == " ":
            await asyncio.sleep(random.uniform(0.055, 0.12))
        else:
            await asyncio.sleep(random.uniform(0.025, 0.065))

    if press_enter:
        await asyncio.sleep(random.uniform(0.12, 0.24))
        await page.keyboard.press("Enter")


def format_element_line(e):
    desc = f'[{e["id"]}] <{e["tag"]}>'
    kind = e.get("type") or e.get("role", "")
    if kind:
        desc += f" {kind}"
    if e.get("label") and ("val" in e and (e["val"] != "" or e["tag"] in ("input", "textarea", "select", "editable"))):
        desc += f' label="{e["label"]}" val="{e.get("val", "")}"'
    else:
        desc += f' "{e.get("text", "")}"'
    if e.get("href"):
        desc += f' href={e["href"]}'
    return desc.replace("  ", " ")


async def decide(
    task,
    shot,
    url,
    elements,
    text,
    history,
    saved,
    plan_text,
    step_info,
    thinking_budget=0,
    loop_warning="",
    shot_mime="image/jpeg",
    on_model_note=None,
    active_step_context="",
):
    system_text = SYSTEM + (FLIGHT_RULES if is_flight_task(task) else "")
    el_lines = "\n".join(format_element_line(e) for e in elements)
    hist = "\n".join(history[-12:]) or "none"
    saved_lines = "\n".join(
        f"{i+1}. {format_saved_item(s)}" for i, s in enumerate(saved)
    ) or "nothing saved yet"
    warn_block = f"\nWARNING: {loop_warning}\n" if loop_warning else ""

    # Narrow Executor view: when active_step_context is supplied, hide the full plan so the model stays focused
    if active_step_context:
        mission_block = f"{active_step_context}\n\nSITE STATUS:\n{plan_text}"
    else:
        mission_block = f"TASK: {task}\n\nPLAN:\n{plan_text}"

    prompt = (
        f"TODAY: {date.today().isoformat()}\n{step_info}\nCURRENT URL: {url}\n"
        f"{warn_block}\n"
        f"{mission_block}\n\n"
        f"SAVED ITEMS:\n{saved_lines}\n\n"
        f"INTERACTIVE ELEMENTS:\n{el_lines}\n\n"
        f"PAGE TEXT:\n{text}\n\nPREVIOUS STEPS:\n{hist}\n\nReply with ONE JSON action."
    )

    return await invoke_llm_json(
        system_text,
        prompt,
        shot=shot,
        shot_mime=shot_mime,
        thinking_budget=thinking_budget,
        on_model_note=on_model_note,
        preserve_local_think=False,
    )


async def act(page, context, a, elements, mouse_pos, stop, pause_ctrl=None):
    """Execute browser action and return the active page (in case close_tab switched tabs)."""
    t = a.get("action")
    if t == "goto":
        await page.goto(a["url"], wait_until="domcontentloaded", timeout=30000)
        await human_sleep(random.uniform(1.2, 2.0), stop, pause_ctrl)
        return page

    if t == "click":
        el = next((e for e in elements if e["id"] == a.get("id")), None)
        if not el:
            raise ValueError(f'Element id {a.get("id")} is not visible on screen')
        prev_url = page.url
        await human_click(page, mouse_pos, el)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=4000)
        except Exception:
            pass
        delay = random.uniform(1.2, 2.1) if page.url != prev_url or el.get("href") else random.uniform(0.55, 0.95)
        await human_sleep(delay, stop, pause_ctrl)
        return page

    if t == "type":
        el = next((e for e in elements if e["id"] == a.get("id")), None)
        if not el:
            raise ValueError(f'Input element id {a.get("id")} is not visible on screen')
        press_enter = bool(a.get("enter"))
        await human_type(page, mouse_pos, el, a.get("text", ""), press_enter=press_enter)
        if press_enter:
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=4500)
            except Exception:
                pass
            await human_sleep(random.uniform(1.1, 1.9), stop, pause_ctrl)
        else:
            await human_sleep(random.uniform(0.35, 0.65), stop, pause_ctrl)
        return page

    if t in ("scroll", "scroll_up"):
        direction = -1 if (t == "scroll_up" or str(a.get("direction", "down")).lower() == "up") else 1
        ticks = random.randint(3, 5)
        for _ in range(ticks):
            await page.mouse.wheel(0, direction * random.randint(140, 200))
            await asyncio.sleep(random.uniform(0.045, 0.10))
        await human_sleep(random.uniform(0.35, 0.65), stop, pause_ctrl)
        return page

    if t == "press":
        await page.keyboard.press(a["key"])
        await human_sleep(random.uniform(0.5, 0.9), stop, pause_ctrl)
        return page

    if t == "go_back":
        try:
            await page.go_back(wait_until="domcontentloaded", timeout=10000)
        except Exception:
            pass
        await human_sleep(random.uniform(0.8, 1.4), stop, pause_ctrl)
        return page

    if t == "close_tab":
        open_pages = [pg for pg in context.pages if not pg.is_closed()]
        if len(open_pages) > 1:
            await page.close()
            remaining = [pg for pg in context.pages if not pg.is_closed()]
            page = remaining[-1]
            try:
                await page.bring_to_front()
            except Exception:
                pass
            await human_sleep(random.uniform(0.3, 0.55), stop, pause_ctrl)
        else:
            try:
                await page.go_back(wait_until="domcontentloaded", timeout=8000)
            except Exception:
                pass
            await human_sleep(random.uniform(0.5, 0.9), stop, pause_ctrl)
        return page

    if t == "wait":
        await human_sleep(random.uniform(2.8, 4.0), stop, pause_ctrl)
        return page

    raise ValueError(f"Unsupported action: {t}")


async def perceive(page):
    """Read the page (elements, text, title, iframes, JPEG screenshot) with zero DOM mutation and no double-sleep."""
    last = None
    for _ in range(3):
        try:
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            try:
                ready = await page.evaluate("() => document.readyState")
                if ready == "loading":
                    await page.wait_for_timeout(300)
            except Exception:
                pass
            snapshot = await page.evaluate(JS_EXTRACT)
            elements = snapshot.get("elements", [])
            title = snapshot.get("title", "")
            iframes = snapshot.get("iframes", [])
            text = snapshot.get("text", "")
            shot = await page.screenshot(type="jpeg", quality=65, caret="initial")
            return elements, text, shot, title, iframes
        except Exception as e:
            last = e
            await page.wait_for_timeout(900)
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


async def run_agent(task, emit, confirm, stop, pause_ctrl=None, max_steps=45, task_id=None):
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

    run_id = str(task_id or uuid.uuid4().hex[:12])
    store = PlannerStore(os.path.join(RUNS_DIR, run_id))
    stall_monitor = StallMonitor()

    async with BROWSER_LOCK:
        profile_dir = get_profile_dir()
        os.makedirs(profile_dir, exist_ok=True)
        channel = os.getenv("BROWSER_CHANNEL", "chrome").strip() or "chrome"

        plan = plan_sites(task)
        if is_flight_task(task):
            max_steps = max(max_steps, 60)
        _start_host, start_url = plan[0]

        async def init_note(msg):
            await emit({"type": "log", "step": 0, "level": "info", "message": msg})

        # Launch Step 0 Thinker in parallel with Chrome launch & start-page navigation (~0s net latency)
        skip_remote_init = host_of(start_url).startswith("127.0.0.1") or host_of(start_url).startswith("localhost")
        planner_task = (
            asyncio.create_task(thinker_init_plan(task, plan, on_model_note=init_note))
            if not skip_remote_init
            else None
        )

        async with async_playwright() as p:
            try:
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=profile_dir,
                    channel=channel,
                    headless=False,
                    no_viewport=True,
                )
            except Exception as e:
                if planner_task and not planner_task.done():
                    planner_task.cancel()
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

            await emit({
                "type": "log",
                "step": 0,
                "level": "info",
                "message": f"plan: Sites to visit (isolated Chrome profile): {', '.join(h for h, _ in plan)}",
            })

            try:
                await page.goto(start_url, wait_until="domcontentloaded", timeout=30000)
                await human_sleep(random.uniform(0.9, 1.5), stop, pause_ctrl)
                await emit({"type": "log", "step": 0, "level": "info", "message": f"goto: Opened start page {start_url}"})
            except Exception as e:
                await emit({
                    "type": "log",
                    "step": 0,
                    "level": "error",
                    "message": f"Initial load warning for {start_url}: {str(e)[:90]}",
                })

            # Collect Step 0 Thinker output and persist immutable goal.json + live plan.json
            init_plan = await planner_task if planner_task else build_fallback_plan(task, plan)
            store.write_goal(
                task,
                hard_constraints=init_plan.get("hard_constraints", []),
                success_criteria=init_plan.get("success_criteria", task),
            )
            store.write_plan(init_plan.get("steps", []))
            active_m = store.get_active_step()
            await emit({
                "type": "log",
                "step": 0,
                "level": "info",
                "message": (
                    f"planner: Created goal.json + {len(store.plan['steps'])} milestones in runs/{run_id}/ | "
                    f"Active #1: {active_m['goal'] if active_m else 'done'}"
                ),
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
            cached_snapshot = None
            pending_stall_reason = None

            try:
                for step in range(1, max_steps + 1):
                    if stop.is_set():
                        await emit({"type": "stopped"})
                        return

                    # Checkpoint 1: Manual Pause / Take Over before perceiving
                    if pause_ctrl.manual_pause:
                        cached_snapshot = None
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
                        store.sync_if_modified()
                        stall_monitor.reset_milestone()
                        pending_stall_reason = None
                        history.append(f"Step {step}: human took over manually and resumed on {page.url}")

                    # Hot-reload plan.json if edited externally mid-run
                    if store.sync_if_modified():
                        stall_monitor.reset_milestone()
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "info",
                            "message": "planner: Detected external edit to plan.json and reloaded active step",
                        })

                    # Follow the website if it opened a new tab
                    if new_pages:
                        cached_snapshot = None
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
                            "message": f"plan: The site opened a new tab ({len(context.pages)} open), switched to it",
                        })
                    elif page.is_closed() and context.pages:
                        cached_snapshot = None
                        page = context.pages[-1]
                        ensure_monitored(page)

                    # 1. PERCEIVE (reuse snapshot if previous turn was non-mutating like save/extract/premature done)
                    cur_host = host_of(page.url)
                    if cur_host:
                        visited.add(cur_host)
                    if cached_snapshot is not None:
                        elements, text, shot, title, iframes = cached_snapshot
                        cached_snapshot = None
                    else:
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

                        await emit({
                            "type": "screenshot",
                            "step": step,
                            "mime": "image/jpeg",
                            "image": base64.b64encode(shot).decode(),
                        })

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
                            await human_sleep(random.uniform(1.2, 2.0), stop, pause_ctrl)
                            await page.goto(next_url, wait_until="domcontentloaded", timeout=30000)
                            site_skipped = True
                            break

                        nav_state["status"] = None
                        await human_sleep(0.8, stop, pause_ctrl)
                        try:
                            elements, text, shot, title, iframes = await perceive(page)
                            await emit({
                                "type": "screenshot",
                                "step": step,
                                "mime": "image/jpeg",
                                "image": base64.b64encode(shot).decode(),
                            })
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
                    open_tab_count = len([pg for pg in context.pages if not pg.is_closed()])
                    step_info = f"STEP: {step} of {max_steps} | OPEN TABS: {open_tab_count}"

                    async def log_model_note(msg):
                        await emit({"type": "log", "step": step, "level": "info", "message": msg})

                    # 2. DECIDE — Thinker Re-Planner if stall threshold breached, else Fast Executor (0-thinking)
                    a = None
                    if pending_stall_reason:
                        reason_now = pending_stall_reason
                        pending_stall_reason = None
                        if store.can_replan():
                            await emit({
                                "type": "log",
                                "step": step,
                                "level": "info",
                                "message": f"planner: Stall threshold hit ({reason_now}); waking Thinker to rewrite plan.json",
                            })
                            try:
                                replan_out = await thinker_replan(
                                    store,
                                    shot,
                                    page.url,
                                    elements,
                                    text,
                                    history,
                                    saved,
                                    reason_now,
                                    on_model_note=log_model_note,
                                )
                                store.apply_replan(replan_out.get("remaining_steps", []))
                                stall_monitor.reset_milestone()
                                diag = str(replan_out.get("diagnosis", "")).strip()
                                await emit({
                                    "type": "log",
                                    "step": step,
                                    "level": "info",
                                    "message": f"planner: Rewrote plan.json (v{store.plan['version']}): {diag[:120]}",
                                })
                                history.append(f"Step {step}: Thinker re-planned ({diag[:90]})")
                                if isinstance(replan_out.get("next_action"), dict) and replan_out["next_action"].get("action"):
                                    a = replan_out["next_action"]
                            except Exception as rp_err:
                                await emit({
                                    "type": "log",
                                    "step": step,
                                    "level": "error",
                                    "message": f"planner: Re-plan failed ({str(rp_err)[:80]}), continuing with Thinking Mode",
                                })
                        else:
                            # Hard cap reached (max 3/task or 1/milestone) -> ask human to intervene safely
                            await emit({
                                "type": "log",
                                "step": step,
                                "level": "error",
                                "message": f"planner: Re-plan cap reached after {reason_now}. Pausing for human takeover.",
                            })
                            pause_ctrl.request_pause(
                                f"Agent stalled ({reason_now}) and reached its re-plan limit. "
                                "Fix the step manually in Chrome, then click Resume."
                            )
                            cached_snapshot = None
                            continue

                    if a is None:
                        store.increment_active_attempts()
                        active_ctx = store.get_executor_context()
                        try:
                            a = await decide(
                                task,
                                shot,
                                page.url,
                                elements,
                                text,
                                history,
                                saved,
                                plan_text,
                                step_info,
                                thinking_budget=0,
                                shot_mime="image/jpeg",
                                on_model_note=log_model_note,
                                active_step_context=active_ctx,
                            )
                        except Exception as e:
                            errors += 1
                            await emit({"type": "log", "step": step, "level": "error", "message": f"LLM error: {e}"})
                            if errors >= 3:
                                await emit({"type": "error", "message": "Too many errors. Stopping."})
                                return
                            continue

                    # Checkpoint 3: If user clicked Pause while LLM was thinking, withhold stale action and re-perceive
                    if pause_ctrl.manual_pause:
                        cached_snapshot = None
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
                        store.sync_if_modified()
                        stall_monitor.reset_milestone()
                        history.append(f"Step {step}: human paused and resumed on {page.url}")
                        continue

                    await emit({
                        "type": "log",
                        "step": step,
                        "level": "info",
                        "message": f'{a.get("action")}: {a.get("thought", "")}',
                    })

                    # Premature "done" guard: block done if plan.json still has pending milestones
                    if a.get("action") == "done":
                        if store.has_pending_steps():
                            nxt_step, _all_done = store.advance_active_step()
                            stall_monitor.reset_milestone()
                            cached_snapshot = (elements, text, shot, title, iframes)
                            await emit({
                                "type": "log",
                                "step": step,
                                "level": "info",
                                "message": f"planner: Blocked premature done; advancing to milestone #{nxt_step['id']}: {nxt_step['goal']}",
                            })
                            history.append(f"Step {step}: advanced to next milestone ({nxt_step['goal']})")
                            continue

                        if pending and nudges < 2:
                            nudges += 1
                            names = ", ".join(h for h, _ in pending)
                            history.append(
                                f"Step {step}: you tried to finish but these sites are NOT visited yet: "
                                f"{names}. Use goto to open the next one."
                            )
                            cached_snapshot = (elements, text, shot, title, iframes)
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
                                    cached_snapshot = (elements, text, shot, title, iframes)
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
                                cached_snapshot = (elements, text, shot, title, iframes)
                                await emit({
                                    "type": "log",
                                    "step": step,
                                    "level": "info",
                                    "message": "plan: Still need to reach the booking page",
                                })
                                continue

                        store.advance_active_step()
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
                            result = "Saved items:\n" + "\n".join(format_saved_item(s) for s in saved)
                        await emit({"type": "done", "result": result})
                        return

                    async def maybe_advance_milestone():
                        if bool(a.get("step_done")):
                            nxt_m, all_done = store.advance_active_step()
                            stall_monitor.reset_milestone()
                            if nxt_m:
                                await emit({
                                    "type": "log",
                                    "step": step,
                                    "level": "info",
                                    "message": f"planner: Completed milestone -> Next #{nxt_m['id']}: {nxt_m['goal']}",
                                })
                            elif all_done:
                                await emit({
                                    "type": "log",
                                    "step": step,
                                    "level": "info",
                                    "message": "planner: All plan.json milestones marked done",
                                })

                    # Batch or single Save (caches perception so next step skips redundant screenshot)
                    if a.get("action") == "save":
                        new_items = normalize_saved_items(a, host_of(page.url), page.url)
                        for item in new_items:
                            saved.append(item)
                            await emit({
                                "type": "log",
                                "step": step,
                                "level": "data",
                                "message": format_saved_item(item),
                            })
                        history.append(f"Step {step}: saved {len(new_items)} item(s) on {host_of(page.url)}")
                        await maybe_advance_milestone()
                        cached_snapshot = (elements, text, shot, title, iframes)
                        errors = 0
                        continue

                    if a.get("action") == "extract":
                        history.append(f'Step {step}: extracted -> {a.get("data")}')
                        await maybe_advance_milestone()
                        cached_snapshot = (elements, text, shot, title, iframes)
                        await emit({"type": "log", "step": step, "level": "data", "message": str(a.get("data"))})
                        continue

                    if a.get("action") == "ask_human":
                        ok = await confirm(a.get("question", "Continue?"))
                        history.append(f"Step {step}: asked human, answer={'yes' if ok else 'no'}")
                        await maybe_advance_milestone()
                        cached_snapshot = (elements, text, shot, title, iframes)
                        if is_flight_task(task) and saved:
                            booking_asked = True
                            booking_approved = ok
                        continue

                    # Safety: never type into password, card, OTP or UPI fields
                    if a.get("action") == "type":
                        el = next((e for e in elements if e["id"] == a.get("id")), None)
                        field_desc = f'{el.get("label", "")} {el.get("text", "")}' if el else ""
                        if el and (el["type"] == "password" or PRIVATE_FIELD.search(field_desc)):
                            history.append(
                                f"Step {step}: BLOCKED typing into a private field ({field_desc.strip()}). "
                                "Use 'handoff' so the human enters it."
                            )
                            cached_snapshot = (elements, text, shot, title, iframes)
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

                    # Human-in-the-loop for sensitive clicks (Submit, Pay, Book, Send, Delete...)
                    if a.get("action") == "click":
                        el = next((e for e in elements if e["id"] == a.get("id")), None)
                        label_or_text = f'{el.get("label", "")} {el.get("text", "")}'.strip() if el else ""
                        if el and SENSITIVE.search(label_or_text):
                            ok = await confirm(f'The agent wants to click "{label_or_text}". Allow?')
                            if not ok:
                                history.append(f"Step {step}: human DENIED click on {label_or_text}")
                                cached_snapshot = (elements, text, shot, title, iframes)
                                continue

                    # Record DOM fingerprint & check calculated stall thresholds
                    dom_h = compute_dom_hash(page.url, elements, text)
                    txt_h = compute_text_hash(text)
                    stall_reason = stall_monitor.record_step(a, elements, host_of(page.url), dom_h, txt_h)
                    if stall_reason:
                        pending_stall_reason = stall_reason
                        await emit({
                            "type": "log",
                            "step": step,
                            "level": "error",
                            "message": f"loop: {stall_reason}",
                        })
                        # Freeze before repeating the bad action so Thinker can inspect & rewrite cleanly
                        cached_snapshot = (elements, text, shot, title, iframes)
                        continue

                    # 3. ACT (with action-aware stealth pacing)
                    try:
                        page = await act(page, context, a, elements, mouse_pos, stop, pause_ctrl)
                        ensure_monitored(page)
                        errors = 0
                        detail = ""
                        if a.get("action") == "type":
                            detail = f' text="{str(a.get("text", ""))[:30]}" id={a.get("id")}'
                        elif a.get("id") is not None:
                            detail = f' id={a.get("id")}'
                        history.append(f"Step {step}: {a.get('action')}{detail} OK ({a.get('thought', '')[:70]})")
                        await maybe_advance_milestone()
                    except Exception as e:
                        errors += 1
                        err_stall = stall_monitor.record_error(e)
                        if err_stall:
                            pending_stall_reason = err_stall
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