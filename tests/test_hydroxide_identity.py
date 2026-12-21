"""Hydroxide message references survive upstream UID renumbering across sessions."""
import contextlib
from email.message import EmailMessage
from email.policy import SMTP
import re
import unittest
from unittest.mock import patch

import mail_gateway as server
from accounts import AccountRecord, Provider


ACCOUNT = AccountRecord(name="proton", provider=Provider.HYDROXIDE, address="user@example.net",
                        username="ProtonUser", password="SYNTHETIC_BRIDGE_PASSWORD", send_as=[])
A, B, C = "a" * 40, "b" * 40, "c" * 40


def message(boundary, subject, message_id="<external@example.org>"):
    mail = EmailMessage(policy=SMTP)
    mail["From"] = "sender@example.org"
    mail["To"] = "user@example.net"
    mail["Subject"] = subject
    mail["Message-ID"] = message_id
    mail.set_content(f"Body for {subject}")
    mail.make_mixed()
    mail.set_boundary(boundary)
    return mail.as_bytes()


class Mailbox:
    """Protocol fixture whose UID mapping can change between or during calls."""
    def __init__(self, messages, replace_on_body=None):
        self.messages = messages
        self.replace_on_body = replace_on_body
        self.calls = []

    def uid(self, operation, *args):
        self.calls.append((operation, *args))
        if operation == "search":
            criteria = " ".join(str(arg) for arg in args if arg is not None)
            if criteria == "ALL":
                matches = sorted(self.messages)
            elif criteria.startswith("HEADER Content-Type "):
                boundary = re.search(r"[a-f0-9]{40}", criteria).group()
                matches = [uid for uid, raw in self.messages.items()
                           if boundary.encode() in raw.split(b"\r\n\r\n", 1)[0]]
            else:
                raise AssertionError(f"Unexpected search: {criteria}")
            return "OK", [b" ".join(str(uid).encode() for uid in matches)]
        if operation != "fetch":
            raise AssertionError(f"Unexpected operation: {operation}")
        ids, fields = args
        if fields == "(UID BODY.PEEK[HEADER] FLAGS)":
            rows = []
            for uid in map(int, ids.split(",")):
                header = self.messages[uid].split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
                rows.append((f"1 (UID {uid} FLAGS () BODY[HEADER] {{{len(header)}}}".encode(), header))
            return "OK", rows
        uid = int(ids)
        if fields == "(RFC822.SIZE)":
            return "OK", [f"1 (UID {uid} RFC822.SIZE {len(self.messages[uid])})".encode()]
        if fields == "(BODY.PEEK[])":
            raw = self.replace_on_body or self.messages[uid]
            return "OK", [(f"1 (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw)]
        raise AssertionError(f"Unexpected fetch: {fields}")


class HydroxideIdentityTests(unittest.TestCase):
    def setUp(self):
        config = patch.object(server, "_config", return_value={"proton": ACCOUNT})
        config.start()
        self.addCleanup(config.stop)

    def sessions(self, *mailboxes):
        connections = iter(mailboxes)

        @contextlib.contextmanager
        def connect(*args, **kwargs):
            yield next(connections)

        return patch.object(server, "_imap", side_effect=connect)

    def test_list_then_read_follows_same_message_after_uid_reassignment(self):
        before = Mailbox({1: message(A, "A"), 2: message(B, "B"), 3: message(C, "C")})
        after = Mailbox({1: message(B, "B"), 2: message(C, "C")})
        with self.sessions(before, after):
            listed = server.list_messages("proton")["messages"]
            selected = next(row for row in listed if row["subject"] == "B")
            result = server.read_message("proton", selected["uid"])
        self.assertEqual(selected["uid"], f"hydroxide:{B}")
        self.assertEqual(result["subject"], "B")
        self.assertIn("Body for B", result["body"])
        self.assertIn(("fetch", "1", "(BODY.PEEK[])"), after.calls)
        self.assertNotIn(("fetch", "2", "(BODY.PEEK[])"), after.calls)

    def test_duplicate_external_message_ids_keep_distinct_references(self):
        mailbox = Mailbox({1: message(A, "First"), 2: message(B, "Second")})
        with self.sessions(mailbox, mailbox):
            listed = server.list_messages("proton")["messages"]
            selected = next(row for row in listed if row["subject"] == "First")
            result = server.read_message("proton", selected["uid"])
        self.assertEqual({row["uid"] for row in listed}, {f"hydroxide:{A}", f"hydroxide:{B}"})
        self.assertEqual(result["subject"], "First")

    def test_missing_or_ambiguous_identity_does_not_fetch_a_message_body(self):
        for messages in ({1: message(A, "Other")}, {1: message(B, "First"), 2: message(B, "Second")}):
            with self.subTest(messages=list(messages)):
                mailbox = Mailbox(messages)
                with self.sessions(mailbox), self.assertRaises(ValueError):
                    server._message(ACCOUNT, f"hydroxide:{B}", "INBOX")
                self.assertFalse(any(call[-1] == "(BODY.PEEK[])" for call in mailbox.calls))

    def test_uid_reset_between_search_and_body_fetch_is_rejected(self):
        mailbox = Mailbox({2: message(B, "Requested")}, replace_on_body=message(C, "Different"))
        with self.sessions(mailbox), self.assertRaises(ValueError):
            server._message(ACCOUNT, f"hydroxide:{B}", "INBOX")
        self.assertIn(("fetch", "2", "(BODY.PEEK[])"), mailbox.calls)

    def test_latest_reference_detects_same_count_message_replacement(self):
        before = Mailbox({1: message(A, "A"), 2: message(B, "B")})
        after = Mailbox({1: message(A, "A"), 2: message(C, "C")})
        with self.sessions(before, after):
            first = server._latest_uid(ACCOUNT)
            second = server._latest_uid(ACCOUNT)
        self.assertEqual(first, f"hydroxide:{B}")
        self.assertEqual(second, f"hydroxide:{C}")

    def test_hydroxide_rejects_raw_numeric_uids(self):
        with self.assertRaises(ValueError), self.sessions(Mailbox({2: message(C, "Wrong")})):
            server._message(ACCOUNT, "2", "INBOX")

    def test_runbox_messages_do_not_use_boundary_identity(self):
        mailbox = Mailbox({2: message(B, "Ordinary multipart mail")})
        listed = server._heads(mailbox, [b"2"], provider=Provider.RUNBOX)
        self.assertEqual(listed[0]["uid"], "2")

    def test_listing_rejects_missing_stable_boundary(self):
        raw = b"From: sender@example.org\r\nSubject: Missing boundary\r\n\r\nBody\r\n"
        with self.sessions(Mailbox({1: raw})), self.assertRaises(Exception):
            server.list_messages("proton")


if __name__ == "__main__":
    unittest.main()
