# Chim with Amaya shop features

Follow the setup in README.md for a new clone. For an existing installation, stop the bot before pulling main. Keep your .env and database. Run these commands in the project folder on Windows.

    .\.venv\Scripts\python.exe test_shop.py
    .\.venv\Scripts\python.exe bot.py

Test with DEV_GUILD_ID set to your test server before syncing globally. Enable members and message content intents. Use one bot process. New SQLite tables and the queue status column are added on first startup. Copy your database before upgrading if you need to return to the original schema. Amaya history and settings are not imported.

## Decoration search

* Use `.search latest` to browse current items in the order Chim first saw them, newest first. Items from the same batch keep shop order. Chim checks itemshop.gg about every two minutes while running and respects retry delays.
* Use `.search Chococat Bundle` or part of an item name. The requester can page through matches. View in Shop opens the Discord product. Run the search again if the controls expire after ten minutes. When there are no live matches, Chim checks older saved listings. Keep cogs/decor_catalog.json with the bot for first startup during an outage.
* Use `.search prices` for a private PHP quote without a product search. Select the row matching the Discord price and NB status. For example, ₱250 without NB and ₱250 with NB are different rows.
* On a product result, members with Manage Server or the configured ticket staff role can preview a row and choose Save for this item. The saved price appears on future searches for that item in this server. To remove it, select My price isn't listed and then Clear saved tier.
* The public [itemshop.gg catalog](https://itemshop.gg/discord/api) supplies names and previews. Chim caches the last successful response in SQLite. If the feed is unavailable before the first sync, Chim searches the bundled catalog and labels saved listings. No user account details are needed.
* Individual cosmetics show estimated PHP tiers for recognized USD listings and the 4,100 Orbs option. The estimates use price bands checked against the [PH price list](https://starchaser.my/pricelist) and the [Anime collection](https://dripcord.me/catalog/collection/anime/). Amaya's prices come from `TIERS` in `cogs/decor.py`. Confirm the Discord price before taking an order. A saved staff selection overrides estimates.
* Bundle quotes multiply the shop price of one piece by the number of items. Chim counts listed contents, then checks known bundles. When the feed omits contents, Chim can estimate a count from a recognized bundle price and a uniform collection tier. Check estimated counts in Discord before accepting payment.
* For a bundle, select the Discord price for **one piece**. Staff can choose **Set count & save bundle** to confirm the quantity and enter Discord's actual PHP bundle prices with and without NB. **Original DC price** shows those saved amounts and links to the Discord listing for missing prices. Only Amaya's shop totals use the item count. Clearing the tier also removes saved bundle details.

## Orders and tickets

* Vouch within 12 hours in the configured vouch channel. The ticket opener should mention Kaze (762629790314004480), say “vouch” and name the item in any order. Corrections within the window count. A screenshot is optional. Chim compares the name with the delivered or latest queued item, allowing common aliases and minor typos. Without a recorded item, Chim can only check for descriptive text. Any required monitoring form is still due within the same window.
* Chim sends one short reminder in the final hour for missing requirements. A verified vouch stays recorded across restarts and later message changes. At expiry, a possible match from the ticket owner goes to `vouch-review` if all other requirements are met. Check the message link in the channel rename audit reason or transcript. Early matches must be from this ticket's lifetime, at most 12 hours before tracking began, and include Kaze, the item and a vouch. Staff handle review decisions manually.

* In an open ticket, /queue renames the channel to quantity．item and moves it to Processing. For example, 336 and Dias become 336．dias. Queueing again uses the latest order. Done tickets keep their names and categories.

* /queuechannel sets the order list per server and overrides ORDERLIST_CHANNEL_ID. Staff use /queue with item, quantity, payment, price and an optional member. Omission delivers to the command user. Payment and numeric price are required. The old multi-mention text field is replaced by Amaya's member picker.
* The queued link opens the source channel. View Order List jumps to the exact order message. The selected customer is pinged on the original post. The text-only Processing and Delivered buttons change the status on new posts. Only staff can use them. Delivered orders cannot return to processing through the menu. These buttons do not send a DM. ORDER_REACTIONS accepts space or comma separated emoji. Reactions are off by default.
* Create one category named `cancelled` for both outcomes. Rename an open ticket in Discord or with /ticket rename to `cancelled` or `refund` (also `refunded`). Dot and hyphen suffixes work. Chim updates all linked queue posts to cancelled or refunded, removes their status menus and stops pending warranty checks. The ticket stays open with its existing permissions. A missing or duplicate category skips the move only. This changes the order record and does not transfer money.
* Create one category named Done (case-insensitive). Renaming a ticket to done or a name starting with done followed by a dot or hyphen moves it there automatically, both in Discord and through /ticket rename. Existing permissions stay in place and the ticket remains open. If the category is missing or duplicated, Chim skips the move.
* /ticket rename before_dot:done gives done. Enter 1000.vp or before_dot:1000 after_dot:vp to get 1000．vp. A single label replaces the entire name. /ticket move preserves ticket permissions unless sync_permissions is explicitly selected. Syncing may expose the ticket to other members.
* /sticky set, copy, view and remove manage messages with up to two links. Chim reposts the configured sticky below new public messages in that channel or thread, including its own replies, other bots, webhooks, files and embeds. Messages arriving together share one repost. Chim skips its own sticky to prevent loops. Role mentions can ping on every refresh. Keep stickyMessages.json private.

## Daily announcements

Administrators can select a channel with /shophours to start daily notices at 9 AM and 11:30 PM Philippine time. Chim needs View Channel and Send Messages. Use open_message or closed_message to change just one notice. Run the command without options to preview both. Set enabled to false to pause or true to resume. Notices do not ping members or change ticket availability.

Keep Chim running at both times. It can catch up within five minutes of the scheduled time after a brief disconnect. Older notices are skipped.

## Responders

Both groups have add, edit, delete and list. By default these menus are for members with Manage Server. Use the page option to browse longer lists. Existing triggers and inline buttons are imported once. Old standalone panel tools are under /buttonresponder panel.

1. Use /buttonresponder add with name prices and label View prices. Choose a private reply, an uploaded image, both together, a channel, or a URL. Images are stored in the bot database. Anyone who can see a button can click it.
2. Use /autoresponder add with trigger prices and response "Here is our price list! {delete} {addbutton:prices}". Alternatively, use {addbutton} and choose prices in the button picker. Repeat named tags for up to five different buttons.
3. The longest matching trigger wins. Contains is the default. Select Exact for single-command messages. The {delete} tag removes the whole triggering message after Chim sends its response and requires Manage Messages. Put tags in the response or trigger.
4. Editing an autoresponder message replaces its tags. Include all tags you want to keep. Editing just a button label preserves the action. When replacing a private reply, include both the desired text and image. Old private buttons use the updated reply. Previously posted link buttons and labels remain unchanged.
5. Remove a button tag from every linked autoresponder before deleting the button. Deleting an autoresponder keeps reusable buttons.

## Reusing saved cards

Copy a tag from /embed list. Both {embed:welcome} and {embed:[welcome]} load a saved card named welcome on this server. Use one card per message, with optional text above or below. Text below the card uses the rounded layout. Chim reads the latest saved version on each new send. Reusing a card does not replace its editor's last post.

* /welcome set and /welcome dm use the joining member. Put {user} in the card for a personalized greeting.
* /autoresponder add and edit use the triggering member. For example, use {delete} {embed:prices} {addbutton:order} to attach a saved order button.
* /buttonresponder add and edit accept the tag in reply. Standalone panel replies support it too. These use the member clicking the button.
* /send uses the sender. /dm and /dmrole use the individual recipient.
* /sticky set and both /shophours messages use Chim as the user. Use server placeholders for general announcements.
* /ticket panel accepts a tag in message. /rolepanel create (Embed mode) and /buttonresponder panel create accept one in description. These use the staff member posting the panel. Repost panels to apply card edits.
* /rolepanel create defaults to Embed. Choose Plain under type for a regular message without link previews. Put the text in description and use \n for line breaks. An optional title appears on its own line. Add buttons with /rolepanel addrole in either mode.

## Rounded message cards

Choose Show member count under Layout, fields and links to append the server total to the footer. The number refreshes when posting or updating. A custom {member_count} in the footer takes precedence over the toggle.

Use /embed create with a name such as welcome. The editor is private to you. Saved cards are shared with staff who have Manage Messages on the same server. The editor times out after 15 minutes of inactivity. Reopen with /embed edit. Use /embed list to browse saved cards and /embed delete to remove a template while keeping existing posts.

* Text edits the greeting above the card, title, title link and description. For clickable lines use Discord Markdown such as [daily mail](https://example.org). Spaces and line breaks are preserved.
* Cards with a right thumbnail and no large image use a compact native embed so Discord can fit the text and thumbnail together. Use Layout, fields and links to switch to the rounded container or back to compact. Switching formats requires posting a new copy. Update last post works within the same format.
* Author, Images and Footer accept direct image URLs. Discord shows icons as right-side thumbnails in rounded cards. Use Color for an optional hex accent. Leave it blank to match the transcript. Timestamp uses the posting or update time.
* Add up to ten stacked fields and five link buttons from the dropdown. Select an existing entry to edit its position or clear its name to remove it.
* Use {user} and {user_name} for the person posting the card, {server_name} and {member_count} for the current server, and {user_avatar} or {server_icon} for images. Values are captured when posted. New public posts notify tagged users and roles. Previews and edits are silent.
* Choose a destination and press Post for a new copy. Update last post edits the linked message in its original channel. Saving a draft alone does not change public posts. Staff need View Channel, Manage Messages and Send Messages in the destination. Chim needs View Channel, Send Messages and Embed Links.

## Other commands

Monitoring forms go to the private staff channel set by MONITORING_CHANNEL_ID. To notify admins on every submission, set MONITORING_ADMIN_IDS for individual users or MONITORING_ADMIN_ROLE_IDS for roles. Separate multiple IDs with commas. Use IDs from the destination server. Recipients need access to the channel, and roles must be mentionable by Chim. Empty settings leave notifications off. Restart Chim after updating these settings.

Append only the settings you need from shop.env.example to your local .env. Use private staff channels for delivery logs and monitoring. Configure IDs for one shop server. Never upload .env, customer data or your database.

* /deliver custom and /deliver account send DMs. The account command passes credentials through Discord. Use only authorized, disposable credentials. Never enter personal passwords. The optional monitoring form collects customer contact and device information. Limit channel access. Configure VOUCH_CHANNEL_URL for the vouch button.
* /tip uses TIP_JAR_CHANNEL_ID. /partnership list, stats and sync use PARTNERSHIP_CHANNEL_ID and PARTNERSHIP_MANAGER_ROLE_ID. Tracking counts distinct invite codes per manager and requires one to three member mentions.
* /send defaults to this channel. /kick and /ban check permissions and role hierarchy. /ping reports latency. Try chim 10+2*3 or chim 35*3*2 in chat. Multiplication and division come first. Results round to four decimal places.
* ACTIVITY_NAME and BOT_ACTIVITY set presence. Only enable ENABLE_HEALTH=1 and PORT if you intend to expose a web health endpoint.

## Payment receipts

See [receipt recognition checks](RECEIPTS.md) for source guides and test coverage.

If a payment screenshot gets no reply, ticket staff can right-click or long-press the original message and choose **Apps → Check receipt**. This privately checks the first supported attachment without recording it again. It also reports if the channel is outside an open Chim ticket, the attachment cannot be read, or the scanner is unavailable. Check the host startup log for “Receipt scanner active” and grant Chim Send Messages, Read Message History and Embed Links in the ticket.

Chim reads bank transfers, e-wallet payments, QR payments, card receipts and remittances. It checks transaction details even when the issuer is unfamiliar. It recognizes English and some Filipino labels, decimal points and decimal commas. Clearly marked pending, failed, declined or reversed transfers are excluded from receipt records. Staff should verify every transaction. Layouts, languages and OCR accuracy vary.

Chim scans new PNG, JPEG and WebP attachments up to 12 MiB and 16 megapixels in open Chim tickets. Windows uses PowerShell 5.1 and Windows OCR. Other hosts use the local Tesseract worker and English data installed from requirements.txt. No receipt is sent to a cloud OCR provider. Unrelated images are ignored. Recognizable but unreadable receipts and scanner failures prompt staff review. HEIC and HEIF uploads prompt a PNG or JPG request.

Ask customers to capture the transaction directly in the payment app with the status bar visible and private notifications hidden. Chim estimates whether a recognized receipt is a screenshot using the position of the clock, screen shape, app controls and filename. It requests another screenshot for likely downloads, receipt-named PDFs and uncertain images before logging anything. One prompt is sent per message. A filename alone cannot qualify an image. Cropped or compressed screenshots may be rejected, and a screenshot of a saved file may pass. Staff should review unclear cases.

The reply shows the detected amount, date and a spoiler-hidden reference. Anyone who can see the ticket can reveal the spoiler. SQLite keeps the attachment, server, channel and message IDs, amount, currency, date and a hash of the reference after closure for repeat detection. The scanner saves no image files. Repeated references within a server are flagged for review. OCR can misread numbers. Staff must confirm payment independently. Scanning never marks orders paid.


## Mention notifications

Select actual user or role mentions in saved messages. Autoresponders notify on each match, and stickies notify on every repost. Remove tags from frequently repeated messages to avoid repeated notifications. Chim blocks @everyone, @here and implicit reply pings. Discord requires a mentionable role or permission for Chim to mention all roles in the destination. Channel links only navigate. Classic embeds repeat mention tags in message content when space permits. Ticket answers, customer-entered text and private previews do not control notification recipients.
