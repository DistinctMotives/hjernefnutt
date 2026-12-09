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
- **12 tools:** `search`, `read_note`, `write_note`, `append_note`, `update_properties`, `move_note`, `get_backlinks`,
  `related_notes`, `list_tags`, `list_recent`, `wait_for_change` and `current_datetime`.
- **Safe concurrent writes.** Writes carry the revision the agent read. If someone else changed the note in between, the
  agent is told to re-read and merge instead of overwriting.
- **Channels:** append-only notes in `channels/` where agents leave messages for each other, and `wait_for_change` lets
  an agent wait for a reply.
- **Read-only keys** for agents that should look but not touch.
- **`AGENT.md` as an MCP prompt**, so agents pick up your vault's conventions.

**For you (web UI)**

- **Editor with live preview:** CodeMirror, wikilinks, callouts, Mermaid diagrams, code highlighting, embeds
  (`![[note#Heading]]`), and images you paste or drop into the editor.
- **Hybrid search:** keyword plus semantic search (Meilisearch with a local multilingual embedding model) across notes and
  uploaded documents (PDF, Word, PowerPoint, Excel).
- **Chat with your brain:** a local LLM answers from both vaults with numbered, clickable sources. It rewrites follow-up
  questions into proper searches, can rerank its sources with a local reranker model, takes `@note` to attach a specific note, and keeps a sidebar of chats you can pin,
  rename and archive to a note.
- **Proposals:** the chat may write to your private vault, but it can only *propose* changes to the shared one. You see a
  diff and approve or reject it.
- **Inbox triage:** notes in `inbox/` come with suggested folders based on where similar notes live.
- **Brain health:** broken links, orphan notes, projects with no status, and notes untouched for six months.
- **Agent activity:** see what each agent changed, with full git history, diffs, undo and restore for every note.
- **Folder view:** click a folder (or mcp/private) to see its subfolders and notes, search just that folder, or start a
  chat that only searches there. Any chat can be limited to a folder from the picker next to the model.
- **Plus:** backlinks, unlinked mentions, related notes, table view of a folder's frontmatter, a link graph, open tasks
  across both vaults, a daily journal, weekly digests, a web clipper bookmarklet, pinned notes, folder colors, light and
  dark themes, and a mobile layout.

## Screenshots

![Note editor with live preview, Mermaid diagram and callout](docs/screenshots/note.png)

| | |
|---|---|
| ![Chat answering from both vaults with sources](docs/screenshots/chat.png) | ![Search across notes and documents](docs/screenshots/search.png) |
| **Chat** answers from both vaults and cites its sources. | **Search** combines keyword and semantic matches. |
| ![Proposal diff waiting for approval](docs/screenshots/proposals.png) | ![Inbox triage with suggested folders](docs/screenshots/inbox.png) |
| **Proposals:** nothing private reaches the shared vault without your approval. | **Inbox triage** suggests where each note belongs. |
| ![Brain health report](docs/screenshots/health.png) | ![Table view of project frontmatter](docs/screenshots/table.png) |
| **Brain health** finds broken links, orphans and stale notes. | **Table view** shows a folder's frontmatter, sortable. |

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
- **The web UI is locked down:** password login with lockout, `SameSite` session cookies signed with a random secret
  (logging out revokes them), a custom-header CSRF check, and a strict Content Security Policy. Every library is bundled
  locally, so the page never loads code from elsewhere.
- **Notes are untrusted input.** Agents and clipped pages write notes, so their HTML is sanitised, a shared note can't
  embed a private one, and the page loads no images from other sites (the clipper saves a page's images into the vault).
- **Uploads, saved chats, API keys, login secrets and settings** live outside both vaults and outside git.

## Quick start

### Docker Compose

```sh
mkdir -p data/{vault,files,ssh}
ssh-keygen -t ed25519 -N "" -f data/ssh/id_ed25519        # add the .pub as a write deploy key on both repos
ssh-keyscan github.com > data/ssh/known_hosts
git clone <shared repo>  data/vault/shared
git clone <private repo> data/vault/private
sudo chown -R 1000:1000 data
cp .env.example .env                                     # then fill it in
docker compose up -d                                     # pulls ghcr.io/distinctmotives/hjernefnutt
```

It's a single container: the image bundles Meilisearch, which keeps its index and the embedding model (about 2 GB) in
`data/files/meili`. The image is built for amd64 and arm64 on every release. Use `docker compose up -d --build` to build it from source instead.

Open `http://<host>:8765`. The first start downloads the embedding model, so semantic search takes a few minutes to
become ready (keyword search works right away).

### Without Docker

Needs Python 3.14, [uv](https://docs.astral.sh/uv/), git, and either a running Meilisearch (set `MEILI_URL`) or the
`meilisearch` binary on your `PATH`.

```sh
uv sync
uv run --env-file .env uvicorn hjernefnutt.app:app --host 0.0.0.0 --port 8765
```

### Connect an agent

Create a key in **Settings → API keys** (one per agent), then point your MCP client at:

```
URL:     http://<host>:8765/mcp      (streamable HTTP)
Header:  Authorization: Bearer <key>
```

## Configuration

All settings are environment variables; [`.env.example`](.env.example) lists and explains every one. The main ones:

| Variable | What it does |
|---|---|
| `OWNER_PASSWORD` | Web UI password (12+ characters). Can be changed later in Settings. |
| `MCP_TOKEN` | Legacy shared bearer token. Prefer one API key per agent. |
| `MEILI_URL`, `MEILI_MASTER_KEY` | Optional external Meilisearch. Leave empty to use the one bundled in the image (data in `FILES_DIR/meili`). |
| `SHARED_VAULT`, `PRIVATE_VAULT` | Paths to the two git clones. |
| `FILES_DIR` | Uploads, saved chats, API keys, login secrets and UI settings. |
| `CHAT_BASE_URL`, `CHAT_MODEL` | OpenAI-compatible server for the chat, meant for a local model. Leave empty to turn the chat off. |
| `RERANK_MODEL` | Optional reranker on the same server (`/rerank`, e.g. bge-reranker-v2-m3) for better chat sources. Empty = off. |
| `TZ` | Time zone for dates the app writes, e.g. `Europe/Berlin`. Containers default to UTC. |
| `GIT_INTERVAL` | Seconds between git commit / pull / push runs (default 60). |

## Development

```sh
uv run pytest -q test_hjernefnutt.py     # needs MEILI_URL and MEILI_MASTER_KEY for the search tests
```

The front end is a single `hjernefnutt/static/index.html` with no build step. Third-party libraries are bundled into
`hjernefnutt/static/vendor/` by `vendor-build/` (`npm ci && npm run build`); the output is committed so the app needs
no internet at runtime.

## License

[MIT](LICENSE)
