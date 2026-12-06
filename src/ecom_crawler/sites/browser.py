from contextlib import asynccontextmanager
from pathlib import Path


@asynccontextmanager
async def open_page(profile: Path, headless: bool = True):
    """A Chromium page with a saved profile, so cookies (and a solved captcha) last between runs."""
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            str(profile), headless=headless, locale="vi-VN", timezone_id="Asia/Ho_Chi_Minh"
        )
        try:
            yield ctx.pages[0] if ctx.pages else await ctx.new_page()
        finally:
            await ctx.close()


async def wait_for_user(page, url: str, instructions: str) -> None:
    """Open `url` in a visible browser and wait until the user closes the window."""
    await page.goto(url)
    print(f"{instructions}\nThen close the browser window to save the session.")
    await page.wait_for_event("close", timeout=0)
