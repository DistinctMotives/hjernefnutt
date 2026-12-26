# Bitwarden Secrets Manager on EU Cloud

This optional integration gives named MCP keys access to a dedicated Secrets Manager project.
The owner manages grants under **API keys → Bitwarden EU**. The shared `MCP_TOKEN` has no access.
Use a separate named key for each trust boundary. Client labels have no effect on permissions.

## Configure Bitwarden

1. In [Bitwarden EU](https://vault.bitwarden.eu), open Secrets Manager and create a dedicated project.
   Use non-sensitive secret names. Add a dummy entry for the first test.
2. Create a [machine account](https://bitwarden.com/help/machine-accounts/) and grant **Can read, write**
   on just this project. Keep other credentials outside it. The server can access everything the machine
   account can reach. The per-agent checks run in Hjernefnutt.
3. Copy the organization and project UUIDs and generate a machine account access token.
   Store the following JSON in a private file outside the repository, vaults and uploaded files.
   Give only the app user read access (UID 1000 in Docker). Keep the token out of chat and command lines.

```json
{
  "organization": "<organization UUID>",
  "project": "<project UUID>",
  "token": "<machine account access token>"
}
```

## Enable the optional SDK

The standard images omit the Bitwarden SDK. Review the [SDK license](https://github.com/bitwarden/sdk-sm/blob/main/LICENSE)
before enabling it. For a private installation build locally with
`docker build --build-arg BITWARDEN_EXTRA=1 -t hjernefnutt:bitwarden .`.
Mount the file read-only at `/run/secrets/bitwarden.json`, set `BITWARDEN_CONFIG=/run/secrets/bitwarden.json`
and restart. For a source checkout use `uv sync --extra bitwarden` and set `BITWARDEN_CONFIG` to the absolute
path of the file. Reconnect MCP clients after enabling. Leave the variable unset to disable the integration.

API keys, grants and pending requests must be backed up together. The file in `FILES_DIR` named
`bitwarden-<organization>-<project>.json` contains IDs and access rules. It contains no secret values.
Changing projects requires restarting and uses a separate grants file.

## Try the approval flow

1. Under **API keys** mark the dummy entry **Requestable**. Every named key can now see its name and ID.
   Hidden entries are visible only to grantees. Unchecking Requestable preserves active grants.
2. Call `list_secrets` from an agent and then `request_secret(secret_id, mode="read")`. For both read and
   update access request `mode="write"`. Requests only record the key ID, secret ID and requested level.
3. Refresh **API keys** and review the pending request. Pick a duration in minutes (default 60, maximum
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
