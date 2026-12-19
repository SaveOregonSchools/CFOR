"""Operator-only registration. No registration credentials in the web process."""
import argparse
import getpass
import sys
import warnings

from . import APP_ID, MOUNT


def register_with_usermgr(origin, one_time_token):
    from usermgr_client import register_app

    return register_app(origin, APP_ID, "CFOR", MOUNT + "/", one_time_token)


def main():
    parser = argparse.ArgumentParser(description="Submit CFOR for UserMgr approval.")
    parser.add_argument("--origin", required=True, help="Trusted UserMgr HTTPS origin")
    args = parser.parse_args()
    try:
        from usermgr_client import RegistrationError
    except (ImportError, SyntaxError):
        parser.error("Install the UserMgr integration client.")
    try:
        if sys.stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("One-time UserMgr registration token: ")
        else:
            token = sys.stdin.readline(256).rstrip("\r\n")
        register_with_usermgr(args.origin, token)
    except RegistrationError as exc:
        parser.error(str(exc))
    except (getpass.GetPassWarning, EOFError, OSError):
        parser.error("Cannot read the token privately. Use a terminal or pipe it through stdin.")
    print("CFOR registration submitted. Review and approve it in UserMgr.")


if __name__ == "__main__":
    main()
