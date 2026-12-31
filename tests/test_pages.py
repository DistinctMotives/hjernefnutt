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


def test_checked_out_secrets(server):
    """The Secrets page lists each key's access with the time left, soonest first, and revokes from there."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        if not page.evaluate("DIR.bitwarden"):
            pytest.skip("needs the Bitwarden SDK")
        now, saved = int(time.time()), []
        fid, inside, alone = "folder:" + str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        grant = lambda minutes: {"mode": "read", "until": now + minutes * 60 if minutes else None}
        rows = [{"id": "create", "name": "Create new secrets"}, {"id": fid, "name": "Media", "grants": {"k2": grant(3000)}},
                {"id": inside, "name": "INSIDE", "folder": fid, "grants": {"k1": grant(150), "k2": grant(20)}},
                {"id": alone, "name": "ALONE", "grants": {"k1": grant(0), "k2": grant(-5)}}]
        keys = [{"id": "k1", "name": "scout"}, {"id": "k2", "name": "coder"}]
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={"enabled": True, "keys": keys, "rows": rows}))

        def access(route):
            saved.append(route.request.post_data_json)
            next(r for r in rows if r["id"] == saved[-1]["sid"])["grants"].pop(saved[-1]["kid"])
            route.fulfill(json={"ok": True})

        page.route("**/api/bitwarden/access", access)
        page.goto(server + "/#/secrets")
        page.reload()
        lines = page.locator("#bw-now > .bw-list .bw-line")
        sync_api.expect(lines).to_have_count(3)
        for i, (who, what, left) in enumerate([("coder", "INSIDE", "20 min left"), ("scout", "INSIDE", "2 h 30 min left"), ("coder", "Media", "2 days left")]):
            assert all(x in lines.nth(i).inner_text() for x in (who, what, left)), lines.nth(i).inner_text()
        page.locator("#bw-now summary").click()  # permanent access is folded away
        sync_api.expect(page.locator("#bw-now details .bw-line")).to_contain_text("ALONE")
        lines.nth(0).get_by_text("Revoke").click()
        sync_api.expect(lines).to_have_count(2)
        lines.nth(0).get_by_text("Revoke").click()
        sync_api.expect(lines).to_have_count(1)
        # the folder lets coder in too, so it has to be blocked; scout has nothing but its own grant
        assert [(x["kid"], x["mode"]) for x in saved] == [("k2", "deny"), ("k1", "inherit")]
        page.context.close()


def test_folder_access_for_several_agents(server):
    """One dialog gives any number of agents access. A read-only key among them gets read, whatever the others get."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        fid, saved = "folder:" + str(uuid.uuid4()), []
        rows = [{"id": "create", "name": "Create new secrets"}, {"id": fid, "name": "Media", "grants": {"k0": {"mode": "read", "until": None}}}]
        keys = [{"id": "k0", "name": "has it"}, {"id": "k1", "name": "scout"}, {"id": "k2", "name": "coder"}, {"id": "k3", "name": "reader", "readonly": True}]
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={"enabled": True, "keys": keys, "rows": rows}))

        def access(route):
            saved.append(route.request.post_data_json)
            route.fulfill(json={"ok": True})

        page.route("**/api/bitwarden/access", access)
        page.evaluate("DIR.bitwarden = true")
        page.evaluate("bwCatalog()")
        page.evaluate("id => bwAccess(id)", fid)
        dialog = page.locator("#bw-dlg")
        give, every, boxes = dialog.get_by_text("Give access", exact=True), dialog.get_by_label("Select all"), dialog.locator('[name="kid"]')
        sync_api.expect(boxes).to_have_count(3)  # not the one that has access
        sync_api.expect(give).to_be_disabled()
        sync_api.expect(every).to_be_focused()
        boxes.nth(2).check()
        sync_api.expect(dialog.locator('[value="write"]')).to_be_disabled()
        every.check()
        boxes.nth(0).uncheck()
        sync_api.expect(every).not_to_be_checked()
        every.check()
        sync_api.expect(boxes.nth(0)).to_be_checked()
        boxes.nth(0).uncheck()
        dialog.locator('[name="access"]').select_option("write")
        dialog.locator('[name="minutes"]').select_option("0")
        sync_api.expect(dialog.locator("legend")).to_have_text("Agents2 of 3 selected")
        give.click()
        sync_api.expect(page.locator(".toast")).to_have_text("2 agents can now use Media.")
        sync_api.expect(dialog).to_have_count(0)
        assert saved == [{"sid": fid, "kid": "k2", "mode": "write", "minutes": 0}, {"sid": fid, "kid": "k3", "mode": "read", "minutes": 0}]
        # a folder many agents can use keeps room for its own name
        keys += [{"id": f"m{i}", "name": f"agent-{i}"} for i in range(8)]
        rows[1]["grants"] = {k["id"]: {"mode": "read", "until": None} for k in keys}
        page.goto(server + "/#/secrets")
        page.reload()
        page.evaluate("DIR.bitwarden = true")
        page.evaluate("bwCatalog()")
        sync_api.expect(page.locator(f'[data-fold="{fid}"] .bw-who')).to_contain_text("and 9 more")
        # on the folder's page the keyboard goes back to the button, not to the Requestable box next to it
        del rows[1]["grants"]["k1"], rows[1]["grants"]["k2"]
        page.evaluate("id => { location.hash = '#/secrets/' + id.slice(7) }", fid)
        page.get_by_role("button", name="Give access…").first.click()
        boxes.nth(0).check()
        rows[1]["grants"]["k1"] = {"mode": "read", "until": None}
        give.click()
        sync_api.expect(page.get_by_role("button", name="Give access…").first).to_be_focused()
        page.context.close()


def test_revoke_access_for_several_agents(server):
    """One dialog ends any number of agents' access: to a folder, with what they have inside it, or to one secret in it."""
    with sync_api.sync_playwright() as p, p.chromium.launch() as browser:
        page = browser.new_page()
        login(page, server)
        fid, sid, saved = "folder:" + str(uuid.uuid4()), str(uuid.uuid4()), []
        read = {"mode": "read", "until": None}
        rows = [{"id": "create", "name": "Create new secrets"}, {"id": fid, "name": "Media", "grants": {"k1": read, "k2": read, "k3": read}},
                {"id": sid, "name": "INSIDE", "folder": fid, "grants": {"k1": read, "k3": read, "k4": read}}]
        keys = [{"id": "k1", "name": "scout"}, {"id": "k2", "name": "coder"}, {"id": "k3", "name": "laptop"}, {"id": "k4", "name": "other"}]
        page.route("**/api/bitwarden/catalog", lambda r: r.fulfill(json={"enabled": True, "keys": keys, "rows": rows}))

        def access(route):
            d = route.request.post_data_json
            saved.append((d["sid"], d["kid"], d["mode"]))
            row = next(r for r in rows if r["id"] == d["sid"])
            if d["mode"] == "deny" and row.get("folder"):
                row["grants"][d["kid"]] = {"mode": "block"}  # as the server does
            else:
                row["grants"].pop(d["kid"], None)
            route.fulfill(json={"ok": True})

        page.route("**/api/bitwarden/access", access)
        page.evaluate("DIR.bitwarden = true")
        page.evaluate("bwCatalog()")
        page.evaluate("id => { location.hash = '#/secrets/' + id.slice(7) }", fid)
        dialog, open_ = page.locator("#bw-dlg"), page.get_by_role("button", name="Revoke access…")
        revoke, boxes = dialog.get_by_text("Revoke access", exact=True), dialog.locator('[name="kid"]')
        # one secret: whoever the folder lets in is blocked from it, the other just loses its own access
        page.locator(f'[data-row="{sid}"] > summary').click()
        open_.nth(1).click()
        sync_api.expect(boxes).to_have_count(4)
        sync_api.expect(revoke).to_be_disabled()  # nothing is ticked for you
        sync_api.expect(dialog).to_contain_text("Access from Media stops for this secret only.")
        sync_api.expect(dialog.locator('[name="inside"]')).to_have_count(0)
        boxes.nth(1).check()
        boxes.nth(3).check()
        revoke.click()
        sync_api.expect(page.locator(".toast")).to_have_text("2 agents can no longer use INSIDE.")
        assert saved == [(sid, "k2", "deny"), (sid, "k4", "inherit")]
        saved.clear()
        # the folder: also what the chosen agents were given on the secrets in it, and nobody else's
        open_.first.click()
        sync_api.expect(boxes).to_have_count(3)
        sync_api.expect(dialog.locator('[name="inside"]')).to_be_checked()
        sync_api.expect(dialog).to_contain_text("scout: INSIDE")
        dialog.get_by_label("Select all").check()
        boxes.nth(2).uncheck()
        revoke.click()
        sync_api.expect(dialog).to_have_count(0)
        assert saved == [(fid, "k1", "deny"), (fid, "k2", "deny"), (sid, "k1", "inherit")]
        sync_api.expect(page.get_by_role("button", name="Give access…").first).to_be_focused()
        sync_api.expect(open_).to_have_count(0)  # one agent left: Change will do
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
        page.locator(f'[data-bw="{sid}"]').click()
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
        page.locator(".bw-item:visible summary").click()
        sync_api.expect(page.locator(".bw-item:visible .bw-line > span")).to_have_text(["Agent", "Read from Servers", "Permanent"])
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
        page.locator('[data-visible="all"]').check()
        inherited = page.locator(f'[data-visible="{sid}"]')
        sync_api.expect(inherited).to_be_checked()
        page.locator(f'#secret-tree [data-sid="{sid}"]').click(button="right")
        page.get_by_role("menuitem", name="Requestable ✓").click()  # an exception, from the sidebar
        sync_api.expect(inherited).not_to_be_checked()
        sync_api.expect(page.locator(f'[data-row="{sid}"] > summary')).to_contain_text("not requestable")
        page.locator(f'[data-row="{sid}"] > summary').click()
        page.locator(f'[data-remove="{sid}"]').click()
        sync_api.expect(page.locator("#ask-b")).to_contain_text("Agents that lose access: Agent.")
        page.locator("#ask-ok").click()
        sync_api.expect(page.locator(f'[data-sid="{sid}"]')).to_have_count(0)
        assert deleted == [sid]

        def create(route):
            made.append(route.request.post_data_json)
            if len(made) == 1:
                return route.fulfill(status=400, json={"error": "Bitwarden unavailable."})
            rows.append({"id": "new", "name": made[-1]["name"], "folder": fid})
            route.fulfill(json={"id": "new"})

        made = []
        page.route("**/api/bitwarden/secret", create)
        folder.locator("summary").click(button="right")
        page.get_by_role("menuitem", name="New secret…").click()
        dialog = page.locator("#bw-dlg")
        sync_api.expect(dialog).to_contain_text("through the folder: Agent.")  # the folder is picked: says who gains access
        dialog.locator('[name="name"]').fill("Mail")
        dialog.get_by_label("Username (optional)").fill("svc-demo")
        dialog.locator('[name="value"]').fill("dummy\n")
        dialog.get_by_role("button", name="Create secret").click()
        sync_api.expect(dialog.get_by_role("alert")).to_have_text("Bitwarden unavailable.")
        sync_api.expect(dialog.locator('[name="value"]')).to_have_value("dummy\n")  # nothing to type again
        dialog.get_by_role("button", name="Create secret").click()
        sync_api.expect(dialog).to_have_count(0)
        assert made[-1] == {"name": "Mail", "username": "svc-demo", "value": "dummy", "folder": fid}
        sync_api.expect(page.locator("#v-secrets h1")).to_have_text("Servers")
        sync_api.expect(page.locator('[data-row="new"]')).to_have_attribute("open", "")

        def username(route):
            users.append(route.request.post_data_json)
            route.fulfill(json={"username": users[-1].get("username", "svc-demo")})

        users = []
        page.route("**/api/bitwarden/username", username)
        page.locator('[data-user="new"]').click()
        sync_api.expect(page.locator("#ask-in")).to_have_value("svc-demo")
        page.locator("#ask-in").fill("svc-mail")
        page.locator("#ask-ok").click()
        sync_api.expect(page.locator("#toasts")).to_contain_text("Username saved")
        assert users == [{"sid": "new"}, {"sid": "new", "username": "svc-mail"}]
        page.context.close()
