"""Release metadata shipped with the server, shared by the web UI and MCP."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
except (OSError, KeyError, ValueError):
    VERSION = "unknown"


def changelog() -> str:
    try:
        return (ROOT / "CHANGELOG.md").read_text()
    except OSError:
        return "No changelog in this build. See the releases page on GitHub."
