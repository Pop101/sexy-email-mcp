"""Provider compatibility checks using synthetic accounts and mocked connections."""
import ssl
import unittest
from unittest.mock import MagicMock, patch

import mail_gateway as server
import mail_transport as transport


RUNBOX = {"name": "legacy", "address": "legacy@example.net", "password": "FAKE_RUNBOX_PASSWORD", "send_as": []}
PROTON = {"name": "proton", "provider": "hydroxide", "address": "alias@example.net",
          "username": "ProtonUser", "password": "FAKE_BRIDGE_PASSWORD", "send_as": []}


class TransportTests(unittest.TestCase):
    def test_existing_accounts_keep_verified_runbox_tls(self):
        with patch.object(transport.imaplib, "IMAP4_SSL") as imap, \
                patch.object(transport.smtplib, "SMTP_SSL") as smtp:
            transport.connect_imap(RUNBOX, 12)
            transport.connect_smtp(RUNBOX, 20)
        self.assertEqual(imap.call_args.args, ("mail.runbox.com", 993))
        self.assertEqual(smtp.call_args.args, ("mail.runbox.com", 465))
        for connection, key, timeout in ((imap, "ssl_context", 12), (smtp, "context", 20)):
            context = connection.call_args.kwargs[key]
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertEqual(connection.call_args.kwargs["timeout"], timeout)

    def test_hydroxide_uses_only_default_loopback_listeners(self):
        with patch.object(transport.imaplib, "IMAP4") as imap, \
                patch.object(transport.smtplib, "SMTP") as smtp, \
                patch.object(transport.imaplib, "IMAP4_SSL") as imap_ssl, \
                patch.object(transport.smtplib, "SMTP_SSL") as smtp_ssl:
            transport.connect_imap(PROTON, 12)
            transport.connect_smtp(PROTON, 20)
        imap.assert_called_once_with("127.0.0.1", 1143, timeout=12)
        smtp.assert_called_once_with("127.0.0.1", 1025, timeout=20)
        imap_ssl.assert_not_called()
        smtp_ssl.assert_not_called()

    def test_unknown_provider_cannot_fall_back_to_another_provider(self):
        with patch.object(transport.imaplib, "IMAP4_SSL") as imap, \
                patch.object(transport.smtplib, "SMTP_SSL") as smtp:
            for connect in (transport.connect_imap, transport.connect_smtp):
                with self.assertRaisesRegex(ValueError, "Unknown mail provider"):
                    connect({**PROTON, "provider": "typo"}, 12)
        imap.assert_not_called()
        smtp.assert_not_called()

    def test_configuration_accepts_mixed_accounts_and_rejects_invalid_logins(self):
        config = server.AccountConfiguration(accounts=[RUNBOX, PROTON])
        self.assertEqual(config.accounts[0].provider, "runbox")
        self.assertEqual(config.accounts[1].username, "ProtonUser")
        for invalid in ({"provider": "typo"}, {"username": ""}, {"username": "user\r\nother"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                server.AccountRecord(**{**PROTON, **invalid})


class ProviderGatewayTests(unittest.TestCase):
    def setUp(self):
        server.DRAFTS.clear()
        self.accounts = {"legacy": RUNBOX, "proton": PROTON}
        for name, value in (("_config", self.accounts), ("_signatures", {})):
            mock = patch.object(server, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def draft(self, account="proton"):
        return server.prepare_email(account, ["recipient@example.org"], "Test", "Synthetic message")

    def test_discovery_reports_provider_without_exposing_login_or_password(self):
        accounts = {row["name"]: row for row in server.list_accounts()["accounts"]}
        self.assertEqual(accounts["legacy"]["provider"], "runbox")
        self.assertEqual(accounts["proton"]["provider"], "hydroxide")
        self.assertNotIn("username", accounts["proton"])
        self.assertNotIn("password", accounts["proton"])

    def test_imap_uses_exact_bridge_username_and_readonly_selection(self):
        conn = MagicMock()
        conn.select.return_value = ("OK", [b"0"])
        with patch.object(server, "connect_imap", return_value=conn):
            with server._imap("proton"):
                pass
        conn.login.assert_called_once_with("ProtonUser", "FAKE_BRIDGE_PASSWORD")
        conn.select.assert_called_once_with('"INBOX"', readonly=True)
        conn.logout.assert_called_once()

    def test_failed_imap_login_closes_connection(self):
        conn = MagicMock()
        conn.login.side_effect = server.imaplib.IMAP4.error("login rejected")
        with patch.object(server, "connect_imap", return_value=conn):
            with self.assertRaises(server.imaplib.IMAP4.error), server._imap("proton"):
                self.fail("A rejected login must not yield a connection")
        conn.logout.assert_called_once()

    def test_hydroxide_send_keeps_approval_and_one_attempt_without_sent_append(self):
        draft = self.draft()
        smtp = MagicMock()
        smtp.send_message.return_value = {}
        with patch.object(server, "connect_smtp", return_value=smtp) as connect, \
                patch.object(server, "_imap") as imap:
            with self.assertRaisesRegex(Exception, "Explicit user approval"):
                server.send_draft("proton", draft["draft_id"])
            connect.assert_not_called()
            result = server.send_draft("proton", draft["draft_id"], approved=True)
            repeated = server.send_draft("proton", draft["draft_id"], approved=True)
        self.assertEqual(result["status"], "sent")
        self.assertTrue(result["saved_to_sent"])
        self.assertEqual(repeated["status"], "already_attempted")
        smtp.login.assert_called_once_with("ProtonUser", "FAKE_BRIDGE_PASSWORD")
        smtp.send_message.assert_called_once()
        self.assertEqual(smtp.send_message.call_args.kwargs["from_addr"], "alias@example.net")
        smtp.quit.assert_called_once()
        smtp.close.assert_called_once()
        imap.assert_not_called()

    def test_runbox_still_appends_sent_copy_and_defaults_username_to_address(self):
        draft = self.draft("legacy")
        smtp = MagicMock()
        smtp.send_message.return_value = {}
        with patch.object(server, "connect_smtp", return_value=smtp), patch.object(server, "_imap") as imap:
            conn = imap.return_value.__enter__.return_value
            conn.list.return_value = ("OK", [b'(\\Sent) "/" "Sent Items"'])
            conn.append.return_value = ("OK", [])
            result = server.send_draft("legacy", draft["draft_id"], approved=True)
        smtp.login.assert_called_once_with("legacy@example.net", "FAKE_RUNBOX_PASSWORD")
        self.assertEqual(conn.append.call_args.args[0], '"Sent Items"')
        self.assertTrue(result["saved_to_sent"])

    def test_changing_provider_or_login_invalidates_prepared_draft(self):
        for change in ({"provider": "runbox"}, {"username": "DifferentUser"}):
            with self.subTest(change=change):
                draft = self.draft()
                with patch.object(server, "_config", return_value={"proton": {**PROTON, **change}}), \
                        patch.object(server, "connect_smtp") as connect:
                    with self.assertRaisesRegex(Exception, "Account or sender permission changed"):
                        server.send_draft("proton", draft["draft_id"], approved=True)
                connect.assert_not_called()

    def test_failed_bridge_login_does_not_send_or_retry(self):
        draft = self.draft()
        smtp = MagicMock()
        smtp.login.side_effect = server.smtplib.SMTPAuthenticationError(535, b"Login rejected")
        with patch.object(server, "connect_smtp", return_value=smtp):
            result = server.send_draft("proton", draft["draft_id"], approved=True)
            repeated = server.send_draft("proton", draft["draft_id"], approved=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(repeated["status"], "already_attempted")
        smtp.send_message.assert_not_called()
        smtp.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
