"""Bundled Meilisearch: when MEILI_URL is unset, hjernefnutt runs its own Meilisearch as a child process.

It listens on 127.0.0.1 only, keeps its index, master key and the embedding model (bge-m3, downloaded by
Meilisearch on first use) under `data_dir`, and stops with the app. The index is disposable: hjernefnutt
rebuilds it from the vaults, so a database Meilisearch can't open after an upgrade is moved aside, not repaired.
"""
import atexit
import ctypes
import functools
import logging
import os
import secrets
import shutil
import signal
import subprocess
import time
from pathlib import Path

import httpx

log = logging.getLogger("hjernefnutt")
ADDR = "127.0.0.1:7700"
SECRETS = ("OWNER_PASSWORD", "MCP_TOKEN")  # never passed on to Meilisearch


try:  # resolved here, not in the forked child: loading a library between fork and exec can deadlock
    _prctl = ctypes.CDLL(None, use_errno=True).prctl
except (OSError, AttributeError):  # not Linux
    _prctl = None


def _die_with_parent():  # Linux: if the app is killed outright, don't leave Meilisearch running
    if _prctl:
        _prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


def _key(data_dir: Path) -> str:
    p = data_dir / "master-key"
    if not p.exists():
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, secrets.token_urlsafe(32).encode())
        os.close(fd)
    return p.read_text().strip()


def _launch(binary: str, data_dir: Path, key: str, addr: str) -> subprocess.Popen:
    cmd = [binary, "--db-path", str(data_dir / "data.ms"), "--dump-dir", str(data_dir / "dumps"),
           "--http-addr", addr, "--env", "production", "--no-analytics",
           "--upgrade-db"]  # a newer Meilisearch upgrades the index in place
    # HOME: Meilisearch caches the Hugging Face model in ~/.cache, so this keeps it across container updates.
    # The key goes in the environment (only this user can read it), not argv (ps shows that to everyone);
    # the app's own secrets stay out.
    environ = {k: v for k, v in os.environ.items() if k not in SECRETS} | {
        "HOME": str(data_dir), "MEILI_LOG_LEVEL": os.environ.get("MEILI_LOG_LEVEL", "WARN"), "MEILI_MASTER_KEY": key,
        # Meilisearch refuses embedding endpoints on internal addresses unless allowed; here only the owner's own
        # EMBED_URL settings choose them (agents can't), so a LAN llama.cpp or Ollama works without extra setup
        "MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS": os.environ.get("MEILI_EXPERIMENTAL_ALLOWED_IP_NETWORKS", "any")}
    return subprocess.Popen(cmd, env=environ, preexec_fn=_die_with_parent)


def _healthy(proc: subprocess.Popen, addr: str, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            return False
        try:
            if httpx.get(f"http://{addr}/health", timeout=1).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    return False


def _started(proc: subprocess.Popen, addr: str, timeout: float) -> bool:
    """True once Meilisearch answers, False if it exited. Still running is not a failure: a large index can take
    minutes to open (longer after a crash); only an exit means this version can't open it."""
    while not _healthy(proc, addr, timeout):
        if proc.poll() is not None:
            return False
        log.warning("bundled Meilisearch is still starting (a large index takes a while to open); waiting")
    return True


def _stop(proc: subprocess.Popen):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def start(data_dir: Path, binary: str = "meilisearch", timeout: float = 120, addr: str = ADDR):
    """Start the bundled Meilisearch and wait until it answers, logging every `timeout` seconds while it opens
    its index. Returns (url, master key, stop)."""
    binary = shutil.which(binary) or binary
    if not Path(binary).is_file():
        raise SystemExit("MEILI_URL is not set and no meilisearch binary was found: set MEILI_URL "
                         "to an external Meilisearch, or use the container image, which bundles one")
    data_dir.mkdir(parents=True, exist_ok=True)
    key = _key(data_dir)
    proc = _launch(binary, data_dir, key, addr)
    if not _started(proc, addr, timeout):
        _stop(proc)
        db = data_dir / "data.ms"
        if not db.exists():
            raise SystemExit("bundled Meilisearch did not start; see its output above")
        old = data_dir / "data.ms.old"
        shutil.rmtree(old, ignore_errors=True)
        db.rename(old)  # e.g. an index this version can't open: start empty, hjernefnutt reindexes the vaults
        log.warning("bundled Meilisearch could not open its index; moved it to %s and starting fresh", old)
        proc = _launch(binary, data_dir, key, addr)
        if not _started(proc, addr, timeout):  # not the index after all (e.g. the port is taken): keep the old one
            _stop(proc)
            shutil.rmtree(db, ignore_errors=True)
            old.rename(db)
            raise SystemExit("bundled Meilisearch did not start, with or without its index; see its output above")

    stop = functools.partial(_stop, proc)
    atexit.register(stop)
    log.info("bundled Meilisearch %s ready, data in %s", addr, data_dir)
    return f"http://{addr}", key, stop
