"""`skywan remote pair | connect | unpair`: let another Mac use this brain.

    skywan remote pair [--host IP] [--port 8765] [--ttl 600] [--new] [--no-qr]
        Prints a six-digit code, the brain's LAN address and a
        skywan://pair?host=...&port=...&token=... URL (a QR too when the
        optional `qrcode` package is installed) and saves the token to
        ~/.skywan/remote.json (0600). `skywan serve --pair` accepts it for
        ten minutes; a live pair is reused unless --new.
    skywan remote connect --url 'skywan://pair?...' [--mode drive] [--no-check]
        From Mac A's URL: prints the exact `skywan-client connect ...` command
        for the other Mac (the Swift client streams its screen and runs the
        brain's commands), with the code to compare against Mac A's screen.
    skywan remote unpair
        Deletes the saved pair: a brain running with --pair refuses its token.
"""
from __future__ import annotations

import argparse
import sys
import time

from .. import remote


def cmd_pair(args: argparse.Namespace) -> int:
    path = remote.remote_file()
    record = None if args.new else remote.load_pair(path)
    if record is None or record.get("port") != args.port or (args.host and record.get("host") != args.host):
        record = remote.save_pair(path, remote.new_token(), args.port, host=args.host, ttl=args.ttl)
    print(remote.pair_block(record, qr=not args.no_qr))
    print(f"\nsaved to {path} (0600): `skywan serve --pair` accepts this token until the code expires; "
          "`skywan remote unpair` forgets it.")
    return 0


def cmd_connect(args: argparse.Namespace) -> int:
    url = args.url_opt or args.url
    if not url:
        print("error: pass Mac A's URL: skywan remote connect --url 'skywan://pair?host=...&token=...'",
              file=sys.stderr)
        return 2
    try:
        pair = remote.parse_pair_url(url)
        remote.check_token(pair["token"])
    except remote.RemoteError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    host, port, token = pair["host"], pair["port"], pair["token"]
    print(f"Pairing with {host}:{port}   code {remote.format_code(pair['code'])}   "
          "(Mac A's screen shows the same code)")
    if pair["expires"]:
        left = pair["expires"] - time.time()
        if left <= 0:
            print(f"  the code expired {-left // 60:.0f} min ago: ask Mac A to run `skywan remote pair` again")
        else:
            print(f"  the code is valid for {left / 60:.0f} more min")
    if args.check:
        print(f"  brain: {remote.probe(host, port)}")
    print("\nOn the other Mac (the one whose screen Skywan sees and controls):")
    print("  " + remote.client_command(host, port, token, args.mode, args.client))
    print(f"\nThrough an SSH tunnel from that Mac instead (encrypted): "
          f"ssh -L {port}:127.0.0.1:{port} <user>@{host}, then")
    print("  " + remote.client_command("127.0.0.1", port, token, args.mode, args.client))
    print("\nModes: dry-run prints commands only; background acts in one app; drive moves the pointer "
          "(--drive-consent); guide explains and never acts.")
    return 0


def cmd_unpair(args: argparse.Namespace) -> int:
    path = remote.remote_file()
    if remote.clear_pair(path):
        print(f"unpaired: removed {path}. A brain running with --pair now refuses that token.")
    else:
        print(f"no saved pair at {path}")
    return 0


def register(subparsers, common) -> None:
    r = subparsers.add_parser("remote", help="pair another Mac with this brain (skywan serve --pair)")
    sub = r.add_subparsers(dest="remote_cmd", required=True)

    p = sub.add_parser("pair", help="print a pairing code and URL (valid 10 min) for another Mac")
    p.add_argument("--host", help="address the other Mac connects to (default: this Mac's LAN IP)")
    p.add_argument("--port", type=int, default=remote.DEFAULT_PORT)
    p.add_argument("--ttl", type=int, default=remote.PAIR_TTL_S, help="seconds the code is valid (default 600)")
    p.add_argument("--new", action="store_true", help="mint a new token even while the saved pair is valid")
    p.add_argument("--no-qr", action="store_true", help="skip the QR code")
    p.set_defaults(func=cmd_pair)

    c = sub.add_parser("connect", help="from Mac A's skywan://pair URL, print the command for the other Mac")
    c.add_argument("url", nargs="?", help="skywan://pair?host=...&port=...&token=...")
    c.add_argument("--url", dest="url_opt", help="same as the positional URL")
    c.add_argument("--mode", default="drive", choices=["dry-run", "background", "drive", "guide"])
    c.add_argument("--client", default="skywan-client", help="client binary to run (default skywan-client)")
    c.add_argument("--check", action=argparse.BooleanOptionalAction, default=True,
                   help="first check that a brain answers on host:port (default)")
    c.set_defaults(func=cmd_connect)

    u = sub.add_parser("unpair", help="forget the saved pair: a brain started with --pair stops accepting its token")
    u.set_defaults(func=cmd_unpair)
