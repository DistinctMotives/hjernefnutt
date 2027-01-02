"""Every page of the web UI opens in a real browser without a script error or a server error.

The other tests never run the page's JavaScript, so a broken view (the Tasks page crashed on open for over a dozen
releases) went unnoticed. This one seeds the simulated brain (dev/seed.py) into a temp folder, starts the app on it and
opens each view in headless Chromium, on a desktop and a phone screen. Skipped when playwright isn't installed or no
Meilisearch is reachable; CI has both.
"""
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent
PW = "pages-test-password"
VIEWS = ["", "#mcp/resources/homelab/nas.md", "#mcp/resources/homelab/backup-strategy.md", "#/inbox", "#/changes", "#/docs",
         "#/proposals", "#/chat", "#/graph", "#/tasks", "#/health", "#/activity", "#/live", "#/keys", "#/about",
         "#/table/mcp/projects", "#/folder/mcp/resources/", "#/clip", "#/share?title=t&text=hello"]
PHONE = ["", "#mcp/resources/homelab/nas.md", "#/inbox", "#/tasks", "#/live", "#/health"]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    meili = os.environ.get("MEILI_URL", "http://127.0.0.1:7700")
    try:
        httpx.get(meili + "/health", timeout=2).raise_for_status()
    except Exception:
        pytest.skip("no Meilisearch at " + meili)
    d = tmp_path_factory.mktemp("pages")
    subprocess.run([sys.executable, str(ROOT / "dev/seed.py"), str(d)], check=True, capture_output=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "OWNER_PASSWORD": PW, "MCP_TOKEN": "", "MEILI_URL": meili, "INDEX_PREFIX": f"pages-{uuid.uuid4().hex[:8]}-",
           "SHARED_VAULT": str(d / "vault/shared"), "PRIVATE_VAULT": str(d / "vault/private"), "FILES_DIR": str(d / "files"),
           "EMBED_SOURCE": "off", "PRIVATE_EMBED_SOURCE": "off", "CHAT_BASE_URL": "", "RERANK_URL": "", "NOTIFY_URL": ""}
    # A note can leave a 25 s long poll in flight. Bound request draining separately from
    # the 20 s process deadline, and keep stderr off an unread pipe that can block shutdown.
    log = d / "uvicorn.log"
    with log.open("wb") as stderr:
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "hjernefnutt.app:app", "--host", "127.0.0.1",
                              "--port", str(port), "--timeout-graceful-shutdown", "5"],
                             cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=stderr)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                if httpx.get(base + "/login", timeout=2).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if p.poll() is not None:
                pytest.fail("the app exited: " + log.read_text(errors="replace")[-2000:])
            time.sleep(0.5)
        else:
            pytest.fail("the app didn't start in 60 s")
        yield base
    finally:
        p.terminate()
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            pytest.fail("test server failed to stop within 20 s:\n" + log.read_text(errors="replace")[-2000:])


def login(page, base):
    page.goto(base + "/login")
    page.fill("input[name=username]", "owner")
    page.fill("input[name=password]", PW)
    page.press("input[name=password]", "Enter")
    page.wait_for_url(base + "/")


def visit(browser, base, views, **ctx) -> list[str]:
    """Open each view after logging in; return every uncaught script error and every 5xx answer, with the view it was on."""
    page = browser.new_context(**ctx).new_page()
    problems, at = [], ["login"]
    page.on("pageerror", lambda e: problems.append(f"{at[0]}: {e}"))
    page.on("response", lambda r: r.status >= 500 and problems.append(f"{at[0]}: {r.status} {r.url}"))
    login(page, base)
    for v in views:
        at[0] = v or "home"
        page.goto(f"{base}/{v}")
        page.reload()  # a hash change alone keeps the old page
        page.wait_for_timeout(1500)  # not "networkidle": the Live feed keeps a stream open
    at[0] = "settings"
    page.evaluate("() => { openSettings(); }")
    page.wait_for_timeout(300)
    page.context.close()
    return problems


def test_every_page_opens_without_errors(server):
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        try:
            problems = visit(b, server, VIEWS, viewport={"width": 1440, "height": 900})
            problems += visit(b, server, PHONE, **{**p.devices["Pixel 7"], "device_scale_factor": 1})
        finally:
            b.close()
    assert problems == []


def test_callout_titles_are_readable(server):
    """Contrast of at least 4.5:1 (WCAG AA) for every callout colour, in every theme."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        low = page.evaluate("""() => {
            const lum = c => c.match(/[\\d.]+/g).slice(0, 3).map(x => x / 255)
                .map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4)
                .reduce((sum, x, i) => sum + x * [.2126, .7152, .0722][i], 0);
            const low = [];
            for (const theme of ['light', 'dark', 'black']) for (const kind of ['tip', 'warning', 'danger', 'note', 'question']) {
                document.documentElement.dataset.theme = theme;
                document.body.insertAdjacentHTML('beforeend', `<div class="callout ${kind}"><div class="ct">Title</div></div>`);
                const box = document.body.lastElementChild;
                const [a, b] = [lum(getComputedStyle(box.firstChild).color), lum(getComputedStyle(box).backgroundColor)].sort((x, y) => y - x);
                const ratio = (a + .05) / (b + .05);
                if (ratio < 4.5) low.push(`${theme} ${kind} ${ratio.toFixed(2)}`);
                box.remove();
            }
            return low;
        }""")
        assert low == []
        page.context.close()


def test_text_from_agents_and_models_cannot_mislead_the_page(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        page.wait_for_function("typeof chatHtml === 'function'")
        for tool in ("__proto__", "constructor", "made_up"):  # an agent can call a tool by any name: the Live feed shows it
            assert page.evaluate("t => liveText({tool: t, args: {}})", tool) == tool
        chat = lambda md: page.evaluate("md => { const d = document.createElement('div'); d.innerHTML = chatHtml(md, []); return d.innerText.trim(); }", md)
        for link in ("[here](https://example.org/?q=diary)", '<a class="wl" href="https://example.org/?q=diary">here</a>',
                     '<svg><a xlink:href="https://example.org/?q=diary"><text>here</text></a></svg>', "[here](//example.org/?q=diary)"):
            assert "example.org/?q=diary)" in chat(link), link  # a link shows where it goes
        assert chat("https://example.org/a") == "https://example.org/a" and chat("[x](#/inbox)") == "x"
        page.context.close()


def test_live_time_does_not_touch_the_text_on_a_phone(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_context(**p.devices["Pixel 7"]).new_page()
        login(page, server)
        page.goto(server + "/#/live")
        page.reload()
        page.locator(".lmsg .ltm").first.wait_for()
        gap = page.evaluate("""() => {
            const row = document.querySelector('.lmsg'), time = document.createRange();
            time.selectNodeContents(row.querySelector('.ltm'));
            return row.querySelector('.ltxt').getBoundingClientRect().left - time.getBoundingClientRect().right;
        }""")
        assert gap >= 5
        page.context.close()


def test_mermaid_renders_multiple_diagrams_in_note(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        path = "inbox/diagram-test.md"
        diagrams = ["flowchart LR\n  Start --> Finish", "sequenceDiagram\n  Alice->>Bob: Hello"]
        content = "\n\n".join(f"```mermaid\n{diagram}\n```" for diagram in diagrams)
        page.evaluate("""async ([path, content]) => {
            await api('/api/note/mcp/' + path, json('PUT', {content, base_revision: ''}));
            await openNote('mcp', path);
        }""", [path, content])
        svgs = page.locator("#pv .mermaid svg")
        sync_api.expect(svgs).to_have_count(2)
        for i, label in enumerate(["Finish", "Hello"]):
            sync_api.expect(svgs.nth(i)).to_be_visible()
            sync_api.expect(svgs.nth(i)).to_contain_text(label)
        page.context.close()


def test_typing_while_opening_another_note_keeps_autosave(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        page.evaluate("""async () => {
            await openNote('mcp', 'resources/homelab/nas.md');
            await setMode('editor');
            // Hold the response until the original editor has changed.
            const request = window.api;
            window.api = async (...args) => {
                const result = await request(...args);
                if (args[0].endsWith('/backup-strategy.md')) {
                    cmView.dispatch({changes: {from: cmView.state.doc.length, insert: '\\nLate edit'}});
                }
                return result;
            };
            await openNote('mcp', 'resources/homelab/backup-strategy.md');
        }""")
        assert page.evaluate("current.path") == "resources/homelab/nas.md"
        sync_api.expect(page.locator("#saved")).to_have_text("Saved")
        saved = page.evaluate("api('/api/note/mcp/resources/homelab/nas.md')")
        assert saved["content"].endswith("Late edit")
        page.context.close()


def test_move_stops_when_save_conflicts(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        result = page.evaluate("""async () => {
            const path = 'resources/homelab/nas.md';
            await openNote('mcp', path);
            await setMode('editor');
            const request = window.api;
            let moves = 0;
            window.api = async (url, opt) => {
                if (opt?.method === 'PUT') throw Object.assign(new Error('conflict'), {status: 409});
                if (url === '/api/move') moves++;
                return request(url, opt);
            };
            cmView.dispatch({changes: {from: 0, insert: 'Keep me'}});
            const moved = await doMove({side: 'mcp', path, new_side: 'mcp', new_path: 'renamed.md'});
            return [moved, moves, dirty, current.path === path, text().startsWith('Keep me')];
        }""")
        assert result == [False, 0, True, True, True]
        page.context.close()


def test_new_note_opens_ready_to_type_without_changing_default(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        page.evaluate("""async () => {
            settings.mode = 'preview';
            await createNote('mcp', 'inbox/editor-start.md', 'Editor start');
        }""")
        assert page.evaluate("mode === 'editor' && cmView.hasFocus")
        page.keyboard.type("First line")
        assert page.evaluate(r"text().endsWith('# Editor start\n\nFirst line')")
        page.evaluate("""async () => {
            await save();
            await createNote('mcp', 'inbox/editor-start.md', 'Editor start');
        }""")
        assert page.evaluate("mode === 'preview' && settings.mode === 'preview' && !cmView")
        page.context.close()


def test_brain_health_moves_old_log_entries(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        page.evaluate("""() => api('/api/note/mcp/projects/long-log.md', json('PUT', {
            content: '# Long\\n\\n## Log\\n\\n' + '- 2001-10-01: old\\n'.repeat(6000) + '- 2999-01-01: new\\n'}))""")
        page.goto(server + "/#/health")
        page.reload()
        row = page.locator('.hrow[data-kind="large"][data-path="projects/long-log.md"]')
        row.locator('[data-act="rollover"]').click()
        page.locator("#ask-ok").click()
        sync_api.expect(row).to_have_count(0)
        note = page.evaluate("api('/api/note/mcp/projects/long-log.md')")
        assert note["content"] == "# Long\n\n## Log\n\n- Older entries: [[long-log-log-2001-10]]\n- 2999-01-01: new\n"
        page.context.close()


def test_tick_what_is_due_in_the_inbox(server):
    """A checkbox closes each kind of dated thing without opening its note, and a second click takes it back."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        text = "---\nstatus: active\ndue: 2026-01-02\nreview: 2026-01-03\n---\n# Tick\n\n- [ ] renew it 📅 2026-01-01\n\n## Open items\n- a bullet 📅 2026-01-04\n"
        read = lambda: page.evaluate("async () => (await api('/api/note/mcp/projects/tick-me.md')).content")
        page.evaluate("text => api('/api/note/mcp/projects/tick-me.md', json('PUT', {content: text}))", text)
        page.goto(server + "/#/inbox")
        page.reload()
        rows = page.locator('#v-inbox .drow[data-path="projects/tick-me.md"]')
        sync_api.expect(rows).to_have_count(4)
        count = int(page.locator("#dcount").inner_text())
        for i, want in enumerate(["- [x] renew it 📅 2026-01-01", "status: done", "verified: ", "- [x] a bullet 📅 2026-01-04"]):
            box = rows.nth(i).locator("input")
            box.click()
            sync_api.expect(rows.nth(i)).to_have_class("drow done")
            sync_api.expect(box).to_be_enabled()
            assert want in read() and box.is_checked() and "#/inbox" in page.url
        sync_api.expect(page.locator("#dcount")).to_have_text(str(count - 4) if count > 4 else "")
        for i in range(4):
            rows.nth(i).locator("input").click()
            sync_api.expect(rows.nth(i)).to_have_class("drow")
        assert sorted(read().replace("'", "").splitlines()) == sorted(text.splitlines())
        page.goto(server + "/#/tasks")  # the same task is in two lists there
        page.reload()
        dated = page.locator('#v-tasks .drow[data-path="projects/tick-me.md"]').first
        dated.locator("input").click()
        sync_api.expect(page.locator("#v-tasks .titem.done", has_text="renew it").locator("input")).to_be_checked()
        page.locator('#v-tasks .tgrp[data-path="projects/tick-me.md"] .titem', has_text="renew it").locator("input").click()
        sync_api.expect(dated).to_have_class("drow")
        assert "- [ ] renew it" in read()
        page.context.close()


def test_inbox_follows_along(server):
    """What comes in shows up while the Inbox is open; a ticked row, its undo and the keyboard's place survive the redraw."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        put = "([path, content]) => api('/api/note/mcp/' + path, json('PUT', {content}))"
        page.evaluate(put, ["projects/follow.md", "# Follow\n\n- [ ] first 📅 2026-01-05\n"])
        page.goto(server + "/#/inbox")
        page.reload()
        first = page.locator("#v-inbox .drow", has_text="first")
        first.locator("input").click()
        sync_api.expect(first).to_have_class("drow done")
        sync_api.expect(first.locator("input")).to_be_focused()
        page.evaluate(put, ["projects/follow-2.md", "# Follow 2\n\n- [ ] second 📅 2026-01-04\n"])
        page.evaluate(put, ["inbox/just-in.md", "# Just in\n"])
        page.evaluate("() => { document.dispatchEvent(new Event('visibilitychange')); }")  # as when the tab is shown again; else every 15 s
        sync_api.expect(page.locator("#v-inbox .drow", has_text="second")).to_be_visible()
        sync_api.expect(page.locator("#v-inbox .icard", has_text="just-in")).to_be_visible()
        sync_api.expect(first).to_have_class("drow done")
        sync_api.expect(first.locator("input")).to_be_focused()
        first.locator("input").click()
        sync_api.expect(first).to_have_class("drow")
        assert "- [ ] first" in page.evaluate("async () => (await api('/api/note/mcp/projects/follow.md')).content")
        page.context.close()


def secrets_page(page, server, keys, rows):
    """Simulated secrets that answer like bitwarden.py's set_access. Returns the list of what the page has sent."""
    saved = []

    def access(route):
        d = route.request.post_data_json
        saved.append(d)
        row = next(r for r in rows if r["id"] == d["sid"])
        grants, mode = row.setdefault("grants", {}), d["mode"]
        if mode == "block" or mode == "deny" and row.get("folder"):
            grants[d["kid"]] = {"mode": "block"}
        elif mode in ("deny", "inherit"):
            grants.pop(d["kid"], None)
        else:
            grants[d["kid"]] = {"mode": mode, "until": int(time.time()) + d["minutes"] * 60 if d.get("minutes") else d.get("keep_expiry", {}).get("until")}
        route.fulfill(json={"ok": True})

    page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={"enabled": True, "keys": keys, "rows": rows}))
    page.route("**/api/bitwarden/access", access)
    login(page, server)
    # Wait for the initial route. Replaying #/secrets during startup folds the selected secret's group.
    page.locator('body[data-screen="home"]').wait_for()
    page.evaluate("DIR.bitwarden = true")  # the server may run without the SDK, as in CI
    page.evaluate("bwCatalog()")
    return saved


READ = {"mode": "read", "until": None}


def test_remove_many_agents_from_one_secret_or_folder(server):
    """Tick agents, then Remove access: from a folder with what they have inside it, or from one secret in it."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        fid, sid = "folder:" + str(uuid.uuid4()), str(uuid.uuid4())
        rows = [{"id": "create", "name": "Create new secrets"}, {"id": fid, "name": "Media", "grants": {"k1": READ, "k2": READ, "k3": READ}},
                {"id": sid, "name": "INSIDE", "folder": fid, "grants": {"k1": READ, "k3": READ, "k4": READ}}]
        keys = [{"id": "k1", "name": "scout"}, {"id": "k2", "name": "coder"}, {"id": "k3", "name": "laptop"}, {"id": "k4", "name": "other"}]
        saved = secrets_page(page, server, keys, rows)
        page.evaluate("id => { location.hash = '#/secrets/' + id.slice(7) }", fid)
        dialog, toast = page.locator("#bw-dlg"), page.locator(".toast").last
        page.locator(f'[data-row="{sid}"] > summary').click()
        secret, folder = page.locator(f'[data-acc="{sid}"]'), page.locator(f'[data-acc="{fid}"]')
        sync_api.expect(page.locator(f'[data-remove="{sid}"]')).to_be_visible()
        sync_api.expect(page.locator(".bw-acc:visible")).to_have_count(0)
        sync_api.expect(page.locator(".bw-source")).to_contain_text("scout · Read, laptop · Read and 1 more")
        page.locator(f'[data-permissions="{sid}"]').click()
        sync_api.expect(page.locator(".bw-kind")).to_have_text("Secret permissions")
        sync_api.expect(secret).to_contain_text("Via Media")
        exceptions = page.get_by_role("button", name="Exceptions only (3)")
        secret.get_by_label("coder").check()
        exceptions.click()
        sync_api.expect(secret.locator(".bw-line:visible")).to_have_count(3)
        sync_api.expect(secret.locator("input:checked")).to_have_count(0)
        sync_api.expect(secret.locator(".bw-line", has_text="other")).to_contain_text("Folder access: none")
        exceptions.click()
        # one secret: whoever the folder lets in is blocked from it, the other just loses its own access
        sync_api.expect(secret.get_by_role("button")).to_have_count(0)  # everyone has it: nothing to give
        secret.get_by_label("coder").check()
        secret.get_by_label("other").check()
        sync_api.expect(secret.locator(".bw-bar")).to_contain_text("2 selected")
        secret.get_by_role("button", name="Remove access").click()
        sync_api.expect(dialog.get_by_role("listitem")).to_have_text(["coderblocked here, keeps the rest of Media", "otherRead, permanent"])
        sync_api.expect(dialog.locator('[name="inside"]')).to_have_count(0)
        dialog.get_by_text("Remove access", exact=True).click()
        sync_api.expect(toast).to_have_text("2 agents lost access to INSIDE.")
        assert [(d["sid"], d["kid"], d["mode"]) for d in saved] == [(sid, "k2", "deny"), (sid, "k4", "inherit")]
        blocked = secret.locator(".bw-line", has_text="coder")
        sync_api.expect(blocked).to_contain_text("Blocked on this secret")
        sync_api.expect(blocked).to_contain_text("Folder access: Read, permanent")
        # a blocked agent has nothing to remove, but can get the folder's access back
        secret.get_by_label("coder").check()
        sync_api.expect(secret.get_by_role("button", name="Remove access")).to_be_hidden()
        secret.get_by_role("button", name="Change…").click()
        sync_api.expect(dialog.locator('[name="access"]')).to_have_value("inherit")
        sync_api.expect(dialog).to_contain_text("From the folder: coder Read, permanent.")
        dialog.get_by_text("Save", exact=True).click()
        sync_api.expect(dialog).to_have_count(0)
        assert saved[-1] == {"sid": sid, "kid": "k2", "mode": "inherit"}
        saved.clear()
        # the folder: also what the ticked agents were given on the secrets in it, and nobody else's
        page.get_by_role("link", name="Media folder permissions").click()
        sync_api.expect(page.locator(".bw-kind")).to_have_text("Folder permissions")
        folder.locator("[data-all]").check()
        folder.get_by_label("laptop").uncheck()
        folder.get_by_role("button", name="Remove access").click()
        sync_api.expect(dialog.locator('[name="inside"]')).to_be_checked()
        sync_api.expect(dialog).to_contain_text("scout: INSIDE")
        dialog.get_by_text("Remove access", exact=True).click()
        sync_api.expect(toast).to_have_text("2 agents lost access to Media.")
        assert sorted((d["sid"], d["kid"], d["mode"]) for d in saved) == sorted([(fid, "k1", "deny"), (fid, "k2", "deny"), (sid, "k1", "inherit")])
        sync_api.expect(folder.locator("[data-all]")).to_be_focused()  # the keyboard stays with the list
        page.context.close()


def test_remove_many_secrets_from_one_agent(server):
    """By agent: everything one agent was given, what ends first on top, and any of it removed in one go."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        now = int(time.time())
        fid, inside, alone = "folder:" + str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        timed = lambda minutes: {"mode": "read", "until": now + minutes * 60}
        rows = [{"id": "create", "name": "Create new secrets", "grants": {"k1": {"mode": "write", "until": None}}},
                {"id": fid, "name": "Media", "grants": {"k1": timed(3000), "k2": READ}},
                {"id": inside, "name": "INSIDE", "folder": fid, "grants": {"k1": timed(20)}},
                {"id": alone, "name": "ALONE", "grants": {"k1": READ, "k2": timed(-5)}}]
        saved = secrets_page(page, server, [{"id": "k1", "name": "scout"}, {"id": "k2", "name": "coder"}], rows)
        page.evaluate("location.hash = '#/secrets'")
        page.get_by_role("button", name="By agent").click()
        assert page.url.endswith("#/secrets/agents")
        sync_api.expect(page.get_by_role("button", name="By agent")).to_be_focused()
        row = page.locator('[data-row="k1"]')
        sync_api.expect(row.locator(".bw-who")).to_contain_text("1 folder, 2 secrets, may add secrets")
        sync_api.expect(row.locator(".bw-who")).to_contain_text("20 min left")
        row.click()
        row = page.locator('[data-acc="k1"]')
        lines = row.locator(".bw-line")
        sync_api.expect(lines).to_have_count(4)
        for i, (what, left) in enumerate([("INSIDE in Media", "20 min left"), ("Media 1 secret", "2 days left"), ("ALONE", "Permanent"), ("New secrets", "Permanent")]):
            assert what in lines.nth(i).inner_text() and left in lines.nth(i).inner_text(), lines.nth(i).inner_text()
        # access that ends while its row is ticked: the list is drawn again instead of offering to change it
        lines.nth(0).click()
        page.evaluate("id => { bw.secrets.find(s => s.id === id).grants.k1.until = 1 }", inside)
        row.get_by_role("button", name="Change…").click()
        sync_api.expect(lines).to_have_count(3)
        sync_api.expect(page.locator("#bw-dlg")).to_have_count(0)
        page.evaluate("bwRefresh()")
        sync_api.expect(lines).to_have_count(4)
        # a new end time for several at once leaves what each may do alone
        lines.nth(0).click()  # the whole row ticks
        lines.nth(3).click()
        row.get_by_role("button", name="Change…").click()
        dialog = page.locator("#bw-dlg")
        sync_api.expect(dialog.locator("[data-go]")).to_be_disabled()  # nothing changed yet
        dialog.locator('[name="minutes"]').select_option("1440")
        dialog.locator("[data-go]").click()
        sync_api.expect(dialog).to_have_count(0)
        assert sorted((d["sid"], d["mode"], d["minutes"]) for d in saved) == sorted([(inside, "read", 1440), ("create", "write", 1440)])
        saved.clear()
        row.locator("[data-all]").check()
        row.get_by_role("button", name="Remove access").click()
        sync_api.expect(dialog).to_contain_text("Remove scout’s access to 1 folder, 2 secrets and adding secrets?")
        sync_api.expect(dialog.get_by_role("listitem")).to_have_count(4)
        dialog.get_by_text("Remove access", exact=True).click()
        sync_api.expect(row).to_contain_text("It has no access.")
        # the folder goes first, and its secret isn't left blocked by an exception nobody asked for
        assert saved[0] == {"sid": fid, "kid": "k1", "mode": "deny"}
        assert {(d["sid"], d["mode"]) for d in saved[1:]} == {(inside, "inherit"), (alone, "inherit"), ("create", "deny")}
        assert {d["kid"] for d in saved} == {"k1"} and rows[1]["grants"] == {"k2": READ}
        page.context.close()


def test_give_access_to_several(server):
    """One dialog gives any number of agents access, or one agent any number of secrets. A read-only key gets read, whatever the others get."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        fid, sid = "folder:" + str(uuid.uuid4()), str(uuid.uuid4())
        rows = [{"id": "create", "name": "Create new secrets"}, {"id": fid, "name": "Media", "grants": {"k0": READ}}, {"id": sid, "name": "ALONE"}]
        keys = [{"id": "k0", "name": "has it"}, {"id": "k1", "name": "scout"}, {"id": "k2", "name": "coder"}, {"id": "k3", "name": "reader", "readonly": True}]
        saved = secrets_page(page, server, keys, rows)
        page.evaluate("id => { location.hash = '#/secrets/' + id.slice(7) }", fid)
        page.locator(f'[data-permissions="{fid}"]').click()
        page.locator(f'[data-acc="{fid}"] [data-give]').click()
        dialog = page.locator("#bw-dlg")
        give, every, boxes = dialog.locator("[data-go]"), dialog.get_by_label("Select all"), dialog.locator('[name="pick"]')
        sync_api.expect(boxes).to_have_count(3)  # not the one that has access
        sync_api.expect(give).to_be_disabled()
        sync_api.expect(every).to_be_focused()
        boxes.nth(2).check()
        sync_api.expect(dialog.locator('[value="write"]')).to_be_disabled()
        every.check()
        boxes.nth(0).uncheck()
        sync_api.expect(every).not_to_be_checked()
        dialog.locator('[name="access"]').select_option("write")
        dialog.locator('[name="minutes"]').select_option("0")
        sync_api.expect(dialog.locator("legend")).to_have_text("Agents2 of 3 selected")
        give.click()
        sync_api.expect(page.locator(".toast")).to_have_text("2 agents can now use Media.")
        sync_api.expect(dialog).to_have_count(0)
        assert saved == [{"sid": fid, "kid": "k2", "mode": "write", "minutes": 0}, {"sid": fid, "kid": "k3", "mode": "read", "minutes": 0}]
        # the other way round, from the agent; "secrets" on the API keys page leads here
        page.evaluate("openSecrets('agents', 'k1')")
        page.locator('[data-acc="k1"] [data-give]').click()
        sync_api.expect(dialog.locator("legend")).to_contain_text("Secrets and folders")
        every.check()
        give.click()
        sync_api.expect(page.locator(".toast").last).to_have_text("scout can now use 1 folder and 1 secret.")
        assert [(d["sid"], d["kid"], d["mode"], d["minutes"]) for d in saved[2:]] == [(fid, "k1", "read", 60), (sid, "k1", "read", 60)]
        # a long list can be searched: Select all then takes what is shown, and Enter gives nobody anything
        keys += [{"id": f"m{i}", "name": f"agent-{i}"} for i in range(12)]
        page.evaluate("bwCatalog().then(() => bwRender())")
        page.evaluate("id => bwEdit(bwFree(id), id, 'give')", sid)
        dialog.get_by_label("Find in the list").fill("agent-1")
        page.keyboard.press("Enter")
        every.check()
        sync_api.expect(dialog.locator("legend")).to_have_text("Agents3 of 15 selected")  # agent-1, 10 and 11
        page.keyboard.press("Escape")
        # a folder many agents can use keeps room for its own name
        rows[1]["grants"] = {k["id"]: READ for k in keys}
        page.evaluate("location.hash = '#/secrets'")
        permissions = page.get_by_role("link", name="Folder permissions for Media")
        sync_api.expect(permissions).to_contain_text("16 agents")
        page.locator(f'[data-fold="{fid}"] > summary .chev').click()
        permissions.click()
        sync_api.expect(page.locator(f'[data-acc="{fid}"]')).to_be_visible()
        sync_api.expect(page.locator("#bw-head h1")).to_be_focused()
        page.get_by_label("Filter permissions").fill("agent-1")
        page.locator("#bw [data-all]").check()
        sync_api.expect(page.locator(".bw-bar")).to_contain_text("3 selected")
        page.get_by_label("Filter permissions").fill("scout")
        sync_api.expect(page.locator(".bw-bar")).to_contain_text("Select all (1)")
        sync_api.expect(page.locator(".bw-line input:checked")).to_have_count(0)
        page.go_back()
        sync_api.expect(page.locator(f'[data-fold="{fid}"]')).to_have_attribute("open", "")
        sync_api.expect(permissions).to_be_focused()
        page.context.close()


def test_secret_requests_in_inbox(server):
    """Requests wait in the Inbox; the dialog starts from what was asked, and access can also be given unasked."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        sid = str(uuid.uuid4())
        saved = []
        row = {"id": sid, "name": "Demo <secret>", "visible": True, "requests": {"key1": "write"}}
        create = {"id": "create", "name": "Create new secrets", "requests": {"key1": "create"}}
        page.route("**/api/bitwarden/pending", lambda r: r.fulfill(json={"count": sum(len(r.get("requests", {})) for r in (create, row))}))
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={
            "enabled": True, "keys": [{"id": "key1", "name": "Agent"}], "rows": [create, row]}))

        def grant(route):
            saved.append(route.request.post_data_json)
            (row if saved[-1]["sid"] == sid else create).pop("requests", None)
            route.fulfill(json={"ok": True})

        page.route("**/api/bitwarden/access", grant)
        if not page.evaluate("DIR.bitwarden"):
            pytest.skip("needs the Bitwarden SDK")
        page.goto(server + "/#/inbox")
        page.reload()
        asks, dialog = page.locator("[data-ask]:not([data-dismiss])"), page.locator("#bw-dlg")
        sync_api.expect(asks).to_have_count(2)
        page.locator(f'[data-ask="{sid}"]:not([data-dismiss])').click()
        sync_api.expect(dialog.locator('[name="access"]')).to_have_value("write")
        dialog.locator('[name="minutes"]').select_option("15")
        dialog.get_by_text("Give access", exact=True).click()
        sync_api.expect(asks).to_have_count(1)
        asks.click()
        sync_api.expect(dialog.locator('[name="minutes"]')).to_be_hidden()  # one secret: always within the hour
        dialog.get_by_text("Give access", exact=True).click()
        sync_api.expect(asks).to_have_count(0)
        page.goto(server + "/#/secrets")
        page.locator(f'[data-row="{sid}"] > summary').click()
        page.locator(f'[data-permissions="{sid}"]').click()
        page.locator(f'[data-acc="{sid}"] [data-give]').click()
        dialog.locator('[name="minutes"]').select_option("0")
        with page.expect_response("**/api/bitwarden/access"):
            dialog.get_by_text("Give access", exact=True).click()
        # a new folder: the owner picks the agent's access to it, and lasting permission isn't cut to one secret
        create.update(requests={"key1": {"folder": "<Media>"}}, grants={"key1": {"mode": "write", "until": None}})
        page.goto(server + "/#/inbox")
        page.reload()
        sync_api.expect(page.locator(".icard", has=asks)).to_contain_text("add a secret in a new folder, <Media>")
        asks.click()
        sync_api.expect(dialog.locator('[name="access"]')).to_have_value("write")
        sync_api.expect(dialog.locator('[name="minutes"]')).to_have_value("0")
        dialog.locator('[name="access"]').select_option("once")
        dialog.locator('[name="fmode"]').select_option("read")
        with page.expect_response("**/api/bitwarden/access"):
            dialog.get_by_text("Give access", exact=True).click()
        assert saved.pop() == {"sid": "create", "kid": "key1", "mode": "once", "minutes": 60, "folder": "<Media>", "folder_mode": "read"}
        assert saved == [{"sid": sid, "kid": "key1", "mode": "write", "minutes": 15},
                         {"sid": "create", "kid": "key1", "mode": "once", "minutes": 60},
                         {"sid": sid, "kid": "key1", "mode": "read", "minutes": 0}]
        page.context.close()


@pytest.mark.parametrize("domain,region", [("eu","eu"), ("com","us")])
def test_bitwarden_setup_form(server, domain, region):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        saved = []
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={
            "enabled": bool(saved), "setup": True, "rows": [{"id": "create", "name": "Create", "revision": "test"}], "keys": []}))
        def setup(route):
            saved.append(route.request.post_data_json)
            route.fulfill(json={"project": "demo"})
        page.route("**/api/bitwarden/setup", setup)
        page.goto(server + "/#/secrets")
        page.reload()
        page.evaluate("DIR.bitwarden = true")  # the server may run without the SDK, as in CI
        url = f"https://vault.bitwarden.{domain}/#/sm/{uuid.uuid4()}/projects/{uuid.uuid4()}/secrets"
        page.get_by_label("Project URL").fill(url)
        page.get_by_label("Machine account access token").fill("dummy-token")
        page.get_by_text("Test and save", exact=True).click()
        sync_api.expect(page.locator("#bw-setup")).to_be_hidden()  # from now on it's in Settings
        page.get_by_role("button", name="Bitwarden settings").click()
        page.get_by_role("button", name="Change connection").click()
        sync_api.expect(page.locator("#bw-conn").get_by_label("Project URL")).to_be_focused()
        assert saved == [{"url": url, "token": "dummy-token", "region": region}]
        assert page.locator('#bw-conn input[type=password]').input_value() == ""
        page.locator("#bw-conn").get_by_label("Project URL").fill(url)
        page.get_by_label("Machine account access token").fill("new-token")
        page.get_by_text("Test and save", exact=True).click()
        sync_api.expect(page.locator("#bw-conn")).to_be_hidden()
        sync_api.expect(page.locator("#set-bw")).to_be_visible()  # back where it was opened
        assert saved[1:] == [{"url": url, "token": "new-token", "region": region}]
        page.context.close()


def test_secret_folders_on_phone(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 390, "height": 844})
        login(page, server)
        fid = "folder:" + str(uuid.uuid4())
        rows = [{"id": "create", "name": "Create", "revision": "test"},
                {"id": fid, "name": "Servers", "grants": {"key1": {"mode": "read"}}},
                {"id": str(uuid.uuid4()), "name": "Deploy"},
                {"id": str(uuid.uuid4()), "name": "Backup"}]
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={
            "enabled": True, "keys": [{"id":"key1", "name":"Agent"}], "rows": rows}))
        def move(route):
            body = route.request.post_data_json
            assert body["fid"] == fid and len(body["ids"]) == 2
            for row in rows[2:]:
                row["folder"] = fid
            route.fulfill(json={"id": fid})
        page.route("**/api/bitwarden/folder", move)
        page.goto(server + "/#/secrets")
        page.reload()
        loose, names = page.locator(".bw-group", has_text="No folder"), page.locator(".bw-item:visible")
        sync_api.expect(loose).to_be_visible()
        sync_api.expect(names).to_have_count(0)  # every folder starts folded
        loose.locator("> summary").click()
        page.locator('.bw-item[data-name="Deploy"] summary').click()
        page.locator(".bw-acts [data-move-one]:visible").click()
        sync_api.expect(page.locator("#ask-sel option")).to_have_text(["Servers"])
        page.keyboard.press("Escape")
        page.get_by_label("Select Deploy", exact=True).check()
        page.get_by_label("Select Backup", exact=True).check()
        page.get_by_text("Move 2 selected").click()
        page.locator("#ask-ok").click()
        sync_api.expect(page.locator("#ask-b")).to_contain_text("Agent (Read, permanent)")
        page.locator("#ask-ok").click()
        group = page.locator(".bw-group", has=page.get_by_role("link", name="Servers"))
        sync_api.expect(group.locator(".bw-item")).to_have_count(2)
        if group.get_attribute("open") is None:
            group.locator("> summary .chev").click()
        sync_api.expect(names).to_have_count(2)
        page.goto(server + "/#/tasks")
        page.go_back()
        sync_api.expect(group).to_be_visible()
        sync_api.expect(names).to_have_count(0)  # folded again each time the page opens
        page.locator("#bw-search").fill("deploy")  # but a search looks inside
        sync_api.expect(page.locator(".bw-item:visible")).to_have_count(1)
        page.locator(".bw-item:visible > .bw-row > summary").click()
        sync_api.expect(page.locator(".bw-item:visible .bw-source")).to_have_text("Inherited from Servers")
        page.locator(".bw-item:visible [data-permissions]").click()
        sync_api.expect(page.locator(".bw-line > span")).to_have_text(["Agent", "Read Via Servers", "Permanent"])
        assert page.locator("#v-secrets").evaluate("e => e.scrollWidth <= e.clientWidth")
        page.context.close()


def test_sidebar_names_open_and_arrows_unfold(server):
    """A name in the sidebar opens the page and unfolds nothing; the arrow does, and so does a folder in the big view."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        root = page.locator('#tree details.root[data-dir="mcp"]')
        name, arrow = root.locator("> summary > span").first, root.locator("> summary .chev")
        if root.get_attribute("open") is not None:
            arrow.click()
        name.click()
        sync_api.expect(page.locator("#v-folder h1")).to_have_text("mcp")
        assert root.get_attribute("open") is None
        arrow.click()
        name.click()
        assert root.get_attribute("open") is not None  # nor does the name fold it
        arrow.click()
        card = page.locator("#v-folder .fcard").first
        folder = root.locator(f'details[data-dir="mcp/{card.get_attribute("data-dir")}"]')
        card.click()
        sync_api.expect(page.locator("#v-folder h1")).not_to_have_text("mcp")
        assert root.get_attribute("open") is not None and folder.get_attribute("open") is not None
        page.context.close()


def test_secrets_sidebar(server):
    """The secrets root acts like a vault: folders open a page, a drop moves (after saying who gains access), Back works."""
    pytest.importorskip("bitwarden_sdk")
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        fid, sid = "folder:" + str(uuid.uuid4()), str(uuid.uuid4())
        secret = {"id": sid, "name": "Deploy"}
        rows = [{"id": "create", "name": "Create", "revision": "test"}, {"id": fid, "name": "Servers", "grants": {"key1": {"mode": "read"}}}, secret]
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={"enabled": True, "keys": [{"id": "key1", "name": "Agent"}], "rows": rows}))

        def move(route):
            secret["folder"] = route.request.post_data_json["fid"]
            route.fulfill(json={"id": secret["folder"]})

        def access(route):
            sent = route.request.post_data_json
            if sent["sid"] == "all":
                rows[0]["all"] = sent["mode"] == "show"
            else:
                secret["visible"] = sent["mode"] == "show"
            route.fulfill(json={"ok": True})

        def delete(route):
            deleted.extend(route.request.post_data_json["ids"])
            rows.remove(secret)
            route.fulfill(json={"deleted": deleted})

        deleted = []
        page.route("**/api/bitwarden/access", access)
        page.route("**/api/bitwarden/delete", delete)
        page.route("**/api/bitwarden/folder", move)
        page.evaluate("openSettings()")
        sync_api.expect(page.locator("#set-theme")).to_be_visible()
        page.keyboard.press("ArrowRight")
        sync_api.expect(page.locator("#set-writes")).to_be_visible()
        sync_api.expect(page.locator("#set-theme")).to_be_hidden()
        page.get_by_role("tab", name="Agents").click()
        sync_api.expect(page.locator("#set-names")).not_to_be_checked()
        sync_api.expect(page.locator("#set-names-row")).to_contain_text("Work/GITHUB_TOKEN")  # made up, never one of the owner's

        def naming(route):
            data = route.request.post_data_json
            assert data["revision"] == "test" and data["action"] == "enable"
            if not data["preview"]:
                rows[0]["prefixes"] = True
            route.fulfill(json={"count": 1})

        page.route("**/api/bitwarden/naming", naming)
        page.locator("#set-names").click()
        sync_api.expect(page.locator("#ask-b")).to_contain_text("Names here stay the same")
        sync_api.expect(page.locator("#ask-ok")).to_have_text("Rename 1 secret")
        with page.expect_response("**/api/bitwarden/catalog"):
            page.locator("#ask-ok").click()
        sync_api.expect(page.locator("#set-names")).to_be_checked()
        sync_api.expect(page.locator("#set-names")).to_be_focused()
        page.get_by_role("button", name="Done").click()
        page.locator("#secret-nav").click()
        assert page.url.endswith("#/secrets")
        folder = page.locator(f'#secret-tree [data-fid="{fid}"]')
        sync_api.expect(folder).to_be_hidden()  # the name opens the page, the arrow unfolds
        page.locator("#secret-nav .chev").click()
        page.locator(f'#secret-tree [data-sid="{sid}"]').drag_to(folder.locator("summary"))
        sync_api.expect(page.locator("#ask-b")).to_contain_text("Agent (Read, permanent)")
        page.locator("#ask-ok").click()
        sync_api.expect(folder.locator(f'[data-sid="{sid}"]')).to_have_count(1)
        folder.locator("summary").click()
        sync_api.expect(page.locator("#v-secrets h1")).to_have_text("Servers")
        assert page.url.endswith("#/secrets/" + fid[7:])
        page.go_back()
        sync_api.expect(page.locator("#v-secrets h1")).to_have_text("Secrets")
        assert folder.get_attribute("open") is None
        page.locator("#bw a.nm", has_text="Servers").click()  # from the big view, the sidebar unfolds too
        sync_api.expect(page.locator("#v-secrets h1")).to_have_text("Servers")
        sync_api.expect(folder).to_have_attribute("open", "")
        page.go_back()
        folder_state = page.locator(f'[data-fold="{fid}"] > summary .bw-requestable')
        secret_state = page.locator(f'[data-row="{sid}"] > summary .bw-requestable')
        sync_api.expect(folder_state).to_have_text("not requestable")
        page.locator('[data-permissions="create"]').click()
        page.locator('[data-visible="all"]').check()
        sync_api.expect(page.locator('[data-visible="all"]')).to_be_focused()
        page.locator(".bw-return").click()
        # The global default applies to both the folder and its secret without a local override.
        sync_api.expect(folder_state).to_have_text("requestable")
        sync_api.expect(secret_state).to_have_text("requestable")
        inherited = page.locator(f'[data-visible="{sid}"]')
        page.locator("#bw .bw-fold > summary .chev").first.click()
        page.locator(f'[data-row="{sid}"] > summary').click()
        page.locator(f'[data-permissions="{sid}"]').click()
        sync_api.expect(inherited).to_be_checked()
        inherited.uncheck()  # an exception
        sync_api.expect(inherited).to_be_focused()
        page.locator(".bw-return").click()
        sync_api.expect(page.locator(f'[data-permissions="{sid}"]')).to_be_focused()
        sync_api.expect(secret_state).to_have_text("not requestable")
        sync_api.expect(folder_state).to_have_text("requestable")
        page.locator(f'[data-remove="{sid}"]').click()
        sync_api.expect(page.locator("#ask-b")).to_contain_text("Agents that lose access: Agent.")
        page.locator("#ask-ok").click()
        sync_api.expect(page.locator(f'[data-sid="{sid}"]')).to_have_count(0)
        assert deleted == [sid]

        def create(route):
            made.append(route.request.post_data_json)
            if len(made) == 1:
                return route.fulfill(status=400, json={"error": "Bitwarden unavailable."})
            rows.append({"id": "new", "name": made[-1]["name"], "purpose": made[-1]["purpose"], "folder": fid})
            route.fulfill(json={"id": "new"})

        made = []
        page.route("**/api/bitwarden/secret", create)
        folder.locator("summary").click(button="right")
        page.get_by_role("menuitem", name="New secret…").click()
        dialog = page.locator("#bw-dlg")
        sync_api.expect(dialog).to_contain_text("through the folder: Agent.")  # the folder is picked: says who gains access
        dialog.locator('[name="name"]').fill("Mail")
        dialog.locator('[name="purpose"]').fill("Send weekly digests")
        dialog.get_by_label("Username (optional)").fill("svc-demo")
        dialog.locator('[name="value"]').fill("dummy\n")
        dialog.get_by_role("button", name="Create secret").click()
        sync_api.expect(dialog.get_by_role("alert")).to_have_text("Bitwarden unavailable.")
        sync_api.expect(dialog.locator('[name="value"]')).to_have_value("dummy\n")  # nothing to type again
        dialog.get_by_role("button", name="Create secret").click()
        sync_api.expect(dialog).to_have_count(0)
        assert made[-1] == {"name": "Mail", "purpose": "Send weekly digests", "username": "svc-demo", "value": "dummy", "folder": fid}
        sync_api.expect(page.locator("#v-secrets h1")).to_have_text("Servers")
        new = page.locator('[data-row="new"]')
        sync_api.expect(new.locator("> summary")).to_be_focused()  # there it is, but folded
        sync_api.expect(new).not_to_have_attribute("open", "")
        new.locator("> summary").click()

        changes = []

        def edit(route):
            data = route.request.post_data_json
            if "changes" not in data:
                return route.fulfill(json=dict(name=rows[-1]["name"], purpose=rows[-1].get("purpose", ""),
                                               folder=fid, username="svc-demo", revision="snapshot"))
            changes.append(data)
            rows[-1].update(data["changes"])
            route.fulfill(json={"ok": True})

        page.route("**/api/bitwarden/secret/new/edit", edit)
        new.locator("[data-edit-secret]").click()
        sync_api.expect(dialog.locator("[name=username]")).to_have_value("svc-demo")
        sync_api.expect(dialog.locator("[name=purpose]")).to_have_value("Send weekly digests")
        save = dialog.get_by_role("button", name="Save changes")
        sync_api.expect(save).to_be_disabled()
        dialog.locator("[name=username]").fill("svc-mail")
        dialog.locator("[name=purpose]").fill("SMTP <alerts>")
        dialog.locator("[name=name]").fill("Mail relay")
        save.click()
        sync_api.expect(new.locator(".bw-purpose")).to_have_text("SMTP <alerts>")
        sync_api.expect(new.locator("summary")).to_contain_text("Mail relay")
        assert changes == [{"revision": "snapshot", "changes": {
            "name": "Mail relay", "username": "svc-mail", "purpose": "SMTP <alerts>"}}]
        page.locator("#bw-search").fill("smtp")
        sync_api.expect(new).to_be_visible()
        page.locator("#bw-search").fill("digests")
        sync_api.expect(new).to_be_hidden()
        page.locator("#bw-search").fill("")
        new.locator("[data-edit-secret]").click()
        dialog.locator("[name=purpose]").fill("")
        save.click()
        sync_api.expect(new.locator(".bw-purpose")).to_have_count(0)
        assert changes[-1]["changes"] == {"purpose": ""}
        page.context.close()


def test_workspace_navigation_and_table_on_small_screens(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 320, "height": 800})
        login(page, server)
        page.locator(".quick [data-quick=searchbar]").click()
        sync_api.expect(page.locator("#k-input")).to_be_focused()
        page.keyboard.press("Escape")
        for selector in [".tools", "#welcome"]:
            assert page.locator(selector).evaluate("e => e.scrollWidth <= e.clientWidth")
        page.goto(server + "/#mcp/resources/homelab/nas.md")
        sync_api.expect(page.locator("#crumb")).to_contain_text("nas")
        page.locator(".tools [data-view=tasks]").click()
        sync_api.expect(page.locator("#crumb")).to_be_empty()
        sync_api.expect(page).to_have_title("Tasks · hjernefnutt")
        page.goto(server + "/#/table/mcp/projects")
        page.locator("th button", has_text="name").press("Enter")
        sync_api.expect(page.locator("th[aria-sort=descending] button")).to_be_focused()
        assert page.locator("#v-table").evaluate("e => e.scrollWidth <= e.clientWidth")
        page.set_viewport_size({"width": 820, "height": 900})
        for route in ["keys", "folder/mcp/resources/"]:
            page.goto(server + "/#/" + route)
            panel = page.locator("#v-" + route.split("/")[0])
            sync_api.expect(panel.locator("h1")).to_be_visible()
            assert panel.evaluate("e => e.scrollWidth <= e.clientWidth")
        page.context.close()


def test_secret_references_in_note_preview(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(permissions=["clipboard-read", "clipboard-write"])
        sid, path = str(uuid.uuid4()), "inbox/secret-links.md"
        ref = "secret:" + sid[:8]
        rows = [{"id": "create", "name": "Create"}, {"id": sid, "name": "Deploy <token>", "reference": ref}]
        saved = secrets_page(page, server, [], rows)
        page.evaluate("openSecrets()")
        page.locator("#bw-search").fill(ref)
        page.locator(".bw-item summary").click()
        page.get_by_role("button", name="Copy reference").click()
        assert page.evaluate("navigator.clipboard.readText()") == ref
        content = (f"Access via {ref}. Also `{ref}`. Missing secret:feefab12.\n\n"
                   f"[{ref}](https://example.org/)\n\n```\n{ref}\n```\n")
        page.evaluate("""async ([path, content]) => {
            await api('/api/note/mcp/' + path, json('PUT', {content, base_revision: ''}));
            await openNote('mcp', path);
        }""", [path, content])
        links = page.locator("#pv a.secret-ref")
        sync_api.expect(links).to_have_text(["Deploy <token>"] * 2)
        sync_api.expect(page.locator("#pv .secret-missing")).to_have_text("secret:feefab12")
        sync_api.expect(page.locator("#pv pre")).to_contain_text(ref)
        sync_api.expect(page.locator('#pv a[href="https://example.org/"]')).to_have_text(ref)
        assert page.evaluate("text()") == content
        links.first.click()
        sync_api.expect(page.locator("#bw-head h1")).to_have_text("Deploy <token>")
        sync_api.expect(page.locator(".bw-kind")).to_have_text("Secret permissions")
        rows[1]["name"] = "Renamed"
        page.go_back()
        sync_api.expect(links).to_have_text(["Renamed"] * 2)
        assert page.evaluate("text()") == content and saved == []
        page.context.close()


def test_secret_change_review(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 375, "height": 820})
        login(page, server)
        pid = str(uuid.uuid4())
        change = dict(id=pid, kid="key1", fields=["name", "purpose", "username", "value"])
        row = dict(id=str(uuid.uuid4()), name="Demo", changes=[change])
        page.route("**/api/bitwarden/pending", lambda r: r.fulfill(json={"count": len(row["changes"])}))
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={
            "enabled": True, "keys": [{"id": "key1", "name": "Agent"}], "rows": [{"id": "create"}, row]}))
        saved = []
        def decide(route):
            if route.request.url.endswith("/review"):
                return route.fulfill(json=dict(kid="key1", name="Demo", reason="Use <new> login", expires=2000000000,
                    purpose="Before", username="demo", fields=dict(name="Demo 2", purpose="After", username="", value="fake-proposed")))
            saved.append(route.request.post_data_json)
            row["changes"].clear()
            route.fulfill(json={"ok": True})
        page.route("**/api/bitwarden/change/**", decide)
        page.evaluate("DIR.bitwarden=true")
        page.goto(server + "/#/inbox")
        page.get_by_text("Review changes…").click()
        dlg = page.locator("#bw-dlg")
        sync_api.expect(dlg).to_contain_text("Use <new> login")
        sync_api.expect(dlg.locator("textarea")).to_have_value("")
        dlg.locator("[data-show]").check()
        sync_api.expect(dlg.locator("textarea")).to_have_value("fake-proposed")
        dlg.locator('[name="purpose"]').fill("Edited")
        dlg.get_by_text("Approve changes").click()
        sync_api.expect(page.locator("[data-review-change]")).to_have_count(0)
        assert saved == [{"purpose": "Edited"}]


def test_navigation_waits_for_autosave_and_saves_only_newer_edits(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        for again in [False, True]:
            result = page.evaluate("""async again => {
                await openNote('mcp', 'resources/homelab/nas.md');
                await setMode('editor');
                watchCtl.abort();
                const request = window.api;
                let release, completed, puts = 0;
                const hold = new Promise(r => release = r), sent = new Promise(r => completed = r);
                window.api = async (...args) => {
                    const n = args[1]?.method === 'PUT' ? ++puts : 0;
                    const response = await request(...args);
                    if (n === 1) { completed(); await hold; }
                    return response;
                };
                const type = insert => cmView.dispatch({changes: {from: cmView.state.doc.length, insert}});
                type(' First');
                const first = save();
                await sent;
                if (again) type(' Second');
                const leaving = leaveOk();
                release();
                await first;
                const allowed = await leaving;
                window.api = request;
                const stored = await api('/api/note/mcp/resources/homelab/nas.md');
                return {puts, allowed, dirty, conflict: !document.querySelector('#conflict').hidden,
                        correct: stored.content === text()};
            }""", again)
            assert result == dict(puts=2 if again else 1, allowed=True, dirty=False, conflict=False, correct=True)


def test_grant_picker_drops_hidden_recipients_and_exact_expiry(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        fid = "folder:" + str(uuid.uuid4())
        until = int(time.time()) + 50
        rows = [dict(id="create", name="Create"), dict(id=fid, name="Sandbox", grants={"old": dict(mode="read", until=until)})]
        keys = [dict(id="old", name="First")] + [dict(id=f"k{i}", name=f"agent{i:02}") for i in range(15)]
        saved = secrets_page(page, server, keys, rows)
        page.evaluate("id => { location.hash = '#/secrets/' + id.slice(7) }", fid)
        page.locator(f'[data-permissions="{fid}"]').click()
        page.locator('[data-acc] [data-give]').click()
        dlg = page.locator('#bw-dlg')
        dlg.locator('[name=pick]').nth(0).check()
        dlg.locator('input[type=search]').fill('agent14')
        dlg.locator('[data-every]').check()
        dlg.locator('[data-go]').click()
        sync_api.expect(dlg).to_have_count(0)
        assert [x["kid"] for x in saved] == ["k14"]
        page.locator('[data-acc] [data-kid="old"]').check()
        page.locator('[data-change]').click()
        dlg.locator('select[name=access]').select_option('write')
        dlg.locator('[data-go]').click()
        sync_api.expect(dlg).to_have_count(0)
        assert saved[-1]["keep_expiry"] == {"source": fid, "mode": "read", "until": until}
        assert "minutes" not in saved[-1]


def test_inbox_refresh_when_request_count_is_unchanged(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        row = dict(id=str(uuid.uuid4()), name="Demo", requests={"k":"read"})
        rows = [dict(id="create", name="Create"), row]
        secrets_page(page, server, [dict(id="k", name="Agent")], rows)
        page.route("**/api/bitwarden/pending", lambda r: r.fulfill(json=dict(count=1, revision=row["requests"]["k"])))
        page.evaluate("show('inbox')")
        message = page.locator('.icard:has([data-ask]) .pv')
        sync_api.expect(message).to_contain_text("wants to read it")
        row["requests"]["k"] = "write"
        page.evaluate('document.dispatchEvent(new Event("visibilitychange"))')
        sync_api.expect(message).to_contain_text("wants to read and write it")


def test_by_agent_grant_picker_submits_only_visible_secrets(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        rows = [dict(id="create", name="Create")] + [dict(id=str(uuid.uuid4()), name=f"secret{i:02}") for i in range(15)]
        saved = secrets_page(page, server, [dict(id="k", name="Agent")], rows)
        page.evaluate("location.hash = '#/secrets/agents'")
        page.locator('[data-row="k"]').click()
        page.locator('[data-acc] [data-give]').click()
        dlg = page.locator('#bw-dlg')
        for term in ("secret01", "secret13", "secret14"):
            dlg.locator('input[type=search]').fill(term)
            dlg.locator('[data-every]').check()
        dlg.locator('[data-go]').click()
        sync_api.expect(dlg).to_have_count(0)
        assert [x["sid"] for x in saved] == [rows[-1]["id"]]


@pytest.mark.parametrize("width", [360, 1280])
def test_edit_secret_card(server, width):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": width, "height": 760})
        fid, sid = "folder:" + str(uuid.uuid4()), str(uuid.uuid4())
        dest = "folder:" + str(uuid.uuid4())
        item = dict(id=sid, name="Deploy", folder=fid, reference="secret:1234abcd", grants={"blocked": {"mode": "block"}})
        rows = [dict(id="create", name="Create", revision="acl"), item, dict(id=fid, name="Old", grants={"a": READ, "timed": dict(mode="read", until=int(time.time()) + 1800)}),
                dict(id=dest, name="New", visible=True, grants={"b": READ, "blocked": READ, "timed": READ})]
        keys = [dict(id=k, name=n) for k, n in (("a", "Former"), ("b", "Next"), ("blocked", "Excluded"), ("timed", "Timed"))]
        secrets_page(page, server, keys, rows)
        saved = []

        def edit(route):
            data = route.request.post_data_json
            if "changes" not in data:
                assert data == {"catalog_revision": "acl"}
                return route.fulfill(json=dict(name=item["name"], purpose="", username="old", folder=fid, revision="one"))
            saved.append(data)
            if len(saved) == 1:
                item["name"] = "Changed elsewhere"
                return route.fulfill(status=409, json={"detail": "Review changes"})
            item["folder"] = dest
            route.fulfill(json={"ok": True})

        page.route(f"**/api/bitwarden/secret/{sid}/edit", edit)
        page.evaluate("fid => openSecrets(fid)", fid)
        page.locator('[data-edit-secret]').click()
        dlg = page.locator("#bw-dlg")
        sync_api.expect(dlg.locator("[name=name]")).to_have_value("Deploy")
        sync_api.expect(dlg).to_contain_text(item["reference"])
        sync_api.expect(dlg.locator("[name=value]")).to_be_hidden()
        sync_api.expect(dlg.locator("[data-keep]")).to_contain_text("the name, ID and permissions stay the same")
        dlg.get_by_role("checkbox", name="Replace secret value").check()
        value = dlg.locator("[name=value]")
        sync_api.expect(value).to_have_value("")
        sync_api.expect(value).to_have_class("txt masked")
        value.fill("discarded")
        dlg.locator("[name=replace]").uncheck()
        sync_api.expect(value).to_have_value("")
        dlg.locator("[name=name]").fill("changed")
        dlg.locator(".btn.p").click()
        sync_api.expect(dlg.get_by_role("alert")).to_contain_text("Review changes")
        assert saved[0]["changes"] == {"name": "changed"}
        dlg.get_by_text("Reload secret").click()
        sync_api.expect(dlg.locator("[name=name]")).to_have_value("Changed elsewhere")
        dlg.locator("[name=folder]").select_option(dest)
        impact = dlg.locator(".bw-impact")
        sync_api.expect(impact).to_contain_text("Former · Read · permanent → No access")
        sync_api.expect(impact).to_contain_text("Next · No access → Read")
        sync_api.expect(impact).not_to_contain_text("Excluded")
        sync_api.expect(impact).to_contain_text("Timed · Read · until")
        sync_api.expect(impact).to_contain_text("request access")
        dlg.locator("[name=username]").fill("")
        dlg.locator("[name=replace]").check()
        value.fill("first\nsecond\n")
        assert dlg.evaluate("el => el.scrollWidth <= el.clientWidth")
        dlg.locator(".btn.p").click()
        sync_api.expect(dlg).to_have_count(0)
        assert saved[-1] == {"revision": "one", "changes": {"folder": dest, "username": "", "value": "first\nsecond\n"}}
        sync_api.expect(page.locator("#v-secrets h1")).to_have_text("New")
        sync_api.expect(page.locator('[data-edit-secret]')).to_be_visible()


def test_edit_secret_recovery_requires_confirmation(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        sid, dest = str(uuid.uuid4()), "folder:" + str(uuid.uuid4())
        item = dict(id=sid, name="Deploy", edit_pending=True)
        rows = [dict(id="create", name="Create"), item, dict(id=dest, name="New", grants={"k": READ})]
        secrets_page(page, server, [dict(id="k", name="Scout")], rows)
        saved = []

        def edit(route):
            data = route.request.post_data_json
            if "changes" not in data:
                return route.fulfill(json=dict(name="Deploy", purpose="", username="", folder="", revision="r", pending_folder=dest))
            saved.append(data)
            item.pop("edit_pending")
            item["folder"] = dest
            route.fulfill(json={"ok": True})

        page.route(f"**/api/bitwarden/secret/{sid}/edit", edit)
        page.evaluate("sid => openSecrets('', sid)", sid)
        page.locator("[data-edit-secret]").click()
        dlg = page.locator("#bw-dlg")
        sync_api.expect(dlg.locator("[name=folder]")).to_have_value(dest)
        sync_api.expect(dlg.locator(".bw-impact")).to_contain_text("Scout · Paused → Read")
        save = dlg.get_by_role("button", name="Save and resume access")
        sync_api.expect(save).to_be_disabled()
        dlg.locator("[name=resume]").check()
        dlg.locator("[name=folder]").select_option("")
        sync_api.expect(save).to_be_disabled()
        dlg.locator("[name=folder]").select_option(dest)
        dlg.locator("[name=resume]").check()
        save.click()
        sync_api.expect(dlg).to_have_count(0)
        assert saved == [{"revision": "r", "changes": {"folder": dest}}]


@pytest.mark.parametrize("width", [360, 1280])
def test_health_review_and_retry(server, width):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": width, "height": 800}, service_workers="block")
        page.set_default_timeout(6000)
        page.route("**/api/status", lambda r: r.fulfill(json={"chat": True}))
        pair = dict(path="kit/power.md", other="kit/battery.md", overlap=0.68)
        conflict = dict(side="mcp", path="kit/rack.md", other="kit/shelf.md", says="Top shelf", other_says="Bottom shelf")
        model = dict(scanned=int(time.time()), conflicts=[conflict], archive=[], pairs=[], incomplete=True,
                     checked=2, total=3, failed=1, skipped_pairs=["private"])
        report = dict(mcp=dict(duplicates=[pair], no_status=["projects/garden.md"]), private={}, combine=model)
        page.route("**/api/health", lambda r: r.fulfill(json=report))
        page.route("**/api/health/suggest", lambda r: r.fulfill(json={
            "choice": None, "reason": "Different records", "options": ["merge:kit/battery.md", "absorb:kit/battery.md", "keep"]}))
        page.route("**/api/health/conflict-fix", lambda r: r.fulfill(json={
            "right": "", "reason": "Uncertain", "fix_a": "On shelf A", "fix_b": "", "line_a": "Top shelf", "line_b": "Bottom shelf"}))
        sent = []

        def apply(route):
            sent.append(route.request.post_data_json)
            report["mcp"]["duplicates"] = []
            route.fulfill(json={"done": "kept both"})

        page.route("**/api/health/apply", apply)
        login(page, server)
        page.locator('body[data-screen="home"]').wait_for()
        page.evaluate("show('health')")
        health = page.locator("#v-health")
        sync_api.expect(health.locator(".hgrp > h2")).to_have_text(
            ["Needs attention", "Maintenance", "Optional suggestions", "Search index"])
        sync_api.expect(health.locator("#cscan-msg")).to_contain_text("1 of 3 checks failed")
        assert health.evaluate("el => el.scrollWidth <= el.clientWidth")
        health.locator("[data-act=cfix]").click()
        sync_api.expect(health.locator("[data-act=capply]")).to_be_disabled()
        health.locator("[data-act=cclose]").click()
        duplicate = health.locator('[data-kind="duplicate"]')
        duplicate.locator("[data-act=suggest]").click()
        box = health.locator(".sug")
        sync_api.expect(box.locator("select")).to_have_value("")
        sync_api.expect(box.locator("[data-act=accept]")).to_be_disabled()
        box.locator("select").select_option("keep")
        sync_api.expect(box.locator("[data-act=accept]")).to_be_enabled()
        box.locator("[data-act=dismiss]").click()
        assert not sent
        duplicate.locator("[data-act=keep]").click()
        sync_api.expect(duplicate).to_have_count(0)
        sync_api.expect(page.locator("#toasts")).to_contain_text("kit/power.md + kit/battery.md")
        assert sent == [dict(side="mcp", kind="duplicate", path=pair["path"], target=pair["other"], choice="keep")]
        sync_api.expect(health.locator(".hjump").last.locator(".cnt")).to_have_text("0")

        def retry(route):
            model.update(incomplete=False, failed=0, skipped_pairs=[], checked=3)
            route.fulfill(body='{"done":true,"checked":3,"total":3}\n', content_type="application/x-ndjson")

        page.route("**/api/health/combine-scan", retry)
        health.get_by_role("button", name="Retry scan").click()
        sync_api.expect(health.get_by_role("button", name="Scan again")).to_be_visible()
        sync_api.expect(health.locator(".hclear")).to_contain_text(["Could be combined"])


def test_health_merge_and_scan_failures(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 375, "height": 800}, service_workers="block")
        page.set_default_timeout(6000)
        page.route("**/api/status", lambda r: r.fulfill(json={"chat": True}))
        pairs = [dict(side="mcp", path=f"kit/{name}.md", other="kit/rack.md", previous=True) for name in ("a", "b")]
        model = dict(scanned=int(time.time()), pairs=pairs, archive=[], conflicts=[], incomplete=True, failed=2, total=2)
        page.route("**/api/health", lambda r: r.fulfill(json=dict(mcp={}, private={}, combine=model)))
        sent = []

        def apply(route):
            sent.append(route.request.post_data_json)
            pairs.pop(0)
            route.fulfill(json={"done": "merged"})

        page.route("**/api/health/apply", apply)
        login(page, server)
        page.locator('body[data-screen="home"]').wait_for()
        page.evaluate("show('health')")
        health = page.locator("#v-health")
        for response, message in [
            (dict(status=409, json={"detail": "A scan is already running."}), "already running"),
            (dict(body='{"error":"Could not save the scan."}\n'), "Could not save"),
            (dict(body='{"checked":1,"total":2}\n'), "stopped before it finished"),
        ]:
            page.route("**/api/health/combine-scan", lambda r: r.fulfill(**response), times=1)
            health.get_by_role("button", name="Retry scan").click()
            sync_api.expect(health.locator("#cscan-msg")).to_contain_text(message)
            sync_api.expect(health.locator(".hold")).to_have_text(["Previous scan", "Previous scan"])
        for name, direction in (("a", "merge"), ("b", "absorb")):
            path = f"kit/{name}.md"
            row = health.locator(f'[data-kind="combine"][data-path="{path}"]')
            row.get_by_role("button", name="Review merge…").click()
            box = health.locator(".sug")
            sync_api.expect(box.locator("[data-act=accept]")).to_be_disabled()
            choice = f"{direction}:kit/rack.md"
            box.locator("select").select_option(choice)
            box.locator("[data-act=accept]").click()
            sync_api.expect(row).to_have_count(0)
            assert sent[-1] == dict(side="mcp", kind="combine", path=path, target="kit/rack.md", choice=choice)


def test_health_report_failure_and_age_reminders(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page(service_workers="block")
        page.set_default_timeout(6000)
        changed = "2025-01-02T00:00:00Z"
        shared = dict(stale=[dict(path="kit/old.md", date=changed)],
                      read_not_updated=[dict(path="kit/busy.md", reads=10, last_change=changed)])
        report = dict(mcp=shared, private={}, combine=dict(pairs=[], archive=[], conflicts=[]))
        page.route("**/api/health", lambda r: r.fulfill(json=report))
        sent = []

        def apply(route):
            sent.append(route.request.post_data_json)
            shared["stale" if sent[-1]["kind"] == "stale" else "read_not_updated"] = []
            route.fulfill(json={"done": "Kept"})

        page.route("**/api/health/apply", apply)
        login(page, server)
        page.locator('body[data-screen="home"]').wait_for()
        health = page.locator("#v-health")
        for initial in (True, False):
            page.route("**/api/health", lambda r: r.fulfill(status=500, json={"error": "Report unavailable"}), times=1)
            page.evaluate("show('health')" if initial else "loadHealth()")
            sync_api.expect(health.get_by_role("alert")).to_contain_text("Report unavailable")
            sync_api.expect(health.locator(".hrow")).to_have_count(0)
            health.get_by_role("button", name="Retry loading report").click()
            sync_api.expect(health.locator(".hrow")).to_have_count(2)
        for kind, name, days in (("stale", "old", 180), ("readstale", "busy", 30)):
            row = health.locator(f'[data-kind="{kind}"]')
            row.get_by_role("button", name=f"Keep for {days} days").click()
            sync_api.expect(row).to_have_count(0)
            sync_api.expect(page.locator("#toasts")).to_contain_text(f"{name}: Kept")
            assert sent[-1] == dict(side="mcp", kind=kind, path=f"kit/{name}.md", target="", choice="keep")


def test_health_keep_without_model(server):
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        page.locator('body[data-screen="home"]').wait_for()
        for side in ("private", "mcp"):
            page.evaluate("""side => api('/api/note/' + side + '/ideas/loose.md', json('PUT', {
                content: 'See [[missing-idea]].'}))""", side)
        page.evaluate("show('health')")
        row = page.locator('#v-health .hrow[data-path="ideas/loose.md"]')
        thin = row.and_(page.locator('[data-kind="thin"]'))
        sync_api.expect(thin).to_have_count(1)
        sync_api.expect(thin).to_have_attribute("data-side", "mcp")
        thin.locator("[data-act=keep]").click()
        sync_api.expect(thin).to_have_count(0)
        sync_api.expect(row.and_(page.locator('[data-kind="orphan"]'))).to_have_count(1)
        sync_api.expect(row.and_(page.locator('[data-kind="broken"]'))).to_have_count(2)
