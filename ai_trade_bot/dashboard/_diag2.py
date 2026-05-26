"""Verify ticker panel is fully populated."""
from playwright.sync_api import sync_playwright


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(viewport={"width": 1680, "height": 1050}).new_page()
    errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto("http://127.0.0.1:5050/", wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(4000)
    print("page errors:", errs)
    print("count badge:", page.eval_on_selector("#tickers-count", "el => el.textContent"))
    print("ticker list:")
    print(page.eval_on_selector("#ticker-list", "el => el.innerText.slice(0, 400)"))
    browser.close()
