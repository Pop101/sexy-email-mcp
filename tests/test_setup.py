"""Credential setup and verification with synthetic accounts and no mailbox access."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch

from scripts import setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / ".secrets"
        self.file = self.root / "accounts.json"
        for name, value in (("ROOT", self.root), ("FILE", self.file)):
            mocked = patch.object(setup, name, value)
            mocked.start()
            self.addCleanup(mocked.stop)
        terminal = patch.object(setup.sys.stdin, "isatty", return_value=True)
        terminal.start()
        self.addCleanup(terminal.stop)
        self.output = io.StringIO()
        redirect = contextlib.redirect_stdout(self.output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def write_accounts(self, rows):
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.file.write_text(json.dumps({"accounts": rows}))
        self.file.chmod(0o600)

    def test_mixed_setup_preserves_exact_bridge_username_and_private_permissions(self):
        replies = ["2", "primary", "", "primary@example.net",
                   "proton", "hydroxide", "alias@proton.me", "ExactProtonLogin"]
        with patch("builtins.input", side_effect=replies), patch.object(
            setup.getpass, "getpass",
            side_effect=["RUNBOX_TEST_PASSWORD", "RUNBOX_TEST_PASSWORD",
                         "BRIDGE_TEST_PASSWORD", "BRIDGE_TEST_PASSWORD"],
        ) as passwords:
            setup.setup()

        first, second = json.loads(self.file.read_text())["accounts"]
        self.assertEqual(first["provider"], "runbox")
        self.assertNotIn("username", first)
        self.assertEqual(second, {"name": "proton", "provider": "hydroxide",
                                  "address": "alias@proton.me", "username": "ExactProtonLogin",
                                  "password": "BRIDGE_TEST_PASSWORD", "send_as": []})
        self.assertIn("bridge password", passwords.call_args_list[2].args[0])
        self.assertIn("not your Proton password", passwords.call_args_list[2].args[0])
        self.assertNotIn("BRIDGE_TEST_PASSWORD", self.output.getvalue())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(self.root.iterdir()), [self.file])

    def test_hydroxide_username_defaults_to_entered_address(self):
        with patch("builtins.input", side_effect=["1", "proton", "hydroxide", "user@proton.me", ""]), patch.object(
            setup.getpass, "getpass", side_effect=["BRIDGE_TEST_PASSWORD", "BRIDGE_TEST_PASSWORD"],
        ):
            setup.setup()
        self.assertEqual(json.loads(self.file.read_text())["accounts"][0]["username"], "user@proton.me")

    def test_failed_rotation_leaves_existing_credentials_intact(self):
        self.write_accounts([{"name": "existing", "address": "user@example.net", "password": "OLD_TEST_PASSWORD"}])
        original = self.file.read_bytes()
        with patch("builtins.input", side_effect=["1", "proton", "hydroxide", "user@proton.me", ""]), patch.object(
            setup.getpass, "getpass", side_effect=["NEW_TEST_PASSWORD", "MISMATCHED_TEST_PASSWORD"],
        ), self.assertRaisesRegex(ValueError, "mismatched"):
            setup.setup(replace=True)
        self.assertEqual(self.file.read_bytes(), original)

    def test_verification_uses_mixed_provider_logins_without_sending(self):
        rows = [{"name": "legacy", "address": "user@example.net", "password": "RUNBOX_TEST_PASSWORD"},
                {"name": "proton", "provider": "hydroxide", "address": "alias@proton.me",
                 "username": "ExactProtonLogin", "password": "BRIDGE_TEST_PASSWORD"}]
        self.write_accounts(rows)
        imaps = [MagicMock(), MagicMock()]
        smtps = [MagicMock(), MagicMock()]
        for imap, smtp in zip(imaps, smtps):
            imap.__enter__.return_value = imap
            imap.list.return_value = ("OK", [])
            smtp.__enter__.return_value = smtp
            smtp.noop.return_value = (250, b"OK")
        with patch.object(setup, "connect_imap", side_effect=imaps) as connect_imap, patch.object(
            setup, "connect_smtp", side_effect=smtps,
        ) as connect_smtp:
            self.assertTrue(setup.verify())
        expected = [call(row, timeout=12) for row in rows]
        self.assertEqual(connect_imap.call_args_list, expected)
        self.assertEqual(connect_smtp.call_args_list, expected)
        for client in (imaps[0], smtps[0]):
            client.login.assert_called_once_with("user@example.net", "RUNBOX_TEST_PASSWORD")
        for client in (imaps[1], smtps[1]):
            client.login.assert_called_once_with("ExactProtonLogin", "BRIDGE_TEST_PASSWORD")
        for smtp in smtps:
            smtp.send_message.assert_not_called()
            smtp.sendmail.assert_not_called()

    def test_cli_reports_failed_verification_with_nonzero_exit(self):
        self.write_accounts([{"name": "proton", "provider": "hydroxide", "address": "user@proton.me",
                              "password": "BRIDGE_TEST_PASSWORD"}])
        imap = MagicMock()
        smtp = MagicMock()
        imap.__enter__.return_value = imap
        smtp.__enter__.return_value = smtp
        for failing in ("imap", "smtp"):
            with self.subTest(failing=failing):
                imap.list.return_value = ("NO" if failing == "imap" else "OK", [])
                smtp.noop.return_value = (500 if failing == "smtp" else 250, b"test")
                with patch.object(setup, "connect_imap", return_value=imap), patch.object(
                    setup, "connect_smtp", return_value=smtp,
                ), patch.object(setup.sys, "argv", ["setup.py", "--verify"]):
                    self.assertEqual(setup.main(), 1)
        self.assertIn("bridge password", self.output.getvalue())
        self.assertNotIn("BRIDGE_TEST_PASSWORD", self.output.getvalue())

    def test_unknown_provider_is_rejected_before_connecting(self):
        self.write_accounts([{"name": "bad", "provider": "hydroixde", "address": "user@proton.me",
                              "password": "BRIDGE_TEST_PASSWORD"}])
        with patch.object(setup, "connect_imap") as imap, patch.object(setup, "connect_smtp") as smtp:
            with self.assertRaisesRegex(ValueError, "Unknown mail provider"):
                setup.verify()
        imap.assert_not_called()
        smtp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
