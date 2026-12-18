"""Manage CFOR accounts from a private terminal. Use CFOR_AUTH_DIR to choose a store."""
import argparse
import getpass
import sqlite3
import sys
import warnings

from dotenv import load_dotenv

from . import PROJECT_ROOT, configured_store, is_configured
from .store import AccountError, normalize


def _prompt():
    if not sys.stdin.isatty():
        raise AccountError("Run this operation privately from a terminal.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass("New passphrase (15–256 characters): ")
        if password != getpass.getpass("Repeat passphrase: "):
            raise AccountError("Passphrases did not match.")
    return password


def _status(store):
    if not store.path.exists():
        print("No account database found. Use init or point CFOR_AUTH_DIR at an existing store.")
        return
    with store.connect() as db:
        shared = db.execute("SELECT 1 FROM memberships WHERE app<>? LIMIT 1", (store.app,)).fetchone()
    print("Shared account directory." if shared else "CFOR-only account directory.")
    if is_configured(store):
        print("CFOR has an active administrator.")
    else:
        print("CFOR needs an administrator. Use grant for an existing identity or init for a new one.")


def main(argv=None):
    load_dotenv(PROJECT_ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__, prog="python -m cfor.access")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Check CFOR enrollment without listing identities")
    commands.add_parser("init", help="Create the first CFOR Admin").add_argument("username")
    commands.add_parser("recover", help="Change a CFOR member's password across linked apps").add_argument("username")
    grant = commands.add_parser("grant", help="Enroll an existing identity in CFOR")
    grant.add_argument("username")
    grant.add_argument("role", choices=("Admin", "User"))
    commands.add_parser("backup", help="Copy the entire store into a fresh directory").add_argument("directory")
    commands.add_parser("restore", help="Restore a snapshot into a fresh CFOR_AUTH_DIR").add_argument("directory")
    args = parser.parse_args(argv)
    try:
        store = configured_store()
        if args.command == "status":
            return _status(store)
        if args.command == "init":
            if is_configured(store):
                raise AccountError("This application already has accounts.")
            store.initialize(normalize(args.username), _prompt())
        elif args.command == "recover":
            print("Changing the password signs the person out of every linked application.")
            store.recover(normalize(args.username), _prompt())
        elif args.command == "grant":
            store.grant(args.username, args.role)
        elif args.command == "backup":
            store.snapshot(configured_store(args.directory))
        elif args.command == "restore":
            configured_store(args.directory).snapshot(store)
    except AccountError as exc:
        parser.error(str(exc))
    except (EOFError, getpass.GetPassWarning):
        parser.error("A private terminal is required. No password was saved.")
    except (OSError, sqlite3.Error):
        parser.error("Check directory permissions and store integrity. Backups and restores need a fresh destination.")
    print("Account operation complete.")


if __name__ == "__main__":
    main()
