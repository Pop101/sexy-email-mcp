"""One-time credential entry. Independent from the running MCP server."""
import argparse
import getpass
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from pydantic import EmailStr, TypeAdapter, ValidationError

from mail_transport import PROVIDERS, connect_imap, connect_smtp

FILE = Path(os.getenv("MAIL_ACCOUNTS_FILE", Path(__file__).resolve().parents[1] / ".secrets/accounts.json"))
ROOT = FILE.parent
EMAIL = TypeAdapter(EmailStr)


def setup(replace=False):
    if not sys.stdin.isatty():
        raise ValueError("Run from an interactive terminal")
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or FILE.is_symlink():
        raise ValueError("Refusing symlinked credential paths")
    os.chmod(ROOT, 0o700)
    if FILE.exists() and json.loads(FILE.read_text()).get("accounts") and not replace:
        raise ValueError("Credentials already configured; use --replace to rotate them")
    count = int(input("Number of mail accounts (1 or 2): ").strip())
    if count not in (1, 2):
        raise ValueError("Account count must be 1 or 2")
    rows = []
    for position in range(1, count + 1):
        name = input(f"Account {position} label (for example primary): ").strip()
        provider = input(f"Account {position} provider (runbox/hydroxide) [runbox]: ").strip().lower() or "runbox"
        if provider not in PROVIDERS:
            raise ValueError("Unknown mail provider")
        address = input(f"Account {position} email address: ").strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", name):
            raise ValueError("Invalid account label")
        if name in {row["name"] for row in rows}:
            raise ValueError("Account labels must be unique")
        try:
            EMAIL.validate_python(address)
        except ValidationError:
            raise ValueError("Invalid email address") from None
        username = None
        if provider == "hydroxide":
            print('First authenticate with XDG_CONFIG_HOME="$PWD/.secrets" .local/bin/hydroxide auth <username> '
                  "and keep its generated bridge password. Use the same XDG_CONFIG_HOME when serving.")
            username = input(f"Hydroxide login username (exactly as used for auth) [{address}]: ").strip() or address
            if any(char in username for char in "\r\n\0"):
                raise ValueError("Invalid login username")
        password = getpass.getpass("Hydroxide bridge password (not your Proton password): "
                                   if provider == "hydroxide" else "Runbox app password: ")
        confirmation = getpass.getpass("Repeat password: ")
        if not password or password != confirmation:
            raise ValueError("Missing or mismatched password; no changes made")
        row = {"name": name, "provider": provider, "address": address, "password": password, "send_as": []}
        if username is not None:
            row["username"] = username
        rows.append(row)
    fd, temporary = tempfile.mkstemp(dir=ROOT, prefix=".accounts-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as dest:
            json.dump({"accounts": rows}, dest, indent=2)
            dest.write("\n")
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(temporary, FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print("Saved login credentials privately (0600). No restart needed.")


def verify():
    rows = json.loads(FILE.read_text())["accounts"]
    if not rows:
        raise ValueError("Mail credentials have not been configured")
    if any(account.get("provider", "runbox") not in PROVIDERS for account in rows):
        raise ValueError("Unknown mail provider")
    success = True
    for account in rows:
        name = account["name"]
        username = account.get("username") or account["address"]
        hint = ("check Hydroxide is running, the login username, and the bridge password"
                if account.get("provider", "runbox") == "hydroxide" else "check login or app password")
        try:
            with connect_imap(account, timeout=12) as imap:
                imap.login(username, account["password"])
                status, _ = imap.list()
                if status != "OK":
                    raise ValueError("Folder list refused")
            print(f"{name}: IMAP OK")
        except Exception:
            success = False
            print(f"{name}: IMAP failed ({hint})")
        try:
            with connect_smtp(account, timeout=12) as smtp:
                smtp.login(username, account["password"])
                if smtp.noop()[0] != 250:
                    raise ValueError("SMTP check refused")
            print(f"{name}: SMTP OK")
        except Exception:
            success = False
            print(f"{name}: SMTP failed ({hint})")
    return success


def main():
    parser = argparse.ArgumentParser(description="Private Runbox and Hydroxide credential setup")
    parser.add_argument("--replace", action="store_true", help="Replace existing credentials")
    parser.add_argument("--verify", action="store_true", help="Test IMAP login and SMTP NOOP without sending")
    args = parser.parse_args()
    try:
        if args.verify:
            return 0 if verify() else 1
        setup(args.replace)
        return 0
    except Exception:
        print("Credential setup failed. Existing configuration preserved.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
