"""Connection security and approved delivery with synthetic account records."""
from imaplib import IMAP4
from smtplib import SMTPAuthenticationError, SMTPNotSupportedError, SMTPServerDisconnected
import ssl
import unittest
from unittest.mock import MagicMock, patch

import mail_gateway as server
from accounts import AccountRecord, ConnectionSecurity, MailEndpoint, Provider


RUNBOX = AccountRecord(name="legacy", address="legacy@example.net",
                       password="FAKE_RUNBOX_PASSWORD", send_as=[])
PROTON = AccountRecord(name="proton", provider=Provider.HYDROXIDE, address="alias@example.net",
                       username="ProtonUser", password="FAKE_BRIDGE_PASSWORD", send_as=[])


class ConnectionTests(unittest.TestCase):
    def test_runbox_defaults_preserve_verified_implicit_tls(self):
        with patch.object(server.imaplib, "IMAP4_SSL") as imap, \
                patch.object(server.smtplib, "SMTP_SSL") as smtp, \
                patch.object(server.imaplib, "IMAP4") as plain_imap, \
                patch.object(server.smtplib, "SMTP") as plain_smtp:
            imap.return_value.select.return_value = ("OK", [b"0"])
            with server._imap(RUNBOX, timeout=12):
                pass
            with server._smtp(RUNBOX, timeout=20):
                pass
        self.assertEqual(imap.call_args.args, ("mail.runbox.com", 993))
        self.assertEqual(smtp.call_args.args, ("mail.runbox.com", 465))
        for connection, key, timeout in ((imap, "ssl_context", 12), (smtp, "context", 20)):
            context = connection.call_args.kwargs[key]
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertEqual(connection.call_args.kwargs["timeout"], timeout)
            connection.return_value.login.assert_called_once_with(RUNBOX.address, RUNBOX.password)
        plain_imap.assert_not_called()
        plain_smtp.assert_not_called()

    def test_endpoint_overrides_apply_to_both_providers(self):
        for original in (RUNBOX, PROTON):
            with self.subTest(provider=original.provider):
                account = original.model_copy(update={
                    "imap": MailEndpoint(host="imap.proxy.example.net", port=2993, security=ConnectionSecurity.TLS),
                    "smtp": MailEndpoint(host="smtp.proxy.example.net", port=2465, security=ConnectionSecurity.TLS),
                })
                with patch.object(server.imaplib, "IMAP4_SSL") as imap, \
                        patch.object(server.smtplib, "SMTP_SSL") as smtp, \
                        patch.object(server.imaplib, "IMAP4") as plain_imap, \
                        patch.object(server.smtplib, "SMTP") as plain_smtp:
                    imap.return_value.select.return_value = ("OK", [b"0"])
                    with server._imap(account, timeout=7):
                        pass
                    with server._smtp(account, timeout=9):
                        pass
                self.assertEqual(imap.call_args.args, ("imap.proxy.example.net", 2993))
                self.assertEqual(smtp.call_args.args, ("smtp.proxy.example.net", 2465))
                imap.return_value.login.assert_called_once_with(account.login, account.password)
                smtp.return_value.login.assert_called_once_with(account.login, account.password)
                plain_imap.assert_not_called()
                plain_smtp.assert_not_called()

    def test_hydroxide_defaults_use_loopback_and_exact_login(self):
        with patch.object(server.imaplib, "IMAP4") as imap, \
                patch.object(server.smtplib, "SMTP") as smtp, \
                patch.object(server.imaplib, "IMAP4_SSL") as imap_ssl, \
                patch.object(server.smtplib, "SMTP_SSL") as smtp_ssl:
            imap.return_value.select.return_value = ("OK", [b"0"])
            with server._imap(PROTON, timeout=12):
                pass
            with server._smtp(PROTON, timeout=20):
                pass
        imap.assert_called_once_with("127.0.0.1", 1143, timeout=12)
        smtp.assert_called_once_with("127.0.0.1", 1025, timeout=20)
        for connection in (imap, smtp):
            connection.return_value.login.assert_called_once_with("ProtonUser", "FAKE_BRIDGE_PASSWORD")
            connection.return_value.starttls.assert_not_called()
        imap.return_value.select.assert_called_once_with('"INBOX"', readonly=True)
        imap.return_value.logout.assert_called_once()
        smtp.return_value.quit.assert_called_once()
        smtp.return_value.close.assert_called_once()
        imap_ssl.assert_not_called()
        smtp_ssl.assert_not_called()

    def test_imap_starttls_verifies_peer_before_login_and_selection(self):
        account = PROTON.model_copy(update={
            "imap": MailEndpoint(host="imap.example.net", port=143, security=ConnectionSecurity.STARTTLS),
        })
        conn = MagicMock()
        conn.select.return_value = ("OK", [b"0"])
        conn.starttls.return_value = ("OK", [])
        with patch.object(server.imaplib, "IMAP4", return_value=conn) as imap, \
                patch.object(server.imaplib, "IMAP4_SSL") as imap_ssl:
            with server._imap(account, timeout=8) as connected:
                self.assertIs(connected, conn)
        imap.assert_called_once_with("imap.example.net", 143, timeout=8)
        context = conn.starttls.call_args.kwargs["ssl_context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        operations = [call[0] for call in conn.method_calls]
        self.assertLess(operations.index("starttls"), operations.index("login"))
        self.assertLess(operations.index("login"), operations.index("select"))
        conn.login.assert_called_once_with("ProtonUser", "FAKE_BRIDGE_PASSWORD")
        imap_ssl.assert_not_called()

    def test_smtp_starttls_verifies_peer_before_login(self):
        account = PROTON.model_copy(update={
            "smtp": MailEndpoint(host="smtp.example.net", port=587, security=ConnectionSecurity.STARTTLS),
        })
        conn = MagicMock()
        conn.ehlo.return_value = (250, b"STARTTLS")
        conn.starttls.return_value = (220, b"Ready for TLS")
        with patch.object(server.smtplib, "SMTP", return_value=conn) as smtp, \
                patch.object(server.smtplib, "SMTP_SSL") as smtp_ssl:
            with server._smtp(account, timeout=8) as connected:
                self.assertIs(connected, conn)
        smtp.assert_called_once_with("smtp.example.net", 587, timeout=8)
        context = conn.starttls.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        operations = [call[0] for call in conn.method_calls]
        self.assertLess(operations.index("starttls"), operations.index("login"))
        conn.login.assert_called_once_with("ProtonUser", "FAKE_BRIDGE_PASSWORD")
        smtp_ssl.assert_not_called()

    def test_imap_starttls_failure_never_logs_in_or_downgrades(self):
        account = PROTON.model_copy(update={
            "imap": MailEndpoint(host="imap.example.net", port=143, security=ConnectionSecurity.STARTTLS),
        })
        for error in (ssl.SSLError("Handshake failed"), IMAP4.error("STARTTLS unsupported")):
            with self.subTest(error=type(error).__name__):
                conn = MagicMock()
                conn.starttls.side_effect = error
                with patch.object(server.imaplib, "IMAP4", return_value=conn) as imap, \
                        patch.object(server.imaplib, "IMAP4_SSL") as imap_ssl:
                    with self.assertRaises(type(error)), server._imap(account):
                        self.fail("A failed handshake must not yield a connection")
                imap.assert_called_once()
                imap_ssl.assert_not_called()
                conn.login.assert_not_called()
                conn.select.assert_not_called()
                conn.logout.assert_called_once()

    def test_smtp_starttls_failure_never_logs_in_or_downgrades(self):
        account = PROTON.model_copy(update={
            "smtp": MailEndpoint(host="smtp.example.net", port=587, security=ConnectionSecurity.STARTTLS),
        })
        for error in (ssl.SSLError("Handshake failed"), SMTPNotSupportedError("STARTTLS unsupported")):
            with self.subTest(error=type(error).__name__):
                conn = MagicMock()
                conn.ehlo.return_value = (250, b"SMTP ready")
                conn.starttls.side_effect = error
                with patch.object(server.smtplib, "SMTP", return_value=conn) as smtp, \
                        patch.object(server.smtplib, "SMTP_SSL") as smtp_ssl:
                    with self.assertRaises(type(error)), server._smtp(account):
                        self.fail("A failed handshake must not yield a connection")
                smtp.assert_called_once()
                smtp_ssl.assert_not_called()
                conn.login.assert_not_called()
                conn.close.assert_called_once()

    def test_implicit_tls_failure_never_falls_back_to_plain(self):
        for context, library, encrypted_name, plain_name in (
            (server._imap, server.imaplib, "IMAP4_SSL", "IMAP4"),
            (server._smtp, server.smtplib, "SMTP_SSL", "SMTP"),
        ):
            with self.subTest(protocol=plain_name):
                with patch.object(library, encrypted_name, side_effect=ssl.SSLError("Untrusted certificate")), \
                        patch.object(library, plain_name) as plain:
                    with self.assertRaises(ssl.SSLError), context(RUNBOX):
                        self.fail("An untrusted peer must not yield a connection")
                plain.assert_not_called()

    def test_imap_auth_failure_closes_socket_even_if_logout_fails(self):
        conn = MagicMock()
        conn.login.side_effect = IMAP4.error("Login rejected")
        conn.logout.side_effect = IMAP4.abort("Connection closed")
        with patch.object(server.imaplib, "IMAP4", return_value=conn):
            with self.assertRaisesRegex(IMAP4.error, "Login rejected"), server._imap(PROTON):
                self.fail("A rejected login must not yield a connection")
        conn.select.assert_not_called()
        conn.logout.assert_called_once()
        conn.shutdown.assert_called_once()

    def test_smtp_auth_failure_closes_socket_even_if_quit_fails(self):
        conn = MagicMock()
        conn.login.side_effect = SMTPAuthenticationError(535, b"Login rejected")
        conn.quit.side_effect = SMTPServerDisconnected("Connection closed")
        with patch.object(server.smtplib, "SMTP", return_value=conn):
            with self.assertRaises(SMTPAuthenticationError), server._smtp(PROTON):
                self.fail("A rejected login must not yield a connection")
        conn.send_message.assert_not_called()
        conn.quit.assert_called_once()
        conn.close.assert_called_once()


class ProviderSendTests(unittest.TestCase):
    def setUp(self):
        server.DRAFTS.clear()
        self.accounts = {"legacy": RUNBOX, "proton": PROTON}
        for name, value in (("_config", self.accounts), ("_signatures", {})):
            mocked = patch.object(server, name, return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)

    def draft(self, account="proton"):
        return server.prepare_email(account, ["recipient@example.org"], "Test", "Synthetic message")

    def test_discovery_reports_provider_without_login_or_password(self):
        accounts = {row["name"]: row for row in server.list_accounts()["accounts"]}
        self.assertEqual(accounts["legacy"]["provider"], "runbox")
        self.assertEqual(accounts["proton"]["provider"], "hydroxide")
        self.assertNotIn("username", accounts["proton"])
        self.assertNotIn("password", accounts["proton"])

    def test_hydroxide_send_requires_approval_and_never_appends_or_repeats(self):
        draft = self.draft()
        smtp = MagicMock()
        smtp.send_message.return_value = {}
        with patch.object(server.smtplib, "SMTP", return_value=smtp) as connect, \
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

    def test_runbox_appends_a_sent_copy_after_smtp_submission(self):
        draft = self.draft("legacy")
        smtp = MagicMock()
        smtp.send_message.return_value = {}
        with patch.object(server.smtplib, "SMTP_SSL", return_value=smtp), \
                patch.object(server, "_imap") as imap:
            conn = imap.return_value.__enter__.return_value
            conn.list.return_value = ("OK", [b'(\\Sent) "/" "Sent Items"'])
            conn.append.return_value = ("OK", [])
            result = server.send_draft("legacy", draft["draft_id"], approved=True)
        self.assertEqual(result["status"], "sent")
        smtp.login.assert_called_once_with("legacy@example.net", "FAKE_RUNBOX_PASSWORD")
        self.assertEqual(conn.append.call_args.args[0], '"Sent Items"')
        self.assertTrue(result["saved_to_sent"])

    def test_connection_identity_changes_invalidate_approved_drafts(self):
        changes = {
            "provider": {"provider": Provider.RUNBOX},
            "login": {"username": "DifferentUser"},
            "imap_host": {"imap": PROTON.imap.model_copy(update={"host": "other.example.net"})},
            "imap_port": {"imap": PROTON.imap.model_copy(update={"port": 21143})},
            "imap_security": {"imap": PROTON.imap.model_copy(update={"security": ConnectionSecurity.TLS})},
            "smtp_host": {"smtp": PROTON.smtp.model_copy(update={"host": "other.example.net"})},
            "smtp_port": {"smtp": PROTON.smtp.model_copy(update={"port": 21025})},
            "smtp_security": {"smtp": PROTON.smtp.model_copy(update={"security": ConnectionSecurity.TLS})},
        }
        for field, change in changes.items():
            with self.subTest(field=field):
                draft = self.draft()
                changed = PROTON.model_copy(update=change)
                with patch.object(server, "_config", return_value={"proton": changed}), \
                        patch.object(server, "_smtp") as smtp:
                    with self.assertRaisesRegex(Exception, "Account or sender permission changed"):
                        server.send_draft("proton", draft["draft_id"], approved=True)
                smtp.assert_not_called()

    def test_rejected_bridge_login_does_not_send_or_retry(self):
        draft = self.draft()
        smtp = MagicMock()
        smtp.login.side_effect = SMTPAuthenticationError(535, b"Login rejected")
        with patch.object(server.smtplib, "SMTP", return_value=smtp) as connect:
            result = server.send_draft("proton", draft["draft_id"], approved=True)
            repeated = server.send_draft("proton", draft["draft_id"], approved=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(repeated["status"], "already_attempted")
        connect.assert_called_once()
        smtp.send_message.assert_not_called()
        smtp.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
