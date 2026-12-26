# Bitwarden Secrets Manager on EU and US Cloud

This optional integration gives named MCP keys access to a dedicated Secrets Manager project.
The owner manages grants under **secrets** in the left sidebar, next to the vaults. The shared `MCP_TOKEN` has no access.
Use a separate named key for each trust boundary. Client labels have no effect on permissions.

## Configure Bitwarden

1. In [Bitwarden EU](https://vault.bitwarden.eu) or [Bitwarden US](https://vault.bitwarden.com), open Secrets Manager and create a dedicated project.
   Use non-sensitive secret names. Add a dummy entry for the first test.
2. Create a [machine account](https://bitwarden.com/help/machine-accounts/) and grant **Can read, write**
   on just this project. Keep other credentials outside it. The server can access everything the machine
   account can reach. The per-agent checks run in Hjernefnutt.
3. Open the project and copy its full browser URL. Generate a machine account access token.
   Keep the token out of chat and command lines.

## Connect in the web UI

The standard images omit the Bitwarden SDK. Review the [SDK license](https://github.com/bitwarden/sdk-sm/blob/main/LICENSE)
before enabling it. For a private installation build locally with
`docker build --build-arg BITWARDEN_EXTRA=1 -t hjernefnutt:bitwarden .`.
To keep the standard image, install the pinned Bitwarden SDK and its dependencies into a private directory
for the container's Python version and architecture. Mount the directory read-only at `/opt/bw` and
set `PYTHONPATH=/opt/bw`. Leave `BITWARDEN_CONFIG` unset to use the setup form.
For a source checkout use `uv sync --extra bitwarden`. Reconnect MCP clients after enabling the SDK.

1. Sign in as owner over HTTPS. Select **secrets** in the sidebar.
2. Paste the project URL and machine account token. Check the region selected from the URL, then select **Test and save**.
3. The server checks project access in the selected region and saves the connection only on success.
   Use **Change connection** at the bottom of the Secrets page to replace the token. The test checks read access to the project.
   Test writes separately with a dummy secret.

The token is stored in plaintext in `FILES_DIR/bitwarden-connection.json` with mode 0600.
Protect that directory and its backups. The UI never returns the saved token.
Changing projects switches to a separate grants file. Returning to an earlier project reuses its grants.

For externally managed configuration, set `BITWARDEN_CONFIG` to a read-only JSON file with
`organization` and `project` UUIDs, a `token` string and a `region` of `us` or `eu` (default). Restart to apply it. This disables the setup form.
Keep that file outside the repository, vaults and uploaded files.

API keys, grants and pending requests must be backed up together. The file in `FILES_DIR` named
`bitwarden-<organization>-<project>.json` contains folder names, IDs and access rules. US configurations use the prefix `bitwarden-us-`. It contains no secret values.

## Organize access by folder

Folders under **secrets** work like the ones in the vaults: select one to open it, use the arrow to fold it, and right-click (or ⋯) to
rename, color or delete it.

1. Right-click **secrets** and choose **New folder…**. Open the folder and choose **Give access…** to let a named key read, or read and write, everything in it.
2. Drag a secret onto a folder, or choose **Move to…** from its menu. To move several, select them on the Secrets page and choose **Move selected**.
   You see which agents gain access before anything moves.
3. A secret belongs to one folder at a time. Agents inherit access immediately. Access given on the secret itself takes priority. When it expires, the folder's access applies again.
4. To make an exception, open a secret, choose **Change** next to the agent and then **Block**. **Use folder access** removes the exception. Exceptions follow secrets when moved.
5. Dragging a secret onto **secrets**, or deleting its folder, removes inherited access. Hjernefnutt stores this grouping locally and leaves the Bitwarden project unchanged.

New secrets start outside any folder. Requestable names and permission to create credentials are managed separately.

## Try the approval flow

1. Under **secrets** open the dummy entry and check **Requestable**. Every named key can now see its name and ID.
   Hidden entries are visible only to grantees. Unchecking Requestable preserves active grants.
2. Call `list_secrets` from an agent and then `request_secret(secret_id, mode="read")`. For both read and
   update access request `mode="write"`. Requests only record the key ID, secret ID and requested level.
3. The request waits in your **Inbox** and counts in the bell. Choose **Give access…** and pick how long: 15 minutes to 30 days (1 hour by default),
   or Permanent. Dismissing a request preserves any existing grant. To change or revoke a grant, open the secret and choose **Change**.
4. Call `list_secrets` again to check the grant. Try `read_secret` with the dummy ID. Revoke it and verify
   that the same call fails. A grant follows the two IDs through renames. A recreated key starts with no grants.
5. To add credentials, call `request_create_secret()` with no arguments. Repeat to check approval.
   The owner can allow one creation within an hour, a duration, or permanent creation. After approval call
   `create_secret(name, value)`. The single-use grant is spent before the outbound request, even if it fails.
   Check Bitwarden before retrying. New secrets start hidden with no grants, even for their creator.
   Only direct writers can create or update credentials. Review and read-only keys can request read access.

**Read returns plaintext to the MCP client.** Clients, models and tools may retain values they receive or send.
Revocation and expiration block future calls. They cannot recall copies already made or cancel in-flight calls.
Never put credentials in notes, requests, labels or secret names. Live and the audit log record operations
and IDs. The secret tools omit values and provider error details. `update_secret(secret_id, value)` replaces the
stored value only. Rotate the actual credential with the issuing service separately. Delete secrets in Bitwarden.
