# Host Chim and Amaya together

Use one Python process running bot.py. The configured Discord owner or anyone with the optional ledger password can access every Discord server in this ledger. The Windows launcher remains local only.

## Sign in with Discord

1. Open Chim in the [Discord Developer Portal](https://discord.com/developers/applications). Under OAuth2, register the exact redirect for each installation you use and save changes.
   - For Open-Amaya.cmd use `http://127.0.0.1:8765/auth/discord/callback`.
   - For hosting use your exact LEDGER_ORIGIN followed by `/auth/discord/callback`, for example `https://shop.example.com/auth/discord/callback`.
2. Put these values in the private host environment or local .env. The launcher checks for .env beside bot.py first, then beside the selected bot.db. Use the application's OAuth2 client secret. Keep the bot token separate. Never commit either secret.

   ```dotenv
   LEDGER_DISCORD_CLIENT_ID=your_application_id
   LEDGER_DISCORD_CLIENT_SECRET=your_oauth2_client_secret
   LEDGER_DISCORD_OWNER_ID=your_personal_discord_user_id
   ```

3. For Discord-only access leave LEDGER_PASSWORD empty. A configured password of at least 16 characters will also work independently. A partially configured Discord login prevents startup. With neither method set, the Windows launcher keeps the original private session link. Hosted mode always requires a login method.
4. Close any previous launcher window. Run Open-Amaya.cmd locally or restart the hosted bot and choose **Sign in with Discord**. Only the specified user ID can sign in via Discord. Chim requests the identify scope and keeps its own session for eight hours. Sign out in the footer.

Local login does not require the bot to be online and reads the local databases. It does not sync data with the host.

## Before switching

1. Confirm your Orihost plan allows a Python web listener, a reachable port, persistent writable storage and either a trusted HTTPS reverse proxy or your own TLS certificate. A bot-only console may lack web access.
2. Stop the old bot and close the ledger. Keep a private copy of both databases. Transfer bot.db and amaya-ledger.db together to the same persistent directory on the host if you want existing history. Include any matching SQLite sidecar files from the stopped installation. Keep these files out of Git and public web folders.
3. Install with `python -m pip install -r requirements.txt`. Set the startup command to `python bot.py`. Set DISCORD_TOKEN privately in the panel or .env. Leave DEV_GUILD_ID blank for global commands. Review channel IDs before using a second server.
4. Set DATABASE_PATH to the persistent bot.db file. The ledger defaults to amaya-ledger.db beside it. Use LEDGER_PATH only for a different location. Check the paths before startup because a missing file creates an empty database.

## Enable online access

Configure Discord sign-in above or set LEDGER_PASSWORD to a new random password of at least 16 characters. Set ENABLE_LEDGER=1, LEDGER_PORT to the assigned internal port and LEDGER_ORIGIN to your exact public address such as https://shop.example.com without a trailing slash. Include the public port if nonstandard. Use a dedicated hostname. Choose one setup below.

- **Host provides HTTPS** — set LEDGER_PROXY_IP to the exact IP of the trusted proxy connecting to Python. The proxy must preserve the public Host header, overwrite X-Forwarded-Proto with https and keep the backend private. The listener defaults to 127.0.0.1. For a separate proxy container set LEDGER_BIND to the private interface reachable by that proxy. Never trust an arbitrary forwarding header or expose this unencrypted backend publicly.
- **Direct HTTPS** — leave LEDGER_PROXY_IP blank. Set LEDGER_CERT and LEDGER_KEY to private file paths for the public hostname's certificate chain and matching key. The default bind is 0.0.0.0. Renew the certificate and restart before expiry.

Start the bot and open LEDGER_ORIGIN. Sign in and select your server. Check a test order before relying on totals. Pending orders do not count as sales. Enter costs for accurate profit. Sign out from the footer. Sessions expire after eight hours or a restart. Eight failed attempts block login for one minute across the dashboard.

Hosted mode replaces the optional health listener. Invalid setup can stop startup. Set ENABLE_LEDGER=0 and restart to run the bot alone. On Linux, reinstall requirements.txt after updating Chim to install the local OCR engine and English language data. The receipt worker needs permission to run a Python subprocess. Test a sample screenshot in an open ticket after restarting.

## Backups and recovery

While hosted mode runs, the first check each Manila calendar day creates verified SQLite copies under amaya-backups/YYYY-MM-DD beside bot.db. Checks run at startup and every 30 minutes. The seven most recent completed daily sets are retained. The two files are copied sequentially. Keep a separate private off-host copy because losing host storage also loses local backups.

To restore, stop Chim and the dashboard. Move current databases and their matching -wal, -shm and -journal sidecars to a separate recovery folder. Copy both files from one completed snapshot to the configured paths. Restart and verify orders and ledger edits. Restoring bot.db also rolls back other bot settings.
