"""One-time credential entry. Independent from the running MCP server."""
import argparse
import getpass
import json
import os
import sys
import tempfile
from pathlib import Path

from accounts import AccountConfiguration, AccountRecord, ConnectionSecurity, MailEndpoint, Provider, PROVIDER_PRESETS

FILE = Path(os.getenv("MAIL_ACCOUNTS_FILE", Path(__file__).resolve().parents[1] / ".secrets/accounts.json"))
ROOT = FILE.parent


def endpoint_settings(protocol: str, default: MailEndpoint) -> MailEndpoint:
    host = input(f"{protocol} host [{default.host}]: ").strip() or default.host
    port = int(input(f"{protocol} port [{default.port}]: ").strip() or default.port)
    choices = "/".join(security.value for security in ConnectionSecurity)
    security = input(f"{protocol} security ({choices}) [{default.security.value}]: ").strip().lower() or default.security
    return MailEndpoint(host=host, port=port, security=security)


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
        choices = "/".join(provider.value for provider in Provider)
        provider = Provider(input(f"Account {position} provider ({choices}) [{Provider.RUNBOX.value}]: ")
                            .strip().lower() or Provider.RUNBOX)
        address = input(f"Account {position} email address: ").strip()
        username = None
        if provider == Provider.HYDROXIDE:
            print("Run Hydroxide separately and use its generated bridge password here.")
            username = input(f"Hydroxide login username (exactly as used for auth) [{address}]: ").strip() or address
        endpoints = PROVIDER_PRESETS[provider]
        for protocol, endpoint in endpoints.items():
            print(f"{protocol.upper()}: {endpoint.host}:{endpoint.port} ({endpoint.security.value})")
        customize = input("Customize endpoints? [y/N]: ").strip().lower()
        if customize in {"y", "yes"}:
            endpoints = {protocol: endpoint_settings(protocol.upper(), endpoint)
                         for protocol, endpoint in endpoints.items()}
        elif customize not in {"", "n", "no"}:
            raise ValueError("Enter yes or no")
        password = getpass.getpass("Hydroxide bridge password (not your Proton password): "
                                   if provider == Provider.HYDROXIDE else "Runbox app password: ")
        confirmation = getpass.getpass("Repeat password: ")
        if not password or password != confirmation:
            raise ValueError("Missing or mismatched password; no changes made")
        rows.append(AccountRecord(name=name, provider=provider, address=address, username=username,
                                  password=password, **endpoints))
    configuration = AccountConfiguration(accounts=rows)
    fd, temporary = tempfile.mkstemp(dir=ROOT, prefix=".accounts-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as dest:
            json.dump(configuration.model_dump(mode="json", exclude_none=True), dest, indent=2)
            dest.write("\n")
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(temporary, FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print("Saved login credentials privately (0600). No restart needed.")


def verify():
    if FILE.is_symlink() or FILE.stat().st_mode & 0o077:
        raise ValueError("Credential file must be private (chmod 600)")
    accounts = AccountConfiguration.model_validate_json(FILE.read_text()).accounts
    if not accounts:
        raise ValueError("Mail credentials have not been configured")
    from mail_gateway import _imap, _smtp

    success = True
    for account in accounts:
        hint = ("check Hydroxide is running, the login username, and the bridge password"
                if account.provider == Provider.HYDROXIDE else "check login or app password")
        try:
            with _imap(account, folder=None, timeout=12) as imap:
                status, _ = imap.list()
                if status != "OK":
                    raise ValueError("Folder list refused")
            print(f"{account.name}: IMAP OK")
        except Exception:
            success = False
            print(f"{account.name}: IMAP failed ({hint})")
        try:
            with _smtp(account, timeout=12) as smtp:
                if smtp.noop()[0] != 250:
                    raise ValueError("SMTP check refused")
            print(f"{account.name}: SMTP OK")
        except Exception:
            success = False
            print(f"{account.name}: SMTP failed ({hint})")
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
