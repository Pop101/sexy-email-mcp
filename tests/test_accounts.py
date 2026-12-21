"""Account compatibility and validation shared by setup and the running gateway."""
import json
import unittest

from pydantic import ValidationError

from accounts import AccountConfiguration, AccountRecord, ConnectionSecurity, MailEndpoint, Provider, PROVIDER_PRESETS


LEGACY = {"name": "primary", "address": "user@example.net", "password": "SYNTHETIC_PASSWORD"}


class AccountTests(unittest.TestCase):
    def test_legacy_configuration_keeps_runbox_defaults(self):
        config = AccountConfiguration.model_validate_json(json.dumps({"accounts": [LEGACY]}))
        account = config.accounts[0]
        self.assertEqual(account.provider, Provider.RUNBOX)
        self.assertEqual(account.login, "user@example.net")
        self.assertEqual(account.imap, PROVIDER_PRESETS[Provider.RUNBOX]["imap"])
        self.assertEqual(account.smtp, PROVIDER_PRESETS[Provider.RUNBOX]["smtp"])

    def test_endpoint_override_preserves_the_other_provider_default(self):
        endpoint = {"host": "bridge.example.net", "port": 1993, "security": "tls"}
        account = AccountRecord(**{**LEGACY, "provider": "hydroxide", "username": "ExactLogin", "imap": endpoint})
        self.assertEqual(account.login, "ExactLogin")
        self.assertEqual(account.imap, MailEndpoint(**endpoint))
        self.assertEqual(account.smtp, PROVIDER_PRESETS[Provider.HYDROXIDE]["smtp"])
        with self.assertRaises(ValidationError):
            account.imap.host = "changed.example.net"

    def test_invalid_endpoints_cannot_silently_use_defaults(self):
        valid = {"host": "mail.example.net", "port": 587, "security": ConnectionSecurity.STARTTLS}
        for change in ({"host": ""}, {"host": "mail.example.net\n"}, {"host": "mail example.net"},
                       {"port": 0}, {"port": 65536}, {"security": "typo"}, {"tls": False}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                AccountRecord(**{**LEGACY, "smtp": {**valid, **change}})
        with self.assertRaises(ValidationError):
            AccountRecord(**{**LEGACY, "imap": {"host": "incomplete.example.net"}})

    def test_accounts_reject_unknown_provider_and_duplicate_labels(self):
        with self.assertRaises(ValidationError):
            AccountRecord(**{**LEGACY, "provider": "hydroixde"})
        with self.assertRaisesRegex(ValidationError, "Account labels must be unique"):
            AccountConfiguration(accounts=[LEGACY, {**LEGACY, "provider": "hydroxide"}])
        with self.assertRaises(ValidationError):
            AccountConfiguration(accounts=[{**LEGACY, "name": name} for name in ("one", "two", "three")])

    def test_misspelled_account_fields_cannot_silently_use_defaults(self):
        with self.assertRaises(ValidationError):
            AccountRecord(**{**LEGACY, "smpt": {"host": "smtp.example.net", "port": 587, "security": "starttls"}})
        with self.assertRaises(ValidationError):
            AccountConfiguration(accounts=[LEGACY], account=[LEGACY])

    def test_delivery_identity_allows_password_rotation_but_tracks_endpoint_changes(self):
        account = AccountRecord(**LEGACY)
        rotated = AccountRecord(**{**LEGACY, "password": "ROTATED_SYNTHETIC_PASSWORD"})
        moved = AccountRecord(**{**LEGACY, "smtp": {"host": "smtp.example.net", "port": 587, "security": "starttls"}})
        self.assertEqual(account.delivery_identity, rotated.delivery_identity)
        self.assertNotEqual(account.delivery_identity, moved.delivery_identity)

    def test_credentials_are_omitted_from_repr_and_validation_errors(self):
        self.assertNotIn(LEGACY["password"], repr(AccountRecord(**LEGACY)))
        invalid = {"address": LEGACY["address"], "password": LEGACY["password"]}
        for model, value in ((AccountRecord, invalid), (AccountConfiguration, {"accounts": [invalid]})):
            with self.subTest(model=model.__name__), self.assertRaises(ValidationError) as raised:
                model.model_validate(value)
            self.assertNotIn(LEGACY["password"], str(raised.exception))


if __name__ == "__main__":
    unittest.main()
