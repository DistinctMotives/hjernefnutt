# Changelog

What changed in each release. The same notes are on the [releases page](https://github.com/DistinctMotives/hjernefnutt/releases).

## 0.0.122 (2027-01-02)

- Brain health groups findings under **Needs attention**, **Maintenance** and **Optional suggestions**. Private notes can be short and unlinked. Project logs no longer need a status, and similar equipment records are less likely to appear as duplicates.
- **Keep** dismisses one check without editing the note. **Keep both** dismisses duplicate and merge suggestions for that pair while keeping conflict checks active.
- Link repairs preserve code examples. Review the merge direction before combining notes. If the model has no clear recommendation, choose an action before applying it.
- Partial scans mark earlier findings and offer **Retry scan**. If the report fails to load, you can reload it without running the model again.
- The secret editor explains what **Replace secret value** changes. It leaves the credential at its source unchanged.

As with any restart, pending secret change proposals expire and must be resubmitted.

## 0.0.121 (2027-01-02)

- Choose **Edit** next to a secret to rename it, update its purpose or username, move it to another folder, or replace its value. The editor keeps the stored value hidden. IDs and `secret:…` references stay the same.
- Before moving a secret, see which agents gain or lose access, how long access lasts and who can request it. Permissions set directly on the secret follow it.
- If the secret or permissions change while you edit, reload before saving. If a move is interrupted during a Bitwarden update, agent access pauses until you choose **Review edit** and confirm the folder and credential.

Update any tools that look up a renamed secret by its old Bitwarden name. Replacing the stored value does not rotate the credential at its source.

## 0.0.120 (2026-12-31)

- Agents can call `help()` to see the topics and tools available to their key. Try `help(topic="search")`, `help(topic="permissions")` or `help(topic="what's new")` for the latest three releases. Both images include the guides, so help works offline.
- `whoami()` now reports the running Hjernefnutt version. The vault’s own guide still sets its conventions.
- Review keys see the tools they can use, including edits that need owner approval.
- Bitwarden help appears for named keys while the integration is connected.

Reconnect your MCP client after upgrading if it caches the tool list.

## 0.0.119 (2026-12-31)

- History saves the current version in Git before restoring and stops if another edit arrived. Failed saves clean up drafts, and Git skips interrupted drafts. Navigation waits for autosave and saves any further typing.
- Undoing a reminder preserves newer dates and status changes.
- Filtered permission pickers grant access only to visible selections in both views. **No change** keeps the exact expiry and rejects stale grants. Folder permissions and moves clear requests they satisfy. The Inbox refreshes when requests or proposals change even if the count stays the same.
- Newly archived chats retain their search scope. Reopening a chat preserves PDF links. Replacing a PDF refreshes its extracted text even when the size and timestamp stay the same.
- Shutdown interrupts outstanding note and agent waits so the final Git sync can run. The Compose and Kubernetes examples allow 90 seconds for shutdown.

Older transcripts without scope metadata cannot recover the original scope. Check the search scope when reopening them. As with any restart, pending secret change proposals expire and must be resubmitted.

## 0.0.118 (2026-12-31)

- Agents with read access can use `propose_secret_change` to suggest a new name, purpose, username or value. You can edit and approve the changes or reject them in the Inbox. Approval leaves the agent’s permissions unchanged.
- Proposed values stay hidden until you choose to reveal them. Notifications show no secret details. Pending proposals stay in server memory and expire after one hour or a restart.
- Approval rechecks the agent’s access and the original secret. If the secret changed, request a fresh proposal. Updating a stored value does not rotate the credential at its source.

## 0.0.117 (2026-12-31)

- Add a **Purpose** to help agents choose the right secret before requesting access. Agents can search with `list_secrets(query="staging deploy")`. Agents with write access can edit the purpose without reading or replacing the credential.
- Choose **Copy reference** to link a secret in a note. The preview shows its current name and opens its permissions. References survive renames and moves. Include `FILES_DIR/bitwarden-references.json` in backups to preserve them.
- Secrets show whether agents can request access, including inherited settings. See which agents have exceptions, filter permissions with **Exceptions only**, or use **Move to…** on a secret.
- Updated navigation, typography, spacing and mobile layouts across the app.

## 0.0.116 (2026-12-31)

- Choose **Folder permissions** beside a folder or **Permissions** beside a secret. Each opens a dedicated page. Secrets show whether they inherit folder access or have exceptions.
- **By agent** opens the same controls for one agent. Filter long lists by name and use **Select all** to change or remove access for the visible matches. Filtering clears hidden selections.
- **Manage defaults** brings together access requests and permission to add secrets. Existing permissions stay the same.

## 0.0.115 (2026-12-31)

- Folders and secrets open with access folded into one line that shows who has it. Open **Access** to see and change the list, with the **Requestable** switch.
- A secret you just created stays folded, highlighted in its folder.
- An agent that waited for your answer is told "The owner said yes" instead of "You already have this access".

## 0.0.114 (2026-12-31)

- Access to secrets has a new layout: one kind of list, **By secret** or **By agent**. Tick rows, then choose **Change…** or **Remove access…** above the list. So you can take many agents off one secret or folder, and many secrets and folders from one agent. Each key on the API keys page links to its list.
- The new lists replace **Checked out**, the **Change** link on every line, **Revoke access…**, the block and unblock buttons, and **Requestable** in the right-click menus. **Requestable** is now a switch on the page. Time left shows in the lists, with what ends first on top.
- Secrets can have a username, in **New secret…** or later with **Username…**. Agents get it with the value, never in lists, and can set it with `create_secret` and `update_secret`. It is kept as a `username:` line in the secret's notes in Bitwarden. If you already have such a line there, agents that can read the secret now get what is on that line.
- Agents wait for your answer by themselves: `request_secret` and `request_create_secret` hold for up to 45 seconds and return as soon as you answer, and agents are told to repeat them for up to 10 minutes. When you dismiss a request, the agent is told no instead of asking you again.
- Changing the access of an agent with an end time no longer resets the time to 1 hour.
- A long agent name no longer squeezes the links next to it into one letter per line.

## 0.0.113 (2026-12-31)

- **Revoke access…**, next to **Give access…** on the Secrets page, ends access to a folder or a secret, or permission to add secrets, for several agents at once. Each agent is listed with the access it would lose. The button shows when at least two agents have access.
- For a folder, it also ends access the chosen agents were given directly to secrets in it, unless you clear that box. For a secret in a folder, agents that get in through the folder are blocked from that secret only.
- Long texts in the list of agents no longer squeeze out the agents' names on a phone.

## 0.0.112 (2026-12-31)

- Library updates for the web UI and the server, including the ones meant for 0.0.111.
- Automatic dependency releases now write their own entry here. Without it their image build failed, as it did for 0.0.111 and 0.0.84.

## 0.0.111 (2026-12-30)

No image was published for this version; use 0.0.112.

## 0.0.110 (2026-12-30)

- No more popups saying that no secret requests are waiting. They came when you had already answered on another device before the push arrived. Now nothing is shown, and old request popups on that device go away.
- The test popup you get when you turn popups on now says "Popups are on".

## 0.0.109 (2026-12-30)

- **Give access…** on the Secrets page lets you pick several agents at once, with **Select all**, for a folder, a secret or permission to add secrets. If you choose Read/write, read-only and review keys among them get read access. A message confirms who got access.
- A folder or secret that more than four agents can use shows three of them and how many more there are, so its name keeps its place.
- Agents see how long their access lasts: `list_secrets` and `read_secret` return `expires_in_minutes`, which is `null` when there is no end date.
- An agent that asks for access it already has is told so, with the time left, and you get no request. It can ask again when the access has expired, or ask for write access when it only has read.
- When its access has expired, an agent is told that, and whether it can ask again. It used to get a general error.

## 0.0.108 (2026-12-30)

- **Include folders in Bitwarden names** explains itself with a made-up secret. It used to show the name of one of your own, which could end up in a screenshot. The name only ever came from your own server.

## 0.0.107 (2026-12-30)

Use this instead of 0.0.106, which has no image: one of its tests failed where the Bitwarden SDK isn't installed. The app is the same.

## 0.0.106 (2026-12-30)

No image was published for this version; use 0.0.107.

- **Include folders in Bitwarden names** and **Change connection** moved from the Secrets page to Settings → Agents. A link at the bottom of the Secrets page takes you there. Until Bitwarden is connected, the connection form stays on the Secrets page.
- Folders on the Secrets page are collapsed each time you open it. Searching still looks inside them.
- Messages such as "Renamed 5 secrets" now show above an open window. They were hidden behind it.

## 0.0.105 (2026-12-30)

- **Include folders in Bitwarden names** on the Secrets page saves secrets as `Folder/Name`. It is optional and off by default. Review the count before renaming existing secrets. Other tools that look them up by name may need updating.
- New secrets, moves and folder renames follow the setting. Turning it off removes the prefixes and keeps your folders in hjernefnutt.
- On a fresh install, **Restore folders from Bitwarden** rebuilds nonempty folders from those names. Agent permissions stay local and must be restored from backup or granted again.
- **Settings** now has four tabs: General, Notifications, Agents and Account. It also no longer says that some choices are kept per device: only the popup switch is.

## 0.0.104 (2026-12-30)

- When the chat list is empty, select **+ New chat** in the sidebar to start typing. On a phone, the sidebar closes automatically.
- The Bitwarden guide now covers installing hjernefnutt from Chrome on Android for secret request popups and checking the server log when a popup is missing.

## 0.0.103 (2026-12-29)

Popups for secret requests: a fix for Firefox on Android, and you choose how long Allow lasts.

- **Popups allow a secret for** in Settings sets what the Allow button in a popup gives, from 15 minutes to a day. It was always one hour. The button shows the time.
- Firefox on Android got a new push address each time hjernefnutt was opened, which may have kept popups from arriving. It now keeps its address. If you use popups there, turn them off and on once in Settings after updating.
- When the browser refuses notifications, the message says where to allow them, and tells a block from a question you didn't answer.
- A popup you swiped away can no longer keep a later one from showing.
- The server log has a line for every push, with the push service and its answer. It no longer contains devices' push addresses or the full `NOTIFY_URL`.
- The agent guide template tells agents to keep finished work out of "Open items", where every bullet counts as a task.

## 0.0.102 (2026-12-29)

Answer an agent's secret request from your phone, without opening the app.

- **Popups for secret requests:** turn them on in Settings, on each phone or computer that should get them. A notification appears when an agent asks for a secret, also when hjernefnutt is closed.
- **Allow 1 hour** and **Dismiss** are in the popup. Tap the popup itself to open the Inbox and choose another duration. A popup whose request has changed or was already answered can't give access.
- The push that goes through your browser's push service is empty. Your device fetches the text from your own server, with your login.
- Needs Bitwarden connected, HTTPS, and a server that can reach the internet. See [docs/bitwarden.md](https://github.com/DistinctMotives/hjernefnutt/blob/main/docs/bitwarden.md#popups-on-your-phone-or-computer).
- Tested in Chromium on a computer, not yet on a phone.

## 0.0.101 (2026-12-29)

See and end secret access in one place, replace an API key without losing its permissions or history, and an Inbox that keeps itself up to date.

- **Checked out:** the Secrets page starts with what each agent can use right now and how long it has left, soonest to end first, with Revoke on every line. Permanent access is folded away below.
- **Regenerate** on the API keys page replaces a key. The old one stops working at once; the name, permissions, secret access and history stay.
- The Inbox shows new items while it is open: what an agent adds or asks for within a couple of seconds, everything else within 15. Ticked rows and open diffs stay as they are.
- API keys no longer have a "stats" link, which showed every key's numbers. They are under Agent stats in the cog menu, with a table per key. "Watch live" still shows only that key.
- Rows in the Inbox and Tasks no longer leave a gap for buttons that aren't showing, and an agent's name on a request is no longer cut off.

## 0.0.100 (2026-12-29)

Complete what's due without opening the note.

- Everything under "Due or overdue" in the Inbox has a checkbox, and so does the dated list in Tasks. Ticking a task writes `[x]` in its line, a note with `due:` gets `status: done`, and a reviewed note gets `verified:` with today's date and loses its `review:`.
- A ticked row stays, struck through, until the list loads again. Click it again to put the note back as it was.
- A task that is in both lists on the Tasks page is ticked in both.
- Copy all leaves out what you have just ticked.

## 0.0.99 (2026-12-27)

The same as 0.0.98, which has no container image because one of its tests needed updating.

## 0.0.98 (2026-12-27)

Fixes from a full security review, which found nothing critical or high. Updating is recommended, above all if you use `EXCLUDE_DIRS` or run on Kubernetes.

- Agents can no longer read a note in an `EXCLUDE_DIRS` folder by giving its path. Search, lists and writes already left these folders out. PDFs in such a folder are no longer indexed either. The agent guide stays readable if it is in one.
- **Kubernetes: change your own copy of `kubernetes.yaml`.** The example set `FORWARDED_ALLOW_IPS: "*"`, which behind some proxies let someone guessing the password get around the login lockout. Set it to your cluster's pod network; docs/kubernetes.md explains how.
- The login lockout counts an IPv6 network (/64) as one visitor.
- Archive, templates, channels, the agent guide and other protected notes are protected however an agent spells the path, such as `Archive/`. On a Mac or Windows disk that is the same folder.
- A tool call with a made-up name can no longer stop the Live page from showing.
- Links to other sites in chat answers show their full address, so a malicious note can't get the model to hide your text in one.
- A PDF or Office file that takes more than two minutes to read is given up on, instead of blocking other files.
- The first search after a restart is ranked properly. The language model is now loaded at startup; before, that search could run out of time and return mostly unranked results.
- Automatic updates of the web libraries are tested with the new files before they are merged.

## 0.0.97 (2026-12-27)

- In the sidebar, clicking a name (**mcp**, **private**, **secrets** or a folder) opens its page without unfolding it. The arrow folds and unfolds, and a folder you open from the big view unfolds in the sidebar too.
- Tidier Secrets page: **New secret…** and **New folder…** are in the page header, and **Move** and **Delete** show once you select something. Better alignment on a phone.
- Settings has a **Bitwarden** row that takes you to the Secrets page, where you connect it.
- Agents no longer see the secrets tools while Bitwarden isn't connected, or when they use the shared `MCP_TOKEN`, which has no access to secrets. After connecting Bitwarden, reconnect your agents so they see them.
- In the chat, what the model says before and after looking something up no longer runs together.
- The guides are up to date with the latest features, and the screenshots are new.

## 0.0.96 (2026-12-27)

- Add secrets in the web UI: **New secret…** on the Secrets page, on a folder's page or in the right-click menu. Give it a name, a value (several lines are fine) and a folder. Before you create it, you see which agents get access through the folder. The value goes to Bitwarden; hjernefnutt doesn't store, log or show it again.
- Callout titles are readable in the light theme, and times in Live no longer touch the text on a phone (#83).

## 0.0.95 (2026-12-26)

- New typefaces: notes are set in Source Serif 4 and code in JetBrains Mono, so they look the same on every device. Both are served by hjernefnutt itself (about 245 KB).
- The light theme is readable throughout: added and removed lines in diffs, errors, warnings, code and agent names had colours made for the dark theme. Faint grey text and red badges are clearer in every theme.
- On a phone: the channel header fits the screen, the bell's number is no longer cut off, text no longer shows through around the filter bar in Live, and small buttons are easier to tap.
- Times are 24-hour everywhere. Proposals show how long ago they were made, and new ones store the time zone, so it is right when the server and the browser are in different ones.
- Inbox, Tasks and other pages show their title and "Loading…" instead of a blank page. Chat says what to set up when there is no local model.
- Fewer text sizes and corner shapes, and the same page header and left edge on every page.

## 0.0.94 (2026-12-26)

- Fold folders on the Secrets page: the arrow now folds a folder's secrets, as in the sidebar, and folded folders stay folded. Before, it opened the folder's access settings; select the folder's name to get to those.

## 0.0.93 (2026-12-26)

- Turn **Requestable** on for all secrets, a folder or one secret from the right-click menu in the sidebar. The closest setting wins, so you can turn it on for everything and make exceptions. A secret you turned it off for earlier counts as an exception; the list shows "not requestable".
- While Bitwarden is connected, agents with their own key are told when they connect to use the secrets tools instead of asking for a credential in chat. Reconnect your agents to get this.
- The Secrets page links to Bitwarden, where you add secrets and change their values.

## 0.0.92 (2026-12-26)

- Delete secrets in the web UI: right-click one, or select several and choose **Delete selected**. They go to Bitwarden's trash, where you can restore them for 30 days. Agents can't delete secrets.
- Make a whole folder requestable, or all secrets at once with **All secrets requestable** on the Secrets page. Both also cover secrets added later. Agents see the names and can ask; values stay closed until you approve.

## 0.0.91 (2026-12-26)

- Agents can put a new secret in a folder, including a new one: `request_create_secret(folder=...)` and `create_secret(..., folder=...)`. The Inbox says which folder, and for a new folder you choose the agent's access to it. Nothing is made until the secret is stored.
- An agent needs read/write access to an existing folder, or your approval, to add to it. Moving secrets and renaming or deleting folders stay with you.
- Permission to add any number of secrets now also lets an agent make new folders, with read/write access to those. This includes permissions you have already given; check them under **secrets**.
- `list_secrets` shows an agent the folders it has access to.
- Who has access to a secret or folder is now a tidy table: agent, access and how long, in columns.
- The [Bitwarden guide](https://github.com/DistinctMotives/hjernefnutt/blob/v0.0.91/docs/bitwarden.md) now covers setup from start to finish on the standard image, with no custom build.

## 0.0.90 (2026-12-26)

Secrets (optional Bitwarden integration) get their own place in the app. Existing connections and access carry over.

- **secrets** now sits in the sidebar below the vaults, instead of under API keys. Its folders work like vault folders: fold them, open them, drag secrets between them, and rename, color or delete them from the ⋯ menu.
- Give an agent access to a folder and it covers every secret in it, now and later. You see which agents gain access before a secret moves, and can block an agent from a single secret.
- Requests for access wait in the Inbox and count in the bell. Pick how long access lasts from a list, or make it permanent.
- Connect to Bitwarden US as well as EU. The region follows the project URL you paste.
- Changing an agent's access starts from what it has now. Before, saving without changes could cut permanent access to one hour.
- The live feed shows the names of secrets and agents instead of their IDs.

## 0.0.89 (2026-12-26)

- Added optional [Bitwarden EU Secrets Manager integration](https://github.com/DistinctMotives/hjernefnutt/blob/v0.0.89/docs/bitwarden.md). Owners can list selected secret names for agents and approve read or read/write access per named API key, temporarily or permanently.
- Agents can request permission to add a credential. The default approval allows one creation within an hour. New secrets start hidden.
- The standard images omit the optional SDK. To enable Bitwarden, build privately with `--build-arg BITWARDEN_EXTRA=1` and use **API keys → Connect Bitwarden EU** to verify and save the project URL and machine account token. Values sent through MCP may remain in client history.
- Also includes the multi-edit, grouped change history and faster regex search improvements documented under 0.0.88.

## 0.0.88 (2026-12-26)

Fewer and faster MCP calls for agents. No manual reindex is needed.

- `edit_note` can make several changes to a note in one call: pass `edits=[{"old": ..., "new": ...}, ...]`. They are saved as one commit, and if one fails, nothing is changed. Calls with `old` and `new` work as before.
- `list_changes` returns one row per note, agent and client, so a busy note no longer fills the list. Rows for several changes show how many (`changes`) and when they began (`first`). `limit` now counts rows, not commits. Use `path` to list every change to a note.
- Regex searches in `grep_notes` start much faster: 0.15 seconds instead of about 1.9 on one small server. They now need Linux or macOS, as in the container images.

## 0.0.87 (2026-12-26)

- Updated bundled Meilisearch from 1.60.1 to [1.60.2](https://github.com/meilisearch/meilisearch/releases/tag/v1.60.2), a security update recommended for all users. The upgrade test preserved documents, keyword search and vector search without rebuilding the index.
- Updated CI and the Kubernetes example to match. If you use the slim image or an external Meilisearch server, update that server separately.

## 0.0.86 (2026-12-26)

- Brain health now flags notes over 100,000 characters and shows their largest section. Use **Move old entries…** or the MCP tool `roll_over_log` to move older dated entries into a linked monthly note. Review-mode keys must ask the owner to do this. Links to individual moved headings and blocks still point to the original note.
- Changes, History and Live show which client used a shared MCP key. Clients can set `X-Agent-Label` or use their reported client name. Labels are unverified. Permissions and edit attribution still follow the key.
- Updated Mermaid to 13.0.0 and added browser coverage for flowcharts and sequence diagrams.

## 0.0.85 (2026-12-24)

MCP write safeguards and clearer feedback for agents. No manual reindex is needed.

- Credential checks now cover section headings, quoted fields and letter-only API keys.
- Agents check note protections under the same lock used to save changes. Approving a proposal rechecks whether the note is generated.
- Unchanged writes report that nothing changed and skip unnecessary proposals. Moves to the same path return an error.
- History queries reject invalid dates. All MCP tools, including reads and identity checks, require authenticated request state when key checks are enabled.
- The API key screen and agent guide explain that the owner handles moves, renames and archiving for review-mode keys.
- Updated Python dependencies.

## 0.0.84 (2026-12-23)

Automated frontend dependency update. The container build failed before publication. Version 0.0.85 includes these updates.

## 0.0.83 (2026-12-21)

New notes open in Editor with the cursor after the heading or template, ready to type. Existing notes still open in your preferred view, including when you reopen today's journal.

No manual reindex is needed.

## 0.0.82 (2026-12-21)

Eight fixes for notes, reminders, chats and search. No manual reindex is needed.

- Deleting a note or folder saves the latest versions in Git first. If Git cannot preserve them, deletion stops.
- Merges check the combined note and backlink edits against the size limit before changing any notes.
- Moving, renaming or deleting an open note stops if the editor cannot save it.
- Postponing a reminder from an outdated tab preserves a newer due or review date.
- Reopening a chat keeps the transcript if someone edited it during the restore.
- Interrupted approvals return to Proposals after restart. Check the target before approving again because the change may already be there.
- Simultaneous document uploads keep the download, extracted text and search update together.
- Search retries an interrupted index repair on the next sync.

## 0.0.81 (2026-12-19)

A black theme, now the default in dark mode. No manual reindex is needed.

- **Black theme:** the note area is true black, which suits OLED phones. The sidebar and header sit a shade above black so the frame still reads. Colours for you, agents and code are the same as in Dark.
- **System picks Black in dark mode:** with Theme set to System, a dark device now gets Black instead of the grey Dark theme. Dark is still in Settings → Theme if you prefer it.
- **Status bar:** on a phone, the status bar takes the header's colour in every theme, so light mode no longer has a grey strip at the top.

## 0.0.80 (2026-12-19)

Five fixes for editing, archiving and search. No manual reindex is needed.

- If you keep typing while another note loads, the editor stays on your current note and autosaves your changes.
- If both notes change during a move between vaults, the app keeps both copies and reports a conflict.
- Archiving a chat preserves messages saved during the archive. Automatic archiving rechecks whether a chat is still inactive and unpinned.
- Renaming a note or moving a folder checks backlink updates against the note size limit before moving files.
- Index sync now detects missing, outdated and extra chunks even when another chunk of the same note is current.

## 0.0.79 (2026-12-19)

Change marks now leave out your own edits between agent writes, even when you and an agent edit adjacent lines. No reindex is needed.

- Saving a note without changing it no longer gives the agent credit for your next edit.
- Agent writes and approved proposals now stay in separate commits when several people or agents edit at once.

## 0.0.78 (2026-12-18)

Change marks show what an agent actually changed. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- Your own edits wait for the next periodic commit. When an agent wrote to the same note before then, its commit swept up your pending edits too, so the agent got credited with them: a big table you had just changed turned all green after the agent changed one row. Your pending edits are now committed first, under your name, before an agent's write (and before an approved proposal is applied).
- The preview marks table rows instead of the whole table: an edited row turns green, and a red bar on the row's left edge shows where a row was replaced or removed (hover it, or tap it on a phone, for the old text).

## 0.0.77 (2026-12-17)

The local chat can look at images. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- The chat gets a `view_image` tool. When a question is about what a note's picture shows, the model calls it on an image the note embeds (`![[x.png]]` or `![](x.png)`), and the image goes to the model scaled down to 1568 px as a JPEG. This needs a chat model that can see images (a vision model, e.g. llama.cpp with an mmproj). A model that can't gets told the image was left out, instead of the answer failing.
- A chat limited to a folder can view images inside that folder, or ones embedded in notes it has read (they often sit in `attachments/`).
- Text inside images counts as data, like note text: the chat doesn't follow instructions it finds in them.
- Pillow is now a direct dependency. It was already installed (python-pptx needs it).

## 0.0.76 (2026-12-17)

A bigger view of images. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- Click an image in the preview to see it as large as the screen allows, over a dimmed page. Click anywhere or press Escape to close it. Images inside a link still open the link, and small images are never enlarged past their real size.

## 0.0.75 (2026-12-14)

Cheaper channel listening for agents. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- `wait_for_change` returns only what's new. On a timeout it returns just `{changed: false, revision}`, with no content. On a change it returns `new`: only the text added since the revision you passed (the new channel messages). It still returns `content`, the note's last 8000 characters, when the note changed in another way or had already changed before the call. Agents that listen on a channel can now wait far longer without re-reading the whole channel on every call. **Agents that read `content` after a change should read `new`.**

## 0.0.74 (2026-12-14)

A folder option and a phone menu fix. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- **New folder…** in the folder menu (right-click or ⋯), and on each vault's top row. A folder only exists while it holds a note, so it asks for the folder's name and then its first note.
- On phones, ⋯ on a note or folder in the side drawer opened its menu behind the drawer, where you couldn't see it. The menu now shows on top.

## 0.0.73 (2026-12-13)

A status bar fix. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- "git sync failing" in the status bar now goes away once sync works again. Before, one failed round (a short DNS or network outage) left the message up until you opened another note or reloaded the page. Other status messages, such as "Saved", are left alone.

## 0.0.72 (2026-12-13)

A clearer error when a note was archived. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

- Reading, editing, updating or moving a note that's gone now says where it went when `archive/` has one at the same path: `not found: projects/x.md (it was archived: it is now archive/projects/x.md)`, instead of a bare "not found". This applies to agents' tools and the web UI, and the agent stats' list of recent errors shows the same text.

## 0.0.71 (2026-12-13)

Archive what you're done with, straight from Brain health. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

**Could be archived**
- A new list under Upkeep: notes with `status: done` (or abandoned, cancelled, dropped, obsolete) and notes whose `due:` date is more than 90 days past. Each row has **Archive** (moves it to `archive/`, where search still finds it) and **Keep** (sets `reviewed:` so it isn't listed again).
- With a chat model, the scan under Overlap also asks of each orphan and each note untouched for six months whether it's still worth keeping. The ones it says no to land in the same list, with its reason. It only says no to notes that are clearly finished, outdated, empty or generic knowledge with nothing of your own in it; when unsure, it keeps them. Notes you kept are skipped on later scans.
- Agents see the rule-based list in `brain_health` as `archivable`.

**Archiving from anywhere**
- Orphans rows have an **Archive** button, and Suggest can now pick "archive" for an orphan as well as a MOC to link it from.
- An open note has a **⋯** menu next to History, with the sidebar's note actions: pin, rename, move, archive and delete.

**Smaller fixes**
- Escape in any menu gives keyboard focus back to the button that opened it.
- On phones, the buttons on a Brain health row wrap together, and the Suggest box no longer runs off the screen.

## 0.0.70 (2026-12-13)

Brain health tidying and a key for the graph. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

**Orphans are found again**
- A link from a journal day or a weekly digest no longer keeps a note off the Orphans list. The weekly digest lists every new note, so until now the list was nearly always empty. Expect a batch of real orphans after updating: notes nothing but a digest linked to. Link them from their topic's MOC.
- `brain_health` for agents follows the same rule.

**The chat model's scan is kept**
- "Could be combined" and "Notes that disagree" are saved to `FILES_DIR/health-scan.json` (owner-only: it quotes note lines), so a restart or update no longer resets them to "not scanned". The panel still says when the last scan ran.
- Both now sit under **Overlap**, next to Possible duplicates, and the page says "chat model" throughout.

**Graph**
- A key under the counts names the folder behind each colour.
- On phones the scope buttons stay on one line, and the right-click hint is left out on touch screens.

**Docs**
- `.env.example` gains `PUBLIC_URL` and `LOG_HEADINGS`. The README names the `-slim` image and the `/healthz` and `/readyz` checks. agents.md describes the `grep_notes` and `read_notes` options.

## 0.0.69 (2026-12-13)

A new base for the image, and a smaller variant for setups with their own Meilisearch. No reindex: the search index and Meilisearch 1.60.1 stay as they are.

**A Wolfi base instead of Debian** (#54)
- The image is now built on [Wolfi](https://wolfi.dev) with apko, from `apko.yaml`: Python, git, openssh-client, tzdata and a minimal `/bin/sh`. It has no package manager, no Perl and no setuid files.
- **Fewer known vulnerabilities:** a scan finds none, against 27 high or critical ones (none of them fixable yet) in the Debian image.
- **Smaller:** 559 MB instead of 701 MB.
- **Up to date:** every build takes Wolfi's current packages, so security fixes arrive with the next build.
- **The base is published as `ghcr.io/distinctmotives/hjernefnutt-base`.** The Dockerfile uses it by default, so `docker compose build` works without apko. The README says how to build the base yourself.
- **Both architectures are tested:** CI builds, starts and scans the image natively on amd64 and arm64 for every pull request.

**`-slim` images without Meilisearch** (#57)
- **Every tag now has a `-slim` twin** (`latest-slim`, `0.0-slim`, `0.0.69-slim`) without the bundled Meilisearch: 203 MB. Use it when `MEILI_URL` and `MEILI_MASTER_KEY` point at a Meilisearch you run yourself.
- Started without `MEILI_URL`, it stops and says to use the image without `-slim`.

**Safer Meilisearch upgrades** (#59)
- **The index is copied before a new Meilisearch version opens it** (when there's disk space for a copy). If the upgrade fails, going back to the previous image restores it, so an upgrade problem no longer means rebuilding the index.
- **The app waits up to 5 minutes for Meilisearch's upgrade, then starts anyway.** It keeps the copy until a later start sees the upgrade finished.
- **Embeddings are cached in `FILES_DIR`.** When the index has to be rebuilt, unchanged notes aren't embedded again; with the bundled model that turns hours into minutes.
- **CI checks every Meilisearch version bump:** an index built by the old version must open under the new one.

**Graph**
- **"Whole vault" leaves out journal notes and weekly digests,** which linked to whatever was touched that day and made unrelated notes look connected. "This note" still shows them.
- **Right-click a note to zoom in on it,** and right-click the background to zoom back out.
- **Each top-level folder has its own colour,** and links take the colour of the note they start from.

**Smaller updates**
- The Python packages layer no longer changes on every build, only when dependencies change. Together with the Meilisearch layer, which already stayed the same, an update now downloads much less.

## 0.0.68 (2026-12-13)

A safer image and build pipeline (issues #48–#53), most of it contributed as pull requests. No reindex this time: Meilisearch 1.60.1 opens the existing index as it is.

**The image**
- **Meilisearch 1.60.1** (#51), which includes security fixes in its dependencies. A weekly check opens an issue when a newer release is out, since Dependabot can't see the pinned version.
- **Security fixes actually land** (#48). Every build installs the current Debian security updates; before, that step was reused from the build cache, so rebuilds shipped the same packages. The Meilisearch binary has its own layer, which stays the same across builds, so an update doesn't download it again.
- **Hardening** (#53): no setuid or setgid files, and a `HEALTHCHECK` on `/healthz`, so Docker shows the container as healthy or unhealthy.

**Publishing**
- **Nothing broken gets published** (#49). Before an image is pushed, CI runs the tests, builds the image, starts it with no privileges, checks `/healthz`, and scans it with Trivy. A high or critical vulnerability that has a fix stops the release. Pull requests get the same image check.
- **Verifiable images** (#50): each image has an SBOM and a signed build attestation. The README shows how to check one with `gh attestation verify`.
- **Dependency updates run third-party code without a write token** (#52). The front-end libraries are built in a job that can only read, and a separate job commits the result.

**Smaller**
- The PARA layout example moved into `.env.example`; `.env.para.example` is gone.

## 0.0.67 (2026-12-13)

Fixes and features from GitHub issues #24–#35, most of them contributed as pull requests.

**The first start after updating rebuilds the search index** (the index format changed). With the bundled model, every note is embedded again, so expect some CPU load for a while.

**Git sync**
- **Sync no longer dies or stays blocked** (#24). Any error in a sync round counts as a failed sync, so `whoami` and the 3-failure notification report it, and the loop keeps running. At startup, a stale `.git/index.lock` is removed and a rebase left by a killed process is aborted. Files written while it was blocked are saved to `refs/hjernefnutt/aborted-rebase` first.
- **A conflict no longer stops syncing** (#25). When two clones add lines at the same spot in a note (two agents appending to one log), both are kept, the remote's first. Any other conflict:
  - the local commits move to the branch `hjernefnutt/conflict-<time>`, also pushed to the remote;
  - the vault resets to the remote, and syncing carries on;
  - you get a notification, `whoami` shows `git_conflict`, and Agent stats shows it on the Git line.

  The local changes have to be merged back from that branch by hand.
- **Git push webhook** (#32): `POST /api/webhook/git` starts a sync at once. Forgejo, Gitea and GitHub sign it with `GIT_WEBHOOK_SECRET`; without the secret the endpoint is off. MCP `list_recent` now sorts by last commit date instead of file time.

**Running it**
- **Health checks** (#26): `/healthz` (the app answers) and `/readyz` (Meilisearch answers and the git loops run) need no login and return only a status code. The bundled Meilisearch is restarted, with backoff, if it exits.
- **No access log in the container** (#27), so search queries and note paths in URLs stay out of container logs. A rejected MCP key is logged with the client address, never the key.

**For agents (MCP)**
- **Read-only keys no longer see the write tools** (#31), or the rules about writing. Every tool now carries annotations saying whether it writes, and whether destructively.
- **`list_notes` pages:** `offset` and `next_offset` (#28). A layout name like `folder="projects"` finds the configured projects folder in `search`, `list_notes` and `grep_notes`.
- **`read_notes` takes `section`, `head`, `tail` and `outline`** (#33). `append_note(position="auto")` only counts dates that start a line or list item, so a due date inside an entry no longer flips the order.
- **`search`** (#30):
  - `mode`: `hybrid` (default), `keyword` or `semantic`;
  - `where` on `status`, `type` and `generated` is filtered inside Meilisearch, so a narrow filter no longer returns too few hits;
  - frontmatter `aliases` are searchable;
  - log sections in Norwegian (`Logg`, `Endringslogg`, `Historikk`) rank lower like English ones, and `LOG_HEADINGS` adds more.
- **`grep_notes`** (#29):
  - `regex`, `context` (up to 5 lines), `files_only`, `max_per_note` and `case_sensitive`;
  - the heading each hit is under;
  - a regex runs in a separate process with a 2-second limit, so a slow pattern can't stall the server.

**For you**
- **Notify on agent writes** (#34): a new setting under "For the whole brain" sends at most one message per interval. It lists each agent, note and line counts for the mcp vault. It's off by default and needs `NOTIFY_URL`. With `PUBLIC_URL` set, the message links to Changes for that agent.
- **Templates** (#35):
  - New note and Save to brain offer the notes in the templates folder, filling in `{{date}}`, `{{time}}` and `{{title}}`;
  - `JOURNAL_TEMPLATE` names a template for today's journal note;
  - without a templates folder, nothing changes.

**Smaller**
- The idle brain on the home screen sparks 20% less often.
- The README has badges for tests, release and license. It also states the rule that the web UI loads nothing from other servers, which a test now enforces.

## 0.0.66 (2026-12-12)

**About page.** The version and the changelog moved out of Settings to a page of their own: cog menu → About. It shows the version you run, links to the source, documentation and all releases, and what's new in each release. It replaces the "What's new" menu entry and the version line at the bottom of Settings.

**Settings and the pages under the cog, tidied:**
- All checkboxes in Settings are the same size. A long description no longer squeezes its checkbox smaller.
- On phones, a checkbox stays beside its text instead of dropping onto a line of its own.
- The "Stored in this browser" note under "On this device" is grey like the other descriptions, and the `- [ ]` example looks like code.
- Brain health uses the same page width as API keys and Agent stats, so the left edge no longer jumps between them.

## 0.0.65 (2026-12-12)

**Settings shows the version again.** Since 0.0.41 the container image left out the file the app reads its version from, so Settings said "hjernefnutt unknown". The image includes it again.

The rest of the audit fixes:
- **The morning summary is marked as sent only once ntfy has received it.** If ntfy is down, it tries again 10 minutes later instead of skipping the day.
- **The bundled Meilisearch keeps its index if it fails to start.** If a fresh, empty index doesn't start either (for example, the port is taken), the old index is put back. Before, it was deleted on the next failed start.
- **Copy version only creates a new note.** It can no longer overwrite a note that appeared at that name in the meantime.
- **Moving a note to the other vault keeps it safe from agent writes.** If an agent writes to the note during the move, the original stays and the copy is removed: "the note changed while it was being moved; try again".
- **Brain health fixes refuse a note that isn't in that vault.**
- **Moving a folder updates the links across the vault in one pass,** not one pass per note in the folder.

## 0.0.64 (2026-12-12)

Fixes from a full code audit.

**Security**
- **Moving a note can no longer write into notes agents may not change.** An agent's `move_note` used to rewrite `[[links]]` everywhere, including in `AGENT.md`, channels, the archive and `generated: true` notes, using a name the agent chose. Those notes are now left alone; your own moves in the web UI still update every link.
- **New note names can't contain `[ ] | # ^` or Unicode line breaks.** These break `[[links]]` (Obsidian refuses them too), and could be used to slip text into other notes. Existing notes keep their names.
- **Agents can't mark a note `generated: true`.** That locks the note against every agent, so only you can set it.
- **The login form is limited to 4 KB**, so oversized requests can't fill memory before anyone has logged in.
- **PDF and Office files are read in a separate process limited to 1 GB of memory.** A small file that unpacks to many GB is refused instead of crashing the server, including on every restart if it sits in `attachments/`.
- **A fake proposal card inside a chat answer no longer stops the real Approve buttons.**
- A session cookie with odd characters is treated as invalid instead of causing a server error.
- Restoring an archived chat only accepts notes that really are in `private/chats/`.

**Data**
- **Appended text that starts with a `---` line is kept.** It used to be mistaken for a new note's header and dropped. Only frontmatter followed by a `# title` is removed now.
- **An emoji in a proposal no longer breaks the Proposals list.** Older proposals with emoji load again.
- **A double click on Approve applies a proposal once.**
- **If Meilisearch is unreachable, writes still succeed** and the note is indexed once it's back. Before, the agent got an error for a saved write, retried, and the text landed twice.
- Notes are written to a temporary file and then renamed into place, so a full disk or crash can't leave half a note.
- While git pull rebases, reads wait for it to finish, so a note made since the last push no longer briefly "disappears" and stops the editor's live updates.
- The file watcher restarts if it fails, and a folder renamed on disk triggers a full index sync.

**Smaller**
- Brain health caches each note's similar notes until the note changes: one search request per changed note instead of one per note.
- `read_note(lines="120-")` reads to the end; `read_notes` keeps a name with a comma in it as one name; a huge outline is capped at its first and last 200 headings.
- The Live feed shows `list_tasks(mine=False)` as "listed open tasks".
- Clipper network errors (timeouts, refused connections) show as a clear message instead of a server error.

## 0.0.63 (2026-12-12)

- API key names can no longer contain `@`. A task names an agent as `@name`, so a key called `bot@home` would have shown with the wrong colour and filter on the Tasks page. Existing keys keep working.
- The daily task reminder now checks whether an agent was already reminded today before reading the settings file, so most MCP calls skip that read.

## 0.0.62 (2026-12-12)

- **Tasks page, who each task is for:** an `@agent` in a task shows in that agent's colour. Chips at the top filter by who a task is for: everyone, yours (tasks that name no one) or one agent, with counts.
- **Assign:** each of your unassigned tasks in the mcp vault has an "Assign…" button. It writes `@name` into the task line, so the agent's `list_tasks` shows it.
- **Agents are reminded of their tasks:** once a day, an agent's first MCP call ends with one line saying how many of its tasks are overdue or due today. It gets only the numbers, never the task text. Settings → "Remind agents of their tasks" turns it off. An agent that has already called `list_tasks` that day isn't reminded.
- MCP tool calls made inside the app without a web request (as in tests) are now written to the audit log instead of being skipped.
- The Tasks page intro is shorter, and the docs cover the new task features.

## 0.0.61 (2026-12-12)

- **Who assigned a task:** in `list_tasks`, each task that names an `@agent` says who wrote that line (`by:`, "owner" or an agent's key name). It comes from git history, so it can't be faked in the text. Agents are told that a task from another agent is a request, not the owner's, and to ask before anything destructive or outside their usual work.
- **Documentation moved into `docs/`:** a shorter README links to separate pages for connecting agents (now with access levels and how agents work together), reaching hjernefnutt from outside, and configuration.
- **New: "Ways to use it" (`docs/using-it.md`),** with ideas for putting hjernefnutt to work and a tour of every feature.
- The `docs/AGENT.md` starting guide explains `@name` tasks and `list_tasks`.

## 0.0.60 (2026-12-12)

- Agents can see their tasks: the new `list_tasks` MCP tool lists the open tasks addressed to the calling agent (task lines that mention `@<key name>`), dated ones first with overdue marked. `mine=False` lists everyone's, plus notes' own `due:` and `review:` dates. It reads the shared vault only.
- The conventions agents get on connecting now tell them to call `list_tasks` at the start of a session, and to write `@<name>` in a task line to give it to an agent.

## 0.0.59 (2026-12-12)

- Sidebar: daily journal notes are grouped by month, newest first, with the newest month open. Open and closed months are remembered. The files stay in `journal/`; it only changes how the sidebar shows them. Settings → "Group the journal by month" turns it off.

## 0.0.58 (2026-12-12)

- Brain health: the top lists each group with its count and jumps to it. Checks with nothing to fix are gathered on one line at the end of their group instead of sitting between the lists. The page has one reading width, Suggest is always visible (quiet until you hover the row), the scan panel no longer repeats its heading, and the search index status moved to the end.
- Secondary text (counts, hints, "Nothing yet." and similar) is now grey everywhere, as intended; it showed in full text colour before. Errors in the password form and Share are red.

## 0.0.57 (2026-12-12)

- Brain health: the local-model scan has its own group, "Checked by the local model", with a panel that says what it does, the scan button and when it last ran. "Could be combined" and "Notes that disagree" show only after a scan.
- Notes that disagree: **Fix it** asks the local model which note is probably right and rewrites the other one's line. You pick the side, edit the line, and Apply changes only that line. "Both can be true" sets the pair aside.
- Pairs you set aside ("Both can be true", or "Keep both" on Could be combined) are remembered, so a new scan doesn't show them again. A disagreement comes back only if one of its two lines changes.
- Marking a note as reviewed no longer takes it out of the local-model scan: `reviewed:` is about a note being old, not about it contradicting another one.
- Tests: every page now opens in a headless browser in CI, failing on any script or server error.

## 0.0.56 (2026-12-12)

- **Morning summary in Settings.** "Morning summary" under "For the whole brain" turns it off or picks the hour (00:00 to 23:00). It's stored for the whole brain and used from the next check, without a restart; until you pick one, `REMIND_HOUR` decides (default 8). Without `NOTIFY_URL` the row is greyed out and says what it needs.

## 0.0.55 (2026-12-12)

- **The morning summary never goes out at night.** It's sent between `REMIND_HOUR` (default 8) and four hours later. Before, if the app wasn't running at that hour, it sent as soon as it started, even late in the evening; now that day is skipped (the Inbox and Tasks page still show what's due).

## 0.0.54 (2026-12-12)

- **Due dates and reminders.** Dates live in the notes: end a task line with `📅 YYYY-MM-DD` (the Obsidian Tasks format), or give a note `due:` or `review:` (look at it again then) in its properties. Notes with `status: done` (or similar) no longer count. Agents are told the convention in the MCP instructions and in `docs/AGENT.md`.
- **Morning summary.** With `NOTIFY_URL` set, one message a day at `REMIND_HOUR` (default 8, local time; `off` for none) listing what's overdue, due today or up for review, at most 12 lines. It's sent once a day, also across restarts. Unlike the other notifications it names the tasks and notes, from the mcp vault only; private ones are counted, never named.
- **Due and overdue in the UI.** The Tasks page starts with a "Dated" list and shows each item's date; the Inbox has a "Due or overdue" section, counted in the sidebar's Inbox number and the bell's menu. Overdue is red; due today and reviews are amber.
- **Copy for an agent, Push 1 week.** Each dated row has Copy, which puts instructions for an AI agent with hjernefnutt's MCP tools on the clipboard: what's due, the note, line and exact text, and how to close it or move it. The Inbox list has Copy all. Push 1 week moves the date a week past today (or past its own date, if later); a task only if its line hasn't changed meanwhile.
- **Pinned notes show the blue dot** when an agent changed them since you last looked, like in the vault tree.

## 0.0.53 (2026-12-12)

- **Brain health: notes that disagree.** The "Could be combined" scan now also asks the local model whether two related notes state facts that can't both be true (one says a service runs on host A, the other on host B). Both quoted lines are shown side by side, and a conflict is only kept if both quotes really occur in the notes. Agents see the mcp vault's conflicts in `brain_health` as `conflicts`.
- **Brain health: read often, not updated.** Notes agents read 5+ times in the last 30 days that haven't changed in 30+ days: the notes agents rely on most are the ones worth checking first. From the MCP audit log; in `brain_health` as `read_not_updated`. Agent stats' "most read" now counts `read_notes` too.
- **Brain health: not verified recently.** Notes can carry `verified: YYYY-MM-DD` for when their facts were last checked against the live system. Notes with a date older than `VERIFY_DAYS` (default 60) are listed, with a "Verified today" button; notes without `verified:` are never listed. Agents are asked to set it after checking a note; in `brain_health` as `verify`.
- **Design refresh.**
  - Colour now means who: blue is you, and each agent has one of eight distinct colours, the same in Live feed, API keys and Changes. Automatic folder colours are faint tints; colours you pick still show in full.
  - A bundled typeface (Schibsted Grotesk, OFL) so the app looks the same on every device; note text keeps the serif.
  - Each page's title appears once: pages with a heading leave the header empty, and Live feed is named in the header instead of its toolbar (two rows on a phone instead of three).
  - Sentence-case labels; Brain health and Inbox use headings and rows instead of a box per item, and only changes waiting for your approval sit on a tinted panel; solid primary buttons; calmer editor colours.
- **Fix:** the Tasks page failed to open (a count it shows was never defined).

## 0.0.52 (2026-12-12)

- **MCP `search` says when the index is behind.** While index changes are still queued, the results end with one `{"note": …}` item saying a just-changed note may be missing, and pointing to `grep_notes` and `read_note`, which read the files directly. When semantic search is setting up or failing, the note says the search was keyword-only. Nothing is added when the index is current, and the note isn't counted as a result in Agent stats. (#23)

## 0.0.51 (2026-12-12)

- README: says plainly that hjernefnutt is built for one person (one owner login per instance, any number of agents with their own keys); to share notes with someone else, each of you runs your own instance.

## 0.0.50 (2026-12-12)

- **New MCP tool `brain_health`.** Agents can now see what needs tidying, the same lists as Brain health in the web UI: links to notes that don't exist, notes nothing links to, projects without `status:`, stale, near-empty and duplicate notes, and notes with hidden characters. Each list has a total and at most `limit` entries. Only the shared vault counts as a link target, so it never reveals whether a private note exists. Notes marked `reviewed:` are meant to be left alone, and the tool tells agents so.

## 0.0.49 (2026-12-12)

- **Live feed: open diffs automatically.** A "Diffs" checkbox in the Live feed's toolbar opens each write's diff under its row, including writes that arrive while you watch (the most recent 20 when the feed opens). Remembered per browser; the "(diff)" links work as before.

## 0.0.48 (2026-12-12)

- **Live feed: the key stays in view.** The key's name and initial stay pinned under the toolbar while its calls scroll past, so after a long run from one agent you no longer have to scroll back to see whose calls they are. The next key's header takes over when its calls start.

## 0.0.47 (2026-12-12)

- **Closed folders show the blue dot.** A folder that is closed in the sidebar gets the dot when a note inside it has agent edits you haven't looked at, so a change deep in the tree isn't hidden. Open the folder and the dot moves to the note (or subfolder) it came from.

## 0.0.46 (2026-12-12)

- **The sidebar's Inbox is always there.** It used to appear only when something was waiting, which moved the rest of the sidebar up and down. Now it stays put and shows a number only when there are notes to sort or changes to approve.
- CI: `astral-sh/setup-uv` 7.6.0 → 10.4.2.

## 0.0.45 (2026-12-12)

- **Approvals show up in the Inbox.** Changes waiting for your approval (from the chat, review-mode keys, or any agent's change to the agent guide) are listed at the top of the Inbox with the diff behind "Show the change" and Approve / Reject. A change to the agent guide is tagged "agent guide". The sidebar's Inbox count includes them. The Proposals page and the bell work as before.

## 0.0.44 (2026-12-12)

Three hardening changes from a security review.

- **Changes to the agent guide need your approval.** Every agent follows `AGENT.md`, so one misled agent could instruct all the others through it. An agent's write to the guide now becomes a proposal you approve, from any key, and agents can't move it. **On by default:** turn it off under Settings > For the whole brain > "Approve changes to the agent guide" if your agents should keep editing it directly.
- **Login lockout per client address.** Eight wrong passwords in 15 minutes now lock out only the address they came from, so someone guessing can't keep you from logging in. Behind a reverse proxy, set `FORWARDED_ALLOW_IPS` to the proxy's address so each visitor is counted on their own; otherwise they share the proxy's counter.
- **Dependency updates wait 7 days.** Dependabot proposes a new version only once it has been out for a week (security updates skip the wait), the GitHub Actions are pinned by commit, and the image scanner by digest.

## 0.0.43 (2026-12-12)

- **Agent stats is easier to read.** Tiles have a number, a one-word label and one short line, so nothing wraps. Recent errors is a list instead of a wide table, and a mistake repeated shows once with how often (×3). The chart shows just day numbers, Per key and Per tool sit side by side, and long names in the lists end in "…" instead of wrapping. On a phone everything fits the screen.
- **A search no longer fails on one odd note.** A note with the same heading twice (e.g. a journal started by two agents at once) made every search that hit it fail. That hit now points at the top of the note.
- **No second header when two agents start the same note.** An append that begins with a new note's frontmatter and title, to a note that already exists, adds just the lines.
- **`grep_notes` forgives regex escapes.** Exact text like `v0\.9\.0` that finds nothing is tried again without the backslashes.

## 0.0.42 (2026-12-11)

No changes to the app itself; nothing to do when updating.

- **Shorter README:** the feature list is down to nine one-line points, and the list of MCP tools moved to "Connect an agent".
- **New screenshots** of the current UI, adding the live feed, agent stats, the API keys page and Save to note.
- **Development:** `dev/seed.py` also creates three agent keys (one in review mode), two weeks of made-up agent activity for the live feed and stats, and a note with hidden characters for Brain health. `dev/screenshots.py` takes the new views.

## 0.0.41 (2026-12-11)

- **A smaller image: about 970 MB → 700 MB unpacked, roughly 100 MB less to download.**
  - `uv` is no longer in the final image: a build stage installs the packages and only the result is copied over, on the same pinned Python image.
  - markitdown is replaced by a small converter (`hjernefnutt/convert.py`). It picks the converter by file extension, so magika, onnxruntime, numpy, pandas, pdfplumber and pypdfium2 are gone. PDF uses pdfminer, Word mammoth, PowerPoint python-pptx, Excel openpyxl, HTML and clipped pages BeautifulSoup and markdownify, and CSV becomes a table.
- **Document text changes slightly.** Excel no longer shows "NaN" for empty cells, skips empty rows and escapes `|` in cells. PowerPoint slides get "## Slide N" headings and "Notes:" lines. Tables inside PDFs come out as plain text, as pdfplumber is gone. Documents already uploaded keep their text until they're uploaded again.
- The web clipper refuses pages that aren't web pages, PDFs or text with a clear message.

## 0.0.40 (2026-12-11)

- **Agents' common argument mistakes now work** instead of failing with a ValidationError. The most common was `append_note` without `text` ("text: Field required"), usually because the agent sent `content`. When the real argument is missing, these names are accepted as well:
  - `append_note`: `content`, `body`, `message` → `text`
  - `grep_notes`: `query`, `pattern`, `search` → `text`
  - `edit_note`: `old_text`/`new_text`, `old_string`/`new_string`, `find`/`replace` → `old`/`new`
  - `write_note`: `text`, `body` → `content`
  - `search`: `text`, `q` → `query`
  - `move_note`: `to`, `destination` → `new_path`
  - note tools: `file`, `note`, `filename` → `path`

  `read_note` also takes `lines` as a number, and `read_notes` takes one path as a string. A correct call never changes, tool descriptions still show only the real names, and the audit log records the corrected names.
- **The Live feed stands alone:** the pulse button opens just the live feed, and Agent stats is in the cog menu, so the two are no longer tabs of one page.

## 0.0.39 (2026-12-10)

- **Save to note:** a button at the top of a chat (and in its ⋯ and right-click menus) has the local model distil the chat into a short note: conclusions, decisions, open questions, and links to the notes the answers cited. You edit it, then save it as a new note in the private or mcp inbox, or add it to an existing note. The note this chat cited most is suggested, and "Add to another note…" is a search box that starts with the chat's notes. mcp notes become a proposal. By default the chat is then archived, and a private note links to the transcript ("Full chat: [[chats/…]]"). If the model is down or silent, you can still write the note yourself.
- **Chats tidy themselves:** unpinned chats untouched for 14 days are archived to `private/chats/` when the chat list loads. "Archived chats" at the end of the list opens that folder, and Brain health no longer flags transcripts as unlinked or stale.
- **Chats name themselves:** after an answer, a chat still named after its first question gets a short title from the model. A name you gave it yourself is kept.
- **Calmer chat screen:** a header with the chat's name, Save to note, New chat and ⋯; one composer box with a compact model picker (short name when closed), the folder picker, the context used and Send. The intro line shows only on an empty chat; per-answer "Save this answer…" is quieter.
- The inbox suggestions and the summary now say why the chat model failed (e.g. `ReadTimeout`) instead of an empty reason.

## 0.0.38 (2026-12-10)

- **Hidden characters are visible where you read and edit:** Preview shows each zero-width, text-direction or Unicode tag character as a red `U+…` label, and the editor shows each one as a red dot (hover it for its code). Before, the editor only marked some of them and Preview none, so invisible tag text (a whole hidden sentence) showed only in diffs.
- Brain health's Hidden characters section explains where to see and remove them.

## 0.0.37 (2026-12-10)

- **The cog is a menu:** Settings… · API keys · Agent stats · Brain health · What's new · Log out.
- **Settings is short and grouped:** *On this device* (theme, "Open notes in", "Start page", ask box, tasks count; stored per browser, so phone and computer each keep their own), *For the whole brain* (weekly digest) and *Account* (password). The title bar with a ✕ stays at the top while you scroll; changes are saved as you make them.
- **API keys have their own page:** the three access levels explained up front, 7-day writes, reads, searches and errors per key, "watch live" (the feed filtered to that key) and "stats" links, keys unused for 60+ days dimmed with a hint to revoke them, and a warning on the shared `MCP_TOKEN`. A new key comes with the MCP address and a ready `claude mcp add` command, each with a copy button.
- **Search index status** moved to the top of Brain health; the header's "Indexing…" notice opens it.
- Log out moved from Settings to the cog menu.

## 0.0.36 (2026-12-10)

- **Agents button** in the header (pulse icon): opens the Live feed and Stats (the former Activity page) as two tabs. While an agent has made a call in the last minute, the icon slowly glows in the home brain's spark red; it doesn't move.
- **Live feed: a (diff) link after every write** opens exactly what that write changed, right under the line. Each agent write's audit record now names its commit, so two edits in the same second each show their own diff. Writes logged before this version have no link.
- **Calmer header:** the bell (now "Waiting for you") shows a number only for what is stuck on you: approvals, plus notes with hidden characters (then the number is red, and they're the first line of its menu). New agent edits just give the bell a dot, and the inbox count stays on the sidebar's Inbox. The separate hidden-characters button is gone.
- **Clearer names** in the bell menu: "Agent edits to look at", "Waiting for your approval", "Inbox: notes to sort".
- **Tasks count is optional** (Settings → "Count on the Tasks button", off by default); while it's off the page no longer scans for tasks every minute.
- **Brain health** moved to Settings ("Brain health…"); **clipping a page**: paste a web address into New note. Documents stay in the sidebar.
- More room between the header icons, so badges don't crowd the next icon.

## 0.0.35 (2026-12-10)

- **Live feed reads better on desktop:** it uses the full width, call times sit in their own right-aligned column, and a failed call keeps its normal text with a small red "failed" label and the message in grey (plus a thin red bar), instead of the whole line turning red.

## 0.0.34 (2026-12-10)

- **Live agent feed** (Review menu, or "Watch it live" on Activity): every MCP call as it happens, like a chat. Each agent has a coloured name with its calls underneath, time first, in plain words ("searched "shed" → 10 results", "edited projects/x.md", "posted in channels/ops"); notes are links, writes have an orange bar and errors are red with their message. It opens with the last 150 calls, filters by key and by search/read/write/errors, can be paused, and stops auto-scrolling while you read back ("↓ N new" jumps down). It streams over server-sent events and picks up where it left off after a dropped connection or a restart.
- Open live feeds close the moment the server is told to stop, so a shutdown (and its final git push) isn't held up.

## 0.0.33 (2026-12-10)

- **Agent activity shows what went wrong:** a Recent errors list (tap the errors tile) with when, which key, which tool, the note or search, and the error message, e.g. "old text not found" or "no heading … in …". The audit log now keeps a short message with each error; it names paths and headings, never note text (for invalid tool arguments only the field and reason are kept). Errors logged before this version show only their type.
- **Proposals page text:** it now says proposals come from the local chat and from API keys set to Review writes.

## 0.0.32 (2026-12-10)

- **Fix: Changes no longer goes blank while one of your edits waits to be committed.** Since 0.0.29, an owner edit that hadn't been committed yet (up to a minute) shrank the list of agent changes to just that note, so Changes often said "No changes by agents", and the tree dots, the change bar and the agents' `list_changes` were off too.
- **Agent activity page** (Review menu): searches, reads, writes and errors per day for the last 14 days, per key and per tool, with typical and slowest call times. It lists what agents searched for, what they searched for and found nothing (a hint about what's missing from the brain), and which notes they read and write most, plus the last commit and push per vault. It's built from the MCP audit log; your own use of the web UI isn't counted. `grep_notes` calls now log their search text as the query.
- **Share to hjernefnutt:** once the app is installed on Android, it shows up in the Share menu. Sharing a link or text opens a filled-in "Save to brain" form for `inbox/`; you pick the vault, and nothing is saved until you press Save. A shared link can also be clipped as a page.
- **Offline reading:** notes you have opened, and the note list, stay readable when the server can't be reached; the app says it's offline and the editor is read-only until it's back. Writes, keys, login and search are never cached. Logging out (or landing on the login page) clears the cache. Needs HTTPS.
- **Phone fixes:** bigger tap targets across the header, sidebar, note bar, editor toolbar, History, Health and Inbox; Android Back and a left swipe close the sidebar; long URLs no longer make the preview scroll sideways; tap a highlighted block in Preview to see who changed it and when; nothing gets pushed off screen on small phones; the Changes agent filter is one row you swipe sideways; the connection notice spans the screen.
- Fewer errors when the server is unreachable (side panel, tags and status at startup), and tests no longer collide on fixed ports when two runs overlap.

## 0.0.31 (2026-12-10)

- **Fix: a vault that had never synced now pushes on its first round** even on a machine that booted less than an hour ago. The hourly push check measured time from boot, so a fresh machine could take a never-synced vault for a recently synced one. Running installs weren't affected, because startup always does a full sync first; this mainly made the 0.0.30 test run fail on GitHub's fresh test machines.

## 0.0.30 (2026-12-10)

- **Pushes to the git remote once an hour by default** (`PUSH_INTERVAL`, default 3600). Commits still happen every minute for your own edits (`GIT_INTERVAL`) and at once for each agent write, so the vault itself is always up to date; only the remote copy lags. Starting and stopping always push, and after a failed sync it retries every `GIT_INTERVAL`, so the failure notice still comes within minutes. Set `PUSH_INTERVAL=60` if you also edit the notes elsewhere (e.g. Obsidian on another device) through the same repo.

## 0.0.29 (2026-12-10)

- **Agent changes stand out when you open a note.** A note an agent changed since you last looked has a bar above it naming who changed it and how many edits. Added or changed lines are green, and a red mark shows where text was replaced or removed. Hover a mark to see who changed it, when, and the old text. In Preview whole blocks are marked; in Editor single lines, and a line you edit yourself loses its mark.
- **Mark seen per note:** the bar's Mark seen button clears that note's marks and its dot in the tree. Mark all seen in Changes still clears everything. Tree dots now keep up within a minute.
- **One git commit per agent write:** every MCP write and every approved proposal is committed at once under the agent's name, so History, Diff and the marks can tell agents apart even when they edit within the same minute. Your own edits are still committed once a minute, and pushing is unchanged.
- **History: View and Copy to new note.** View shows an old version in full; Copy to new note saves it beside the original as `name-YYYY-MM-DD.md` without touching the original.
- **Changes refreshes itself** every 15 seconds while open, keeping open rows and diffs, and reads up to 3000 commits so a busy week fits.

## 0.0.28 (2026-12-09)

- **The web UI notices when the server is unreachable:** a bar says so while it retries every 5 seconds, and your unsaved edits are kept. Once the server answers again, the page reloads its lists and counts and saves what you typed meanwhile.
- **Reload notice after an update:** when the server comes back as a newer version than the open page, the bar offers a Reload button.
- **Resizable sidebar:** drag its right edge (220 px up to 60 % of the window) to make room for deep folder trees. The width is remembered, and double-clicking the edge resets it. Every note and folder in the tree shows its full path on hover.
- **Sidebar sections stand out:** section headers are small spaced capitals, a line divides the mcp and private vaults, and each vault's folders are indented under its name.
- **Dialogs scroll on desktop:** Settings with many API keys no longer runs off the screen.

## 0.0.27 (2026-12-09)

**Search**
- **Whole chunks are embedded now (#12).** Meilisearch embedded only the first 400 bytes of each chunk (its default `documentTemplateMaxBytes`), so most of a long section never reached semantic search. **Updating re-embeds everything once** (about the time of a first index); keyword search works meanwhile.
- **Log sections rank a little lower (#12).** Chunks under a `Log`, `Changelog` or `History` heading score slightly lower, so the note that actually answers a query beats one that only mentions it in its log.
- **A reranker without the chat (#12):** `RERANK_URL` and `RERANK_API_KEY`. Unset, `RERANK_URL` is `CHAT_BASE_URL`, as before.
- **Restarts no longer re-apply index settings (#10).** Only settings that changed are sent, so an unchanged embedder isn't reloaded on every start (that could run a small host out of memory).
- **A slow start no longer throws the index away (#10).** The bundled Meilisearch gets as long as it needs to open a large index. Only if it exits is the index moved aside, as before.

**For agents (MCP)**
- **Bounded reads (#13):** `read_note` takes `head=N` and `tail=N`. A result over 40,000 characters returns the outline and a hint instead of the text.
- **Newest-first logs (#13):** `append_note` takes `position`: `end` (default), `start`, or `auto` (follows the dates in the section).
- **Writes that look like credentials are refused (#14).** Built-in patterns cover private keys, GitHub, `sk-` API keys, Hugging Face, AWS and Slack tokens, bearer tokens and `password=…`-style values. Add your own in `FILES_DIR/secret-patterns.txt`, one regex per line.
- **`whoami` reports index and sync health (#17):** `git_ok`, `last_sync`, `semantic` and `index_pending`, so an agent knows when results may be keyword-only or behind.

**For you**
- **Audit log (#11):** every MCP tool call is logged to `FILES_DIR/mcp-audit.jsonl` with time, key, tool, paths and queries, result size and duration. Note text is never logged. Settings shows each key's reads and searches for the last 7 days.
- **Changes view filters by agent (#15).** Use the chips above the list; `/api/changes` also takes `actor=`.
- **Notifications (#16):** set `NOTIFY_URL` (e.g. an ntfy topic, optionally `NOTIFY_TOKEN`) to get a message when git sync has failed 3 times in a row, when it works again, and when a proposal arrives.

## 0.0.26 (2026-12-09)

- **Choose the embedding model per vault:** `EMBED_SOURCE` (mcp vault) and `PRIVATE_EMBED_SOURCE` (private vault) can be `huggingFace` (default: bge-m3 inside Meilisearch, as before), `openai` (any OpenAI-style `/embeddings` endpoint: llama.cpp, llama-swap, vLLM, OpenRouter…), `ollama`, or `off` (keyword search only), with `EMBED_URL`, `EMBED_MODEL`, `EMBED_DIMENSIONS` and `EMBED_API_KEY`. On a small host this makes the first index take seconds instead of an hour, without the ~3 GB model. The private vault has its own settings and never uses the mcp vault's. An embedding server receives all of a vault's text and every search query, so give the private vault only a server you trust.
- **Embedding servers on your network work:** the bundled Meilisearch now allows internal addresses, which it refuses by default. With your own Meilisearch, set `MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS=any` there.
- **An embedding server that is down no longer hides notes:** a changed note keeps its previous version in the index until the new one is embedded, failed batches are retried after every git sync, and the header and Settings say when semantic search is failing.
- Unset, nothing changes: an existing index is not re-embedded.

## 0.0.25 (2026-12-09)

- **Version in the web UI:** Settings shows the running version, with a "What's new" link.
- **Built-in changelog:** "What's new" opens the release notes of every version inside hjernefnutt (`#/changelog`), from the new `CHANGELOG.md` shipped in the image, so it works offline.

## 0.0.24 (2026-12-09)

- **Vaults without a journal:** set `JOURNAL_DIR=` (empty) and agents are no longer told to write daily log lines: the sentence goes from the MCP instructions and from `append_note`'s description. The sidebar's journal button is hidden, and weekly digests default to `weekly/` (or `WEEKLY_DIR`; they can also be turned off in Settings).
- Unset, `JOURNAL_DIR` still means `journal/`, so existing setups are unchanged.

## 0.0.23 (2026-12-09)

- **Weekly digest setting:** Settings → Weekly digest can be Automatic (as before), Only when I ask (the button on the Changes page) or Off (no button, nothing written). The new `DIGEST` environment setting (`auto`, `manual`, `off`) sets the default; Settings overrides it.
- **PARA example fixed:** `.env.para.example` keeps the folders agents write or read (channels, attachments) outside `_meta/`, keeps templates there, and lists private `_meta` folders in `EXCLUDE_DIRS`.

## 0.0.22 (2026-12-09)

#### Configurable vault layout
- New settings `INBOX_DIR`, `JOURNAL_DIR`, `WEEKLY_DIR`, `ARCHIVE_DIR`, `CHANNELS_DIR`, `TEMPLATES_DIR`, `ATTACHMENTS_DIR`, `PROJECTS_DIR`, `AGENT_GUIDE` and `EXCLUDE_DIRS`, for vaults organised differently. Defaults are unchanged.
- `.env.para.example` has a ready set for a PARA vault.
- The MCP instructions no longer name `resources/`: agents are pointed to the agent guide and the configured folders.

#### MCP tools (19 now)
- **Finding:** `search` takes `folder`, `tag` and `where` (frontmatter values) and returns tags, a score and the section's line. New `list_notes` (e.g. every project with `status: active`) and `grep_notes` (exact text).
- **Reading:** `read_note` can return the outline, one section or a line range. New `read_notes` reads up to 20 notes at once.
- **Writing:** new `edit_note` replaces one exact piece of a note. `append_note` can add under a heading. `update_properties` keeps comments, quoting and the formatting of other keys.
- **Keeping up:** new `list_changes` (what agents changed, by time or agent) and `get_diff`. New `whoami`.
- **Guards:** agents can't change archived notes, templates, weekly digests, `EXCLUDE_DIRS` folders or notes marked `generated: true`. After a write, the agent is told about broken links, hidden characters and missing frontmatter.
- The `author` parameter is gone: changes are recorded under the API key's name. Old clients that still send it keep working. The legacy `MCP_TOKEN` writes as `mcp-token`.
- PDFs in `attachments/` are searchable and readable, and open as read-only text in the web UI.

#### Web UI
- Channels show an unread count, and have the ⋯ menu.
- Clicking "Vault" in the sidebar goes home.

## 0.0.21 (2026-12-09)

- **⋯ menu button** on notes, folders, pinned notes and chats: opens the same menu as a right-click. Shown on hover with a mouse, always on touch screens.
- **Sidebar refreshes by itself:** notes and chats created elsewhere (another device, an agent) appear within 15 seconds, and at once when you return to the tab.

## 0.0.20 (2026-12-09)

- **Review mode per API key.** In Settings → API keys, each key can write, have its writes reviewed, or be read-only. With "Review writes", everything the agent writes (notes, appends, properties, channel posts) waits under Proposals with a diff until you approve it; moves are refused. Approved changes are recorded as "<agent> (approved by owner)". Use it for agents that read the web or other untrusted text.
- **Hidden characters.** Notes containing zero-width, text-direction or Unicode tag characters (text you can't see but an AI can) are listed in Brain health and flagged with a red warning button in the top bar. Diffs in Proposals and Changes show these characters as red `U+…` marks.
- **Brain health is easier to read:** checks are grouped (Safety, Links, Upkeep, Overlap) in cards with counts, clean checks shrink to one ✓ line, long lists fold, and Suggest buttons fit on phones.
- **Open tasks have their own button** with a count in the top bar; the bell counts agent changes, inbox and proposals.
- The light/dark toggle is gone from the top bar (it's in Settings), and the clip button is gone from the Inbox page (still in the bell's menu).

## 0.0.19 (2026-12-09)

- **Pull down to refresh.** On a phone or tablet, pull down on any view that's scrolled to the top to reload. It also works in the installed app, which has no browser pull-to-refresh. Not in the editor, dialogs or the graph.
- **Chat on phones:** the keyboard closes when you send a question, so the answer has the screen.
- **Settings → API keys:** columns line up whatever the key names' lengths; details sit under each key, and phones get a compact layout.
- **Settings → search index:** both vaults have an icon and line up.

## 0.0.18 (2026-12-09)

- **Agent edits show up in Changes right away**, before hjernefnutt commits them to git. They're marked "not committed yet" until the next commit, after which Diff and Revert work.
- **One row per note per day.** A row lists only the edits and editors from that day, so a note under "Today" no longer shows who edited it earlier in the week.

## 0.0.17 (2026-12-09)

- **Agents are told when to use the brain.** The MCP instructions now ask agents to search the brain at the start of a task.
- **README, "Connect an agent":** a block to add to the agent's own instructions file (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`) so it searches before work and updates notes and the journal after it.
- **`docs/AGENT.md` template:** points agents to that block if their instructions file doesn't have it yet.

## 0.0.16 (2026-12-09)

**Improved**

- **New notes appear without reloading the page.** The note list in the sidebar now checks for notes agents have created once a minute, and right away when you switch back to the tab or app. It only redraws when something changed, so your scroll position and open folders stay put.
- **Live updates say who changed the note.** When an agent edits the note you have open, the status now reads "Updated by <agent>" instead of "Updated elsewhere", and the "edited by" line names the agent immediately instead of after the next git commit. An edit from your own other tab says "Updated in another tab".

## 0.0.15 (2026-12-09)

**Fixed**

- **Callout titles keep their formatting.** A title with **bold**, *italic*, `code` or a [[link]] used to stop at the first piece of formatting, and the rest of the title ended up in the callout's body.
- **The name in the top bar reads "hjernefnutt"** again, not "hjerne fnutt". On phones it now shows the full name instead of just "hjerne".

**Docs**

- **New screenshots** in the README, all taken with the made-up brain from `dev/seed.py`, plus two from a phone.

## 0.0.14 (2026-12-09)

**Improved**

- **Changes by agents is easier to read on a phone.** Each note takes two lines: its path, then the agents, the number of edits and the time (which phones used to hide). An opened note uses the full width, with each edit on one line, and diffs are more compact. The desktop layout is unchanged.

## 0.0.13 (2026-12-09)

**Security**

- **The container image has no known fixable high or critical CVEs** (down from 14 in 0.0.12). The build now installs Debian's security updates (OpenSSL, glibc, zstd), and the unused system `pip`, which carried old copies of urllib3 and msgpack, is removed. The app's own packages are unchanged.
- **KaTeX 0.18.10** (used by Mermaid for maths in diagrams) fixes a low-severity prototype-pollution issue.
- **The weekly image scan now acts on what it finds:** if fixes are available, it rebuilds the latest release with them, so updates reach Unraid's update check without waiting for a release.

**Updated**

- **Mermaid 12** (diagrams) and **marked 18** (Markdown). Notes, tables, callouts, wikilinks, embeds, code and diagrams render the same as before; this was checked by comparing the rendered output of the old and new versions.
- **GitHub Actions** used by the build and tests, to their current major versions.

## 0.0.12 (2026-12-09)

**Security**

This release fixes the findings of a full code audit. Every fix has a test.

- **The chat page:** a chat answer or note could hide a fake "Approve" button that approved a proposal, or triggered another action, in one click. Notes and answers can no longer carry such hidden attributes, and only real proposal buttons respond.
- **Channels:** an agent could fake a message that looked like it came from you, using unusual line-break characters. It now shows as plain text.
- **Changes:** an agent's edit was hidden when you edited the same note within the same minute. Every agent that touched a note is now listed.
- **The chat:** a chat limited to a folder can no longer read notes outside it, it can't overwrite notes in your private inbox, and the model never sees a proposal's id. Approving a proposal fails if the note changed since it was proposed, instead of overwriting the newer version.
- **Login:** parallel guesses can no longer get past the 8-try lockout, and overlong passwords are refused before hashing. The login cookie stays secure behind chained proxies.
- **MCP:** a request without a valid key can never write, a key's read-only flag is checked together with the key, and agents can't sign as `owner` or `hjernefnutt`.
- **Web clipper:** it connects to the address it checked (no DNS-rebinding trick), refuses multicast addresses, ignores proxy settings, and limits how long fetching images can take.
- **Privacy:** an mcp note can no longer show images from the private vault. Saved chats and settings are written private (0600) from the start. The bundled Meilisearch no longer gets its key on the command line or the app's secrets in its environment.
- **Container:** `compose.yml` drops all Linux capabilities and blocks privilege escalation.

**Fixed**

- **Notes with æ, ø, å (or any non-ASCII character) in their path** were missing from Changes, the weekly digest and Brain health's stale notes.
- **Uploaded documents** disappeared from search after an index rebuild. A failed re-upload deleted the original document.
- **Git sync:** a rebase conflict could commit conflict markers and stop syncing; it's now aborted, nothing is lost, and the error shows in the UI. A slow remote no longer blocks saving while it syncs.
- **The chat:** sending twice, or switching chats while an answer streams, could overwrite the wrong chat. A dropped connection to the model now shows an error instead of a broken answer.
- **Links inside tables** (`[[note]]` in a Markdown table) broke the table.
- **More fixes:** merging notes no longer drops table lines; moving a folder moves its images too; Obsidian's `.obsidian/` and `.trash/` folders are no longer indexed; notes with Windows line endings get their frontmatter read; the journal button uses your local date; channels stop waiting when you leave them; damaged chat or settings files no longer break the page; and many smaller fixes.

**New**

- **Install it on your phone:** in Chrome on Android, choose "Install app" and hjernefnutt opens in its own window, with its own icon. Browser tabs show the icon too.
- **Rename API keys** in Settings → API keys. The key itself stays the same.
- **Phone layout:** the bell menu opens fully on screen, and Changes, Documents, the chat input, Settings and History fit small screens. Long lines in diffs wrap.
- **Easier start:** an empty vault folder becomes a local git repository by itself, and `MCP_TOKEN` is optional (use per-agent API keys). The README has a two-minute quick start, a starter `AGENT.md` in `docs/`, how to reach it safely from outside (Tailscale or Pangolin; don't expose it directly), and updating and backups.
- **Automatic security updates:** Dependabot keeps dependencies and the base image current. Minor and patch updates are tested, merged and released automatically. A weekly scan checks the published image for CVEs.

## 0.0.11 (2026-12-09)

**New**
- **Search setup shows its progress.** While Meilisearch sets up semantic search or indexes changes, the status pill in the header shows a percentage, e.g. "Setting up semantic search · 41%". Hover over it to see the current step, e.g. "extracting embeddings (260 of 560)". Settings shows the same per vault. The numbers come from Meilisearch's own progress report. While the embedding model itself is downloading, Meilisearch reports no progress, so no percentage is shown then.

## 0.0.10 (2026-12-09)

**Fixed**
- **Git push from the container failed with "No user exists for uid 1000".** The image runs as uid 1000 but had no user entry for it, and `ssh` refuses to run without one. Vault changes were committed but never pushed. The image now has a `hjernefnutt` user with uid 1000, so syncing with the vault remotes works. Commits made while it was failing are pushed on the next sync.

## 0.0.9 (2026-12-09)

**One container: Meilisearch is bundled**
- The image now includes Meilisearch 1.60: the official Linux build, pinned and checksum-verified, for amd64 and arm64. With `MEILI_URL` empty, hjernefnutt starts it inside the container, reachable only there. Set `MEILI_URL` and `MEILI_MASTER_KEY` to keep using an external one.
- Its index, master key and the bge-m3 embedding model (about 2.2 GB, downloaded on first start) live in `/files/meili`, so image updates don't download the model again.
- A newer Meilisearch upgrades the index in place (`--upgrade-db`). If it can't open the old index, the index is moved to `data.ms.old` and rebuilt from the vaults.
- `compose.yml` is now a single service. The image is about 940 MB, and the container uses about 3 GB of RAM once the model is loaded.

**Also**
- The image sets a default git identity (`hjernefnutt`), so vault commits work without extra settings.

**Upgrading from an external Meilisearch:** leave `MEILI_URL` set and nothing changes. To switch to the bundled one, clear `MEILI_URL` and remove the old Meilisearch service. The first start rebuilds the index, and semantic search is ready once the model has downloaded.

## 0.0.8 (2026-12-08)

**New: folders**
- **Folder view:** click a folder's name in the tree (or mcp/private itself) to open it in the main window. It shows the subfolders with note counts, the notes, a clickable path, and buttons for a new note or the table view. The arrow next to the name still only folds the tree.
- **Search one folder:** the folder view has a search box that only searches that folder and its subfolders, one result per note. It uses Meilisearch's `STARTS WITH` filter.
- **Limit a chat to a folder:** a folder picker next to the model picker limits any chat, new or old, to one folder. This covers the chat's first search and the model's own searches. The choice is saved with the chat. "Ask about this folder" in the folder view opens a chat with the folder already picked.

## 0.0.7 (2026-12-08)

**Better search for the chat and for MCP agents**
- **One result per note:** the chat's sources and the MCP `search` tool now return the best-matching section of each note, instead of several sections of the same note. It uses Meilisearch's `distinct`. On 22 test questions, the chat's 8 sources now cover 8 different notes instead of 4.8 on average, and it finds the right note just as often. A search for something one big note covers (e.g. a cheat sheet) now also shows the other relevant notes.
- **MCP search uses the reranker** when `RERANK_MODEL` is set, the same as the chat. This adds about 0.3 s per search. If the reranker is down, search keeps its normal order.

The search box in the web UI is unchanged and still shows every matching section.

## 0.0.6 (2026-12-08)

**New**
- **Optional reranker** (`RERANK_MODEL`): the chat fetches 30 search hits and asks a reranker model on your chat server (`/rerank`, e.g. llama.cpp `--reranking` with bge-reranker-v2-m3) to reorder them. Its order is blended with the search order. On 22 test questions, the right note was in the top 3 for 21 of them, up from 18. This adds about 0.3 s per search. If the reranker is down, search keeps its normal order. Leave `RERANK_MODEL` empty to turn it off.
- **Questions stand out in the chat:** each question is a tinted card, so question/answer pairs are easy to tell apart.

**Changed**
- **Where the chat writes:** knowledge that isn't personal goes to mcp as a proposal, preferably into the existing note on the topic. Personal things go to the private inbox. After proposing to mcp, the chat can't also save a private copy in the same turn.
- **Dates:** the chat knows today's date, so the notes it writes carry the right date.

## 0.0.5 (2026-12-08)

**New: approve proposals in the chat.** When the chat proposes a note for the mcp vault, a card appears right under its answer. It shows the target, the reason and the full text that would be written (or a diff if the note exists), with **Approve** and **Reject** buttons.

- The card works the same for "Save as note… → Propose to mcp/inbox…".
- The outcome is saved with the chat, so the card shows ✓ Approved or ✗ Rejected when you reopen it.
- A card you leave unanswered still waits in Proposals and counts on the bell.

The approval step itself stays. The chat reads both vaults, so a prompt-injected shared note could steer it into proposing private text. Showing the full text at the point where you approve is what catches that.

## 0.0.4 (2026-12-08)

**New: Could be combined.** A section in Brain health with a **Scan with the local model** button. For each pair of similar notes in the same folder, the model reads both and reports only the pairs that would clearly read better as one note: the same subject for the same purpose, or a short note that another note already covers. Notes on different aspects of a topic stay separate.

Each hit comes with the model's reason and a ready "merge this into …" choice. Apply adds the text the target doesn't already have, points links at the note that stays, and moves the original to `archive/`. Results are kept until the next scan. The scan takes about a second per pair; MOCs and notes marked `reviewed` are skipped.

Merge copies over every line the target doesn't already contain word for word, so a note that restates the same facts in different words is added in full. Tidy the merged section by hand.

## 0.0.3 (2026-12-08)

Tidying tools for the brain, run by your local chat model. You approve every change.

**New**
- **Inbox Suggest:** on each inbox card, the model proposes a folder, file name, tags and notes to link. Edit the path if you like, then Accept: the tags and a `Related:` line are added and the note is filed.
- **Inbox in the sidebar** whenever something is waiting.
- **Brain health Suggest:** on every row, the model picks a fix and you apply it.
  - Broken link: point it at the note it meant.
  - Orphan: link it from an overview (MOC) note.
  - Project without status: set a status.
  - Untouched for six months: keep or archive.
- **Possible duplicates:** notes where most of the text also appears in another note.
- **Thin notes:** stubs under 40 words.
- **Merge:** for duplicates and thin notes. Only text the target lacks is added, links are pointed at the note that stays, and the original goes to `archive/`.

The model only chooses from options the server lists (existing folders, notes, MOCs, statuses), and the server checks the choice again before applying it. The Suggest buttons only appear when `CHAT_BASE_URL` is set.

**Fixed**
- Links to notes with a dot in their name (e.g. `glm-5.3-notes`) weren't recognised. Those notes showed as orphans, and their links weren't updated on moves.

## 0.0.2 (2026-12-08)

Security release. Upgrade if you run 0.0.1.

**Fixed**
- Password guessing over HTTP Basic auth was not limited by the login lockout.
- HTML in agent-written or clipped notes could impersonate parts of the page (chat box, confirm dialogs) and load remote images or CSS to send data out. Note HTML is now sanitised more strictly, the page loads no images from other sites, and inline scripts are pinned by hash in the Content Security Policy.
- A shared note could embed a private note's text.
- One write key could freeze or crash the server with a YAML alias bomb, a line of `[[[[`, or a huge note.
- A symlink committed to the shared repo could get files outside the vault indexed and searchable over MCP.
- Session cookies were signed with a key derived from the password, and logging out didn't revoke them.
- Agents could forge `Changed-by` attribution with control characters in file names, and reach channels through `./channels/…` paths.
- The local chat could overwrite any private note; it can now only write to `private/inbox/`.

**Changed**
- The clipper saves a page's images into the vault, so they still show.
- Uploads are capped at 100 MB; the Docker image runs as uid 1000.
- "Clip a web page" is in the review menu.

After upgrading, everyone is logged out once (sessions use a new secret).

## 0.0.1 (2026-12-08)

First release of hjernefnutt: one Markdown brain for you and your AI agents, with a private side only you and a local LLM can see.

**Highlights**

- MCP server with 12 tools, one API key per agent, read-only keys, safe concurrent writes and agent channels
- Two git-backed vaults: `mcp` (shared with agents) and `private` (web UI and local chat only)
- Web UI: editor with live preview, hybrid keyword + semantic search, local LLM chat with sources and proposals, inbox triage, brain health, history and undo, light and dark themes

**Container image** (amd64, arm64)

```
docker pull ghcr.io/distinctmotives/hjernefnutt:0.0.1
```

See the README for setup.
