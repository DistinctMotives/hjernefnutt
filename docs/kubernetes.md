# Running on Kubernetes

[`kubernetes.yaml`](kubernetes.yaml) is one plain example for `kubectl apply`: the app from the `-slim` image, and
Meilisearch as its own StatefulSet. The comment at its top lists the two Secrets to create first.

```sh
kubectl create namespace hjernefnutt
kubectl -n hjernefnutt create secret generic hjernefnutt \
  --from-literal=OWNER_PASSWORD='<12+ chars>' --from-literal=MEILI_MASTER_KEY="$(openssl rand -hex 32)"
kubectl -n hjernefnutt create secret generic hjernefnutt-ssh \
  --from-file=id_ed25519=./id_ed25519 --from-file=known_hosts=./known_hosts   # only to sync with a git remote
kubectl apply -f docs/kubernetes.yaml
```

## One pod, never more

Each vault is a git checkout on a volume, with in-process locks, a file watcher and a sync loop. Two pods on the same
volume would corrupt it. So the Deployment has `replicas: 1` and `strategy: Recreate`: a rolling update would run the
old and new pod side by side. The app scales up (more CPU and memory), not out.

## Settings

- **Secret `hjernefnutt`:** `OWNER_PASSWORD` and `MEILI_MASTER_KEY` (the app and Meilisearch both read it). Add
  `MCP_TOKEN`, `NOTIFY_TOKEN`, `GIT_WEBHOOK_SECRET` or `EMBED_API_KEY` here if you use them.
- **ConfigMap `hjernefnutt`:** everything else from [`.env.example`](../.env.example) and
  [configuration.md](configuration.md). `MEILI_URL` points at the Meilisearch Service.
- **SSH:** the Secret `hjernefnutt-ssh` is mounted at `/ssh` with mode `0440`, owned by root and group 1000
  (`fsGroup`). ssh accepts that key because uid 1000 doesn't own the file. Without the Secret, the vaults stay
  local-only git repos. To sync with a remote, clone into the `vault-shared` volume first (for example from a one-off
  pod), as in the README.
- **Ingress:** set `PUBLIC_URL` and the host. The app runs with `--proxy-headers`. `FORWARDED_ALLOW_IPS: "*"` trusts
  `X-Forwarded-For` from any client that reaches the pod. Only do that when nothing but the Ingress controller can
  reach port 8765 (a NetworkPolicy, or a cluster you alone use); otherwise set it to the controller's pod network.
  [remote-access.md](remote-access.md) still applies: put authentication in front of it.

## Security context

Both pods run as uid/gid 1000, with all capabilities dropped and no privilege escalation. The app also runs with
`readOnlyRootFilesystem: true`: it writes only to the volumes and to an `emptyDir` at `/tmp` (`HOME`).

## Meilisearch

The default embedder (bge-m3) runs inside Meilisearch, on CPU. Request about 1 CPU and 3 GiB of memory; the first
index of a large vault takes a while. `HOME` is on its volume, so the downloaded model (~2 GB) survives restarts. To
embed elsewhere instead, set `EMBED_SOURCE` and `EMBED_URL` in the ConfigMap (see
[configuration.md](configuration.md)); an embedding server on an internal address also needs
`MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS` on the Meilisearch container. Keep its image tag in step with
`MEILI_VERSION` in the [`Dockerfile`](../Dockerfile).

## Probes

`/healthz` (liveness) and `/readyz` (readiness) need no login. `/readyz` turns 503 while Meilisearch is unreachable or
a vault's git loop isn't running, so the pod leaves the Service until it recovers.

## Backups

The vaults are git: push them to a remote. The `files` volume (uploads, chats, API keys, password) needs a volume
snapshot or a copy. The Meilisearch volume can be rebuilt from the vaults; see [Updating and backups in the README](../README.md#updating-and-backups).
