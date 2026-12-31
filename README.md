<p align="center">
  <img src="assets/readme/icon.png" alt="Clown icon" width="140">
</p>

<h1 align="center">Dandy's World Run Bot</h1>

<p align="center">A Discord bot for hosting Dandy's World runs.</p>

<p align="center">
  <b><a href="https://discord.com/oauth2/authorize?client_id=1478226294306111662">Add it to your server</a></b> or <a href="#running-your-own">run your own</a>.
</p>

- Gardenview and Lab runs, with set toons or open to anyone
- Required toons, plus Any spots where players choose their own toon
- All 40 toons, with emojis and art
- Players add the lab cards they're bringing, so the host can check them quickly
- Waitlist for full runs
- Renames a voice channel for the run and changes it back after
- Voice activity or push-to-talk for each run
- Only sends real Roblox links, so nobody can use it to send scam links

## How to use it

### Hosting

1. Type `/raid start`.
2. Pick **Gardenview** or **Lab**, then pick a voice channel (**Open** runs let anyone join, with no set toons).
3. Press **Toons** and tick the required ones, then pick how many **Any spots** to add (open runs don't need this).
4. Press **Post Run** and paste your Roblox link.
5. When you're done, press **Manage** on the post, then **End Run**.

The bot renames the voice channel during the run and changes it back after.

While a run is active, only configured hosts and people with **Manage Messages** can type in its signup text channel. Players can still use the signup buttons. The bot needs **Manage Channels** and **Manage Roles** there to lock and reopen chat.

**Manage** is also where you close signups, edit the info, remove someone, or turn **Push-to-Talk Only** on or off. It starts off for new setups. The run host and roles exempted in `/raid setup` can still use an open mic when it’s on.

If signups are open and spots remain, the run host can press **Manage → Ping for Players** to notify the configured run role and link back to the signup post. The button is available immediately if the role is off cooldown and the host skipped the opening ping. An opening ping or a **Ping for Players** request starts a 15-minute cooldown for that role across runs in the same server. Reopen **Manage** when the cooldown ends to refresh the button.

### Joining

1. Pick a toon on the post, or press **Any Toon** to choose your own. The Roblox link is in your private signup confirmation, and the bot also tries to DM it to you.
2. To get the link again, press **Join on Roblox** on the signup post.
3. For lab runs, press **My Cards** and pick or type up to 4 cards.
4. Press **Leave Run** if you can't make it.

If the run is full, press **Join Waitlist** to get a DM when a spot opens.

## Commands

Players only need the buttons on the post.

| Command | What it does | Who can use it |
|---|---|---|
| `/raid start` | Post a run | Hosts |
| `/raid manage` | Manage a run if you can't find its post | Hosts |
| `/raid setup` | Permission check, host and ping roles, toons, emojis, open run roles | Manage Server |

Hosts are anyone with Manage Server, plus the roles you pick in `/raid setup`.

## Running your own

You need Python 3.12.

1. Download this repo (**Code > Download ZIP**) and unzip it.
2. Make an app in the [Discord Developer Portal](https://discord.com/developers/applications). In the **Bot** tab, copy the token and turn on **Server Members Intent**.
3. Invite it with the `bot` and `applications.commands` scopes and permissions number `437406736`.
4. In **Server Settings > Roles**, drag the bot's role above your members' roles.
5. Copy `.env.example` to `.env` and put your token in it (keep this file private).
6. Start it:

```bash
pip install -r requirements.txt
python bot.py
```

Then run `/raid setup` in your server to check its permissions and pick your host roles.

## Changing things

- **Defaults:** `config.py`
- **New toon:** add the name to `toons.py`, a `DW<Name>.png` to `assets/emojis` and a `<Name>.png` to `assets/art`
- **New lab card:** add it to `assets/cards.json`

Restart the bot after any change.

## Common problems

- **Bot is offline:** `python bot.py` has to be running.
- **Nicknames don't change:** move the bot's role higher (it can't rename the server owner).
- **Channel name changes late:** Discord only allows 2 renames every 10 minutes.
- If a finished run's voice channel still has its run name or signup chat stays locked, press **Fix Run Channels** in `/raid setup`.
- **Something else doesn't work:** run `/raid setup` and fix anything marked ❌.

## Tests

```bash
python -m unittest discover -s tests
```

<p align="center">
  <img src="assets/readme/balloons.png" alt="Balloon clown with confetti" width="70%">
</p>

## Credits

- Bot made by [Dreaming-Nemleria](https://github.com/Dreaming-Nemleria).
- Icon and balloon art by `@h_healer.` on Discord.
- [Dandy's World](https://www.roblox.com/games/16116270224) and its characters, art and emojis belong to Qwelver and BlushCrunch Studio.
- Toon pictures and card info come from the [Dandy's World Wiki](https://dandys-world-robloxhorror.fandom.com/), shared under [CC BY-SA](https://www.fandom.com/licensing).

This is an unofficial fan project.

## License

The code is under the [MIT License](LICENSE), not including the pictures, emojis and card text in `assets`.
