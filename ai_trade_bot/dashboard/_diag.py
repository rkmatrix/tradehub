"""Inspect the live dashboard for JS errors, failed fetches, and slow rendering."""
from playwright.sync_api import sync_playwright


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": 1680, "height": 1050}).new_page()

        errs, console, network = [], [], []
        page.on("pageerror", lambda e: errs.append(("pageerror", str(e))))
        page.on("console", lambda msg: console.append((msg.type, msg.text)))
        page.on("requestfailed", lambda r: network.append(("FAIL", r.url, r.failure)))
        page.on("response", lambda r: r.status >= 400 and network.append((r.status, r.url, "")))

        page.goto("http://127.0.0.1:5050/", wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(6000)

        print("=== pageerrors ===")
        for e in errs:
            print("  ", e)
        print("=== console ({}) ===".format(len(console)))
        for kind, text in console[-25:]:
            print(f"  [{kind}] {text}")
        print("=== failed/4xx/5xx requests ===")
        for n in network:
            print("  ", n)

        # snapshot the dynamic state
        for sel in ["#bot-status-label", "#bot-pid", "#kpi-equity", "#signal-row"]:
            try:
                txt = page.eval_on_selector(sel, "el => el.textContent.trim().slice(0,80)")
                print(f"  DOM {sel}: {txt!r}")
            except Exception as ex:
                print(f"  DOM {sel}: ERR {ex}")

        browser.close()


if __name__ == "__main__":
    main()
