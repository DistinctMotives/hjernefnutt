# Build stage: uv installs the dependencies into /app/.venv. Only that venv is copied into the final image, so uv itself
# (44 MB) isn't shipped. Both stages use the same Python image, so the venv runs on the Python it was built with.
FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS build
COPY --from=ghcr.io/astral-sh/uv:python3.14-trixie-slim@sha256:5a81133c178ad30d16e45cf046d3ae4f28ca050d2858cdee8dd2a7b4cc83024e /usr/local/bin/uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python3

# Bundled Meilisearch (used when MEILI_URL is unset): the official glibc build, pinned and checksum-verified.
# Its own stage: CI rebuilds the runtime stage every time, but this one stays cached. Copied to / (not into an existing
# directory, whose mtime would change), its layer keeps the same digest, so users don't pull 359 MB again each update.
FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS meili
ARG TARGETARCH
ARG MEILI_VERSION=v1.60.1
RUN set -e; case "$TARGETARCH" in \
      amd64) a=amd64;   sum=26c0be1309175050ce9b4d86b0f7653575af77595c1c4504a9892c1d1ecf7a27 ;; \
      arm64) a=aarch64; sum=c5a527e4b6eef3e1e31d557439388669711a4443f978899349cb50d8a47772a1 ;; \
      *) echo "unsupported arch $TARGETARCH"; exit 1 ;; esac; \
    python3 -c "import urllib.request, sys; urllib.request.urlretrieve(sys.argv[1], '/meilisearch')" \
      "https://github.com/meilisearch/meilisearch/releases/download/$MEILI_VERSION/meilisearch-linux-$a"; \
    echo "$sum  /meilisearch" | sha256sum -c -; chmod 755 /meilisearch

FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS runtime
# CI never takes this stage from cache (no-cache-filters: runtime), so each CI build installs the current Debian
# security fixes, even before the pinned base image is rebuilt. The system pip is
# unused (uv installs the app into /app/.venv) and only carries its own outdated copies of urllib3 and msgpack.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends git openssh-client tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && rm -rf /usr/local/bin/pip* /usr/local/lib/python3*/site-packages/pip /usr/local/lib/python3*/site-packages/pip-*.dist-info \
 && ln -s /meilisearch /usr/local/bin/meilisearch \
 && useradd -u 1000 -U -M -d /tmp -s /usr/sbin/nologin hjernefnutt  # ssh (git push) needs a passwd entry for its uid
# The app runs as uid 1000 and needs none of the setuid/setgid binaries the Debian base ships (su, mount, ...)
RUN find / -xdev -perm /6000 -type f -exec chmod a-s {} +
COPY --from=meili /meilisearch /meilisearch
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# pyproject.toml: the app reads its version from it (without it, Settings says "unknown")
COPY pyproject.toml CHANGELOG.md ./
COPY hjernefnutt ./hjernefnutt
ENV PATH=/app/.venv/bin:$PATH HOME=/tmp \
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
