# Build stage: uv installs the dependencies into /app/.venv. Only that venv is copied into the final image, so uv itself
# (44 MB) isn't shipped. Both stages use the same Python image, so the venv runs on the Python it was built with.
FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS build
COPY --from=ghcr.io/astral-sh/uv:python3.14-trixie-slim@sha256:5a81133c178ad30d16e45cf046d3ae4f28ca050d2858cdee8dd2a7b4cc83024e /usr/local/bin/uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python3

FROM python:3.14-slim-trixie@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58
# Debian security fixes land on every build, even before the pinned base image is rebuilt. The system pip is
# unused (uv installs the app into /app/.venv) and only carries its own outdated copies of urllib3 and msgpack.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends git openssh-client tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && rm -rf /usr/local/bin/pip* /usr/local/lib/python3*/site-packages/pip /usr/local/lib/python3*/site-packages/pip-*.dist-info \
 && useradd -u 1000 -U -M -d /tmp -s /usr/sbin/nologin hjernefnutt  # ssh (git push) needs a passwd entry for its uid
# Bundled Meilisearch (used when MEILI_URL is unset): the official glibc build, pinned and checksum-verified
ARG TARGETARCH
ARG MEILI_VERSION=v1.60.0
RUN set -e; case "$TARGETARCH" in \
      amd64) a=amd64;   sum=6aa190953325972b0b443927c906273db5a8600566c24771664d930765b575c4 ;; \
      arm64) a=aarch64; sum=262ad9ec1ce5d0b6d80252aab6b154952273eb812174c4fd57908a3049c16c17 ;; \
      *) echo "unsupported arch $TARGETARCH"; exit 1 ;; esac; \
    python3 -c "import urllib.request, sys; urllib.request.urlretrieve(sys.argv[1], '/usr/local/bin/meilisearch')" \
      "https://github.com/meilisearch/meilisearch/releases/download/$MEILI_VERSION/meilisearch-linux-$a"; \
    echo "$sum  /usr/local/bin/meilisearch" | sha256sum -c -; chmod 755 /usr/local/bin/meilisearch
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
CMD ["uvicorn", "hjernefnutt.app:app", "--host", "0.0.0.0", "--port", "8765", "--proxy-headers", "--no-access-log"]
