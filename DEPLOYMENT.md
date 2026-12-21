# Deployment

The application runs as a systemd service and exposes Streamable HTTP on `127.0.0.1:3110/mcp`. An authenticated HTTPS gateway should terminate public traffic and forward it to this loopback backend.

| Component | Value |
|---|---|
| Backend | `127.0.0.1:3110/mcp` |
| Service | `mail-mcp.service` |
| Proton bridge | Independently managed Hydroxide service; endpoints in the account record |
| Account configuration | `.secrets/accounts.json` (0600) |
| Templates | `.secrets/templates.json` (0600, ignored) |
| Signatures | `.secrets/signatures.json` (0600, ignored) |
| Backend token | `MAIL_MCP_TOKEN` in the service environment |
| Public origin | `MAIL_PUBLIC_ORIGIN` when the gateway forwards the public Host or Origin |
| Subscription polling | `MAIL_POLL_SECONDS` (default 60, minimum 5) |
| Deployment files | `deploy/mail-mcp.service`, `deploy/mail-mcp.conf` |

Never commit `.env`, `.secrets/`, account records, private templates, private signatures, gateway tokens, or local backup files.

## External Hydroxide service

For Proton Mail, provide an independently installed, authenticated, and supervised Hydroxide service. Follow its [upstream installation and authentication instructions](https://codeberg.org/emersion/hydroxide#setup), then configure the gateway using the [Hydroxide account example](README.md#proton-mail-with-hydroxide). This repository deploys the MCP server; the bridge's process management, state, and version are managed separately.

The gateway needs Hydroxide's exact authentication username and generated bridge password. Optional `imap` and `smtp` settings configure each endpoint's host, port, and security mode. Defaults use loopback ports 1143 and 1025 without TLS; configure validated TLS for remote connections. Once the external service is ready:

```bash
.venv/bin/python scripts/setup.py
.venv/bin/python scripts/setup.py --verify
```

Choose `hydroxide` for the Proton account. If accounts are already configured, use `scripts/setup.py --replace` and re-enter the accounts you want to keep. Verification checks each account's IMAP login and SMTP NOOP without sending mail; it exits unsuccessfully if either check fails. Re-run it after endpoint or credential changes. When upgrading the external bridge, also check message reads, attachments, and prepared replies against the [documented compatibility scope](README.md#proton-mail-with-hydroxide).

## Update

```bash
.venv/bin/python -m unittest discover -s tests -v
sudo systemctl restart mail-mcp
.venv/bin/python deploy/smoke_test.py
.venv/bin/python deploy/subscription_smoke.py
```

The smoke test checks backend health, authentication, tool discovery, account status, prompts, and resources without reading or sending mail. Set `MAIL_PUBLIC_URL` to the full public connector URL to include OAuth and public-route checks. The subscription probe opens a modern `subscriptions/listen` stream and verifies its acknowledgment and resource filter. Set `MAIL_PUBLIC_TOKEN` and pass `--public` with the full connector URL to test through the gateway as well.

To recover a failed application update, restore the previous application revision and restart the MCP service. Routine application updates do not require rebuilding the HTTPS gateway or changing the independently deployed Hydroxide service.

To rotate credentials, use `scripts/setup.py --replace` from an interactive terminal. Verify with `scripts/setup.py --verify`; verification authenticates to IMAP and SMTP but sends no mail.

Template and signature files are read when a draft is prepared, so edits do not require a service restart. Keep them mode 0600. They are local operational data, not public source assets.

This is a focused derivative of `mexican75/simple-email-mcp`. The active application is `mail_gateway.py`; credential setup and smoke tests are operational support and are not imported by the server.
