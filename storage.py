"""storage.py — guild config persistence for Dandy's World Run Bot"""

import json
import os
import shutil

import config
import toons

GUILD_CONFIG_FILE = "guild_config.json"

# Emoji names the old version saved as defaults. They are dropped on upgrade so the new art shows.
_OLD_DEFAULT_EMOJIS = {
    "Looey": "ISB_looi",
    "Bobette": "ISB_bobitti",
    "Shelly": "ISB_shilli",
    "Sprout": "ISB_sproit",
    "Cosmo": "ISB_cismi",
    "Vee": "ISB_vii",
}


# File access

def _read(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("the file isn't a list of servers")
    return data


def _load_guild_config() -> dict:
    """Read guild_config.json, or its backup if it's damaged.

    Raises an error when neither can be read. Carrying on with empty settings would make
    the next save wipe every server.
    """
    if not os.path.exists(GUILD_CONFIG_FILE):
        return {}
    try:
        data = _read(GUILD_CONFIG_FILE)
    except OSError as e:
        raise RuntimeError("The settings file is busy. Try again in a moment.") from e
    except ValueError as e:
        print(f"[WARNING] {GUILD_CONFIG_FILE} is damaged, using the backup: {e}")
        try:
            data = _read(GUILD_CONFIG_FILE + ".bak")
        except (OSError, ValueError) as e2:
            raise RuntimeError(
                "The settings file is damaged and there's no backup. The bot owner needs to fix it."
            ) from e2
    for cfg in data.values():
        _upgrade(cfg)
    return data


def _save_guild_config(data: dict) -> None:
    # Keep the last good version, but never replace it with a damaged one
    try:
        _read(GUILD_CONFIG_FILE)
        shutil.copyfile(GUILD_CONFIG_FILE, GUILD_CONFIG_FILE + ".bak")
    except (OSError, ValueError):
        pass
    # Write to a second file first so a crash can't leave a half-written config
    tmp = GUILD_CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, GUILD_CONFIG_FILE)


def _upgrade(cfg: dict) -> None:
    """Convert the old fixed "characters" roster so saved servers also get the new toons."""
    cfg.pop("waitroom_channel_id", None)  # waiting rooms were removed
    if "characters" not in cfg and "character_emojis" not in cfg:
        return
    old_roster = {toons.canonical(n): s for n, s in cfg.pop("characters", {}).items()}
    if old_roster:
        cfg["toon_slots"] = {n: s for n, s in old_roster.items() if n in toons.PLAYABLE}
        cfg["custom_toons"] = {n: s for n, s in old_roster.items() if n not in toons.PLAYABLE}
        cfg["default_team"] = list(old_roster)
    cfg["emoji_overrides"] = {
        toons.canonical(n): e
        for n, e in cfg.pop("character_emojis", {}).items()
        if _OLD_DEFAULT_EMOJIS.get(n) != e
    }


def _guild(guild_id: int) -> dict:
    return _load_guild_config().get(str(guild_id), {})


def _update(guild_id: int, **values) -> None:
    data = _load_guild_config()
    # New servers start with no host roles, so a role that happens to be called "Host" gets nothing
    data.setdefault(str(guild_id), {"host_role_ids": []}).update(values)
    _save_guild_config(data)


# Toons

def get_all_toons(guild_id: int) -> dict[str, int]:
    """Every toon this server could offer and its slots, including ones it has turned off."""
    cfg = _guild(guild_id)
    slots = {**config.TOON_SLOTS, **cfg.get("toon_slots", {})}
    return {name: slots.get(name, 1) for name in toons.PLAYABLE} | cfg.get("custom_toons", {})


def get_roster(guild_id: int) -> dict[str, int]:
    """The toons hosts can pick from, mapped to their default slots."""
    hidden = _guild(guild_id).get("hidden_toons", [])
    return {n: s for n, s in get_all_toons(guild_id).items() if n not in hidden}


def set_toon(guild_id: int, name: str, slots: int) -> None:
    cfg = _guild(guild_id)
    key = "toon_slots" if name in toons.PLAYABLE else "custom_toons"
    _update(
        guild_id,
        **{key: {**cfg.get(key, {}), name: slots}},
        hidden_toons=[n for n in cfg.get("hidden_toons", []) if n != name],
    )


def set_offered_toons(guild_id: int, group: list[str], offered: list[str]) -> None:
    """Keep only `offered` from `group`. Built-in toons get hidden; custom ones are deleted."""
    cfg = _guild(guild_id)
    removed = [n for n in group if n not in offered]
    hidden = [n for n in cfg.get("hidden_toons", []) if n not in group]
    _update(
        guild_id,
        hidden_toons=hidden + [n for n in removed if n in toons.PLAYABLE],
        custom_toons={n: s for n, s in cfg.get("custom_toons", {}).items() if n not in removed},
        emoji_overrides={
            n: e for n, e in cfg.get("emoji_overrides", {}).items()
            if n not in removed or n in toons.PLAYABLE
        },
    )


# Emoji overrides

def get_emoji_overrides(guild_id: int) -> dict[str, str]:
    """Server emoji names by toon. An empty string means "show the name, not an emoji"."""
    return _guild(guild_id).get("emoji_overrides", {})


def set_emoji_override(guild_id: int, toon: str, emoji: str | None) -> None:
    overrides = {n: e for n, e in get_emoji_overrides(guild_id).items() if n != toon}
    if emoji is not None:
        overrides[toon] = emoji
    _update(guild_id, emoji_overrides=overrides)


# Server settings

def get_casual_roles(guild_id: int) -> list[str]:
    return list(_guild(guild_id).get("casual_roles", config.CASUAL_ROLES))


def set_casual_roles(guild_id: int, roles: list[str]) -> None:
    _update(guild_id, casual_roles=roles)


def get_host_role_ids(guild_id: int) -> list[int]:
    return _guild(guild_id).get("host_role_ids", [])


def set_host_role_ids(guild_id: int, role_ids: list[int]) -> None:
    _update(guild_id, host_role_ids=role_ids)


def needs_host_roles(guild_id: int) -> bool:
    """True for servers saved by an older version, which matched host roles by name."""
    data = _load_guild_config()
    return str(guild_id) in data and "host_role_ids" not in data[str(guild_id)]


def get_ping_role_id(guild_id: int) -> int | None:
    return _guild(guild_id).get("ping_role_id")


def set_ping_role_id(guild_id: int, role_id: int | None) -> None:
    _update(guild_id, ping_role_id=role_id)


def get_run_ping_time(guild_id: int, role_id: int) -> int:
    return _guild(guild_id).get("run_ping_times", {}).get(str(role_id), 0)


def set_run_ping_time(guild_id: int, role_id: int, timestamp: int) -> None:
    ping_times = _guild(guild_id).get("run_ping_times", {})
    ping_times[str(role_id)] = timestamp
    _update(guild_id, run_ping_times=ping_times)


def get_ptt_role_ids(guild_id: int) -> list[int] | None:
    """Roles that skip push-to-talk, or None if the server never picked any."""
    return _guild(guild_id).get("ptt_role_ids")


def set_ptt_role_ids(guild_id: int, role_ids: list[int]) -> None:
    _update(guild_id, ptt_role_ids=role_ids)


# Voice channels being used by runs, with the name and voice settings to put back

def get_all_borrowed(guild_id: int) -> dict[int, dict]:
    return {int(c): v for c, v in _guild(guild_id).get("borrowed_channels", {}).items()}


def get_borrowed(guild_id: int, channel_id: int) -> dict | None:
    return get_all_borrowed(guild_id).get(channel_id)


def set_borrowed(guild_id: int, channel_id: int, original: dict | None) -> None:
    borrowed = get_all_borrowed(guild_id)
    if original is None:
        if borrowed.pop(channel_id, None) is None:
            return
    else:
        borrowed[channel_id] = original
    _update(guild_id, borrowed_channels={str(c): v for c, v in borrowed.items()})


# Signup channels whose posting permissions need to be restored

def get_signup_chat_locks(guild_id: int) -> dict:
    return _guild(guild_id).get("signup_chat_locks", {})


def set_signup_chat_lock(guild_id: int, channel_id: int, snapshot: dict | None) -> None:
    locks = get_signup_chat_locks(guild_id)
    if snapshot is None:
        locks.pop(str(channel_id), None)
    else:
        locks[str(channel_id)] = snapshot
    _update(guild_id, signup_chat_locks=locks)


# Run nicknames waiting to be restored

def get_run_nicknames(guild_id: int) -> dict:
    return _guild(guild_id).get("run_nicknames", {})


def set_run_nickname(guild_id: int, member_id: int, record: dict | None) -> None:
    nicknames = get_run_nicknames(guild_id)
    if record is None:
        nicknames.pop(str(member_id), None)
    else:
        nicknames[str(member_id)] = record
    _update(guild_id, run_nicknames=nicknames)


# Remembered run setups

def get_last_setup(guild_id: int, user_id: int) -> dict:
    return _guild(guild_id).get("last_setups", {}).get(str(user_id), {})


def set_last_setup(guild_id: int, user_id: int, setup: dict) -> None:
    _update(guild_id, last_setups={**_guild(guild_id).get("last_setups", {}), str(user_id): setup})


def get_default_team(guild_id: int) -> list[str]:
    return _guild(guild_id).get("default_team", config.DEFAULT_TEAM)
