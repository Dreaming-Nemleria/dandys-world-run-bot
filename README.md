# Dandy's World Run Bot

A Discord bot for hosting Dandy's World runs. Post a run, people pick their toon, and the bot handles the rest.

- Serious, casual and lab runs
- All 40 toons, with emojis and art
- Players type the lab cards they're bringing, so the host can check them quickly
- Waitlist for full runs
- Renames a voice channel for the run and changes it back after
- Voice activity or push-to-talk for each run
- Only sends real Roblox links, so nobody can use it to send scam links

## How to use it

### Hosting

1. Type `/raid start`.
2. Pick **Serious**, **Casual** or **Lab**, then pick a voice channel.
3. Press **Toons** and tick the ones you want. Casual runs skip this.
4. Press **Post Run** and paste your Roblox link.
5. When you're done, press **Manage** on the post, then **End Run**.

The bot renames the voice channel during the run and changes it back after. It remembers your setup for next time.

**Manage** is also where you close signups, edit the info, remove someone, or turn voice activity on or off.

### Joining

1. Pick a toon on the post. The bot DMs you a card with the run details and a **Join on Roblox** button.
2. For lab runs, press **My Cards** and type what you're bringing, like `Day Off, Turbo`. You can bring up to 4.
3. Press **Leave Run** if you can't make it.

If the run is full, press **Join Waitlist** to get a DM when a spot opens.

## Commands

| Command | What it does | Who can use it |
|---|---|---|
| `/raid start` | Post a run | Hosts |
| `/raid manage` | Manage a run | Hosts |
| `/raid list` | Show active runs | Everyone |
| `/raid help` | Show help | Everyone |
| `/raid setup` | Host roles, ping role, toons, emojis, casual roles | Manage Server |

Hosts are anyone with Manage Server, plus the roles you pick in `/raid setup`.

## Running the bot

There's no public bot to invite, so you run your own. You need Python 3.12.

1. Download this repo (**Code > Download ZIP**) and unzip it.
2. Make an app in the [Discord Developer Portal](https://discord.com/developers/applications). In the **Bot** tab, copy the token and turn on **Server Members Intent**.
3. Invite it with the `bot` and `applications.commands` scopes and permissions number `437406736`.
4. In **Server Settings > Roles**, drag the bot's role above your members' roles.
5. Copy `.env.example` to `.env` and put your token in it. Don't share this file.
6. Start it:

```bash
pip install -r requirements.txt
python bot.py
```

Then run `/raid setup` in your server and pick your host roles. The bot is only online while this is running.

## Changing things

- **Defaults:** `config.py`
- **New toon:** add the name to `toons.py` then a `DW<Name>.png` to `assets/emojis` and a `<Name>.png` to `assets/art`
- **New lab card:** add it to `assets/cards.json`

Restart the bot after any change.

## Common problems

- **Nicknames don't change:** move the bot's role higher. It can't rename the server owner.
- **Channel name changes late:** Discord only allows 2 renames every 10 minutes. It'll catch up.
- **Channel is stuck with the run name:** press **Fix Voice Channels** in `/raid setup`.
- **Bot says it can't use a channel:** give it the permissions it lists in that channel.

## Tests

```bash
python -m unittest discover -s tests
```

## Credits

- [Dandy's World](https://www.roblox.com/games/16116270224) and its characters, art and emojis belong to Qwelver and BlushCrunch Studio.
- Toon pictures and card info come from the [Dandy's World Wiki](https://dandys-world-robloxhorror.fandom.com/), shared under [CC BY-SA](https://www.fandom.com/licensing).

This is a fan project. It isn't made or approved by the people behind the game.

## License

The code is under the [MIT License](LICENSE). That doesn't cover the pictures, emojis or card text in `assets`, which belong to the people credited above.
