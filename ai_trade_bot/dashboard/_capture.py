"""One-shot Playwright screenshot of the live cockpit (run while the dashboard is up on 5050)."""
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "screenshots"
OUT.mkdir(exist_ok=True)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 1680, "height": 1050},
            device_scale_factor=2,  # retina; sharper Inter rendering
            color_scheme="dark",
        )
        page = ctx.new_page()
        page.goto("http://127.0.0.1:5050/", wait_until="networkidle", timeout=30000)
        # Give the dynamic widgets a beat to populate from /api/* + sockets
        page.wait_for_timeout(2500)
        # Above-the-fold capture (true viewport, not full-page)
        page.screenshot(path=str(OUT / "dashboard_top.png"), full_page=False)
        # Full-page capture (the entire dashboard scroll)
        page.screenshot(path=str(OUT / "dashboard_full.png"), full_page=True)
        browser.close()
    print("OK", OUT / "dashboard_top.png", OUT / "dashboard_full.png")


if __name__ == "__main__":
    main()
