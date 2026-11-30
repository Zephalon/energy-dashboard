"""Renders the README screenshots from demo data (see tools/demo_data.py).

Starts the app on a free port with a temporary demo database, logs in with Playwright and saves
one PNG per page (first screen) to docs/screenshots/. Fails on browser console errors or warnings.
Needs Playwright in the venv (not in requirements.txt):

  .venv/bin/pip install playwright && .venv/bin/python -m playwright install chromium
  .venv/bin/python tools/screenshots.py
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import demo_data  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
VIEWPORT = {"width": 1280, "height": 900}
PAGES = (  # (file name, path, heading to scroll to the top or None)
    ("uebersicht", "/", None),
    ("verlauf", "/?from=2026-08&to=2026-10", "Verlauf"),  # up to 3 months preselect the daily view
    ("prognosen", "/prognosen", None),
    ("energieausweis", "/energieausweis", None),
)
SCROLL_BELOW_HEADER = "e => scrollTo(0, e.getBoundingClientRect().top + scrollY - document.querySelector('header').offsetHeight - 24)"
CHART_SETTLE_MS = 1500  # Chart.js entry animation


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for(url: str, timeout: float = 20) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"Server unter {url} nicht erreichbar")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        env_file = demo_data.build(Path(tmp))
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "flask", "--app", "passenger_wsgi:application", "run", "--port", str(port)],
            cwd=ROOT,
            # FLASK_SKIP_DOTENV: flask run would load the real .env first, its values win over the demo file
            env={**os.environ, "ENV_FILE": str(env_file), "FLASK_SKIP_DOTENV": "1"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        problems: list[str] = []
        try:
            _wait_for(f"{base}/login")
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport=VIEWPORT, device_scale_factor=2)
                page.on("console", lambda m: m.type in ("error", "warning") and problems.append(f"{m.type}: {m.text}"))
                page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
                page.goto(f"{base}/login")
                page.fill("input[name=password]", demo_data.PASSWORD)
                page.press("input[name=password]", "Enter")
                page.wait_for_url(f"{base}/")
                for name, path, heading in PAGES:
                    page.goto(base + path)
                    page.wait_for_load_state("networkidle")
                    if heading:
                        page.get_by_text(heading, exact=True).first.evaluate(SCROLL_BELOW_HEADER)
                    page.wait_for_timeout(CHART_SETTLE_MS)
                    page.screenshot(path=OUT / f"{name}.png")  # first screen only, full pages get too long
                    print(f"{name}.png ({path})")
                browser.close()
        finally:
            server.terminate()
            server.wait()
    if problems:
        sys.exit("Browser-Konsole:\n" + "\n".join(problems))


if __name__ == "__main__":
    main()
