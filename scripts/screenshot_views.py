"""Screenshot each Streamlit view for the GitHub Pages preview.

Run: uv run python scripts/screenshot_views.py
Requires the Streamlit app running at localhost:8501.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

APP_URL = "http://localhost:8501"
OUT_DIR = Path(__file__).resolve().parents[1] / "docs" / "screenshots"

VIEWS = [
    ("prop-hit", "Prop Hit %"),
    ("parlays", "Parlays"),
    ("dk-props", "DK Props"),
    ("recent-form", "Recent Form"),
    ("teams", "Teams"),
    ("players", "Players"),
    ("leaderboards", "Leaderboards"),
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1600, "height": 1600},
            device_scale_factor=2,
        )
        page.goto(APP_URL, wait_until="networkidle")
        page.wait_for_timeout(4000)  # Streamlit initial render + data load

        for slug, label in VIEWS:
            # Click the view radio option by its label text.
            page.locator("label", has_text=label).first.click()
            page.wait_for_timeout(3500)  # let the view compute + render
            page.screenshot(
                path=str(OUT_DIR / f"{slug}.png"), full_page=True
            )
            print(f"captured {slug}.png")
        browser.close()


if __name__ == "__main__":
    main()
