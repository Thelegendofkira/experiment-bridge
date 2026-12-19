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
    "transcribe", "embedding", "veo", "robotics", "aqa",
)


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


def main():
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("ERROR: GEMINI_API_KEY is missing in backend/.env")
        return

    client = genai.Client(api_key=api_key)

    # 1. Read whatever models are currently configured in backend/.env
    env_single = os.getenv("GEMINI_MODEL", "").strip()
    env_list = [m.strip() for m in os.getenv("GEMINI_MODELS", "").split(",") if m.strip()]
    configured = list(dict.fromkeys(([env_single] if env_single else []) + env_list))

    # 2. Discover all models actually available on this API key
    listed_all = set()
    discovered = []
    try:
        for m in client.models.list():
            name = m.name.replace("models/", "")
            listed_all.add(name)
            low = name.lower()
            if any(s in low for s in SKIP_KEYWORDS):
                continue
            if any(k in low for k in ("flash", "pro", "hydrogen", "gemma")):
                discovered.append(name)
    except Exception as e:
        print(f"ERROR calling models.list(): {e}")
        return

    discovered.sort()
    to_test = list(dict.fromkeys(configured + discovered))

    print(f"Found {len(discovered)} candidate models on your API key.")
    print(f"Testing {len(to_test)} models with Vision (PNG) + JSON output...\n")
    print(f"{'STATUS':<6} {'MODEL':<34} {'IN_ACCOUNT':<10} {'TIME':<7} DETAIL")
    print("-" * 95)

    img_part = types.Part.from_bytes(data=make_tiny_png(), mime_type="image/png")
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.2,
    )

    working = []
    for name in to_test:
        in_acct = "YES" if name in listed_all else "NO"
        t0 = time.perf_counter()
        try:
            resp = client.models.generate_content(
                model=name,
                contents=[img_part, 'Reply with JSON: {"ok": true}'],
                config=cfg,
            )
            dt = time.perf_counter() - t0
            preview = (resp.text or "").strip().replace("\n", " ")[:35]
            print(f"{'PASS':<6} {name:<34} {in_acct:<10} {dt:5.2f}s  {preview}")
            working.append((dt, name))
        except Exception as e:
            dt = time.perf_counter() - t0
            err = str(e).replace("\n", " ")[:60]
            print(f"{'FAIL':<6} {name:<34} {in_acct:<10} {dt:5.2f}s  {err}")

    print("-" * 95)
    if working:
        working.sort(key=lambda x: x[0])
        top = [m for _, m in working[:4]]
        print("\nFastest working models — paste these into backend/.env:")
        print(f"GEMINI_MODEL={top[0]}")
        print(f"GEMINI_MODELS={','.join(top)}")
    else:
        print("\nNo models passed. Check your GEMINI_API_KEY, billing/quota, or network proxy.")


if __name__ == "__main__":
    main()