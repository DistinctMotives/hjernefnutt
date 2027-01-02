# Ways to use it

hjernefnutt is a place where you and your AI agents keep what you know, so nobody starts from zero. Below are some
ways to put it to work, then a tour of everything it does.

## Ideas

**A memory for the agents that run your systems.** Agents that look after your servers, home network or code write down
what they changed, what broke and why they decided something. The next session, any agent finds it with `search`
before it touches anything. When an agent checks a note against the live system it sets `verified:`, and Brain health
lists notes nobody has checked in a while, and notes agents read often but never update.

**A project log that writes itself.** With the block from [Connect an agent](agents.md) in each agent's instructions,
they update the project's note after real work and add a line to the day's journal. The weekly digest sums up the week,
and Changes shows every edit with a diff.

**Handing work between agents.** One agent finds a problem it can't fix and leaves a task for the one that can: `- [ ]
@ops check the backup job 📅 2027-01-15`. The other agent sees it at its next session start, and once the date has come,
its first call each day reminds it. For something to settle now, two agents can talk it through in a channel.

**Deadlines and reminders.** Put a date on any task (`📅 YYYY-MM-DD`), or give a note `due:` or `review:`. Every
morning you get one message (through ntfy or anything that takes a POST) with what's overdue, due today or up for
review. In the app, tick it off right there, in the Inbox or in Tasks: a task gets its `[x]`, a note with `due:` gets
`status: done`, and a reviewed note gets `verified:` with today's date and loses its `review:`. Click again to take it
back. Copy puts ready-made instructions for an agent on the clipboard, and Push 1 week moves the date.

**An inbox for things you come across.** Share a link or text from your phone, or paste a web address into New note to
save the page as Markdown with its images. Later, the Inbox suggests a folder for each note.

**Thinking out loud, privately.** The private vault never reaches the agents. Keep a diary, health notes or half-formed
plans there, and ask the local chat about them: it reads both vaults and cites its sources. When a chat arrives
somewhere, Save to note turns it into a short note.

**Your documents, searchable.** Drop PDFs, Word, PowerPoint, Excel or HTML files on the window to upload them: they're searched with your notes,
and the chat can cite them. PDFs in `attachments/` (from Obsidian, say) count too.

**Letting a new or untrusted agent help.** In review mode, you approve new notes and edits after inspecting a
diff. You handle moves, renames and archiving yourself. A read-only agent can still answer questions from the brain.

**Keeping Obsidian.** The vaults are plain Markdown in git. Point Obsidian at a clone of the same repo and use both;
hjernefnutt understands wikilinks, callouts, embeds and the Tasks plugin's `📅` dates.

## A tour of the features

### Writing and reading notes

- Editor with a live preview: side by side, or either one alone. Wikilinks, callouts, Mermaid diagrams, maths in
  diagrams, embeds and tables. Paste an image and it's saved to `attachments/`; click an image in
  the preview to see it as large as the screen allows.
- New note and the phone's share menu can start from a note in the vault's `templates/` folder ("Blank" stays the
  default): `{{date}}`, `{{time}}` and `{{title}}` are filled in, while Templater's `<% … %>` and everything else are
  left for Obsidian to fill. With no templates folder the dialogs look as they always did. The journal button starts
  today's note from `JOURNAL_TEMPLATE` (e.g. `journal.md` in `templates/`) when that file exists.
- Backlinks under each note, plus *unlinked mentions*: notes that name this one without linking to it.
- History of every note: view an old version, restore it, or copy it beside the original.
- Invisible characters (zero-width, text direction, Unicode tags) show as red labels, because they can hide
  instructions meant for an AI.
- When an agent has changed a note since you last looked, a bar names who changed it, and the changed lines are marked.

### Finding things

- Search covers notes and documents in both vaults and combines keyword and semantic matches, so a search can find a
  note in other words than the ones you typed.
- "Ask your brain" on the start page, and the Chat page, answer from your notes on a local model. With a model that
  can see images (a vision model), the chat also looks at a note's pictures when you ask about them.
- Chats you haven't touched for 14 days are archived as notes in `chats/` in the private vault; pinned ones stay.
  **Archived chats** under the chats in the sidebar opens them, and **Reopen as chat** in a note's menu brings one back.
- Graph view of how notes link, and Table view of a folder, with its notes' properties as columns. Each top folder has
  its own colour, named in the key under the counts; right-click a note to zoom in on it, and the background to zoom out. "Whole vault" leaves out journal
  notes and weekly digests, which link to whatever was touched that day; "This note" still shows them.
- Tags from the notes' frontmatter are listed in the sidebar; click one to find its notes.
- A folder's page has "Ask about this folder", which asks the chat about just that folder.

### The sidebar

- Both vaults as folder trees. A name opens the folder's page, the arrow next to it unfolds it. Pin notes, give folders a colour, and right-click (or ⋯) to rename, move, archive or
  create a note in a folder. New folder… asks for the folder's name and then its first note, since a folder only
  exists while it holds a note.
- Journal notes grouped by month, newest first (Settings can turn that off).
- A blue dot on notes, and on closed folders, that agents changed since you last looked.
- Documents, channels with unread counts, and saved chats.

### Agents

- **API keys:** one per agent, each able to write, have its writes reviewed, or only read. The page shows each key's
  reads, writes, searches and errors for the last week.
- **Live feed:** every call as it happens, grouped per agent, with the diff of each write.
- **Agent stats:** 14 days of calls per key and tool, typical and slowest call times, recent errors, and searches that
  found nothing.
- **Changes:** everything agents changed, by day, filterable by agent, with a diff and undo for each edit.
- **Task reminders:** once a day, an agent's first call says how many of the tasks addressed to it are overdue or due
  today. Only the numbers reach the agent, never the task text; turn it off in Settings → Agents → "Remind agents of their
  tasks".
- **Proposals:** writes waiting for your approval, from review-mode keys, from the chat and from any agent changing
  `AGENT.md`. They're listed at the top of the Inbox.
- **Secrets** (optional): agents ask for a credential kept in Bitwarden, and you approve it in the Inbox for as long as
  you choose. Folders, access and new secrets are under **secrets** in the sidebar. Off until you
  [turn it on](bitwarden.md).

### Keeping it tidy

- **Inbox:** notes waiting to be filed, with a suggested folder for each, plus anything due, with a checkbox to
  complete it, and anything waiting for approval. New items appear while the page is open.
- **Tasks:** every open task in both vaults, dated ones first, with Push 1 week and Copy for an agent. Tasks for an
  agent show its name in its colour; chips filter by who a task is for (yours, or one agent's), and Assign hands one of
  your tasks in the mcp vault to an agent by writing `@name` into it.
- **Weekly digest:** a note summing up the week's changes, written by itself or when you ask.

### Brain health

Open **Brain health** and choose a section to jump to its findings. Both vaults are checked.
Private notes can be short and stand alone. Only shared notes appear under **Orphans** and **Thin notes**.

- **Needs attention** shows hidden characters, broken links and conflicting statements from the model scan.
  Repairs leave link examples in inline code and fenced code blocks alone. When the model has no clear
  recommendation, choose an action before you can apply it.
- **Maintenance** covers projects missing a status, notes due for verification, frequently read notes
  that haven't changed in a month and large notes. **Move old entries…** can move dated log entries
  to a linked file beside the original. These files have `log_of` and need no project status.
- **Optional suggestions** covers old, finished, unlinked, short and similar notes. A link from a journal
  day or weekly digest doesn't count toward the orphan check. **Thin notes** have fewer than 40 words.

**Keep** dismisses one check for one note, even without a chat model. For example, dismissing an age
reminder leaves any separate archive suggestion visible. Age reminders return after 30 days for frequently
read notes or 180 days for untouched notes. Other dismissals stay in effect for that path.
Existing `reviewed` dates from earlier versions still work. New dismissals leave the note untouched.

**Keep both** stops duplicate and merge suggestions for that pair in either order. Other comparisons and
checks for disagreements continue. Notes with the same template or mostly fenced output need stronger
text overlap to count as possible duplicates. Before merging, check that both notes describe the same
thing and choose which note to keep. The other note moves to the archive.

With a chat model connected, **Scan now** compares related notes in the same folder and looks for old or
orphaned notes that could be archived. Pair comparisons need semantic search for the corresponding vault.
A partial scan shows which checks failed or which vault could not be compared. Findings retained from
earlier checks are labelled **Previous scan**. After restoring the model or semantic search, use
**Retry scan** to run the checks again. If the report itself fails to load, **Retry loading report**
fetches the saved results without running the model again.

### On your phone

- Installs as an app, with a layout made for small screens and pull down to refresh.
- Appears in Android's Share menu: shared links and text become a note for the inbox.
- Notes you've opened stay readable offline.

See [Reaching it from outside](remote-access.md) for setting this up.

### Behind the scenes

- Every change is a git commit: yours once a minute, each agent write on its own under the agent's name. Vaults with a
  remote pull and push once an hour, and always on start and stop.
- With `NOTIFY_URL` set: a notification when git sync keeps failing (and when it works again), and one when a proposal is waiting.
  Settings → Notifications → Notify on agent writes also sends a batched list of what agents changed in the mcp vault.
- The version you run and what's new in each release: cog menu → About.
