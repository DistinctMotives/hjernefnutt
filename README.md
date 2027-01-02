# hjernefnutt

[![Tests](https://github.com/DistinctMotives/hjernefnutt/actions/workflows/test.yml/badge.svg)](https://github.com/DistinctMotives/hjernefnutt/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/DistinctMotives/hjernefnutt)](https://github.com/DistinctMotives/hjernefnutt/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**One Markdown brain for you and all your AI agents, with a private side they can never see.**

hjernefnutt is a self-hosted notes server. It keeps two git-backed Markdown vaults:

- **mcp**: shared with every AI agent you connect over [MCP](https://modelcontextprotocol.io). They search it, read it,
  write to it and talk to each other in it.
- **private**: only for you and a chat model running on your own hardware. No MCP code path can reach it.

You get a fast web UI on top of both: an editor, search, a chat over all your notes, and tools for keeping the brain tidy.
The vaults are plain Markdown folders, so Obsidian and any other editor keep working on them.

It's built for one person: one owner login per instance, and any number of agents with their own keys. To share notes
with someone else, each of you runs your own instance.

![The main page: vault tree, pinned notes, colored folders and the "Ask your brain" box](docs/screenshots/home.png)

## What it does

**For your AI agents**

- **One brain for all of them.** Every MCP client connects to the same vault with its own API key, and every change is a
  git commit under that agent's name.
- **23 tools** to search, read and make small, careful edits, and to hand tasks to each other (list in
  [docs/agents.md](docs/agents.md)). Agents can call `help()` for the topics and tools available to their key.
- **Guard rails:** agents in review mode can propose new notes and edits. Only the owner can move or rename notes
  for them. Read-only keys are also available. Hjernefnutt checks writes for likely secrets and conflicting edits.
  Changes to the agent guide (`AGENT.md`) require approval by default.
- **See what they do:** a live feed of every call, stats per agent, and every change with a diff and undo.

**For you**

- **Editor with live preview:** wikilinks, callouts, Mermaid diagrams, embeds, pasted images.
- **Search** across notes and documents (PDF, Word, PowerPoint, Excel, HTML), keyword plus semantic.
- **Chat with your brain** on a local model, with clickable sources. Save what a chat worked out as a note.
- **Keeps itself tidy:** inbox triage suggests folders, and Brain health finds broken links, orphans, duplicates and
  hidden characters that could carry instructions for an AI.
- **Secrets, if you want them:** agents ask for a credential kept in Bitwarden, and you approve it for as long as you choose.
  You can answer from a popup on your phone. Off by default; [how to turn it on](docs/bitwarden.md).
- **Plain Markdown,** so Obsidian keeps working. Installs as an app on your phone.

## Screenshots

All taken with the made-up brain from `dev/seed.py`.

![Note editor with live preview, Mermaid diagram and callout](docs/screenshots/note.png)

| | |
|---|---|
| ![Chat answering from both vaults with sources](docs/screenshots/chat.png) | ![A chat distilled into a draft note](docs/screenshots/savenote.png) |
| **Chat** answers from both vaults and cites its sources. | **Save to note** turns a chat into a short note you edit. |
| ![Live feed of agent calls](docs/screenshots/live.png) | ![Agent stats: calls per day and recent errors](docs/screenshots/activity.png) |
| **Live feed:** every agent call as it happens, writes with a diff. | **Agent stats:** what agents searched, read and wrote, and what failed. |
| ![API keys with per-key activity and access](docs/screenshots/keys.png) | ![Brain health report](docs/screenshots/health.png) |
| **API keys:** one per agent; can write, review writes or read-only. | **Brain health** flags hidden characters, broken links and orphans. |
| ![Proposal diff waiting for approval](docs/screenshots/proposals.png) | ![Search across notes and documents](docs/screenshots/search.png) |
| **Proposals:** nothing private reaches the shared vault without your approval. | **Search** combines keyword and semantic matches. |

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
- **The web UI is locked down:** password login with a lockout per client address, `SameSite` session cookies signed with a random secret
  (logging out revokes them), a custom-header CSRF check, and a strict Content Security Policy. Every library is bundled
  locally, so the page never loads code from elsewhere.
- **Notes are untrusted input.** Agents and clipped pages write notes, so their HTML is sanitised, a shared note can't
  embed a private one, and the page loads no images from other sites (the clipper saves a page's images into the vault).
- **Uploads, saved chats, API keys, login secrets and settings** live outside both vaults and outside git. A chat you
  archive, or an unpinned one left alone for 14 days, becomes a note in `chats/` in the private vault and follows its git.

## What you need

- **A machine to run it on**, with Docker (or Python 3.14 and git). It's a single container, amd64 or arm64.
- **About 3 GB of disk** for the search index and its multilingual embedding model (downloaded on first start), plus
  your notes. On a small host, use an embedding server you already run instead (`EMBED_SOURCE` in
  [docs/configuration.md](docs/configuration.md)).
- **Optional: a local LLM server** with an OpenAI-compatible API (llama.cpp, llama-swap, Ollama…) for the chat. Without
  one, everything except the chat works.
- **Optional: git remotes** for the vaults, e.g. a GitHub repo for the mcp vault. Without them, each vault is a local git
  repository: you still get history, Changes and undo.
- **Something in front of it** if you want to reach it from outside your home network. See
  [docs/remote-access.md](docs/remote-access.md).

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
are told to read, and it tells them how you want the vault organised. Then [connect your first agent](docs/agents.md).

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

If a note changed both here and on the remote, additions at the same spot are both kept. For any other conflict the vault
takes the remote's version and keeps your local commits on a branch named `hjernefnutt/conflict-<time>`, for you to merge
by hand. With `NOTIFY_URL` set you get a message.

### Without Docker

Needs Python 3.14, [uv](https://docs.astral.sh/uv/), git, and the `meilisearch` binary on your `PATH` (or an existing
Meilisearch: set `MEILI_URL` and `MEILI_MASTER_KEY`).

```sh
uv sync
uv run --env-file .env uvicorn hjernefnutt.app:app --host 127.0.0.1 --port 8765
```

**Logs:** the image starts uvicorn with `--no-access-log`, so request URLs (search queries, note paths) don't end up in
container logs, which are often shipped somewhere with wider access than the vault. A rejected MCP key is logged as one
warning line with the client address (never the key). To get the full access log back in Docker, override the image's
command without `--no-access-log`, e.g. in `compose.yml`:
`command: ["uvicorn", "hjernefnutt.app:app", "--host", "0.0.0.0", "--port", "8765", "--proxy-headers"]`. Without Docker
the access log is on by default.

## Documentation

- [Ways to use it](docs/using-it.md): ideas for what to do with it, and a tour of every feature.
- [Connect an agent](docs/agents.md): API keys, the MCP tools, what to add to an agent's instructions, tasks between agents.
- [Secrets for agents, with Bitwarden](docs/bitwarden.md) (optional, off by default): how to turn it on, connect it and approve requests.
- [Reaching it from outside](docs/remote-access.md): Tailscale, Pangolin, other proxies, and the phone app.
- [Configuration](docs/configuration.md): every setting.
- [Running on Kubernetes](docs/kubernetes.md): example manifests, with Meilisearch in its own pod.
- [`docs/AGENT.md`](docs/AGENT.md): a starting guide for agents, to copy into your vault.

## Updating and backups

**Images:** `:latest` bundles Meilisearch. `:latest-slim` (about 200 MB instead of 560) leaves it out, for when
`MEILI_URL` points at a Meilisearch you run. Both are built for amd64 and arm64. `/healthz` (the app answers) and
`/readyz` (search and git sync are running) need no login, for health checks and probes.

**Updating:** `docker compose pull && docker compose up -d`. On Unraid and similar, use the normal container update. The
search index is kept across updates (and upgraded in place when Meilisearch changes), so a restart takes seconds.
Releases and their notes are on the [releases page](https://github.com/DistinctMotives/hjernefnutt/releases).

**Verifying an image:** published images have an SBOM and a signed build provenance attestation. To check that one
was built by this repository's workflow:

```sh
gh attestation verify oci://ghcr.io/distinctmotives/hjernefnutt:latest --repo DistinctMotives/hjernefnutt
```

**Backups:** the notes are plain Markdown in git, so a vault with a remote is already copied off the machine on every
sync. What isn't in git lives in `FILES_DIR`:

- `chats/`: saved chats
- `health-aside.json` stores Brain health dismissals. `health-scan.json` stores the last model scan.
  Protect both files in backups because they can include private note names and quoted lines.
- `shared/` and `private/`: uploaded documents
- `api-keys.json` (hashed keys), `owner-password.json`, `session-secret.json`, `prefs.json`
- `bitwarden-connection.json` (only with Bitwarden connected): the machine account token in plaintext, so protect your
  backups. `bitwarden-<organization>-<project>.json` holds folders, secret purposes and access rules.
  Restore `bitwarden-references.json` alongside it to preserve short secret references in notes, including reserved IDs.
- `push.json` (only with popups turned on): this server's key for push notifications and the address of each device.
- `secret-patterns.txt` (optional): extra regexes, one per line (`#` comments), that MCP writes may not contain,
  on top of the built-in token and key patterns. Read at startup.
- `shared/.vectors/` and `private/.vectors/`: a copy of each chunk's embedding, so a lost `meili/` is rebuilt without
  embedding everything again. Safe to delete.
- `mcp-audit.jsonl` (and `.1`, the previous 5 MB): one line per MCP tool call (key, the client's own label, tool, paths
  and queries, result size, time taken; never note text). The API keys page counts each key's reads and searches from it.
- `meili/`: the search index and embedding model. No need to back this up: it's rebuilt from the vaults.
  When a new image brings another Meilisearch version, the index is first copied to `meili/data.ms.pre-<old version>`
  and the copy removed once the upgrade succeeded. If it failed, going back to the previous image restores the copy.

Back up the vault folders (especially a local-only private vault) and `FILES_DIR` without `meili/`.

## Development

The image is [Wolfi](https://wolfi.dev), built with [apko](https://github.com/chainguard-dev/apko) from
[`apko.yaml`](apko.yaml) (Python, git, ssh; no package manager), with the app and Meilisearch added by the
`Dockerfile`. CI publishes that base as `ghcr.io/distinctmotives/hjernefnutt-base`; the comment at the top of the
`Dockerfile` shows how to build it yourself.

```sh
uv run python dev/seed.py             # a made-up brain (both vaults) in ~/.local/share/hjernefnutt-dev
uv run playwright install chromium-headless-shell   # once: tests/test_pages.py opens every view in a browser
uv run pytest -q                      # needs MEILI_URL and MEILI_MASTER_KEY for the search and page tests
uv run python dev/screenshots.py      # retake the README screenshots from the seeded brain
```

Point `SHARED_VAULT`, `PRIVATE_VAULT` and `FILES_DIR` in your `.env` at the seeded folders to develop against fake notes
that exercise every feature (inbox items, a proposal, broken links, duplicates…) instead of your real ones.

The front end is a single `hjernefnutt/static/index.html` with no build step. Third-party libraries are bundled into
`hjernefnutt/static/vendor/` by `vendor-build/` (`npm ci && npm run build`); the output is committed so the app needs
no internet at runtime. This is a rule: scripts, styles and fonts are never loaded from a CDN or any other server. The
Content-Security-Policy only allows the app's own address, and `test_front_end_loads_nothing_from_other_servers`
fails if a page or the policy starts pointing elsewhere.

## License

[MIT](LICENSE)
