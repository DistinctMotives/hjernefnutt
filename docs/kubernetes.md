# Running on Kubernetes

[`kubernetes.yaml`](kubernetes.yaml) is one plain example for `kubectl apply`: the app from the `-slim` image, and
Meilisearch as its own StatefulSet.

```sh
kubectl create namespace hjernefnutt
kubectl -n hjernefnutt create secret generic hjernefnutt \
  --from-literal=OWNER_PASSWORD='<12+ chars>' --from-literal=MEILI_MASTER_KEY="$(openssl rand -hex 32)"
kubectl -n hjernefnutt create secret generic hjernefnutt-ssh \
  --from-file=id_ed25519=./id_ed25519 --from-file=known_hosts=./known_hosts   # only to sync with a git remote
# edit the ConfigMap (VAULT_REMOTE, PUBLIC_URL, FORWARDED_ALLOW_IPS) and the Ingress host, then:
kubectl apply -f docs/kubernetes.yaml
```

On the first start Meilisearch downloads the embedding model (~2 GB). Until it answers, the app exits and Kubernetes
restarts it, so expect a few restarts before both pods are ready.

## One pod, never more

Each vault is a git checkout on a volume, with in-process locks, a file watcher and a sync loop. Two pods on the same
volume would corrupt it. So the Deployment has `replicas: 1` and `strategy: Recreate`: a rolling update would run the
old and new pod side by side. The app scales up (more CPU and memory), not out.

## Storage

One ReadWriteOnce claim, `data`, holds both vaults (`/data/vault/shared`, `/data/vault/private`) and `FILES_DIR`
(`/data/files`), each in its own folder. They aren't mounted at a volume's root because that may hold `lost+found`,
which would end up inside a vault, and `git clone` won't clone into it. One claim also means one snapshot covers
everything worth backing up. Meilisearch has its own claim.

The init container `prepare` creates the folders (in Python: the image has no coreutils) and, on the first start,
clones `VAULT_REMOTE` into the mcp vault. Without `VAULT_REMOTE` the vaults start as local-only git repos.

## Settings

- **Secret `hjernefnutt`:** `OWNER_PASSWORD` and `MEILI_MASTER_KEY` (the app and Meilisearch both read it). Add
  `MCP_TOKEN`, `NOTIFY_TOKEN`, `GIT_WEBHOOK_SECRET`, `EMBED_API_KEY`, `PRIVATE_EMBED_API_KEY` or `RERANK_API_KEY` here if
  you use them.
- **ConfigMap `hjernefnutt`:** everything else from [`.env.example`](../.env.example) and
  [configuration.md](configuration.md). `MEILI_URL` points at the Meilisearch Service.
- **SSH:** the Secret `hjernefnutt-ssh` is mounted at `/ssh` with mode `0440`, owned by root and group 1000
  (`fsGroup`). ssh accepts the key because uid 1000 doesn't own the file. `known_hosts` must name the host as ssh sees
  it, with the port when it isn't 22: `[git.example.org]:2222 ssh-ed25519 AAAA...`.
- **Ingress:** set `PUBLIC_URL` and the host. The app runs with `--proxy-headers`. Set `FORWARDED_ALLOW_IPS` to the
  network your Ingress controller's pods are in (`10.244.0.0/16` in the example is a common default). Don't use `"*"`:
  many proxies add to an `X-Forwarded-For` the visitor sent, and with `"*"` the visitor's own part counts, so someone
  guessing the password gets around the login lockout with a new made-up address per try. With a wrong network, all
  visitors share one lockout. If other pods can reach port 8765, limit it to the controller with a NetworkPolicy.
  [remote-access.md](remote-access.md) still applies: put authentication in front of it.

## Security context

Both pods run as uid/gid 1000, with all capabilities dropped and no privilege escalation. The app also runs with
`readOnlyRootFilesystem: true`: it writes only to its volume and to an `emptyDir` at `/tmp` (`HOME`).

## Meilisearch

The default embedder (bge-m3) runs inside Meilisearch, on CPU. Request about 1 CPU and 3 GiB of memory, and allow up
to 8 GiB: loading the model is OOM-killed at 4 GiB. The first index of a large vault takes a while. `HOME` is on its
volume, so the model survives restarts. To embed elsewhere instead, set `EMBED_SOURCE` and `EMBED_URL` in the
ConfigMap (see [configuration.md](configuration.md)); an embedding server on an internal address also needs
`MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS` on the Meilisearch container. Keep its image tag in step with
`MEILI_VERSION` in the [`Dockerfile`](../Dockerfile). The image's entrypoint is `tini --`, so `args` names the binary
before `--upgrade-db`.

## Probes

`/healthz` (startup and liveness) and `/readyz` (readiness) need no login. `/readyz` turns 503 while Meilisearch is
unreachable or a vault's git loop isn't running, so the pod leaves the Service until it recovers.

## Backups

The vaults are git: push them to a remote. The `data` volume also holds `FILES_DIR` (uploads, chats, API keys,
password), which needs a volume snapshot or a copy. The Meilisearch volume can be rebuilt from the vaults; see
[Updating and backups in the README](../README.md#updating-and-backups).
