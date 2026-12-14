# config.py - defaults for every server. Most of this can be changed per server with /raid setup.

# Slots for toons that usually need more than one player. Every other toon gets 1.
TOON_SLOTS = {
    "Shelly": 2,
}

# Toons already ticked the first time someone hosts a serious or lab run.
# After that, the panel remembers each host's last team.
DEFAULT_TEAM = ["Looey", "Bobette", "Bassie", "Shelly", "Sprout", "Cosmo", "Vee"]

# Default Roblox link pre-filled in the run details form.
# Hosts can edit or replace it each time. Set to "" to leave the field blank.
ROBLOX_INVITE = ""

# Whether voice activity starts on for each type of run. Off means push-to-talk.
# Hosts can switch it for each run, and the panel remembers their choice.
VOICE_ACTIVITY = {"serious": False, "casual": True, "lab": True}

# Roles that keep voice activity even when a run is push-to-talk, until a server picks its own
# in /raid setup.
SERIOUS_PTT_ROLES = ["Advisor", "Admin", "Mod"]

# Lab Cards each player can bring into a lab run. The game allows a deck of 4.
MAX_CARDS = 4

# Buttons shown on casual run signups. No slot limits - anyone can pick any role.
CASUAL_ROLES = ["Distractor", "Extractor", "Support"]

# Role to mention when a run is posted with ping on, unless /raid setup picks another.
PING_ROLE = "Dandy's World"

# Embed color. Change to any hex color.
EMBED_COLOR = 0x9B59B6

# Only used once, when a server that used an older version is upgraded: its roles with these names
# become its host roles. New servers pick their host roles in /raid setup.
ADMIN_ROLES = ["Mod", "Admin", "Host"]
