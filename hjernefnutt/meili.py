"""Bundled Meilisearch: when MEILI_URL is unset, hjernefnutt runs its own Meilisearch as a child process.

It listens on 127.0.0.1 only and keeps its index, master key and the embedding model (bge-m3, downloaded by
Meilisearch on first use) under `data_dir`. It stops with the app and is restarted if it exits. The index is
disposable: hjernefnutt rebuilds it from the vaults, so a database Meilisearch can't open after an upgrade is
moved aside, not repaired. Rebuilding takes hours with a local embedder, so before another version opens it, it is
copied to data.ms.pre-<its version> until that version has upgraded it; going back to that version restores the copy.
"""
import asyncio
import atexit
import ctypes
import logging
import os
import re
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


def _version(text: str) -> str:
    m = re.search(r"\d+\.\d+\.\d+", ".".join(text.split()))
    return m.group() if m else ""


def _binary_version(binary: str) -> str:
    try:
        return _version(subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=60).stdout)
    except (OSError, subprocess.SubprocessError):
        return ""


def _copy_index(db: Path, copy: Path):
    """Keep the index as it was. Without room for that, start anyway: it can be rebuilt."""
    tmp = copy.with_name(copy.name + ".tmp")  # renamed when complete: a copy cut short is never restored
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        size = sum(f.stat().st_size for f in db.rglob("*") if f.is_file())
        if shutil.disk_usage(db.parent).free < 2 * size:  # the copy, and room for the upgrade itself
            raise OSError(f"the index is {size >> 20} MB and there is not room for two of it")
        shutil.copytree(db, tmp)
        tmp.rename(copy)
        log.info("kept a copy of the index in %s until the new Meilisearch has upgraded it", copy)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        log.warning("could not copy the index before the Meilisearch upgrade, continuing without a copy: %s", e)


UPGRADE_WAIT = 300  # seconds start() waits for an index upgrade; the app starts before it ends, it can't hang startup


def _upgraded(proc: subprocess.Popen, addr: str, key: str) -> bool | None:
    """/health answers before the index upgrade (a task) is done: False if that task failed, None if it still
    runs after UPGRADE_WAIT (searches then queue behind it in Meilisearch)."""
    end = time.monotonic() + UPGRADE_WAIT
    while proc.poll() is None:
        if time.monotonic() > end:
            return None
        try:
            r = httpx.get(f"http://{addr}/tasks?types=upgradeDatabase&limit=1", timeout=10,
                          headers={"Authorization": f"Bearer {key}"}).raise_for_status()
            tasks = r.json()["results"]
            if not tasks or tasks[0]["status"] not in ("enqueued", "processing"):
                return not tasks or tasks[0]["status"] == "succeeded"
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    return False


def _set_aside(db: Path) -> Path:
    old = db.with_name("data.ms.old")
    shutil.rmtree(old, ignore_errors=True)
    db.rename(old)
    return old


def _stop(proc: subprocess.Popen):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class Child:
    """The running bundled Meilisearch: calling it stops it, `watch` restarts it when it exits."""

    def __init__(self, launch, addr: str, proc: subprocess.Popen):
        self.launch, self.addr, self.proc = launch, addr, proc

    def __call__(self):
        _stop(self.proc)

    async def watch(self, restarted, delay: float = 1, max_delay: float = 60):
        """Runs until cancelled. `restarted` is awaited each time a new process answers."""
        wait, since = delay, time.monotonic()
        while True:
            while self.proc.poll() is None:
                await asyncio.sleep(0.5)
            if time.monotonic() - since > max_delay:  # it ran for a while: not a crash loop
                wait = delay
            log.error("bundled Meilisearch exited (%s); restarting in %g s", self.proc.returncode, wait)
            await asyncio.sleep(wait)
            wait, since = min(wait * 2, max_delay), time.monotonic()
            try:  # on the event loop's thread: PR_SET_PDEATHSIG fires when the forking *thread* exits
                self.proc = self.launch()
            except OSError:
                log.exception("bundled Meilisearch could not be restarted")
                continue
            while self.proc.poll() is None:
                if await asyncio.to_thread(_healthy, self.proc, self.addr, 1):
                    await restarted()
                    break


def start(data_dir: Path, binary: str = "meilisearch", timeout: float = 120, addr: str = ADDR):
    """Start the bundled Meilisearch and wait until it answers, logging every `timeout` seconds while it opens
    its index. Returns (url, master key, Child)."""
    binary = shutil.which(binary) or binary
    if not Path(binary).is_file():
        raise SystemExit("MEILI_URL is not set and no meilisearch binary was found: set MEILI_URL (and "
                         "MEILI_MASTER_KEY) to a Meilisearch you run, or use the image without -slim, which bundles one")
    data_dir.mkdir(parents=True, exist_ok=True)
    key = _key(data_dir)
    db, record = data_dir / "data.ms", data_dir / "VERSION"  # record: the last version that opened the index
    version = _binary_version(binary)
    seen = record if record.exists() else db / "VERSION"
    last = _version(seen.read_text()) if seen.exists() else ""
    upgrading = False
    if version and (data_dir / f"data.ms.pre-{version}").is_dir():  # back on the old version after a failed upgrade
        if db.exists():
            _set_aside(db)
        (data_dir / f"data.ms.pre-{version}").rename(db)
        log.warning("restored the index as Meilisearch %s left it", version)
    elif version and last and last != version and db.exists():
        upgrading, copy = True, data_dir / f"data.ms.pre-{last}"
        record.write_text(last)  # the upgrade rewrites data.ms/VERSION, maybe before it fails
        if not copy.exists():  # one from an interrupted start is older than whatever that start left behind
            _copy_index(db, copy)
    proc = _launch(binary, data_dir, key, addr)
    if not _started(proc, addr, timeout):
        _stop(proc)
        if not db.exists():
            raise SystemExit("bundled Meilisearch did not start; see its output above")
        old, upgrading = _set_aside(db), False  # e.g. an index this version can't open: start empty, hjernefnutt reindexes
        log.warning("bundled Meilisearch could not open its index; moved it to %s and starting fresh", old)
        proc = _launch(binary, data_dir, key, addr)
        if not _started(proc, addr, timeout):  # not the index after all (e.g. the port is taken): keep the old one
            _stop(proc)
            shutil.rmtree(db, ignore_errors=True)
            old.rename(db)
            raise SystemExit("bundled Meilisearch did not start, with or without its index; see its output above")

    upgraded = _upgraded(proc, addr, key) if upgrading else None
    if upgrading and upgraded is None:  # VERSION stays the old one: the next start checks again and drops the copy
        log.warning("Meilisearch %s is still upgrading the index from %s after %ds; starting anyway, and keeping "
                    "data.ms.pre-%s until a later start sees the upgrade finished", version, last, UPGRADE_WAIT, last)
    elif upgrading and not upgraded:
        log.error("Meilisearch %s could not upgrade the index from %s; go back to the previous hjernefnutt "
                  "version to use it as it was (data.ms.pre-%s)", version, last, last)
    elif version:
        if upgrading:  # only now: a fresh or unopened index leaves the copy for going back
            shutil.rmtree(data_dir / f"data.ms.pre-{last}", ignore_errors=True)
        record.write_text(version)

    child = Child(lambda: _launch(binary, data_dir, key, addr), addr, proc)
    atexit.register(child)
    log.info("bundled Meilisearch %s ready, data in %s", addr, data_dir)
    return f"http://{addr}", key, child
