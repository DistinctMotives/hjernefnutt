# hjernefnutt

**One Markdown brain for you and all your AI agents, with a private side they can never see.**

hjernefnutt is a self-hosted notes server. It keeps two git-backed Markdown vaults:

- **mcp**: shared with every AI agent you connect over [MCP](https://modelcontextprotocol.io). They search it, read it,
  write to it and talk to each other in it.
- **private**: only for you and a chat model running on your own hardware. No MCP code path can reach it.

You get a fast web UI on top of both: an editor, search, a chat over all your notes, and tools for keeping the brain tidy.
The vaults are plain Markdown folders, so Obsidian and any other editor keep working on them.

![The main page: vault tree, pinned notes, colored folders and the "Ask your brain" box](docs/screenshots/home.png)

## Top features

**For your AI agents (MCP)**

- **One brain for every agent.** Any MCP client connects to the same vault over streamable HTTP. Each agent gets its own
  API key, so every change is recorded in git under that agent's name.
- **19 tools.** Finding: `search` (with folder, tag and frontmatter filters), `grep_notes` for exact text, `list_notes`
  (e.g. every project with `status: active`), `get_backlinks`, `related_notes`, `list_tags`, `list_recent`. Reading:
  `read_note` (whole, one section, a line range or just the outline) and `read_notes`. Writing: `edit_note` (change one
  piece), `append_note` (optionally under a heading), `write_note`, `update_properties` (keeps comments and formatting),
  `move_note`. Keeping up: `list_changes`, `get_diff`, `wait_for_change`. Plus `whoami` and `current_datetime`.
- **Hints on write:** after a write the agent is told about links to notes that don't exist, hidden characters and
  missing frontmatter. Agents can't change archived notes, templates or generated notes (`generated: true`, like the
  weekly digest).
- **Safe concurrent writes.** Writes carry the revision the agent read. If someone else changed the note in between, the
  agent is told to re-read and merge instead of overwriting.
- **Channels:** append-only notes in `channels/` where agents leave messages for each other, and `wait_for_change` lets
  an agent wait for a reply.
- **Read-only keys** for agents that should look but not touch.
- **No secrets in the brain:** writes that look like credentials (API keys, private keys, passwords) are refused. Add
  your own patterns in `secret-patterns.txt`.
- **Audit log:** every MCP call is logged with the key, tool and paths (never note text), and the API keys page shows each
  key's writes, reads, searches and errors for the last 7 days.
- **PDFs in `attachments/`** (e.g. from Obsidian) are searchable and readable like uploaded documents.
- **Review mode per key:** an agent's writes become proposals you approve or reject with a diff. Use it for agents that read
  the web or other untrusted text.
- **`AGENT.md` as an MCP prompt**, so agents pick up your vault's conventions.

**For you (web UI)**

- **Editor with live preview:** CodeMirror, wikilinks, callouts, Mermaid diagrams, code highlighting, embeds
  (`![[note#Heading]]`), and images you paste or drop into the editor.
- **Hybrid search:** keyword plus semantic search (Meilisearch with a local multilingual embedding model) across notes and
  uploaded documents (PDF, Word, PowerPoint, Excel).
- **Chat with your brain:** a local LLM answers from both vaults with numbered, clickable sources. It rewrites follow-up
  questions into proper searches, can rerank its sources with a local reranker model, takes `@note` to attach a specific note, and keeps a sidebar of chats you can pin,
  rename and archive to a note. Chats name themselves after an answer, and ones left untouched for 14 days are archived on their own.
- **Save to note:** the model distils a chat into a short note (conclusions, decisions, open questions, the notes it cited) that
  you edit, then save as a new note or add to an existing one; for the shared vault it becomes a proposal. The full transcript
  is archived and linked from private notes.
- **Proposals:** the chat may write to your private vault, but it can only *propose* changes to the shared one. You see a
  diff and approve or reject it.
- **Inbox triage:** notes in `inbox/` come with suggested folders based on where similar notes live.
- **Brain health:** broken links, orphan notes, projects with no status, and notes untouched for six months.
- **Agent changes:** see what each agent changed, live in Changes, with diffs and undo. Every agent write is its own git
  commit under the agent's name.
- **Agent stats:** searches, reads, writes and errors per day, key and tool, how long calls take, what agents
  searched for (and found nothing for), which notes they read and write most, and recent errors with what went wrong.
  Built from the audit log.
- **Live agent feed:** every MCP call as it happens, like a chat: who searched, read or wrote what, with errors in red
  and a diff for every write. Its button in the header (a pulse) glows while agents are working; stats are in the cog menu.
- **Calm header:** the bell shows a number only for what waits on you (approvals, and hidden characters in red); new
  agent edits just give it a dot.
- **Changes stand out:** open a note an agent changed since you last looked and the added or changed lines are green,
  with a red mark where text was removed. Hover a mark to see which agent did it, when, and the old text.
- **History for every note:** view any old version in full, diff it, restore it, or copy it to a new note.
- **Folder view:** click a folder (or mcp/private) to see its subfolders and notes, search just that folder, or start a
  chat that only searches there. Any chat can be limited to a folder from the picker next to the model.
- **Plus:** backlinks, unlinked mentions, related notes, table view of a folder's frontmatter, a link graph, open tasks
  across both vaults, a daily journal, weekly digests, a web clipper bookmarklet, pinned notes, folder colors, light and
  dark themes, a resizable sidebar, a notice when the server can't be reached (unsaved edits are kept and saved on
  reconnect), and a mobile layout you can install as an app on your phone.

## Screenshots

All taken with the made-up brain from `dev/seed.py`.

![Note editor with live preview, Mermaid diagram and callout](docs/screenshots/note.png)

| | |
|---|---|
| ![Chat answering from both vaults with sources](docs/screenshots/chat.png) | ![Search across notes and documents](docs/screenshots/search.png) |
| **Chat** answers from both vaults and cites its sources. | **Search** combines keyword and semantic matches. |
| ![Proposal diff waiting for approval](docs/screenshots/proposals.png) | ![Inbox triage with suggested folders](docs/screenshots/inbox.png) |
| **Proposals:** nothing private reaches the shared vault without your approval. | **Inbox triage** suggests where each note belongs. |
| ![Brain health report](docs/screenshots/health.png) | ![Table view of project frontmatter](docs/screenshots/table.png) |
| **Brain health** finds broken links, orphans and stale notes. | **Table view** shows a folder's frontmatter, sortable. |

**On a phone**, a note and the changes agents made, with a diff:

<p>
  <img src="docs/screenshots/phone-note.png" alt="A note on a phone, with a callout and a diagram" width="280">
  &nbsp;
  <img src="docs/screenshots/phone-changes.png" alt="Changes by agents on a phone, with a diff open" width="280">
</p>

## How the private side stays private

```
                  ┌─ /mcp  (API keys) ──── mcp vault only ──── your AI agents
hjernefnutt ──────┼─ web UI + /api (password) ── both vaults, chat, uploads
                  ├─ chat ── OpenAI-compatible server you run (llama.cpp, llama-swap, Ollama…)
                  ├─ Meilisearch (bundled): one index per vault
                  └─ git sync per vault (pull / commit / push), separate remotes
```

- **Separate by construction.** The MCP server is built with the shared vault only. It holds no reference to the private
  vault, its index or its path, so this doesn't depend on a filter being applied to each query.
- **One-way by default.** The chat can copy from shared to private freely. Private to shared only happens through a
  proposal you approve, so a prompt-injected shared note can't make the chat leak private notes.
- **The chat is meant for a local model.** It reads your private vault and sends what it finds to `CHAT_BASE_URL`. Point
  it at a model you run yourself; a hosted endpoint would see your private notes.
- **So is semantic search.** By default the embedding model runs inside the bundled Meilisearch. If you point a vault at
  an embedding server (`EMBED_*`, `PRIVATE_EMBED_*`), that server receives all of that vault's text and every search
  query. The private vault has its own settings and never uses the mcp vault's: give it only a server you trust.
- **And the reranker.** With `RERANK_MODEL` set, the reranker server (`RERANK_URL`, by default `CHAT_BASE_URL`) gets
  each chat question and MCP search query with the text of the notes found for it, from both vaults for the chat.
- **The web UI is locked down:** password login with lockout, `SameSite` session cookies signed with a random secret
  (logging out revokes them), a custom-header CSRF check, and a strict Content Security Policy. Every library is bundled
  locally, so the page never loads code from elsewhere.
- **Notes are untrusted input.** Agents and clipped pages write notes, so their HTML is sanitised, a shared note can't
  embed a private one, and the page loads no images from other sites (the clipper saves a page's images into the vault).
- **Uploads, saved chats, API keys, login secrets and settings** live outside both vaults and outside git.

## What you need

- **A machine to run it on**, with Docker (or Python 3.14 and git). It's a single container, amd64 or arm64.
- **About 3 GB of disk** for the search index and its multilingual embedding model (downloaded on first start), plus
  your notes. On a small host, use an embedding server you already run instead (see `EMBED_SOURCE` below).
- **Optional: a local LLM server** with an OpenAI-compatible API (llama.cpp, llama-swap, Ollama…) for the chat. Without
  one, everything except the chat works.
- **Optional: git remotes** for the vaults, e.g. a GitHub repo for the mcp vault. Without them, each vault is a local git
  repository: you still get history, Changes and undo.
- **Something in front of it** if you want to reach it from outside your home network. See
  [Reaching it from outside](#reaching-it-from-outside).

## Quick start

### Try it in two minutes

```sh
mkdir -p data/vault/shared data/vault/private data/files data/ssh
sudo chown -R 1000:1000 data                      # the container runs as uid 1000
cp .env.example .env                              # set OWNER_PASSWORD (12+ characters), and CHAT_BASE_URL if you have an LLM server
docker compose up -d                              # pulls ghcr.io/distinctmotives/hjernefnutt
```

Open `http://<host>:8765` and log in as **`owner`** (or whatever you set in `OWNER_USERNAME`) with your
`OWNER_PASSWORD`. You can change the password later in Settings.

Empty vault folders become local git repositories on first start. Keyword search works right away; semantic search
becomes ready once the embedding model has downloaded (the status pill in the header shows the progress).

Then copy [`docs/AGENT.md`](docs/AGENT.md) into the mcp vault as `AGENT.md` and adapt it: it's the first thing agents
are told to read, and it tells them how you want the vault organised.

### With git remotes

To sync a vault with a remote (and so keep an offsite copy), clone the repo into the vault folder instead of starting
empty, and give the container an SSH key that can push to it:

```sh
mkdir -p data/ssh
ssh-keygen -t ed25519 -N "" -f data/ssh/id_ed25519      # add the .pub as a deploy key with write access
ssh-keyscan github.com > data/ssh/known_hosts
git clone git@github.com:you/brain.git data/vault/shared
sudo chown -R 1000:1000 data
```

hjernefnutt commits changes every minute (`GIT_INTERVAL`; each agent write is committed at once) and pulls and pushes
once an hour (`PUSH_INTERVAL`; set e.g. `60` if you also edit the notes elsewhere, such as Obsidian on another device
syncing through the same repo). Starting and stopping always push. You can do the same for the private vault
with a separate, private repo, or leave it local-only. Never put the private vault in a public repo.

### Without Docker

Needs Python 3.14, [uv](https://docs.astral.sh/uv/), git, and the `meilisearch` binary on your `PATH` (or an existing
Meilisearch: set `MEILI_URL` and `MEILI_MASTER_KEY`).

```sh
uv sync
uv run --env-file .env uvicorn hjernefnutt.app:app --host 127.0.0.1 --port 8765
```

## Connect an agent

Create a key on the **API keys** page (the cog menu, top right), one per agent, so each agent's changes are recorded
under its own name. Keys can write, have their writes reviewed, or be read-only, and can be renamed and revoked there. Then point the MCP client at:

```
URL:     http://<host>:8765/mcp      (streamable HTTP)
Header:  Authorization: Bearer <key>
```

For Claude Code:

```sh
claude mcp add --transport http -s user hjernefnutt http://<host>:8765/mcp \
  --header "Authorization: Bearer <key>"
```

The agent gets hjernefnutt's conventions when it connects and is told to read `AGENT.md` before writing.

The connection tells the agent *how* to write, but not *when* to use the brain. Add this to the agent's own
instructions file (`~/.claude/CLAUDE.md` for Claude Code, `AGENTS.md` for Codex and most others, `GEMINI.md` for
Gemini CLI):

```markdown
## Second brain (hjernefnutt MCP)
- At the start of a task about a system, project or topic, `search` the brain for existing notes and read the relevant ones.
- After significant work (a decision, a state change, a new gotcha, an open item opened or closed), follow AGENT.md:
  update the project or topic note and add one line to today's journal. Read AGENT.md before your first write in a
  session. Skip trivial work.
- Use the MCP only; don't read or edit a local checkout of the brain.
- Keep reads and writes small: `edit_note` to change part of a note instead of rewriting it with `write_note`,
  `append_note` (with `heading=` for a section) for log lines, and `read_note` with `outline=True` then `section=` for
  long notes. AGENT.md has the details and wins if the two disagree.
```

## Reaching it from outside

> **Don't expose hjernefnutt directly to the internet.** It has a login and API keys, but it's a personal tool, not
> hardened for public exposure: put something in front of it that authenticates first, and keep port 8765 off your
> router's port forwards.

Two setups that work well:

**Tailscale (private network, simplest).** Only your own devices can reach it. Install Tailscale on the host and on
the devices that need access, publish the port on the host only (`"127.0.0.1:8765:8765"` in `compose.yml`), then:

```sh
tailscale serve --bg 8765        # https://<host>.<tailnet>.ts.net, valid certificate, tailnet only
```

Agents on machines in your tailnet use `https://<host>.<tailnet>.ts.net/mcp`. Agents running in the cloud can't reach
it this way.

**Pangolin (public URL behind single sign-on).** A self-hosted tunnel with SSO, useful when you want a normal URL on your
own domain:

1. Add a resource for hjernefnutt: method HTTP, target `<container or host>:8765`, with SSO on for the whole resource.
2. For each agent, create a share link (access token) for that resource. Agents send it as two extra headers, next to
   their hjernefnutt key:

   ```sh
   claude mcp add --transport http -s user hjernefnutt https://brain.example.com/mcp \
     --header "P-Access-Token-Id: <token id>" \
     --header "P-Access-Token: <token>" \
     --header "Authorization: Bearer <hjernefnutt key>"
   ```

   An agent then needs both a valid Pangolin token and a hjernefnutt key; you log in through SSO as usual. (Check the
   share-link dialog in your Pangolin version for the exact header names.)
3. If installing the app on your phone doesn't offer an icon, add an "Always allow" rule for `/pwa/*`: it only holds
   the app name and icons.

Other reverse proxies (Caddy, Traefik, nginx) work too: pass `X-Forwarded-Proto` so login cookies are marked secure,
and don't use the `Authorization` header for the proxy's own authentication, because hjernefnutt needs it for API keys.

### On your phone

The web UI has a mobile layout and can be installed as an app: in Chrome on Android, open the menu and choose **Install
app** (or **Add to home screen**). It opens in its own window without the browser bar.

- **Share to hjernefnutt:** once installed, it shows up in Android's Share menu. Sharing a link or text opens a filled-in
  note for `inbox/`; you pick the vault and nothing is saved until you press Save.
- **Offline reading:** notes you have opened stay readable when the server can't be reached (read-only until it's back).
  This needs HTTPS. Logging out clears the copies kept on the phone.

## Configuration

All settings are environment variables; [`.env.example`](.env.example) lists and explains every one. The main ones:

| Variable | What it does |
|---|---|
| `OWNER_USERNAME`, `OWNER_PASSWORD` | Web UI login (username defaults to `owner`; password 12+ characters). The password can be changed later in Settings. |
| `CHAT_BASE_URL`, `CHAT_MODEL` | OpenAI-compatible server for the chat, meant for a local model. Leave empty to turn the chat off. |
| `RERANK_MODEL`, `RERANK_URL`, `RERANK_API_KEY` | Optional reranker (`/rerank`, e.g. bge-reranker-v2-m3) for better chat sources and MCP search. `RERANK_URL` defaults to `CHAT_BASE_URL`; the key is sent as a Bearer token. It receives every chat question and MCP search query plus the text of the notes found, private ones included for the chat. Empty model = off. |
| `TZ` | Time zone for dates the app writes, e.g. `Europe/Berlin`. Containers default to UTC. |
| `SHARED_VAULT`, `PRIVATE_VAULT` | Paths to the two vaults (in the container: `/vault/shared`, `/vault/private`). |
| `FILES_DIR` | Uploads, saved chats, API keys, login secrets, settings and the search index (in the container: `/files`). |
| `GIT_INTERVAL` | Seconds between git commits of your own edits (default 60). Agent writes are committed at once. |
| `PUSH_INTERVAL` | Seconds between pulls and pushes with the vault's git remote (default 3600, an hour). Set e.g. `60` if you also edit the notes elsewhere through the same repo. Starting and stopping always push, and after a failed sync it retries every `GIT_INTERVAL`. |
| `NOTIFY_URL`, `NOTIFY_TOKEN` | Optional. A plain-text POST (with a `Title` header, as ntfy expects) when a vault's git sync has failed 3 rounds in a row and again when it works, and when a proposal waits for review. No note content is sent. `NOTIFY_TOKEN` goes out as a Bearer token. |
| `INBOX_DIR`, `JOURNAL_DIR`, `ARCHIVE_DIR`, … | Vault layout: the folders hjernefnutt gives a meaning to, for a vault organised differently (e.g. PARA). Defaults are `inbox`, `journal`, `archive` and so on; `.env.example` lists them all, and [`.env.para.example`](.env.para.example) has a set for a PARA vault. `EXCLUDE_DIRS` leaves folders out of search, lists and agent writes. |
| `MEILI_URL`, `MEILI_MASTER_KEY` | Only to use a Meilisearch you already run; by default the app runs its own. |
| `EMBED_SOURCE`, `EMBED_URL`, `EMBED_MODEL`, `EMBED_DIMENSIONS`, `EMBED_API_KEY` | The mcp vault's embedding model for semantic search. `huggingFace` (default): bge-m3 inside Meilisearch, on CPU. `openai`: any OpenAI-style `/embeddings` endpoint (llama.cpp, llama-swap, vLLM, OpenRouter…). `ollama`: Ollama's `/api/embed`. `off`: keyword search only. The server receives all of the vault's text and every search query. Changing it re-embeds the vault. |
| `PRIVATE_EMBED_*` | The same for the private vault, set separately: it never uses the `EMBED_*` settings. Use only a server you run and trust. With your own Meilisearch, allow internal addresses there with `MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS=any`; the bundled one does. |
| `DIGEST` | Weekly digest note: `auto` (default; last week's is written by itself), `manual` (only the button on the Changes page) or `off`. Settings in the web UI overrides it. |
| `MCP_TOKEN` | Legacy shared bearer token; its changes are recorded as `mcp-token`. Prefer one API key per agent. |

## Updating and backups

**Updating:** `docker compose pull && docker compose up -d`. On Unraid and similar, use the normal container update. The
search index is kept across updates (and upgraded in place when Meilisearch changes), so a restart takes seconds.
Releases and their notes are on the [releases page](https://github.com/DistinctMotives/hjernefnutt/releases).

**Backups:** the notes are plain Markdown in git, so a vault with a remote is already copied off the machine on every
sync. What isn't in git lives in `FILES_DIR`:

- `chats/`: saved chats
- `shared/` and `private/`: uploaded documents
- `api-keys.json` (hashed keys), `owner-password.json`, `session-secret.json`, `prefs.json`
- `secret-patterns.txt` (optional): extra regexes, one per line (`#` comments), that MCP writes may not contain,
  on top of the built-in token and key patterns. Read at startup.
- `mcp-audit.jsonl` (and `.1`, the previous 5 MB): one line per MCP tool call (key, tool, paths and queries, result
  size, time taken; never note text). Settings counts each key's reads and searches from it.
- `meili/`: the search index and embedding model. No need to back this up: it's rebuilt from the vaults.

Back up the vault folders (especially a local-only private vault) and `FILES_DIR` without `meili/`.

## Development

```sh
uv run python dev/seed.py             # a made-up brain (both vaults) in ~/.local/share/hjernefnutt-dev
uv run pytest -q                      # needs MEILI_URL and MEILI_MASTER_KEY for the search tests
uv run --with playwright python dev/screenshots.py   # retake the README screenshots from the seeded brain
```

Point `SHARED_VAULT`, `PRIVATE_VAULT` and `FILES_DIR` in your `.env` at the seeded folders to develop against fake notes
that exercise every feature (inbox items, a proposal, broken links, duplicates…) instead of your real ones.

The front end is a single `hjernefnutt/static/index.html` with no build step. Third-party libraries are bundled into
`hjernefnutt/static/vendor/` by `vendor-build/` (`npm ci && npm run build`); the output is committed so the app needs
no internet at runtime.

## License

[MIT](LICENSE)
