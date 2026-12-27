"""README screenshots from the simulated brain: dark desktop views and two phone views.

    uv run python dev/seed.py                                  # fresh made-up brain (restart the app after)
    set -a; . ./.env; set +a                                   # OWNER_PASSWORD (and OWNER_USERNAME, if set)
    uv run --with playwright python dev/screenshots.py [NAME ...]

Needs the dev app running on the seeded vaults with its search index built; the chat shot also needs the chat
model. NAME picks shots: home note search chat (also savenote) proposals health keys live activity phone
(default: all). They are written
to docs/screenshots/. First time only: uv run --with playwright playwright install chromium
"""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("HJERNEFNUTT_URL", "http://127.0.0.1:8765")
OUT = Path(__file__).resolve().parent.parent / "docs/screenshots"
only = set(sys.argv[1:])
want = lambda name: not only or name in only


def login(page):
    page.goto(BASE + "/login")
    page.fill("input[name=username]", os.environ.get("OWNER_USERNAME", "owner"))
    page.fill("input[name=password]", os.environ["OWNER_PASSWORD"])
    page.press("input[name=password]", "Enter")
    page.wait_for_timeout(1500)


def save(page, name):
    page.screenshot(path=OUT / f"{name}.png")
    print("saved", OUT / f"{name}.png")


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors = []
    pg = browser.new_page(viewport={"width": 1440, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)[:150]))
    login(pg)

    # Black theme (what a new install shows on a dark system), editor and preview side by side, a pinned note, and the interesting folders open
    dirs = pg.evaluate("[...document.querySelectorAll('details[data-dir]')].map(d => d.dataset.dir)")
    open_dirs = [d for d in dirs if d.startswith("mcp/") and d.endswith(("inbox/", "projects/", "resources/", "homelab/"))]
    prefs = {"settings": {"theme": "black", "mode": "both"}, "pins": ["mcp:resources/homelab/homelab-moc.md"],
             "openDirs": open_dirs + ["mcp", "private"]}
    pg.evaluate("b => fetch('/api/prefs', {method: 'PATCH', headers: {'X-Hjernefnutt': '1', "
                "'Content-Type': 'application/json'}, body: JSON.stringify(b)})",
                {k: json.dumps(v) for k, v in prefs.items()})
    pg.wait_for_timeout(500)

    def view(name, route, wait=2500):
        if want(name):
            pg.goto(f"{BASE}/{route}")
            pg.reload()  # a hash change alone doesn't reload the prefs set above
            pg.wait_for_timeout(wait)
            save(pg, name)

    view("home", "", 3000)
    view("note", "#mcp/resources/homelab/nas.md", 4000)
    if want("search"):
        pg.goto(f"{BASE}/#mcp/resources/homelab/nas.md")
        pg.reload()
        pg.wait_for_timeout(2500)
        pg.keyboard.press("Control+k")
        pg.keyboard.type("restore test offsite", delay=40)
        pg.wait_for_timeout(3000)
        save(pg, "search")
        pg.keyboard.press("Escape")
    view("proposals", "#/proposals")
    view("health", "#/health")
    view("keys", "#/keys")
    view("live", "#/live", 3500)
    view("activity", "#/activity", 3500)

    if want("chat"):
        pg.goto(f"{BASE}/#/chat")
        pg.reload()
        pg.wait_for_timeout(2000)
        pg.fill("#ask", "What's still open in my backup plan, and is there anything in my notes that would help? "
                        "Keep it short.")
        pg.press("#ask", "Enter")
        last, still = -1, 0
        for _ in range(240):  # the answer streams: done once sources are shown and the text stops growing
            pg.wait_for_timeout(1000)
            n = pg.evaluate("document.querySelector('#thread')?.innerText.length || 0")
            still, last = (still + 1 if n == last else 0), n
            if pg.locator(".srcs a").count() and still >= 4:
                break
        for _ in range(30):  # the chat names itself after the answer
            pg.wait_for_timeout(1000)
            if pg.locator("#chattitle").inner_text() not in ("New chat", "") and not pg.locator("#chattitle").inner_text().startswith("What"):
                break
        save(pg, "chat")
        pg.click("#savenote")
        for _ in range(120):  # the model distils the chat into a draft note
            pg.wait_for_timeout(1000)
            if pg.input_value("#cntext").strip():
                break
        pg.wait_for_timeout(500)
        save(pg, "savenote")
        pg.keyboard.press("Escape")

    if want("phone"):
        # Pixel 7 at half its pixel density, so the files stay small
        phone = browser.new_context(**{**p.devices["Pixel 7"], "device_scale_factor": 1.3125}, color_scheme="dark")
        ph = phone.new_page()
        login(ph)
        ph.goto(f"{BASE}/#mcp/resources/homelab/nas.md")
        ph.wait_for_timeout(3500)
        ph.locator("[data-mode=preview]").click()
        ph.wait_for_timeout(2000)
        save(ph, "phone-note")
        ph.goto(f"{BASE}/#/changes")
        ph.reload()
        ph.wait_for_timeout(2500)
        row = ph.locator(".crow", has_text="garden-sensors").first  # an agent's edit from the seed
        row.tap()
        ph.wait_for_timeout(800)
        ph.get_by_text("Diff", exact=True).locator("visible=true").first.tap()
        ph.wait_for_timeout(1500)
        save(ph, "phone-changes")

    browser.close()
    if errors:
        sys.exit("page errors: " + "; ".join(errors))
