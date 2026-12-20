"""Persistent settings and profiles (JSON under ~/.config/tonedeck)."""
import copy
import json
import os
import re
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "tonedeck"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "tonedeck"
STATE_FILE = CONFIG_DIR / "state.json"
PROFILE_DIR = CONFIG_DIR / "profiles"
CHAIN_DIR = CONFIG_DIR / "chains"

DEFAULTS = {
    # Device overrides: "" means auto-detect.
    "devices": {"game_sink": "", "voice_sink": "", "mic_source": ""},
    "headset": {
        "master": 70,          # %
        "balance": 0,          # -100 = all chat ... +100 = all game
        "eq_enabled": False,
        "eq_default": True,    # make the EQ sink the default output
        "eq_preset": "Flat",
        "eq_bands": [0] * 10,
        "sidetone": 0,         # 0-128, via HeadsetControl if supported
    },
    "mic": {
        "gain": 80,            # % (hardware capture volume)
        "processing": False,
        "default_source": True,
        "highpass": True,
        "highpass_freq": 90,
        "denoise": True,
        "denoise_vad": 60,     # rnnoise VAD threshold %, acts as a noise gate
        "eq_preset": "Broadcast",
        "eq": [3, 3, 2],       # low, presence, air (dB)
        "compressor": True,
        "comp_threshold": -22,
        "comp_ratio": 3,
        "output_gain": 0,      # dB
        "monitor": False,
        "monitor_volume": 60,  # %
    },
}

# Keys that belong to the machine, not to a profile.
_NON_PROFILE = {"devices"}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def load():
    try:
        return _merge(DEFAULTS, json.loads(STATE_FILE.read_text()))
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULTS)


def save(state):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)


def _profile_path(name):
    slug = re.sub(r"[^A-Za-z0-9 _.-]", "", name).strip()
    if not slug:
        raise ValueError("Profile name must contain letters or numbers")
    return PROFILE_DIR / f"{slug}.json"


def list_profiles():
    if not PROFILE_DIR.is_dir():
        return []
    return sorted(p.stem for p in PROFILE_DIR.glob("*.json"))


def save_profile(name, state):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in state.items() if k not in _NON_PROFILE}
    _profile_path(name).write_text(json.dumps(data, indent=2))


def load_profile(name, state):
    data = json.loads(_profile_path(name).read_text())
    data = {k: v for k, v in data.items() if k not in _NON_PROFILE}
    merged = _merge(DEFAULTS, data)
    merged["devices"] = copy.deepcopy(state["devices"])
    return merged


def delete_profile(name):
    _profile_path(name).unlink(missing_ok=True)
