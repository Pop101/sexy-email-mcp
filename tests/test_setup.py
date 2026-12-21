"""Credential setup and read-only verification using synthetic accounts."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

from accounts import AccountConfiguration, ConnectionSecurity, Provider
from scripts import setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / ".secrets"
        self.file = self.root / "accounts.json"
        for name, value in (("ROOT", self.root), ("FILE", self.file)):
            self.enterContext(patch.object(setup, name, value))
        self.enterContext(patch.object(setup.sys.stdin, "isatty", return_value=True))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def write_accounts(self, rows):
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.file.write_text(json.dumps({"accounts": rows}))
        self.file.chmod(0o600)

    def test_mixed_setup_preserves_exact_login_and_private_credentials(self):
        replies = ["2", "primary", "", "primary@example.net", "",
                   "proton", "hydroxide", "alias@proton.me", "ExactProtonLogin", ""]
        with patch("builtins.input", side_effect=replies), patch.object(
            setup.getpass, "getpass",
            side_effect=["RUNBOX_TEST_PASSWORD"] * 2 + ["BRIDGE_TEST_PASSWORD"] * 2,
        ) as passwords:
            setup.setup()
        first, second = AccountConfiguration.model_validate_json(self.file.read_text()).accounts
        self.assertEqual(first.provider, Provider.RUNBOX)
        self.assertEqual(second.login, "ExactProtonLogin")
        self.assertEqual(second.smtp.security, ConnectionSecurity.PLAIN)
        self.assertIn("bridge password", passwords.call_args_list[2].args[0])
        self.assertNotIn(second.password, self.output.getvalue())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)

    def test_setup_accepts_explicit_endpoint_overrides(self):
        replies = ["1", "primary", "", "user@example.net", "y",
                   "imap.example.net", "1993", "tls", "smtp.example.net", "587", "starttls"]
        with patch("builtins.input", side_effect=replies), patch.object(
            setup.getpass, "getpass", return_value="SYNTHETIC_PASSWORD",
        ):
            setup.setup()
        account = AccountConfiguration.model_validate_json(self.file.read_text()).accounts[0]
        self.assertEqual(account.imap.host, "imap.example.net")
        self.assertEqual(account.imap.port, 1993)
        self.assertEqual(account.smtp.security, ConnectionSecurity.STARTTLS)

    def test_failed_rotation_preserves_existing_file(self):
        self.write_accounts([{"name": "old", "address": "user@example.net", "password": "OLD_TEST_PASSWORD"}])
        original = self.file.read_bytes()
        with patch("builtins.input", side_effect=["1", "proton", "hydroxide", "user@proton.me", "", ""]), patch.object(
            setup.getpass, "getpass", side_effect=["NEW_TEST_PASSWORD", "MISMATCHED_TEST_PASSWORD"],
        ), self.assertRaisesRegex(ValueError, "mismatched"):
            setup.setup(replace=True)
        self.assertEqual(self.file.read_bytes(), original)

    def test_verification_reuses_gateway_contexts_with_validated_accounts(self):
        rows = [{"name": "legacy", "address": "user@example.net", "password": "RUNBOX_TEST_PASSWORD"},
                {"name": "proton", "provider": "hydroxide", "address": "alias@proton.me",
                 "username": "ExactProtonLogin", "password": "BRIDGE_TEST_PASSWORD",
                 "smtp": {"host": "bridge.example.net", "port": 1465, "security": "tls"}}]
        self.write_accounts(rows)
        accounts = AccountConfiguration.model_validate({"accounts": rows}).accounts
        with patch("mail_gateway._imap") as imap, patch("mail_gateway._smtp") as smtp:
            imap.return_value.__enter__.return_value.list.return_value = ("OK", [])
            smtp.return_value.__enter__.return_value.noop.return_value = (250, b"OK")
            self.assertTrue(setup.verify())
        self.assertEqual(imap.call_args_list, [call(row, folder=None, timeout=12) for row in accounts])
        self.assertEqual(smtp.call_args_list, [call(row, timeout=12) for row in accounts])
        smtp.return_value.__enter__.return_value.send_message.assert_not_called()
        smtp.return_value.__enter__.return_value.sendmail.assert_not_called()

    def test_cli_returns_failure_when_either_protocol_check_fails(self):
        self.write_accounts([{"name": "proton", "provider": "hydroxide", "address": "user@proton.me",
                              "password": "BRIDGE_TEST_PASSWORD"}])
        for failing in ("imap", "smtp"):
            with self.subTest(failing=failing), patch("mail_gateway._imap") as imap, patch("mail_gateway._smtp") as smtp:
                imap.return_value.__enter__.return_value.list.return_value = ("NO" if failing == "imap" else "OK", [])
                smtp.return_value.__enter__.return_value.noop.return_value = (500 if failing == "smtp" else 250, b"test")
                with patch.object(setup.sys, "argv", ["setup.py", "--verify"]):
                    self.assertEqual(setup.main(), 1)
        self.assertIn("bridge password", self.output.getvalue())

    def test_verification_refuses_publicly_readable_configuration(self):
        self.write_accounts([{"name": "primary", "address": "user@example.net", "password": "SYNTHETIC_PASSWORD"}])
        self.file.chmod(0o644)
        with patch("mail_gateway._imap") as imap, patch("mail_gateway._smtp") as smtp:
            with self.assertRaisesRegex(ValueError, "private"):
                setup.verify()
        imap.assert_not_called()
        smtp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
