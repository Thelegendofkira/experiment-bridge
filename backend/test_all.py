import asyncio
import os
import struct
import time
import zlib
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

SKIP_KEYWORDS = (
    "tts", "image", "imagen", "live", "audio", "native",
    "transcribe", "embedding", "veo", "robotics", "aqa", "vision-001",
)
TIMEOUT_SEC = 10
MAX_CONCURRENT = 6


def make_tiny_png():
    """Build a valid 16x16 RGB PNG in memory to test vision input."""
    w, h = 16, 16
    raw = b"".join(b"\x00" + b"\x40\x80\xff" * w for _ in range(h))

    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


async def test_one(sem, client, name, in_acct, img_part, cfg):
    async with sem:
        t0 = time.perf_counter()
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=name,
                    contents=[img_part, 'Reply with JSON: {"ok": true}'],
                    config=cfg,
                ),
                timeout=TIMEOUT_SEC,
            )
            dt = time.perf_counter() - t0
            preview = (resp.text or "").strip().replace("\n", " ")[:35]
            return ("PASS", name, in_acct, dt, preview)
        except asyncio.TimeoutError:
            dt = time.perf_counter() - t0
            return ("FAIL", name, in_acct, dt, f"TIMEOUT after {TIMEOUT_SEC}s")
        except Exception as e:
            dt = time.perf_counter() - t0
            err = str(e).replace("\n", " ")[:65]
            return ("FAIL", name, in_acct, dt, err)


async def main():
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("ERROR: GEMINI_API_KEY is missing in backend/.env", flush=True)
        return

    client = genai.Client(api_key=api_key)

    env_single = os.getenv("GEMINI_MODEL", "").strip()
    env_list = [m.strip() for m in os.getenv("GEMINI_MODELS", "").split(",") if m.strip()]
    configured = list(dict.fromkeys(([env_single] if env_single else []) + env_list))

    print("Listing models available on your API key...", flush=True)
    listed_all = set()
    discovered = []
    try:
        models = await asyncio.wait_for(
            asyncio.to_thread(lambda: list(client.models.list())),
            timeout=15,
        )
        for m in models:
            name = m.name.replace("models/", "")
            listed_all.add(name)
            low = name.lower()
            if any(s in low for s in SKIP_KEYWORDS):
                continue
            if any(k in low for k in ("flash", "hydrogen", "pro")):
                discovered.append(name)
    except Exception as e:
        print(f"ERROR calling models.list(): {e}", flush=True)
        return

    discovered.sort()
    to_test = list(dict.fromkeys(configured + discovered))

    print(f"Configured in .env : {', '.join(configured) or '(none)'}", flush=True)
    print(f"Discovered ({len(discovered):>2})   : {', '.join(discovered)}", flush=True)
    print(f"\nTesting {len(to_test)} models in parallel (timeout={TIMEOUT_SEC}s each)...\n", flush=True)
    print(f"{'STATUS':<6} {'MODEL':<34} {'IN_ACCOUNT':<10} {'TIME':<7} DETAIL", flush=True)
    print("-" * 100, flush=True)

    img_part = types.Part.from_bytes(data=make_tiny_png(), mime_type="image/png")
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.2,
    )

    sem = asyncio.Semaphore(MAX_CONCURRENT)
    tasks = [
        test_one(sem, client, name, "YES" if name in listed_all else "NO", img_part, cfg)
        for name in to_test
    ]
    results = await asyncio.gather(*tasks)

    # Show PASS first (fastest -> slowest), then FAIL
    results.sort(key=lambda r: (0 if r[0] == "PASS" else 1, r[3]))
    working = []
    for status, name, in_acct, dt, detail in results:
        print(f"{status:<6} {name:<34} {in_acct:<10} {dt:5.2f}s  {detail}", flush=True)
        if status == "PASS":
            working.append(name)

    print("-" * 100, flush=True)
    if working:
        top = working[:4]
        print("\nFastest working models — paste these into backend/.env:", flush=True)
        print(f"GEMINI_MODEL={top[0]}", flush=True)
        print(f"GEMINI_MODELS={','.join(top)}", flush=True)
    else:
        print("\nNo models passed. Check your GEMINI_API_KEY, quota, or network/proxy.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())