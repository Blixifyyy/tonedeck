"""PipeWire filter-chain configs: headset EQ, mic processing, mic monitoring.

Each chain is a small standalone PipeWire client config that is run with
`pipewire -c <file>` (see services.py).
"""
import os
from pathlib import Path

from . import presets, spajson
from .state import CHAIN_DIR

HEADSET_SINK = "tonedeck_headset_eq"          # virtual sink apps play into
HEADSET_OUT = "tonedeck_headset_eq_out"       # its output stream -> A50 Game
MIC_IN = "tonedeck_mic_in"                    # capture stream from the Yeti
MIC_SOURCE = "tonedeck_mic"                   # virtual processed mic
MONITOR_IN = "tonedeck_monitor_in"
MONITOR_OUT = "tonedeck_monitor_out"

# --------------------------------------------------------------------------- LADSPA plugins

RNNOISE = "librnnoise_ladspa.so"   # github.com/werman/noise-suppression-for-voice
SC4M = "sc4m_1916.so"              # swh-plugins mono compressor


def ladspa_dirs():
    dirs = [d for d in os.environ.get("LADSPA_PATH", "").split(":") if d]
    dirs += [str(Path.home() / ".ladspa"), str(Path.home() / ".local/lib/ladspa"),
             "/usr/lib/ladspa", "/usr/lib64/ladspa", "/usr/local/lib/ladspa",
             "/usr/lib/x86_64-linux-gnu/ladspa", "/usr/lib/aarch64-linux-gnu/ladspa"]
    return dirs


def find_ladspa(filename):
    for d in ladspa_dirs():
        p = Path(d) / filename
        if p.is_file():
            return str(p)
    return None


# --------------------------------------------------------------------------- helpers

def _bq(name, label, freq, q=0.707, gain=0.0):
    return {"type": "builtin", "name": name, "label": label,
            "control": {"Freq": float(freq), "Q": float(q), "Gain": float(gain)}}


def _chain_links(nodes):
    """Link nodes in series using their in/out port names."""
    links = []
    for a, b in zip(nodes, nodes[1:]):
        links.append({"output": f"{a['name']}:{_port(a, 'out')}",
                      "input": f"{b['name']}:{_port(b, 'in')}"})
    return links


def _port(node, direction):
    if node["type"] == "ladspa":
        return "Output" if direction == "out" else "Input"
    return "Out" if direction == "out" else "In"


def _graph(nodes):
    return {"nodes": nodes, "links": _chain_links(nodes),
            "inputs": [f"{nodes[0]['name']}:{_port(nodes[0], 'in')}"],
            "outputs": [f"{nodes[-1]['name']}:{_port(nodes[-1], 'out')}"]}


def _conf(module):
    return spajson.dumps_conf({
        "context.properties": {"log.level": 0},
        "context.spa-libs": {"audio.convert.*": "audioconvert/libspa-audioconvert",
                             "support.*": "support/libspa-support"},
        "context.modules": [
            {"name": "libpipewire-module-rt", "args": {}, "flags": ["ifexists", "nofail"]},
            {"name": "libpipewire-module-protocol-native"},
            {"name": "libpipewire-module-client-node"},
            {"name": "libpipewire-module-adapter"},
            module,
        ],
    })


def write(name, text):
    CHAIN_DIR.mkdir(parents=True, exist_ok=True)
    path = CHAIN_DIR / f"{name}.conf"
    if not path.exists() or path.read_text() != text:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text)
        tmp.replace(path)
    return path


# --------------------------------------------------------------------------- headset EQ

def headset_preamp(bands):
    """Pull overall level down by the largest boost so boosted bands don't clip."""
    return -max([0.0] + [float(b) for b in bands])


def headset_params(bands):
    p = {"preamp:Gain": headset_preamp(bands)}
    for i, g in enumerate(bands, 1):
        p[f"band{i}:Gain"] = float(g)
    return p


def headset_conf(game_sink, bands):
    # A high shelf at 0 Hz is a plain gain stage (same trick as PipeWire's own parametric EQ).
    nodes = [_bq("preamp", "bq_highshelf", 0, 1.0, headset_preamp(bands))]
    for i, (f, g) in enumerate(zip(presets.HEADSET_FREQS, bands), 1):
        nodes.append(_bq(f"band{i}", "bq_peaking", f, presets.HEADSET_Q, g))
    return _conf({"name": "libpipewire-module-filter-chain", "args": {
        "node.description": "A50 Game (Tonedeck EQ)",
        "media.name": "A50 Game (Tonedeck EQ)",
        "filter.graph": _graph(nodes),
        "audio.channels": 2,
        "audio.position": ["FL", "FR"],
        "capture.props": {"node.name": HEADSET_SINK, "media.class": "Audio/Sink"},
        "playback.props": {"node.name": HEADSET_OUT, "node.passive": True,
                           "target.object": game_sink, "node.target": game_sink,
                           "node.dont-fallback": True, "node.dont-reconnect": True,
                           "stream.dont-remix": True},
    }})


# --------------------------------------------------------------------------- mic processing

def mic_features(m):
    """Which optional stages are actually usable."""
    rn, comp = find_ladspa(RNNOISE), find_ladspa(SC4M)
    return {"highpass": bool(m["highpass"]),
            "denoise": bool(m["denoise"] and rn), "rnnoise_path": rn,
            "compressor": bool(m["compressor"] and comp), "sc4m_path": comp}


def mic_params(m):
    f = mic_features(m)
    low, mid, high = m["eq"]
    p = {"low:Gain": low, "mid:Gain": mid, "high:Gain": high, "out:Gain": m["output_gain"]}
    if f["highpass"]:
        p["hp:Freq"] = m["highpass_freq"]
    if f["denoise"]:
        p["rnnoise:VAD Threshold (%)"] = m["denoise_vad"]
    if f["compressor"]:
        p["comp:Threshold level (dB)"] = m["comp_threshold"]
        p["comp:Ratio (1:n)"] = m["comp_ratio"]
    return p


def mic_conf(mic_source, m):
    f = mic_features(m)
    eq = presets.MIC_EQ
    low, mid, high = m["eq"]
    nodes = []
    if f["highpass"]:
        nodes.append(_bq("hp", "bq_highpass", m["highpass_freq"], 0.707))
    if f["denoise"]:
        nodes.append({"type": "ladspa", "name": "rnnoise", "plugin": f["rnnoise_path"],
                      "label": "noise_suppressor_mono",
                      "control": {"VAD Threshold (%)": float(m["denoise_vad"]),
                                  "VAD Grace Period (ms)": 200.0}})
    nodes += [_bq("low", "bq_lowshelf", eq["low"]["freq"], eq["low"]["q"], low),
              _bq("mid", "bq_peaking", eq["mid"]["freq"], eq["mid"]["q"], mid),
              _bq("high", "bq_highshelf", eq["high"]["freq"], eq["high"]["q"], high)]
    if f["compressor"]:
        nodes.append({"type": "ladspa", "name": "comp", "plugin": f["sc4m_path"], "label": "sc4m",
                      "control": {"RMS/peak": 0.3, "Attack time (ms)": 8.0,
                                  "Release time (ms)": 150.0,
                                  "Threshold level (dB)": float(m["comp_threshold"]),
                                  "Ratio (1:n)": float(m["comp_ratio"]),
                                  "Knee radius (dB)": 6.0, "Makeup gain (dB)": 0.0}})
    nodes.append(_bq("out", "bq_highshelf", 0, 1.0, m["output_gain"]))
    return _conf({"name": "libpipewire-module-filter-chain", "args": {
        "node.description": "Yeti (Tonedeck processed)",
        "media.name": "Yeti (Tonedeck processed)",
        "filter.graph": _graph(nodes),
        "audio.rate": 48000,
        "audio.channels": 1,
        "audio.position": ["MONO"],
        "capture.props": {"node.name": MIC_IN, "node.passive": True,
                          "target.object": mic_source, "node.target": mic_source,
                          "node.dont-fallback": True, "node.dont-reconnect": True},
        "playback.props": {"node.name": MIC_SOURCE, "media.class": "Audio/Source"},
    }})


# --------------------------------------------------------------------------- mic monitoring

def monitor_conf(source, sink):
    return _conf({"name": "libpipewire-module-loopback", "args": {
        "node.description": "Tonedeck mic monitor",
        "audio.channels": 1,
        "audio.position": ["MONO"],
        "capture.props": {"node.name": MONITOR_IN, "node.passive": True,
                          "target.object": source, "node.target": source,
                          "node.dont-fallback": True, "node.dont-reconnect": True},
        "playback.props": {"node.name": MONITOR_OUT, "media.role": "Communication",
                           "target.object": sink, "node.target": sink,
                           "node.dont-fallback": True, "node.dont-reconnect": True},
    }})
