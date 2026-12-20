"""Everything the app does, without any UI. Used by both the GUI and the CLI."""
import time

from . import audio, chains, headsetctl, presets, services, state


class Core:
    def __init__(self):
        self.state = state.load()
        self.sinks, self.sources, self.streams = [], [], []
        self.game = self.voice = self.mic = self.mic_jack = None
        self.headset_info = None
        self.error = ""

    # ------------------------------------------------------------------ basics
    def save(self):
        state.save(self.state)

    def refresh(self, streams=False):
        try:
            self.sinks = audio.sinks()
            self.sources = audio.sources()
            if streams:
                self.streams = audio.streams()
            self.error = ""
        except audio.AudioError as e:
            self.error = str(e)
            return
        d = self.state["devices"]
        self.game, self.voice = audio.find_headset(self.sinks, d["game_sink"], d["voice_sink"])
        self.mic = audio.find_mic(self.sources, d["mic_source"])
        self.mic_jack = audio.find_mic_jack(self.sinks)

    def refresh_headset_info(self):
        self.headset_info = headsetctl.status()
        return self.headset_info

    def has(self, kind, name):
        return any(d.name == name for d in (self.sinks if kind == "sink" else self.sources))

    def _wait_for(self, kind, name, timeout=4.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            devs = audio.sinks() if kind == "sink" else audio.sources()
            if any(d.name == name for d in devs):
                return True
            time.sleep(0.2)
        return False

    @property
    def eq_running(self):
        return self.has("sink", chains.HEADSET_SINK)

    @property
    def mic_running(self):
        return self.has("source", chains.MIC_SOURCE)

    # ------------------------------------------------------------------ headset
    def headset_levels(self):
        h = self.state["headset"]
        master, bal = h["master"], h["balance"]
        game = master * (1 - max(0, -bal) / 100)
        voice = master * (1 - max(0, bal) / 100)
        return round(game), round(voice)

    def apply_headset_volume(self):
        g, v = self.headset_levels()
        if self.game:
            audio.set_volume("sink", self.game.name, g)
        if self.voice:
            audio.set_volume("sink", self.voice.name, v)

    def apply_headset_eq(self):
        """(Re)start or stop the EQ chain to match settings."""
        h = self.state["headset"]
        if h["eq_enabled"] and self.game:
            chains.write("headset", chains.headset_conf(self.game.name, h["eq_bands"]))
            services.restart("headset")
            if self._wait_for("sink", chains.HEADSET_SINK):
                self.apply_eq_default()
            else:
                raise RuntimeError("The EQ sink didn't appear. Check `journalctl --user -u "
                                   "tonedeck-chain@headset`.")
        else:
            was_default = audio.get_default("sink") == chains.HEADSET_SINK
            services.stop("headset")
            if was_default and self.game:
                audio.set_default("sink", self.game.name)

    def apply_eq_default(self):
        h = self.state["headset"]
        cur = audio.get_default("sink")
        if h["eq_enabled"] and h["eq_default"]:
            if cur != chains.HEADSET_SINK:
                audio.set_default("sink", chains.HEADSET_SINK)
        elif cur == chains.HEADSET_SINK and self.game:
            audio.set_default("sink", self.game.name)

    def live_headset_eq(self):
        """Push band gains to the running chain without restarting it."""
        h = self.state["headset"]
        if not (h["eq_enabled"] and self.game):
            return
        chains.write("headset", chains.headset_conf(self.game.name, h["eq_bands"]))
        audio.pw_set_params([chains.HEADSET_SINK, chains.HEADSET_OUT],
                            chains.headset_params(h["eq_bands"]))

    def set_eq_preset(self, name):
        if name in presets.HEADSET_PRESETS:
            self.state["headset"]["eq_preset"] = name
            self.state["headset"]["eq_bands"] = list(presets.HEADSET_PRESETS[name])

    def apply_sidetone(self):
        headsetctl.set_sidetone(self.state["headset"]["sidetone"])

    # ------------------------------------------------------------------ mic
    def apply_mic_gain(self):
        m = self.state["mic"]
        if self.mic:
            audio.set_volume("source", self.mic.name, m["gain"])

    def set_mic_mute(self, mute):
        if self.mic:
            audio.set_mute("source", self.mic.name, mute)

    def apply_mic_chain(self):
        m = self.state["mic"]
        if m["processing"] and self.mic:
            chains.write("mic", chains.mic_conf(self.mic.name, m))
            services.restart("mic")
            if not self._wait_for("source", chains.MIC_SOURCE):
                raise RuntimeError("The processed mic didn't appear. Check `journalctl --user "
                                   "-u tonedeck-chain@mic`.")
            self.apply_mic_default()
        else:
            was_default = audio.get_default("source") == chains.MIC_SOURCE
            services.stop("mic")
            if was_default and self.mic:
                audio.set_default("source", self.mic.name)
        self.refresh()
        if m["monitor"]:
            self.apply_monitor()

    def apply_mic_default(self):
        m = self.state["mic"]
        cur = audio.get_default("source")
        if m["processing"] and m["default_source"]:
            if cur != chains.MIC_SOURCE:
                audio.set_default("source", chains.MIC_SOURCE)
        elif cur == chains.MIC_SOURCE and self.mic:
            audio.set_default("source", self.mic.name)

    def live_mic(self):
        m = self.state["mic"]
        if not (m["processing"] and self.mic):
            return
        chains.write("mic", chains.mic_conf(self.mic.name, m))
        audio.pw_set_params([chains.MIC_IN, chains.MIC_SOURCE], chains.mic_params(m))

    def set_mic_preset(self, name):
        if name in presets.MIC_PRESETS:
            self.state["mic"]["eq_preset"] = name
            self.state["mic"]["eq"] = list(presets.MIC_PRESETS[name])

    def meter_source(self):
        if self.state["mic"]["processing"] and self.mic_running:
            return chains.MIC_SOURCE
        return self.mic.name if self.mic else None

    # ------------------------------------------------------------------ monitoring
    def apply_monitor(self):
        m = self.state["mic"]
        sink = self.voice or self.game
        src = self.meter_source()
        if m["monitor"] and sink and src:
            chains.write("monitor", chains.monitor_conf(src, sink.name))
            services.restart("monitor")
            for _ in range(20):
                idx = audio.find_stream_by_node(chains.MONITOR_OUT)
                if idx is not None:
                    audio.set_stream_volume(idx, m["monitor_volume"])
                    break
                time.sleep(0.2)
        else:
            services.stop("monitor")

    def apply_monitor_volume(self):
        idx = audio.find_stream_by_node(chains.MONITOR_OUT)
        if idx is not None:
            audio.set_stream_volume(idx, self.state["mic"]["monitor_volume"])

    # ------------------------------------------------------------------ everything
    def apply_all(self, volumes=True):
        """Bring the sound system in line with saved settings. Returns warnings."""
        warnings = []
        self.refresh()
        if self.error:
            return [self.error]
        steps = [("headset EQ", self.apply_headset_eq), ("mic processing", self.apply_mic_chain)]
        if volumes:
            steps = [("headset volume", self.apply_headset_volume),
                     ("mic gain", self.apply_mic_gain)] + steps
        if not self.state["mic"]["monitor"]:
            steps.append(("mic monitor", self.apply_monitor))
        for label, fn in steps:
            try:
                fn()
            except Exception as e:  # keep going; report at the end
                warnings.append(f"{label}: {e}")
        if not self.game:
            warnings.append("Astro A50 not found (is the base station plugged in?)")
        if not self.mic:
            warnings.append("Blue Yeti not found")
        return warnings
