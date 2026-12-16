# Chim shop update

See [SHOP.md](SHOP.md) for installation, updated queue and ticket options, and shop commands. These replace older command examples below.

# Chim — Discord Bot

An all-in-one Discord bot written in Python (discord.py 2.x). It has:

- 🎫 **Tickets** with Claim/Close buttons and HTML transcripts (sent to a log channel and DMed to the opener)
- 👋 **Welcome messages** (plus an optional welcome DM)
- 🏷️ **Role assignment**: auto-role on join and button role panels
- 💬 **Auto responders**
- 🔘 **Button responders**: buttons that reply privately and can link to another channel
- 📢 **Send messages** to any channel, plain or as an embed
- ✉️ **DMs** to one member or a whole role

All settings are configured with slash commands and saved in SQLite. Buttons keep working after restarts.

---

## 1. Create the bot on Discord

1. Go to <https://discord.com/developers/applications> → **New Application**.
2. Open **Bot** → **Reset Token** → copy the token (you'll need it in step 2).
3. On the same page, turn on these **Privileged Gateway Intents**:
   - **Server Members Intent** (welcome, auto-role, /dmrole)
   - **Message Content Intent** (auto responders, transcripts)
4. Open **OAuth2 → URL Generator**:
   - Scopes: `bot`, `applications.commands`
   - Bot permissions: `Manage Roles`, `Manage Channels`, `View Channels`, `Send Messages`,
     `Embed Links`, `Attach Files`, `Read Message History`, `Mention Everyone` (to ping the staff role)
   - Open the generated URL and invite the bot to your server.
5. In **Server Settings → Roles**, drag the bot's role **above** any role it should hand out.

## 2. Run it

Requires Python 3.10+.

```bash
git clone <your-repo-url>
cd chim
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then paste your token into .env
python bot.py
```

Tip: set `DEV_GUILD_ID` in `.env` to your server's ID while testing so commands show up instantly.

## 3. Commands

Admin commands are hidden from members who don't have the needed permission. You can change who sees them in **Server Settings → Integrations → your bot**.

### Tickets
Quick start:
1. `/ticket setup staff_role transcript_channel [default_category]`
2. `/ticket preset [order_category] [report_category] [other_category]`: creates the **order / report / other** buttons, each with its form
3. `/ticket panel channel [message]`: posts the grey ticket buttons. With `message:` the bot posts your panel text as a plain message (use `\n` for new lines); without it, you post the text yourself and the bot posts just the buttons under it.

| Command | What it does |
|---|---|
| `/ticket setup` | Staff role, transcript channel, default category |
| `/ticket preset` | Adds the order / report / other types and their forms |
| `/ticket panel channel [message] [title]` | Posts the ticket buttons |
| `/ticket refresh` | Updates posted panels (happens automatically when you edit types) |
| `/ticket settings` | Shows all settings, types, categories and questions |
| `/ticket type add name [category] [label] [emoji]` | Adds a new button |
| `/ticket type edit type [category] [label] [emoji]` | **Change which category a type's tickets go to**, or its button text or emoji |
| `/ticket type remove type` · `/ticket type list` | Remove or list types |
| `/ticket question add type label [placeholder] [required] [long]` | Adds a form question (max 5 per type) |
| `/ticket question remove type question` · `/ticket question clear type` | Edit the form |
| `/ticket close [reason]` · `/ticket add member` · `/ticket remove member` | Use inside a ticket |
| `/ticket bulkclose` | Close many tickets at once: pick from a private list (up to 25) or close all. Each still gets a transcript |
| `/ticket rename [before] [after]` | Change the part before and/or after the dot, e.g. `order．0004` → `paid．0004` (staff only; Discord allows 2 renames per 10 minutes) |

How it works: a member presses a button → fills in the form → a private channel like `order．0012` is created in that type's category, showing their answers (question in bold, answer underneath) with a #FEE3FF accent, and grey **Claim** and **Close** buttons. Only staff and admins can close tickets, and closing only asks to confirm; staff can add a reason afterwards with **Edit Reason** (or use `/ticket close reason:`). The **transcript channel** then gets a "Ticket Closed" log (ID, opener, closer, open time, claimer, type, reason) with the HTML transcript attached and an **Edit Reason** button. The opener also gets the transcript by DM. Download the `.html` file and open it in a browser to read it.

### Welcome and auto-role
| Command | What it does |
|---|---|
| `/welcome set channel [message]` | Set the welcome channel and message |
| `/welcome dm [message]` | DM new members (run it with no message to turn it off) |
| `/welcome test` · `/welcome disable` | Preview or turn off |
| `/autorole add role` · `remove` · `list` | Roles given automatically on join |

Placeholders: `{mention}` `{user}` `{server}` `{count}`. Use `\n` for a new line.

### Role buttons
| Command | What it does |
|---|---|
| `/rolepanel create channel [title] [description]` | Posts an empty role panel |
| `/rolepanel addrole panel role [label] [emoji] [style]` | Adds a button that toggles the role |
| `/rolepanel removebutton panel button` | Removes a button |

### Responders

Use /buttonresponder add to save a named private text or image reply, a channel jump, or a web link. Then use /autoresponder add with a trigger and response. Include {addbutton:name} or use {addbutton} with the button picker. Use {delete} to remove the triggering message. Templates support {mention}, {user} and {server}. Both groups include edit, delete and list. See [SHOP.md](SHOP.md#responders) for examples.

### Standalone button panels

| Command | What it does |
|---|---|
| `/buttonresponder panel create channel [title] [description]` | Posts an empty button panel |
| `/buttonresponder panel addbutton panel label response [redirect_channel] [emoji] [style]` | Clicking the button privately replies with `response`; if `redirect_channel` is set, the reply includes a **Go to #channel** button |
| `/buttonresponder panel removebutton panel button` | Removes a button |

### Order queue
| Command | What it does |
|---|---|
| `/queuechannel channel` | Sets where order confirmations are posted |
| `/queue item quantity deliver_to [payment] [price]` | Posts an **order confirmation** in the queue channel. "queued" links back to the channel you ran it in (e.g. the ticket), and you get a **View Order List** button that jumps to the confirmation |

`quantity` takes text or numbers. `price` gets ₱ added if you type only a number. In `deliver_to`, type `@` to mention one or more people; they get pinged. Staff and admins only.

### Messaging
| Command | What it does |
|---|---|
| `/send channel message [embed] [title] [colour]` | Sends a message as the bot |
| `/dm member message [embed] [title]` | DMs one member |
| `/dmrole role message [title]` | DMs everyone with a role (admins only; sends one every 1.5s) |

## 4. Hosting 24/7

`python bot.py` only runs while your computer is on. To keep it online, run it on a VPS (Oracle Cloud free tier, Hetzner, DigitalOcean) or on a bot host. If your host wipes files on redeploy (for example Railway or Render without a volume), point `DATABASE_PATH` at a persistent volume, or your settings will reset.

## Project layout

```
bot.py               entry point, loads cogs, syncs slash commands
db.py                SQLite schema + helpers
cogs/tickets.py      ticket system
cogs/welcome.py      welcome messages + auto-role
cogs/roles.py        button role panels
cogs/autoresponder.py
cogs/buttons.py      button responders
cogs/messaging.py    /send, /dm, /dmrole
utils/panels.py      shared, restart-safe panel buttons
utils/transcript.py  HTML transcript builder
```
