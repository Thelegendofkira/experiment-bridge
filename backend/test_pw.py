import asyncio
import os
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from patchright.async_api import async_playwright
from agent import get_profile_dir


async def main():
    profile_dir = get_profile_dir()
    os.makedirs(profile_dir, exist_ok=True)
    channel = os.getenv("BROWSER_CHANNEL", "chrome").strip() or "chrome"
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            channel=channel,
            headless=False,
            no_viewport=True,
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto("https://duckduckgo.com", wait_until="domcontentloaded")
        await page.screenshot(path="test.png")
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())