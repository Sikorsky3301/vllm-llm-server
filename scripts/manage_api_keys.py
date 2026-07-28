"""Manage per-user nginx API keys for the vllm-ops-stack reverse proxy.

Edits nginx/api_keys.map, the flat file nginx's `map` block `include`s to
resolve the Authorization header to a username (see
nginx/templates/default.conf.template). nginx does NOT watch this file for
changes - after add/revoke/rotate you must reload nginx for the change to
take effect:

    docker compose exec nginx nginx -s reload

(a graceful reload; no dropped connections, no effect on the vllm/model
container). Pass --reload to any mutating command to do this automatically.
"""
import argparse
import re
import secrets
import subprocess
import sys
from pathlib import Path

KEY_FILE = Path(__file__).resolve().parent.parent / "nginx" / "api_keys.map"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ENTRY_RE = re.compile(r'^"Bearer (?P<key>[^"]+)"\s+(?P<user>\S+?);\s*$')


def load_entries(path: Path):
    """Return list of (username, key) for real (non-comment) entries."""
    entries = []
    if not path.exists():
        return entries
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ENTRY_RE.match(line.strip())
        if m:
            entries.append((m.group("user"), m.group("key")))
    return entries


def write_entries(path: Path, entries):
    """Atomically rewrite the key file from a list of (username, key)."""
    lines = [
        "# Managed by scripts/manage_api_keys.py - do not hand-edit.\n",
        '# Format: "Bearer <key>" <username>;\n',
    ]
    for user, key in entries:
        lines.append(f'"Bearer {key}" {user};\n')
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    tmp.replace(path)


def cmd_add(args):
    entries = load_entries(args.file)
    if any(u == args.username for u, _ in entries) and not args.force:
        sys.exit(
            f"error: user '{args.username}' already has a key; "
            f"use 'rotate' or pass --force to replace it"
        )
    entries = [(u, k) for u, k in entries if u != args.username]
    new_key = "sk-" + secrets.token_urlsafe(32)
    entries.append((args.username, new_key))
    write_entries(args.file, entries)
    print(f"Added user '{args.username}'.")
    print(f"API key (save this now, it will not be shown again in full):\n  {new_key}")
    _maybe_reload(args)


def cmd_revoke(args):
    entries = load_entries(args.file)
    remaining = [(u, k) for u, k in entries if u != args.username]
    if len(remaining) == len(entries):
        sys.exit(f"error: no key found for user '{args.username}'")
    write_entries(args.file, remaining)
    print(f"Revoked key for user '{args.username}'.")
    _maybe_reload(args)


def cmd_rotate(args):
    entries = load_entries(args.file)
    if not any(u == args.username for u, _ in entries):
        sys.exit(f"error: no existing key for user '{args.username}' to rotate")
    args.force = True
    cmd_add(args)


def cmd_list(args):
    entries = load_entries(args.file)
    if not entries:
        print("No keys provisioned yet.")
        return
    for user, key in sorted(entries):
        shown = key if args.show_full else f"{key[:9]}...{key[-4:]}"
        print(f"{user:20s} {shown}")


def _maybe_reload(args):
    if not args.reload:
        print("Run 'docker compose exec nginx nginx -s reload' to apply this change.")
        return
    try:
        subprocess.run(
            ["docker", "compose", "exec", "nginx", "nginx", "-s", "reload"],
            check=True,
        )
        print("nginx reloaded.")
    except Exception as e:
        print(f"warning: automatic reload failed ({e}); reload manually.")


def _validate_username(args):
    if hasattr(args, "username") and not USERNAME_RE.match(args.username):
        sys.exit(
            f"error: invalid username {args.username!r} "
            f"(allowed: A-Za-z0-9_- , max 64 chars)"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=KEY_FILE)
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="Provision a new API key for a user")
    p_add.add_argument("username")
    p_add.add_argument("--force", action="store_true", help="Replace an existing key for this user")
    p_add.add_argument("--reload", action="store_true", help="Reload nginx automatically after writing")
    p_add.set_defaults(func=cmd_add)

    p_revoke = sub.add_parser("revoke", help="Remove a user's API key")
    p_revoke.add_argument("username")
    p_revoke.add_argument("--reload", action="store_true")
    p_revoke.set_defaults(func=cmd_revoke)

    p_rotate = sub.add_parser("rotate", help="Replace a user's existing key with a new one")
    p_rotate.add_argument("username")
    p_rotate.add_argument("--reload", action="store_true")
    p_rotate.set_defaults(func=cmd_rotate)

    p_list = sub.add_parser("list", help="List provisioned users (keys masked by default)")
    p_list.add_argument("--show-full", action="store_true")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args()
    _validate_username(args)
    args.func(args)


if __name__ == "__main__":
    main()
