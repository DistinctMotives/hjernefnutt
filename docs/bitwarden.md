# Bitwarden Secrets Manager on EU and US Cloud

This optional integration gives named MCP keys access to a dedicated Secrets Manager project.
The owner manages grants under **Secrets** in the left sidebar. The shared `MCP_TOKEN` has no access.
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

1. Sign in as owner over HTTPS. Open **Secrets → Connect Bitwarden**.
2. Paste the project URL and machine account token. Check the region selected from the URL, then select **Test and save**.
3. The server checks project access in the selected region and saves the connection only on success.
   Use **Change Bitwarden connection** to replace the token. The test checks read access to the project.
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

1. Choose **New folder** in Secrets. Expand its permissions and grant a named key read or read/write access.
2. Choose **All secrets**, select the entries to group, then choose **Move selected**. Review destination grants before confirming.
3. A secret belongs to one folder at a time. Agents inherit access immediately. Existing individual grants take priority. Expired grants fall back to the folder.
4. Expand a secret and choose **Block** for an individual exception. **Clear override** restores inheritance. Overrides follow secrets when moved.
5. Moving to **Unfiled** or deleting a folder removes inherited access. Hjernefnutt stores this grouping locally and leaves the Bitwarden project unchanged.

New secrets start unfiled. Requestable names and permission to create credentials are managed separately.

## Try the approval flow

1. Under **Secrets** mark the dummy entry **Requestable**. Every named key can now see its name and ID.
   Hidden entries are visible only to grantees. Unchecking Requestable preserves active grants.
2. Call `list_secrets` from an agent and then `request_secret(secret_id, mode="read")`. For both read and
   update access request `mode="write"`. Requests only record the key ID, secret ID and requested level.
3. Refresh **Secrets** and review the pending request. Pick a duration in minutes (default 60, maximum
   525600) or Permanent. Dismissing a request preserves any existing grant. Click a grant to change or revoke it.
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
