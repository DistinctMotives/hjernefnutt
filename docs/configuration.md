# Configuration

All settings are environment variables; [`.env.example`](../.env.example) lists and explains every one. The main ones:

| Variable | What it does |
|---|---|
| `OWNER_USERNAME`, `OWNER_PASSWORD` | Web UI login (username defaults to `owner`; password 12+ characters). The password can be changed later in Settings. |
| `CHAT_BASE_URL`, `CHAT_MODEL` | OpenAI-compatible server for the chat, meant for a local model. Leave `CHAT_BASE_URL` empty to turn the chat off. Set `CHAT_MODEL` to a model id or alias your server has. |
| `RERANK_MODEL`, `RERANK_URL`, `RERANK_API_KEY` | Optional reranker (`/rerank`, e.g. bge-reranker-v2-m3) for better chat sources and MCP search. `RERANK_URL` defaults to `CHAT_BASE_URL`; the key is sent as a Bearer token. It receives every chat question and MCP search query plus the text of the notes found, private ones included for the chat. Empty model = off. |
| `TZ` | Time zone for dates the app writes, e.g. `Europe/Berlin`. Containers default to UTC. |
| `SHARED_VAULT`, `PRIVATE_VAULT` | Paths to the two vaults (in the container: `/vault/shared`, `/vault/private`). |
| `FILES_DIR` | Uploads, saved chats, API keys, login secrets, settings and the search index (in the container: `/files`). |
| `GIT_INTERVAL` | Seconds between git commits of your own edits (default 60). Agent writes are committed at once. |
| `PUSH_INTERVAL` | Seconds between pulls and pushes with the vault's git remote (default 3600, an hour). Set e.g. `60` if you also edit the notes elsewhere through the same repo. Starting and stopping always push, and after a failed sync it retries every `GIT_INTERVAL`. |
| `GIT_WEBHOOK_SECRET` | Optional HMAC-SHA256 secret for `POST /api/webhook/git`, to sync vaults that have a git remote at once instead of waiting for `PUSH_INTERVAL`. Disabled (`404`) when empty. Accepts Forgejo/Gitea (`X-Forgejo-Signature` / `X-Gitea-Signature`) and GitHub (`X-Hub-Signature-256`) push webhooks. |
| `NOTIFY_URL`, `NOTIFY_TOKEN` | Optional. A plain-text POST (with a `Title` header, as ntfy expects) when a vault's git sync has failed 3 rounds in a row and again when it works, and when a proposal waits for review, and for agent writes if you turn that on (below). No note content is sent. `NOTIFY_TOKEN` goes out as a Bearer token. |
| `REMIND_HOUR` | Default `8`. With `NOTIFY_URL` set, one message a morning at this local hour with what's overdue, due today or up for review: tasks marked `📅 YYYY-MM-DD` and notes with `due:` or `review:` in their properties. It names the tasks and notes, from the mcp vault only; private ones are counted, never named. It goes out between that hour and four hours later (never at night after a late restart). `off` sends none. Settings → Morning summary overrides it. The same dates show on the Tasks page and in the Inbox. |
| `PUBLIC_URL` | Optional, the address you open the web UI at (e.g. `https://brain.example.org`). With it, the agent-write notification links to Changes, filtered by the agent when only one wrote. Settings → Notify on agent writes (off by default; needs `NOTIFY_URL`) sends at most one message per interval: agent, note and +/− line counts, at most 12 lines. It names notes from the mcp vault only; your own edits and proposals you approved aren't listed. |
| `INBOX_DIR`, `JOURNAL_DIR`, `ARCHIVE_DIR`, … | Vault layout: the folders hjernefnutt gives a meaning to, for a vault organised differently (e.g. PARA). Defaults are `inbox`, `journal`, `archive` and so on; `.env.example` lists them all, with an example set for a numbered PARA vault. `EXCLUDE_DIRS` leaves folders out of search and lists, and agents can't read or write there (except the agent guide, if it is in one). |
| `LOG_HEADINGS` | More headings (comma-separated) whose sections search ranks a little lower, besides `log`, `changelog`, `history`, `logg`, `endringslogg` and `historikk`. |
| `JOURNAL_TEMPLATE` | Optional. A file name inside `TEMPLATES_DIR` (e.g. `journal.md`): the journal button starts today's note from that template when the file exists, otherwise it makes a bare note. |
| `MEILI_URL`, `MEILI_MASTER_KEY` | Only to use a Meilisearch you already run; by default the app runs its own. With them set, the `-slim` image tags (`latest-slim`, `0.0-slim`, …) leave out the bundled Meilisearch: about half the image's size. |
| `EMBED_SOURCE`, `EMBED_URL`, `EMBED_MODEL`, `EMBED_DIMENSIONS`, `EMBED_API_KEY` | The mcp vault's embedding model for semantic search. `huggingFace` (default): bge-m3 inside Meilisearch, on CPU. `openai`: any OpenAI-style `/embeddings` endpoint (llama.cpp, llama-swap, vLLM, OpenRouter…). `ollama`: Ollama's `/api/embed`. `off`: keyword search only. The server receives all of the vault's text and every search query. Changing it re-embeds the vault. |
| `PRIVATE_EMBED_*` | The same for the private vault, set separately: it never uses the `EMBED_*` settings. Use only a server you run and trust. With your own Meilisearch, allow internal addresses there with `MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS=any`; the bundled one does. |
| `DIGEST` | Weekly digest note: `auto` (default; last week's is written by itself), `manual` (only the button on the Changes page) or `off`. Settings in the web UI overrides it. |
| `PYTHONPATH`, `BITWARDEN_CONFIG` | Only for the optional [Bitwarden secrets](bitwarden.md). `PYTHONPATH=/opt/bw` turns it on once the SDK is mounted there. `BITWARDEN_CONFIG` is a JSON file with the connection, instead of the form in the web UI. |
| `MCP_TOKEN` | Legacy shared bearer token; its changes are recorded as `mcp-token`. Prefer one API key per agent. |

## Health checks

Both need no login and return only a status code.

| Endpoint | For | Status |
|---|---|---|
| `GET /healthz` | liveness probe | 200 while the app serves requests. |
| `GET /readyz` | readiness probe | 200 when Meilisearch answers and each vault's git loop is running, else 503. A git remote that is down does not fail it. |

Neither answers until startup is done (opening a large index takes minutes), so give a liveness probe a startup delay.
The bundled Meilisearch is restarted if it exits.
