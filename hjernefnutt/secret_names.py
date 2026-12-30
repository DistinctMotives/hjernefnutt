"""Offline administrator command. Stop the app first. Output counts only."""
import argparse
import os
from pathlib import Path

from .bitwarden import Access, Bitwarden


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enable", "disable", "restore"))
    parser.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    args = parser.parse_args()
    files = Path(os.getenv("FILES_DIR", "/files"))
    try:
        provider = Bitwarden(Path(os.getenv("BITWARDEN_CONFIG") or files / "bitwarden-connection.json"))
        path = files / f"bitwarden-{provider.scope}.json"
        access = Access(provider, path, None)
        state = access._state()
        if args.action != "restore" and not path.exists():
            parser.exit(1, "No local access file. Check the mount or use restore on a fresh install.\n")
        names = provider.catalog()
        folders = sum(k.startswith("folder:") for k in state)
        assigned = sum(bool(state.get(sid, {}).get("folder")) for sid in names)
        print(f"Project secrets: {len(names)}, local folders: {folders}, assigned secrets: {assigned}", flush=True)
        display = {sid: access._display(state, sid, raw) for sid, raw in names.items()}
        count = access.naming(args.action, access.revision(state), preview=not args.apply)
        print(f"{args.action} {'applied' if args.apply else 'preview'}: {count} affected")
        if args.apply:
            current = access._state()
            actual = provider.catalog()
            if args.action == "restore":
                expected = names
            else:
                if {k: v for k, v in current.items() if k != "naming"} != {k: v for k, v in state.items() if k != "naming"}:
                    parser.exit(1, "Access rules changed during sync. Check the access file.\n")
                expected = {}
                for sid, leaf in display.items():
                    folder = current.get(current.get(sid, {}).get("folder"), {}).get("name", "")
                    expected[sid] = access._stored(current, folder, leaf)
            if actual != expected or current["naming"] != {"enabled": args.action != "disable"}:
                parser.exit(1, "Verification failed. Check project access and retry.\n")
            print("Verified secret IDs, names and naming setting.")
    except Exception:
        parser.exit(1, "Sync failed. Check configuration, write access and key names. Retry with the same access file.\n")


if __name__ == "__main__":
    main()
