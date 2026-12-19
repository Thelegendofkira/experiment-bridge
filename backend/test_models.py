import asyncio
import base64
import os
import sys
import time
from dotenv import load_dotenv
from google import genai
from google.genai import types

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
if not API_KEY:
    print("ERROR: GEMINI_API_KEY is missing in backend/.env", flush=True)
    sys.exit(1)

# Minimal valid 1x1 PNG to test NaviAgent's multimodal (screenshot + JSON) requirement
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

CANDIDATE_MODELS = [
    "gemini-helium",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-decision-1",
    "gemini-live-1",
    "gemini-live-duplex-1",
    "gemini-4-live",
    "gemini-4-live-translate",
    "gemini-3.8-live",
    "gemini-3.8-live-extended-thinking",
    "gemini-3.1-flash-live-preview",
    "gemini-3.5-live-translate-preview",
]

PER_CALL_TIMEOUT = 10.0
MAX_CONCURRENCY = 6


def discover_extra_models(client):
    """Discover exact Gemma 4 and extra Gemini generateContent model IDs on this key."""
    extras = []
    try:
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "")
            methods = getattr(m, "supported_generation_methods", None) or []
            low = name.lower()
            if "gemma-4" in low or ("gemini" in low and "generateContent" in methods):
                if name not in CANDIDATE_MODELS and name not in extras:
                    extras.append(name)
    except Exception as e:
        print(f"Note: client.models.list() skipped ({str(e)[:100]})", flush=True)

    gemma4 = [m for m in extras if "gemma-4" in m.lower()][:6]
    others = [m for m in extras if "gemma-4" not in m.lower()][:6]
    return gemma4 + others


async def probe_model(client, sem, model_name):
    """Test image+JSON first (NaviAgent requirement); only check text-only on 400/unsupported errors."""
    async with sem:
        t0 = time.perf_counter()
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=TINY_PNG, mime_type="image/png"),
                        'Reply with JSON: {"ok": true}',
                    ],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.0,
                        max_output_tokens=32,
                    ),
                ),
                timeout=PER_CALL_TIMEOUT,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            text = (resp.text or "").strip().replace("\n", " ")[:60]
            return ("NAVI_READY", ms, model_name, text)
        except asyncio.TimeoutError:
            ms = int((time.perf_counter() - t0) * 1000)
            return ("TIMEOUT", ms, model_name, f"Timed out after {PER_CALL_TIMEOUT:.0f}s")
        except Exception as e_mm:
            err_mm = str(e_mm).replace("\n", " ")[:120]
            low = err_mm.lower()
            # Skip second call if model doesn't exist, is unauthorized, or has no quota
            if any(k in low for k in ("404", "not_found", "not found", "429", "quota", "403", "permission")):
                ms = int((time.perf_counter() - t0) * 1000)
                return ("FAIL", ms, model_name, err_mm)

        # Only reach here if model exists but rejected image or JSON mode -> test plain text
        t1 = time.perf_counter()
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_name,
                    contents="Reply with OK",
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        max_output_tokens=16,
                    ),
                ),
                timeout=PER_CALL_TIMEOUT,
            )
            ms = int((time.perf_counter() - t1) * 1000)
            text = (resp.text or "").strip().replace("\n", " ")[:40]
            return ("TEXT_ONLY", ms, model_name, f"{text} | mm_err={err_mm[:55]}")
        except asyncio.TimeoutError:
            ms = int((time.perf_counter() - t1) * 1000)
            return ("TIMEOUT", ms, model_name, f"Text fallback timed out after {PER_CALL_TIMEOUT:.0f}s")
        except Exception as e_txt:
            ms = int((time.perf_counter() - t1) * 1000)
            err_txt = str(e_txt).replace("\n", " ")[:120]
            return ("FAIL", ms, model_name, err_txt)


async def main_async():
    client = genai.Client(api_key=API_KEY)
    extras = await asyncio.to_thread(discover_extra_models, client)
    models_to_test = CANDIDATE_MODELS + extras

    print(f"Testing {len(models_to_test)} models concurrently (timeout={PER_CALL_TIMEOUT:.0f}s)...\n", flush=True)
    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    tasks = [asyncio.create_task(probe_model(client, sem, name)) for name in models_to_test]

    results = []
    for coro in asyncio.as_completed(tasks):
        res = await coro
        status, ms, name, detail = res
        results.append(res)
        print(f"[{status:10}] {ms:5} ms | {name:36} | {detail}", flush=True)

    navi_ready = sorted([r for r in results if r[0] == "NAVI_READY"], key=lambda x: x)
    text_only = sorted([r for r in results if r[0] == "TEXT_ONLY"], key=lambda x: x)

    print("\n" + "=" * 76, flush=True)
    print("SUMMARY — WORKING MODELS FOR NAVIAGENT (Image + JSON, fastest first):", flush=True)
    print("=" * 76, flush=True)
    if navi_ready:
        for _st, ms, name, _det in navi_ready:
            print(f"  OK  {ms:5} ms  {name}", flush=True)
        recommended = ",".join(name for _, _, name, _ in navi_ready[:3])
        print(f"\nSuggested backend/.env line:\n  GEMINI_MODELS={recommended}", flush=True)
    else:
        print("  None of the tested models passed Image + JSON mode.", flush=True)

    if text_only:
        print("\nWORKING (Text-Only — not compatible with screenshot+JSON mode):", flush=True)
        for _st, ms, name, _det in text_only:
            print(f"  TXT {ms:5} ms  {name}", flush=True)


if __name__ == "__main__":
    asyncio.run(main_async())