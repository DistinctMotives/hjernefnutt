# The runtime base is Wolfi, built with apko from apko.yaml; CI passes the one it just published. To build it yourself:
#   apko build apko.yaml hjernefnutt-base base.tar --arch host && docker load < base.tar
#   docker build --build-arg BASE_IMAGE=hjernefnutt-base:latest-amd64 .        (or -arm64)
ARG BASE_IMAGE=ghcr.io/distinctmotives/hjernefnutt-base:latest

# Two images: the default target bundles Meilisearch; `--target slim` (tags with -slim) leaves it out for setups that
# set MEILI_URL to a Meilisearch they already run.

# Build stage: uv installs the dependencies into /venv. Only that venv is copied into the final image, so uv itself
# (44 MB) isn't shipped. Both stages use the same base image, so the venv runs on the Python it was built with.
# /venv, not under /app: copied into a new top-level directory, its layer only changes when the dependencies do.
FROM ${BASE_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:python3.14-trixie-slim@sha256:5a81133c178ad30d16e45cf046d3ae4f28ca050d2858cdee8dd2a7b4cc83024e /usr/local/bin/uv /usr/local/bin/uv
USER 0
WORKDIR /app
COPY pyproject.toml uv.lock ./
ARG BITWARDEN_EXTRA
RUN UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/venv uv sync --frozen ${BITWARDEN_EXTRA:+--extra bitwarden} --no-dev --no-install-project --python /usr/bin/python3.14

# Bundled Meilisearch (used when MEILI_URL is unset): the official glibc build, pinned and checksum-verified.
# Its own stage on a pinned image: the runtime stage rebuilds whenever a Wolfi package changes, but this one stays
# cached. Copied to / (not into an existing directory, whose mtime would change), its layer keeps the same digest, so
# users don't pull 359 MB again on each update.
FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS meili
ARG TARGETARCH
ARG MEILI_VERSION=v1.60.2
RUN set -e; case "$TARGETARCH" in \
      amd64) a=amd64;   sum=81c44a22db2181fe85df5374ebf3869dc48fc2d04783fae3d170b25d1fab9f0d ;; \
      arm64) a=aarch64; sum=4a0ee80921333870ec1fee190da86f365b6495a67f25c3842a04eca5569ec234 ;; \
      *) echo "unsupported arch $TARGETARCH"; exit 1 ;; esac; \
    python3 -c "import urllib.request, sys; urllib.request.urlretrieve(sys.argv[1], '/meilisearch')" \
      "https://github.com/meilisearch/meilisearch/releases/download/$MEILI_VERSION/meilisearch-linux-$a"; \
    echo "$sum  /meilisearch" | sha256sum -c -; chmod 755 /meilisearch

# The app without Meilisearch: published with -slim
FROM ${BASE_IMAGE} AS slim
USER 0
COPY --from=build /venv /venv
WORKDIR /app
# pyproject.toml: the app reads its version from it (without it, Settings says "unknown")
COPY pyproject.toml CHANGELOG.md ./
COPY docs/agents.md docs/bitwarden.md ./docs/
COPY hjernefnutt ./hjernefnutt
ENV PATH=/venv/bin:$PATH HOME=/tmp \
    GIT_AUTHOR_NAME=hjernefnutt GIT_AUTHOR_EMAIL=hjernefnutt@localhost \
    GIT_COMMITTER_NAME=hjernefnutt GIT_COMMITTER_EMAIL=hjernefnutt@localhost \
    GIT_SSH_COMMAND="ssh -i /ssh/id_ed25519 -o UserKnownHostsFile=/ssh/known_hosts -o IdentitiesOnly=yes" \
    GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=* \
    GIT_CONFIG_KEY_1=core.symlinks GIT_CONFIG_VALUE_1=false
USER 1000:1000
EXPOSE 8765
# generous start period: the first index build can take a while; no curl in the image, so use python3
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz')" || exit 1
CMD ["uvicorn", "hjernefnutt.app:app", "--host", "0.0.0.0", "--port", "8765", "--proxy-headers", "--no-access-log"]

# The default image: the same plus the bundled Meilisearch, used when MEILI_URL is unset
FROM slim
USER 0
# no coreutils in the base, so Python makes the link that puts it on PATH
RUN ["python3.14", "-c", "import os; os.makedirs('/usr/local/bin', exist_ok=True); os.symlink('/meilisearch', '/usr/local/bin/meilisearch')"]
COPY --from=meili /meilisearch /meilisearch
USER 1000:1000
