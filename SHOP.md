# Chim with Amaya shop features

Follow the setup in README.md for a new clone. For an existing installation, stop the bot before pulling main. Keep your .env and database. Run these commands in the project folder on Windows.

    .\.venv\Scripts\python.exe test_shop.py
    .\.venv\Scripts\python.exe bot.py

Test with DEV_GUILD_ID set to your test server before syncing globally. Enable members and message content intents. Use one bot process. New SQLite tables and the queue status column are added on first startup. Copy your database before upgrading if you need to return to the original schema. Amaya history and settings are not imported.

## Orders and tickets

* /queuechannel sets the order list per server and overrides ORDERLIST_CHANNEL_ID. Staff use /queue with item, quantity, payment, price and an optional member. Omission delivers to the command user. Payment and numeric price are required. The old multi-mention text field is replaced by Amaya's member picker.
* The queued link opens the source channel. View Order List opens the queue. Mentions on the post are silent. Processing and Delivered change the status on new posts. Only staff can use them. Delivered is final. These buttons do not send a DM. ORDER_REACTIONS accepts space or comma separated emoji. An empty value disables them.
* /ticket rename before_dot:done gives done. Enter 1000.vp or before_dot:1000 after_dot:vp to get 1000．vp. A single label replaces the entire name. /ticket move preserves ticket permissions unless sync_permissions is explicitly selected. Syncing may expose the ticket to other members.
* /sticky set, copy, view and remove manage messages with up to two links. Copied role mentions can ping on refresh. Sticky settings live in stickyMessages.json. Keep this file private.
* /autoresponse add, list and remove use longest matching text. Add {delete} to a trigger to remove its source message. Chim's /autoresponder remains separate. Avoid overlapping triggers.

## Other commands

Append only the settings you need from shop.env.example to your local .env. Use private staff channels for delivery logs and monitoring. Configure IDs for one shop server. Never upload .env, customer data or your database.

* /deliver custom and /deliver account send DMs. The account command passes credentials through Discord. Use only authorized, disposable credentials. Never enter personal passwords. The optional monitoring form collects customer contact and device information. Limit channel access. Configure VOUCH_CHANNEL_URL for the vouch button.
* /tip uses TIP_JAR_CHANNEL_ID. /partnership list, stats and sync use PARTNERSHIP_CHANNEL_ID and PARTNERSHIP_MANAGER_ROLE_ID. Tracking counts distinct invite codes per manager and requires one to three member mentions.
* /embed previews a sample order. /send defaults to this channel. /kick and /ban check permissions and role hierarchy. /ping reports latency. Try chim 12*3 or amaya 12*3 in chat.
* ACTIVITY_NAME and BOT_ACTIVITY set presence. Only enable ENABLE_HEALTH=1 and PORT if you intend to expose a web health endpoint.
