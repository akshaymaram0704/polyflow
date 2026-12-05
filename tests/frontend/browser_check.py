"""Browser integration against a running, seeded API (optional playwright extra)."""

import argparse
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright


async def check(base_url, output):
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1440, "height": 1100})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(base_url + "/dashboard#/traders")
        await page.wait_for_function(
            "document.querySelector('#board-status')?.textContent.includes('refreshes')"
        )
        assert await page.locator("#lb tbody tr").count() > 0
        assert "API request failed" not in await page.locator("#lb tbody").inner_text()
        output.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(output / "leaderboard.png"), full_page=True)
        # Real request failure must not silently become an empty success.
        await page.route(
            "**/traders/leaderboard**",
            lambda route: route.fulfill(
                status=503, content_type="application/json", body='{"detail":"Test outage"}'
            ),
        )
        await page.locator("#refresh-board").click()
        await page.wait_for_function(
            "document.querySelector('#board-status')?.textContent.includes('unavailable')"
        )
        assert "request failed" in await page.locator("#lb tbody").inner_text()
        await page.unroute("**/traders/leaderboard**")
        await page.route(
            "**/traders/leaderboard**",
            lambda route: route.fulfill(status=200, content_type="application/json", body="[]"),
        )
        await page.locator("#refresh-board").click()
        await page.wait_for_function(
            "document.querySelector('#lb tbody')?.textContent.includes('No scored wallets')"
        )
        await page.unroute("**/traders/leaderboard**")
        # Retry works after an error and a legitimate empty response.
        await page.locator("#refresh-board").click()
        await page.wait_for_function("document.querySelector('#lb tbody tr details') !== null")
        await page.goto(base_url + "/dashboard#/copy")
        await page.wait_for_selector("#copy-form")
        await page.screenshot(path=str(output / "paper-copying.png"), full_page=True)
        await page.locator("#copy-connect").click()
        await page.wait_for_function(
            "document.querySelector('#copy-status')?.textContent !== 'Operator access required.'"
        )
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.goto(base_url + "/dashboard#/traders")
        await page.wait_for_selector("#lb")
        await page.screenshot(path=str(output / "leaderboard-mobile.png"), full_page=True)
        assert not errors, errors
        print("PASS: real API rendering, error, empty, retry, paper controls, mobile; no JS errors")
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8743")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(check(args.url, args.output))
