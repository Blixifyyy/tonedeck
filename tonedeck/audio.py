"""Talking to the sound server.

Volumes, mutes, defaults and stream routing go through `pactl` (the PulseAudio
API, served by pipewire-pulse). Live filter parameters go through `pw-cli`.
"""
import json
import shutil
import subprocess
from dataclasses import dataclass, field


class AudioError(RuntimeError):
    pass


def run(args, timeout=5, check=True):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise AudioError(f"'{args[0]}' is not installed")
    except subprocess.TimeoutExpired:
        raise AudioError(f"'{' '.join(args)}' timed out")
    if check and p.returncode != 0:
        raise AudioError((p.stderr or p.stdout).strip() or f"{args[0]} exited with {p.returncode}")
    return p


def have(tool):
    return shutil.which(tool) is not None


# --------------------------------------------------------------------------- pactl

@dataclass
class Device:
    index: int
    name: str
    description: str
    kind: str                     # "sink" or "source"
    volume: int = 0               # average %, all channels
    mute: bool = False
    props: dict = field(default_factory=dict)

    @property
    def is_monitor(self):
        return self.props.get("device.class") == "monitor" or self.name.endswith(".monitor")

    @property
    def is_ours(self):
        return self.name.startswith("tonedeck_")

    @property
    def text(self):
        p = self.props
        return " ".join([self.name, self.description, p.get("device.product.name", ""),
                         p.get("device.description", ""), p.get("device.profile.description", "")]).lower()


@dataclass
class Stream:
    index: int
    sink: int
    app: str
    title: str
    props: dict = field(default_factory=dict)


def _avg_volume(vol):
    vals = []
    for ch in (vol or {}).values():
        try:
            vals.append(int(str(ch.get("value_percent", "0")).rstrip("%")))
        except (ValueError, AttributeError):
            pass
    return round(sum(vals) / len(vals)) if vals else 0


def _pactl_json(what):
    out = run(["pactl", "-f", "json", "list", what]).stdout
    try:
        return json.loads(out) if out.strip() else []
    except ValueError as e:
        raise AudioError(f"Could not parse pactl output for {what}: {e}")


def _devices(kind):
    items = _pactl_json(kind + "s")
    return [Device(index=d.get("index", -1), name=d.get("name", ""),
                   description=d.get("description", "") or d.get("name", ""),
                   kind=kind, volume=_avg_volume(d.get("volume")), mute=bool(d.get("mute")),
                   props=d.get("properties") or {}) for d in items]


def sinks():
    return _devices("sink")


def sources():
    return [d for d in _devices("source") if not d.is_monitor]


def streams():
    """Application playback streams (excluding our own plumbing)."""
    out = []
    for s in _pactl_json("sink-inputs"):
        p = s.get("properties") or {}
        if str(p.get("node.name", "")).startswith("tonedeck_"):
            continue
        app = p.get("application.name") or p.get("application.process.binary") or "Unknown"
        out.append(Stream(index=s.get("index", -1), sink=s.get("sink", -1), app=app,
                          title=p.get("media.name", ""), props=p))
    return out


def find_stream_by_node(node_name):
    for s in _pactl_json("sink-inputs"):
        if (s.get("properties") or {}).get("node.name") == node_name:
            return s.get("index")
    return None


def set_volume(kind, name, percent):
    percent = max(0, min(150, int(round(percent))))
    run(["pactl", f"set-{kind}-volume", name, f"{percent}%"])


def set_mute(kind, name, mute):
    run(["pactl", f"set-{kind}-mute", name, "1" if mute else "0"])


def set_stream_volume(index, percent):
    run(["pactl", "set-sink-input-volume", str(index), f"{int(percent)}%"])


def get_default(kind):
    return run(["pactl", f"get-default-{kind}"], check=False).stdout.strip()


def set_default(kind, name):
    run(["pactl", f"set-default-{kind}", name])


def move_stream(index, sink_name):
    run(["pactl", "move-sink-input", str(index), sink_name])


# --------------------------------------------------------------------------- device matching

def _by_name(devs, name):
    return next((d for d in devs if d.name == name), None) if name else None


def find_headset(sink_list, game_override="", voice_override=""):
    """Return (game_sink, voice_sink) for an Astro A50 base station.

    The A50 base shows up as two outputs, usually labelled "Game" and "Voice"
    (or "Chat"). Names vary by headset generation and distro, so this matches
    loosely; the Devices page lets the user pick explicitly.
    """
    cands = [s for s in sink_list if not s.is_ours and ("a50" in s.text or "astro" in s.text)]
    game = _by_name(sink_list, game_override)
    voice = _by_name(sink_list, voice_override)
    is_voice = lambda s: any(w in s.text for w in ("voice", "chat"))
    if voice is None:
        voice = next((s for s in cands if is_voice(s) and s is not game), None)
    if game is None:
        game = (next((s for s in cands if "game" in s.text and s is not voice), None)
                or next((s for s in cands if s is not voice and not is_voice(s)), None))
    if voice is None:
        voice = next((s for s in cands if s is not game), None)
    return game, voice


def find_mic(source_list, override=""):
    dev = _by_name(source_list, override)
    if dev:
        return dev
    return next((s for s in source_list if not s.is_ours and "yeti" in s.text), None)


def find_mic_jack(sink_list):
    """The Yeti's own headphone jack (a USB playback device)."""
    return next((s for s in sink_list if not s.is_ours and "yeti" in s.text), None)


# --------------------------------------------------------------------------- pw-cli

def pw_node_ids(names):
    out = run(["pw-dump"], timeout=8).stdout
    ids = []
    for obj in json.loads(out or "[]"):
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("node.name") in names:
            ids.append(obj["id"])
    return ids


def pw_set_params(node_names, params):
    """Change filter-chain controls on a running chain, e.g. {"band1:Gain": 3.0}."""
    if not params:
        return False
    from .spajson import dumps_inline
    flat = []
    for k, v in params.items():
        flat += [k, float(v)]
    pod = "{ params = " + dumps_inline(flat) + " }"
    ids = pw_node_ids(set(node_names))
    for i in ids:
        run(["pw-cli", "set-param", str(i), "Props", pod], check=False)
    return bool(ids)
