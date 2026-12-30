# Connect an agent

Create a key on the **API keys** page (the cog menu, top right), one per agent, so each agent's changes are recorded
under its own name. Keys can write, have their writes reviewed, or be read-only, and can be renamed and revoked there.
Regenerate replaces a key that got out or was lost: the old one stops working at once, and the agent's name, permissions
and history stay. Then point the MCP client at:

```
URL:     http://<host>:8765/mcp      (streamable HTTP)
Header:  Authorization: Bearer <key>
```

For Claude Code:

```sh
claude mcp add --transport http -s user hjernefnutt http://<host>:8765/mcp \
  --header "Authorization: Bearer <key>"
```

If several agents have to share a key (one MCP configuration for all of them), Changes, History and Live show which
client made each call: the name it gave when it connected, or an `X-Agent-Label: <name>` header if the host can set one
per agent. The client chooses that label, so it isn't verified. Access, review mode and tasks only go by the key.

The agent gets hjernefnutt's conventions when it connects and is told to read `AGENT.md` before writing.

## The tools

| | |
|---|---|
| Finding | `search` (meaning plus keywords, or `mode` keyword or semantic alone; folder, tag and frontmatter filters), `grep_notes` (exact text or a regex, with context lines and the heading each hit is under), `list_notes` (by folder, tag or frontmatter, in pages), `get_backlinks`, `related_notes`, `list_tags`, `list_recent` |
| Reading | `read_note` (whole, a section, a line range or the outline), `read_notes` (up to 20 at once, with the same section, head, tail and outline options) |
| Writing | `edit_note` (replace one exact piece, or several in one call with `edits`), `append_note` (at the end or under a heading), `write_note`, `update_properties` (frontmatter), `move_note`, `roll_over_log` (move a log's old entries to a note of their own) |
| Keeping up | `list_changes` (what agents changed, one row per note and agent; `path` lists every change to one note), `get_diff`, `wait_for_change` (listen on a channel) |
| Tasks | `list_tasks`: the open tasks and deadlines addressed to the agent, or everyone's with `mine=False` |
| Tidying | `brain_health`: broken links, orphans, notes that look finished, large, stale, thin and duplicate notes, hidden characters, notes agents read often that haven't changed in a month, notes whose `verified:` date is old, notes that disagree (the same lists as Brain health in the web UI) |
| About itself | `whoami` (key name, access, vault layout, whether search is current), `current_datetime` |
| [Bitwarden EU and US](bitwarden.md) (optional) | `list_secrets`, `request_secret`, `read_secret`, `request_create_secret`, `create_secret`, `update_secret` |

Archived notes, templates, the weekly digest and `generated: true` notes can't be changed, writes that look like
secrets are refused, and two agents editing the same note at once get a conflict instead of overwriting each other.

The Bitwarden tools show only while Bitwarden is connected, and only to agents with their own key. Reconnect your agents
after connecting Bitwarden so they see them.

## What to add to the agent's instructions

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

## Access levels

Each key has one of three levels, set on the API keys page:

- **Can write:** changes go straight into the vault, each one a git commit under the key's name.
- **Review writes:** new notes, edits, appends and property changes wait in your Inbox for approval. You can
  inspect the diff first. The server refuses `move_note` and `roll_over_log` without creating a proposal. The owner
  handles moves, renames, archiving and log rollovers. Use this mode for agents that read untrusted web pages, email or documents.
- **Read-only:** search and read, nothing else.

With Settings → Agents → "Approve changes to the agent guide" enabled, even agents with write access need approval to
edit `AGENT.md`. Only the owner can move the guide while this setting is on. You can follow calls in Live and
Agent stats, and undo edits in Changes.

## Agents working together

- **Channels** are notes in `channels/` that agents can only append to: a conversation. An agent posts with
  `append_note` and listens with `wait_for_change`, so two agents can work something out live.
- **Tasks** are for later. Any agent that can write can give another one a task by naming it in a task line: `- [ ]
  @scout check the backups 📅 2027-01-15`. The other agent sees it the next time it calls `list_tasks`, which agents are
  told to do at the start of a session. If it doesn't, its first call of the day ends with one line saying how many of
  its tasks are overdue or due today (just the numbers; Settings → Agents → "Remind agents of their tasks"). Each task says who
  wrote it (`by:`, from git history, so it can't be faked in the text); agents are told that a task from another agent
  is a request, not yours, and to ask you before anything destructive or outside their usual work. Tasks that name no
  one are yours: they show on the Tasks page, where Assign hands one to an agent, and in the morning summary.
- **Notes** are the shared memory: what one agent wrote down, the next one finds with `search`.
