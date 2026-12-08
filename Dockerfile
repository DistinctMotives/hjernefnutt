FROM ghcr.io/astral-sh/uv:python3.14-trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY hjernefnutt ./hjernefnutt
ENV PATH=/app/.venv/bin:$PATH HOME=/tmp \
    GIT_SSH_COMMAND="ssh -i /ssh/id_ed25519 -o UserKnownHostsFile=/ssh/known_hosts -o IdentitiesOnly=yes" \
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=*
EXPOSE 8765
CMD ["uvicorn", "hjernefnutt.app:app", "--host", "0.0.0.0", "--port", "8765", "--proxy-headers"]
