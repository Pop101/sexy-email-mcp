# Deployment

The application runs as a systemd service and exposes Streamable HTTP on `127.0.0.1:3110/mcp`. An authenticated HTTPS gateway should terminate public traffic and forward it to this loopback backend.

| Component | Value |
|---|---|
| Backend | `127.0.0.1:3110/mcp` |
| Service | `mail-mcp.service` |
| Optional Proton bridge | `hydroxide.service`, IMAP `127.0.0.1:1143`, SMTP `127.0.0.1:1025` |
| Account configuration | `.secrets/accounts.json` (0600) |
| Templates | `.secrets/templates.json` (0600, ignored) |
| Signatures | `.secrets/signatures.json` (0600, ignored) |
| Hydroxide state | `.secrets/hydroxide/` (0700, ignored) |
| Backend token | `MAIL_MCP_TOKEN` in the service environment |
| Public origin | `MAIL_PUBLIC_ORIGIN` when the gateway forwards the public Host or Origin |
| Subscription polling | `MAIL_POLL_SECONDS` (default 60, minimum 5) |
| Deployment files | `deploy/mail-mcp.service`, `deploy/mail-mcp.conf` |

Never commit `.env`, `.secrets/`, account records, private templates, private signatures, gateway tokens, or local backup files.

## Hydroxide service

Runbox accounts connect directly to Runbox. Proton Mail accounts also need the local Hydroxide bridge. `deploy/hydroxide.service` is an optional service for that bridge; `mail-mcp.service` does not require it for Runbox-only deployments.

The service examples use user/group `leonl` and checkout `/home/leonl/hosted_projects/mcp/mail`. Adjust those values for your host. Follow the [Hydroxide build and authentication steps](README.md#proton-mail-with-hydroxide) as the service user, from that checkout. They build `.local/bin/hydroxide` and authenticate with `XDG_CONFIG_HOME` set to the checkout's `.secrets` directory. The service uses the same directory and exposes `.secrets/hydroxide/` as writable state inside its sandbox. Authentication creates that directory before the service starts.

After authentication, stop any foreground bridge process, then install and start the service:

```bash
sudo install -m 644 deploy/hydroxide.service /etc/systemd/system/hydroxide.service
sudo systemctl daemon-reload
sudo systemctl enable --now hydroxide
.venv/bin/python scripts/setup.py
.venv/bin/python scripts/setup.py --verify
```

Choose `hydroxide` for the Proton account and enter its generated bridge password. If accounts are already configured, use `scripts/setup.py --replace` and re-enter the accounts you want to keep. Verification checks each provider's IMAP login and SMTP NOOP without sending mail; it exits unsuccessfully if either check fails.

The bridge listens only on `127.0.0.1`, and CardDAV is disabled. It must share the MCP server's host network. Keep the default IMAP and SMTP ports, as the gateway's Hydroxide provider uses those endpoints.

For a deployment that needs Proton Mail at startup, add this optional ordering with `sudo systemctl edit mail-mcp`:

```ini
[Unit]
Wants=hydroxide.service
After=hydroxide.service
```

This starts Hydroxide alongside the MCP server without making Runbox access depend on the bridge. Ordering waits for the bridge process to start, not for a successful Proton login. Re-run `--verify` after service or credential changes. To rotate the bridge password, stop Hydroxide, repeat `auth` as the service user with the same `XDG_CONFIG_HOME`, update the private account record through `scripts/setup.py --replace`, and restart Hydroxide.

## Update

```bash
git submodule update --init --recursive
.venv/bin/python -m unittest discover -s tests -v
sudo systemctl restart mail-mcp
.venv/bin/python deploy/smoke_test.py
.venv/bin/python deploy/subscription_smoke.py
```

The smoke test checks backend health, authentication, tool discovery, account status, prompts, and resources without reading or sending mail. Set `MAIL_PUBLIC_URL` to the full public connector URL to include OAuth and public-route checks. The subscription probe opens a modern `subscriptions/listen` stream and verifies its acknowledgment and resource filter. Set `MAIL_PUBLIC_TOKEN` and pass `--public` with the full connector URL to test through the gateway as well.

When an update changes the Hydroxide submodule commit, build the new binary before restarting the bridge:

```bash
(cd hydroxide && go build -o ../.local/bin/hydroxide.new ./cmd/hydroxide)
mv .local/bin/hydroxide.new .local/bin/hydroxide
sudo systemctl restart hydroxide
.venv/bin/python scripts/setup.py --verify
```

Keep the submodule at the parent repository's pinned commit; `git submodule update --remote` selects a different revision.

To recover a failed application update, restore the previous application revision, initialize its pinned submodule, and restart the service. Rebuild Hydroxide if its revision changed. Routine application updates do not require rebuilding the HTTPS gateway.

To rotate credentials, use `scripts/setup.py --replace` from an interactive terminal. Verify with `scripts/setup.py --verify`; verification authenticates to IMAP and SMTP but sends no mail.

Template and signature files are read when a draft is prepared, so edits do not require a service restart. Keep them mode 0600. They are local operational data, not public source assets.

This is a focused derivative of `mexican75/simple-email-mcp`. The active application is `mail_gateway.py`; credential setup and smoke tests are operational support and are not imported by the server.
