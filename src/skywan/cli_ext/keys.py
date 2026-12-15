"""`skywan keys` — bring your own API key for the CLI (a private file, never the Keychain).

    skywan keys set glm            # prompts for the key (never echoed), saves GLM_API_KEY
    skywan keys set glm --value K  # non-interactive (scripts, CI)
    skywan keys set glm --stdin    # reads the key from stdin
    skywan keys list               # env-var names that have a saved key
    skywan keys remove glm
"""
from __future__ import annotations

import argparse
import getpass
import sys

from ..config import DEFAULT_KEY_ENVS, Config
from ..keys import list_saved, remove_key, save_key, store_path


def _env_for(vendor: str) -> str:
    envs = Config().key_envs.get(vendor)
    if not envs:
        known = ", ".join(sorted(DEFAULT_KEY_ENVS))
        raise SystemExit(f"unknown vendor {vendor!r}; known: {known}")
    return envs[0]


def cmd_keys(args: argparse.Namespace) -> int:
    if args.action == "list":
        names = list_saved()
        print(f"Saved keys ({store_path()}):" if names else "No keys saved yet.")
        for name in names:
            print(f"  {name}")
        return 0
    env = _env_for(args.vendor)
    if args.action == "remove":
        print(f"removed {env}" if remove_key(env) else f"no saved key for {env}")
        return 0
    if args.stdin:
        value = sys.stdin.readline().strip()
    elif args.value:
        value = args.value
    else:
        value = getpass.getpass(f"Paste the {args.vendor} API key (input hidden): ").strip()
    try:
        save_key(env, value)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"saved {env}; `skywan run --provider {args.vendor}:<model>` now works without exporting it")
    return 0


def register(subparsers, common) -> None:
    p = subparsers.add_parser("keys", help="save your own API keys for the CLI in ~/.skywan/keys.json (no Keychain)")
    p.add_argument("action", choices=["set", "list", "remove"])
    p.add_argument("vendor", nargs="?", help="vendor: " + ", ".join(sorted(DEFAULT_KEY_ENVS)))
    p.add_argument("--value", help="the key (otherwise you are prompted; input hidden)")
    p.add_argument("--stdin", action="store_true", help="read the key from stdin")
    p.set_defaults(func=cmd_keys)
