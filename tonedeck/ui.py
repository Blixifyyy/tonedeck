"""GTK4 / libadwaita interface."""
import threading
from collections import OrderedDict

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import audio, chains, headsetctl, presets, services, state  # noqa: E402
from .core import Core  # noqa: E402
from .meter import LevelMeter  # noqa: E402

APP_ID = "io.github.tonedeck.Tonedeck"
CUSTOM = "Custom"


# --------------------------------------------------------------------------- background worker

class Worker:
    """One background thread; jobs with the same key collapse to the newest."""

    def __init__(self, on_error):
        self.on_error = on_error
        self._cv = threading.Condition()
        self._jobs = OrderedDict()
        threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, key, fn, done=None):
        with self._cv:
            self._jobs.pop(key, None)
            self._jobs[key] = (fn, done)
            self._cv.notify()

    def _loop(self):
        while True:
            with self._cv:
                while not self._jobs:
                    self._cv.wait()
                _, (fn, done) = self._jobs.popitem(last=False)
            try:
                res = fn()
            except Exception as e:  # report to UI
                GLib.idle_add(self.on_error, str(e))
                continue
            if done:
                GLib.idle_add(lambda d=done, r=res: (d(r), False)[1])


# --------------------------------------------------------------------------- widget helpers

def _row(cls, title="", subtitle="", **kw):
    """Rows that show text literally (app names and the like can contain '&' or '<')."""
    row = cls(**kw)
    row.set_use_markup(False)
    row.set_title(title)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def scale_row(title, subtitle, lo, hi, step, value, on_change, fmt=None, marks=()):
    row = _row(Adw.ActionRow, title=title, subtitle=subtitle or "")
    adj = Gtk.Adjustment(value=value, lower=lo, upper=hi, step_increment=step,
                         page_increment=step * 5)
    sc = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj, digits=0,
                   draw_value=False, hexpand=True, valign=Gtk.Align.CENTER)
    sc.set_size_request(300, -1)
    fmt = fmt or (lambda v: f"{v:g}")
    label = Gtk.Label(label=fmt(value), width_chars=8, xalign=1.0)
    label.add_css_class("dim-label")
    label.add_css_class("numeric")
    for m in marks:
        sc.add_mark(m, Gtk.PositionType.BOTTOM, None)

    def changed(s):
        v = round(s.get_value() / step) * step
        label.set_label(fmt(v))
        on_change(v)
    sc.connect("value-changed", changed)
    row.add_suffix(sc)
    row.add_suffix(label)
    return row, sc


def switch_row(title, subtitle, active, on_change):
    row = _row(Adw.ActionRow, title=title, subtitle=subtitle or "")
    sw = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
    sw.connect("notify::active", lambda s, _p: on_change(s.get_active()))
    row.add_suffix(sw)
    row.set_activatable_widget(sw)
    return row, sw


def combo_row(title, subtitle, items, selected, on_change):
    row = _row(Adw.ComboRow, title=title, subtitle=subtitle or "", model=Gtk.StringList.new(items))
    row.set_selected(selected)
    row.connect("notify::selected", lambda r, _p: on_change(r.get_selected()))
    return row


def info_row(title, subtitle=""):
    row = _row(Adw.ActionRow, title=title, subtitle=subtitle)
    row.set_subtitle_selectable(True)
    return row


def db(v):
    return f"{v:+.0f} dB"


def pct(v):
    return f"{v:.0f}%"


# --------------------------------------------------------------------------- window

class Window(Adw.ApplicationWindow):
    def __init__(self, app, core):
        super().__init__(application=app, title="Tonedeck", default_width=860, default_height=820)
        self.core = core
        self.quiet = False            # True while we set widgets programmatically
        self.worker = Worker(self.toast)
        self.meter = LevelMeter(lambda lvl: GLib.idle_add(self._show_level, lvl))
        self._save_id = 0
        self._stream_sig = None

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.build()

        self.connect("close-request", self._on_close)
        GLib.timeout_add_seconds(2, self._tick)
        GLib.timeout_add_seconds(30, self._tick_battery)
        self.worker.submit("refresh", lambda: core.refresh(streams=True), self._after_refresh)
        self.worker.submit("battery", core.refresh_headset_info, self._after_battery)

    # ------------------------------------------------------------------ layout
    def build(self):
        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.ViewSwitcher(stack=self.stack,
                                                 policy=Adw.ViewSwitcherPolicy.WIDE))
        tv = Adw.ToolbarView() if hasattr(Adw, "ToolbarView") else None
        if tv:
            tv.add_top_bar(header)
            tv.set_content(self.stack)
            self.toasts.set_child(tv)
        else:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(header)
            box.append(self.stack)
            self.stack.set_vexpand(True)
            self.toasts.set_child(box)

        self.stack.add_titled_with_icon(self.headset_page(), "headset", "Headset",
                                        "audio-headphones-symbolic")
        self.stack.add_titled_with_icon(self.mic_page(), "mic", "Microphone",
                                        "audio-input-microphone-symbolic")
        self.stack.add_titled_with_icon(self.routing_page(), "routing", "App Routing",
                                        "view-list-symbolic")
        self.stack.add_titled_with_icon(self.profiles_page(), "profiles", "Profiles",
                                        "document-save-symbolic")
        self.stack.add_titled_with_icon(self.devices_page(), "devices", "Devices",
                                        "preferences-system-symbolic")

    def rebuild(self):
        name = self.stack.get_visible_child_name()
        self.build()
        self.stack.set_visible_child_name(name or "headset")
        self._stream_sig = None
        self._after_refresh(None)

    # ------------------------------------------------------------------ headset page
    def headset_page(self):
        h = self.core.state["headset"]
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup(title="Astro A50")
        self.row_game = info_row("Game output", "Looking…")
        self.row_voice = info_row("Voice output", "Looking…")
        self.row_battery = info_row("Battery", "")
        self.row_battery.set_visible(False)
        for r in (self.row_game, self.row_voice, self.row_battery):
            g.add(r)
        page.add(g)

        g = Adw.PreferencesGroup(title="Volume")
        r, self.sc_master = scale_row("Master", "Sets both A50 outputs", 0, 100, 1, h["master"],
                                      self.on_master, pct)
        g.add(r)
        r, self.sc_balance = scale_row(
            "Chat / Game mix", "Left favours voice chat, right favours game", -100, 100, 1,
            h["balance"], self.on_balance,
            lambda v: "Even" if v == 0 else (f"Game {v:.0f}" if v > 0 else f"Chat {-v:.0f}"),
            marks=(0,))
        g.add(r)
        page.add(g)

        g = Adw.PreferencesGroup(title="Equalizer",
                                 description="A 10-band EQ applied to the A50 Game output.")
        r, self.sw_eq = switch_row("Enable EQ", "Adds an “A50 Game (Tonedeck EQ)” output",
                                   h["eq_enabled"], self.on_eq_enabled)
        g.add(r)
        r, self.sw_eq_default = switch_row("Use EQ as default output",
                                           "New apps and media keys go through the EQ",
                                           h["eq_default"], self.on_eq_default)
        g.add(r)
        names = list(presets.HEADSET_PRESETS) + [CUSTOM]
        sel = names.index(h["eq_preset"]) if h["eq_preset"] in names else len(names) - 1
        self.cb_eq = combo_row("Preset", "", names, sel, self.on_eq_preset)
        g.add(self.cb_eq)

        bands = Gtk.Box(spacing=4, homogeneous=True, margin_top=12, margin_bottom=12,
                        margin_start=12, margin_end=12)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.add_css_class("card")
        frame.append(bands)
        self.band_scales = []
        for i, f in enumerate(presets.HEADSET_FREQS):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            sc = Gtk.Scale(orientation=Gtk.Orientation.VERTICAL,
                           adjustment=Gtk.Adjustment(value=h["eq_bands"][i], lower=-12, upper=12,
                                                     step_increment=1, page_increment=3),
                           inverted=True, draw_value=True, digits=0, vexpand=True)
            sc.set_size_request(-1, 220)
            sc.set_value_pos(Gtk.PositionType.TOP)
            sc.add_mark(0, Gtk.PositionType.RIGHT, None)
            sc.connect("value-changed", self.on_band, i)
            lbl = Gtk.Label(label=f"{f // 1000}k" if f >= 1000 else str(f))
            lbl.add_css_class("caption")
            col.append(sc)
            col.append(lbl)
            bands.append(col)
            self.band_scales.append(sc)
        g.add(frame)
        reset = Gtk.Button(label="Reset to flat", halign=Gtk.Align.END, margin_top=6)
        reset.connect("clicked", lambda _b: self.cb_eq.set_selected(0))
        g.add(reset)
        page.add(g)

        self.grp_hc = Adw.PreferencesGroup(
            title="Headset hardware",
            description="Needs HeadsetControl with support for your A50 generation.")
        r, self.sc_sidetone = scale_row("Sidetone", "Hear your own voice in the headset", 0, 128,
                                        1, h["sidetone"], self.on_sidetone)
        self.grp_hc.add(r)
        self.grp_hc.set_visible(False)
        page.add(self.grp_hc)
        self._sync_eq_sensitivity()
        return page

    def _sync_eq_sensitivity(self):
        on = self.core.state["headset"]["eq_enabled"]
        self.sw_eq_default.set_sensitive(on)

    # ------------------------------------------------------------------ mic page
    def mic_page(self):
        m = self.core.state["mic"]
        feats = chains.mic_features(m)
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup(title="Blue Yeti")
        self.row_mic = info_row("Input", "Looking…")
        g.add(self.row_mic)
        lvl_row = _row(Adw.ActionRow, title="Level")
        self.level = Gtk.LevelBar(min_value=0, max_value=1, hexpand=True,
                                  valign=Gtk.Align.CENTER)
        self.level.set_size_request(300, -1)
        self.level.add_offset_value("low", 0.70)
        self.level.add_offset_value("high", 0.90)
        self.level.add_offset_value("full", 1.0)
        lvl_row.add_suffix(self.level)
        g.add(lvl_row)
        r, self.sc_gain = scale_row("Gain", "Mic hardware level", 0, 100, 1, m["gain"],
                                    self.on_gain, pct)
        g.add(r)
        r, self.sw_mute = switch_row("Mute", "", False, self.on_mute)
        g.add(r)
        r, self.sc_jack = scale_row("Yeti headphone jack", "Volume of the Yeti's own 3.5 mm "
                                    "output", 0, 100, 1, 50, self.on_jack, pct)
        self.row_jack = r
        r.set_visible(False)
        g.add(r)
        page.add(g)

        g = Adw.PreferencesGroup(
            title="Voice effects",
            description="Creates a “Yeti (Tonedeck processed)” mic. Pick it in Discord, OBS, "
                        "games, or make it the default below.")
        r, self.sw_proc = switch_row("Enable voice effects", "", m["processing"], self.on_proc)
        g.add(r)
        r, self.sw_mic_default = switch_row("Use processed mic as default input", "",
                                            m["default_source"], self.on_mic_default)
        g.add(r)
        page.add(g)
        self.mic_fx = []

        g = Adw.PreferencesGroup(title="Clean-up")
        r, _ = switch_row("High-pass filter", "Removes rumble, desk bumps and fan hum",
                          m["highpass"], lambda v: self.on_mic_struct("highpass", v))
        g.add(r)
        r, _ = scale_row("High-pass cutoff", "", 40, 200, 5, m["highpass_freq"],
                         lambda v: self.on_mic_live("highpass_freq", v), lambda v: f"{v:.0f} Hz")
        g.add(r)
        sub = ("AI noise removal (RNNoise). Higher strength gates more aggressively."
               if feats["rnnoise_path"] else
               "Install noise-suppression-for-voice (librnnoise_ladspa.so) to enable")
        r, _ = switch_row("Noise suppression", sub, m["denoise"],
                          lambda v: self.on_mic_struct("denoise", v))
        r.set_sensitive(bool(feats["rnnoise_path"]))
        g.add(r)
        r, _ = scale_row("Noise suppression strength", "Voice-detection threshold", 0, 95, 5,
                         m["denoise_vad"], lambda v: self.on_mic_live("denoise_vad", v), pct)
        r.set_sensitive(bool(feats["rnnoise_path"]))
        g.add(r)
        page.add(g)
        self.mic_fx.append(g)

        g = Adw.PreferencesGroup(title="Voice EQ")
        names = list(presets.MIC_PRESETS) + [CUSTOM]
        sel = names.index(m["eq_preset"]) if m["eq_preset"] in names else len(names) - 1
        self.cb_mic_eq = combo_row("Preset", "", names, sel, self.on_mic_preset)
        g.add(self.cb_mic_eq)
        self.mic_eq_scales = []
        for i, (title, sub) in enumerate([("Low / warmth", "Shelf below 150 Hz"),
                                          ("Presence", "Around 3 kHz, intelligibility"),
                                          ("Air", "Shelf above 9 kHz")]):
            r, sc = scale_row(title, sub, -12, 12, 1, m["eq"][i],
                              lambda v, i=i: self.on_mic_eq(i, v), db, marks=(0,))
            g.add(r)
            self.mic_eq_scales.append(sc)
        page.add(g)
        self.mic_fx.append(g)

        g = Adw.PreferencesGroup(title="Dynamics")
        sub = ("Evens out loud and quiet speech" if feats["sc4m_path"] else
               "Install swh-plugins (sc4m_1916.so) to enable")
        r, _ = switch_row("Compressor", sub, m["compressor"],
                          lambda v: self.on_mic_struct("compressor", v))
        r.set_sensitive(bool(feats["sc4m_path"]))
        g.add(r)
        for key, title, lo, hi, step, fmt in [
                ("comp_threshold", "Threshold", -40, 0, 1, db),
                ("comp_ratio", "Ratio", 1, 10, 0.5, lambda v: f"{v:g}:1")]:
            r, _ = scale_row(title, "", lo, hi, step, m[key],
                             lambda v, k=key: self.on_mic_live(k, v), fmt)
            r.set_sensitive(bool(feats["sc4m_path"]))
            g.add(r)
        r, _ = scale_row("Output gain", "Make-up gain after processing", -12, 18, 1,
                         m["output_gain"], lambda v: self.on_mic_live("output_gain", v), db,
                         marks=(0,))
        g.add(r)
        page.add(g)
        self.mic_fx.append(g)

        g = Adw.PreferencesGroup(title="Monitoring",
                                 description="Hear your mic, with effects, in the A50 voice "
                                             "channel.")
        r, _ = switch_row("Listen to mic", "", m["monitor"], self.on_monitor)
        g.add(r)
        r, _ = scale_row("Monitor level", "", 0, 100, 1, m["monitor_volume"],
                         self.on_monitor_volume, pct)
        g.add(r)
        page.add(g)
        self._sync_mic_sensitivity()
        return page

    def _sync_mic_sensitivity(self):
        on = self.core.state["mic"]["processing"]
        self.sw_mic_default.set_sensitive(on)
        for g in self.mic_fx:
            g.set_sensitive(on)

    # ------------------------------------------------------------------ routing page
    def routing_page(self):
        page = Adw.PreferencesPage()
        self.grp_streams = Adw.PreferencesGroup(
            title="Playing now",
            description="Send each app to an output. Tip: put game and music on the A50 Game "
                        "(or EQ) output, and Discord / TeamSpeak on A50 Voice, so the "
                        "headset's Chat/Game dial balances them.")
        self.stream_rows = []
        page.add(self.grp_streams)
        return page

    def _update_streams(self):
        sinks = [s for s in self.core.sinks if s.name != chains.HEADSET_SINK or
                 self.core.eq_running]
        sig = (tuple((s.index, s.app, s.title, s.sink) for s in self.core.streams),
               tuple(s.name for s in sinks))
        if sig == self._stream_sig:
            return
        self._stream_sig = sig
        for r in self.stream_rows:
            self.grp_streams.remove(r)
        self.stream_rows = []
        if not self.core.streams:
            r = _row(Adw.ActionRow, title="Nothing is playing")
            self.grp_streams.add(r)
            self.stream_rows.append(r)
            return
        labels = [s.description for s in sinks]
        for st in self.core.streams:
            cur = next((i for i, s in enumerate(sinks) if s.index == st.sink), 0)
            row = combo_row(st.app, st.title, labels, cur,
                            lambda i, st=st: self.on_move_stream(st, sinks[i].name))
            self.grp_streams.add(row)
            self.stream_rows.append(row)

    # ------------------------------------------------------------------ profiles page
    def profiles_page(self):
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Save current settings")
        self.entry_profile = Adw.EntryRow(title="Profile name")
        btn = Gtk.Button(label="Save", valign=Gtk.Align.CENTER)
        btn.add_css_class("suggested-action")
        btn.connect("clicked", self.on_save_profile)
        self.entry_profile.add_suffix(btn)
        self.entry_profile.connect("entry-activated", self.on_save_profile)
        g.add(self.entry_profile)
        page.add(g)
        self.grp_profiles = Adw.PreferencesGroup(title="Profiles")
        self.profile_rows = []
        page.add(self.grp_profiles)
        self._update_profiles()
        return page

    def _update_profiles(self):
        for r in self.profile_rows:
            self.grp_profiles.remove(r)
        self.profile_rows = []
        names = state.list_profiles()
        if not names:
            r = _row(Adw.ActionRow, title="No profiles yet",
                              subtitle="Save one for gaming, music, streaming…")
            self.grp_profiles.add(r)
            self.profile_rows.append(r)
        for name in names:
            r = _row(Adw.ActionRow, title=name)
            load = Gtk.Button(label="Load", valign=Gtk.Align.CENTER)
            load.connect("clicked", lambda _b, n=name: self.on_load_profile(n))
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Delete")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda _b, n=name: self.on_delete_profile(n))
            r.add_suffix(load)
            r.add_suffix(rm)
            self.grp_profiles.add(r)
            self.profile_rows.append(r)

    # ------------------------------------------------------------------ devices page
    def devices_page(self):
        page = Adw.PreferencesPage()
        self.grp_dev = Adw.PreferencesGroup(
            title="Device selection",
            description="Auto-detection looks for “A50”/“Astro” and “Yeti”. Override it here "
                        "if it picks the wrong output.")
        self.dev_rows = []
        page.add(self.grp_dev)

        g = Adw.PreferencesGroup(title="Components")
        rn, sc = chains.find_ladspa(chains.RNNOISE), chains.find_ladspa(chains.SC4M)
        for title, ok, hint in [
            ("PipeWire tools", audio.have("pw-cli") and audio.have("pipewire"),
             "Install pipewire / pipewire-utils"),
            ("pactl", audio.have("pactl"), "Install pulseaudio-utils / libpulse"),
            ("Noise suppression (RNNoise)", bool(rn), "Optional: noise-suppression-for-voice"),
            ("Compressor (swh-plugins)", bool(sc), "Optional: swh-plugins"),
            ("HeadsetControl", headsetctl.available(), "Optional: battery & sidetone"),
            ("systemd user session", services.has_systemd(),
             "Chains run as child processes; run `tonedeck apply` at login"),
        ]:
            r = _row(Adw.ActionRow, title=title, subtitle=(rn if "RNNoise" in title and rn else
                                                     sc if "swh" in title and sc else
                                                     "" if ok else hint))
            icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic" if ok else
                                                "dialog-warning-symbolic")
            r.add_suffix(icon)
            g.add(r)
        page.add(g)

        g = Adw.PreferencesGroup(title="Maintenance")
        r = _row(Adw.ActionRow, title="Re-apply everything",
                          subtitle="Rebuild filters and volumes from saved settings")
        b = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda _b: self.worker.submit("apply", self.core.apply_all,
                                                           self._after_apply))
        r.add_suffix(b)
        g.add(r)
        page.add(g)
        return page

    def _update_device_rows(self):
        sig = (tuple(s.name for s in self.core.sinks), tuple(s.name for s in self.core.sources))
        if getattr(self, "_dev_sig", None) == sig:
            return
        self._dev_sig = sig
        for r in self.dev_rows:
            self.grp_dev.remove(r)
        self.dev_rows = []
        d = self.core.state["devices"]
        sinks = [s for s in self.core.sinks if not s.is_ours]
        srcs = [s for s in self.core.sources if not s.is_ours]
        for key, title, devs in [("game_sink", "A50 Game output", sinks),
                                 ("voice_sink", "A50 Voice output", sinks),
                                 ("mic_source", "Microphone", srcs)]:
            names = [""] + [x.name for x in devs]
            labels = ["Automatic"] + [x.description for x in devs]
            if d[key] and d[key] not in names:
                names.append(d[key])
                labels.append(f"{d[key]} (disconnected)")
            row = combo_row(title, "", labels, names.index(d[key]),
                            lambda i, k=key, n=names: self.on_device(k, n[i]))
            self.grp_dev.add(row)
            self.dev_rows.append(row)

    # ------------------------------------------------------------------ periodic refresh
    def _tick(self):
        self.worker.submit("refresh", lambda: self.core.refresh(streams=True),
                           self._after_refresh)
        return True

    def _tick_battery(self):
        self.worker.submit("battery", self.core.refresh_headset_info, self._after_battery)
        return True

    def _after_refresh(self, _res):
        c = self.core
        if c.error:
            self.row_game.set_subtitle(c.error)
            return
        eq = " · EQ active" if c.eq_running else ""
        self.row_game.set_subtitle(c.game.description + eq if c.game else
                                   "Not found — is the base station plugged in and on?")
        self.row_voice.set_subtitle(c.voice.description if c.voice else "Not found")
        if c.mic:
            fx = " · effects active" if c.mic_running else ""
            self.row_mic.set_subtitle(c.mic.description + fx)
            self.quiet = True
            self.sw_mute.set_active(c.mic.mute)
            self.quiet = False
        else:
            self.row_mic.set_subtitle("Not found — is the Yeti plugged in?")
        self.row_jack.set_visible(c.mic_jack is not None)
        if c.mic_jack and not self.sc_jack.has_focus():
            self.quiet = True
            self.sc_jack.set_value(c.mic_jack.volume)
            self.quiet = False
        self.meter.start(c.meter_source())
        self._update_streams()
        self._update_device_rows()

    def _after_battery(self, info):
        if info is None:
            self.row_battery.set_visible(False)
            self.grp_hc.set_visible(False)
            return
        self.row_battery.set_visible(info.battery >= 0)
        if info.battery >= 0:
            self.row_battery.set_subtitle(f"{info.battery}%" + (" · charging" if info.charging
                                                                 else ""))
        self.grp_hc.set_visible(info.sidetone)

    def _show_level(self, dbfs):
        # map -60..0 dBFS to 0..1
        self.level.set_value(max(0.0, min(1.0, (dbfs + 60) / 60)))
        return False

    def _after_apply(self, warnings):
        self.toast("Applied" if not warnings else "; ".join(warnings))
        self._after_refresh(None)

    # ------------------------------------------------------------------ actions
    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))
        return False

    def save_soon(self):
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(400, self._save_now)

    def _save_now(self):
        self._save_id = 0
        self.core.save()
        return False

    def run(self, key, fn, done=None):
        self.save_soon()
        self.worker.submit(key, fn, done or (lambda _r: self._after_refresh(None)))

    # headset
    def on_master(self, v):
        if self.quiet:
            return
        self.core.state["headset"]["master"] = int(v)
        self.run("hs-vol", self.core.apply_headset_volume, lambda _r: None)

    def on_balance(self, v):
        if self.quiet:
            return
        self.core.state["headset"]["balance"] = int(v)
        self.run("hs-vol", self.core.apply_headset_volume, lambda _r: None)

    def on_eq_enabled(self, on):
        if self.quiet:
            return
        self.core.state["headset"]["eq_enabled"] = on
        self._sync_eq_sensitivity()
        if on and not self.core.game:
            self.toast("A50 Game output not found; EQ will start once it's connected")
        self.run("hs-eq", self.core.apply_headset_eq)

    def on_eq_default(self, on):
        if self.quiet:
            return
        self.core.state["headset"]["eq_default"] = on
        self.run("hs-eq-default", self.core.apply_eq_default)

    def on_eq_preset(self, idx):
        if self.quiet:
            return
        names = list(presets.HEADSET_PRESETS) + [CUSTOM]
        name = names[idx]
        if name == CUSTOM:
            self.core.state["headset"]["eq_preset"] = CUSTOM
            self.save_soon()
            return
        self.core.set_eq_preset(name)
        self.quiet = True
        for sc, g in zip(self.band_scales, self.core.state["headset"]["eq_bands"]):
            sc.set_value(g)
        self.quiet = False
        self.run("hs-eq-live", self.core.live_headset_eq, lambda _r: None)

    def on_band(self, sc, i):
        if self.quiet:
            return
        h = self.core.state["headset"]
        h["eq_bands"][i] = round(sc.get_value())
        if h["eq_preset"] != CUSTOM:
            h["eq_preset"] = CUSTOM
            self.quiet = True
            self.cb_eq.set_selected(len(presets.HEADSET_PRESETS))
            self.quiet = False
        self.run("hs-eq-live", self.core.live_headset_eq, lambda _r: None)

    def on_sidetone(self, v):
        if self.quiet:
            return
        self.core.state["headset"]["sidetone"] = int(v)
        self.run("sidetone", self.core.apply_sidetone, lambda _r: None)

    # mic
    def on_gain(self, v):
        if self.quiet:
            return
        self.core.state["mic"]["gain"] = int(v)
        self.run("mic-gain", self.core.apply_mic_gain, lambda _r: None)

    def on_mute(self, on):
        if self.quiet:
            return
        self.worker.submit("mic-mute", lambda: self.core.set_mic_mute(on))

    def on_jack(self, v):
        if self.quiet or not self.core.mic_jack:
            return
        name = self.core.mic_jack.name
        self.worker.submit("mic-jack", lambda: audio.set_volume("sink", name, v))

    def on_proc(self, on):
        if self.quiet:
            return
        self.core.state["mic"]["processing"] = on
        self._sync_mic_sensitivity()
        if on and not self.core.mic:
            self.toast("Yeti not found; effects will start once it's connected")
        self.meter.stop()
        self.run("mic-chain", self.core.apply_mic_chain)

    def on_mic_default(self, on):
        if self.quiet:
            return
        self.core.state["mic"]["default_source"] = on
        self.run("mic-default", self.core.apply_mic_default)

    def on_mic_struct(self, key, v):
        """A setting that adds/removes a processing stage → restart the chain."""
        if self.quiet:
            return
        self.core.state["mic"][key] = v
        if self.core.state["mic"]["processing"]:
            self.meter.stop()
            self.run("mic-chain", self.core.apply_mic_chain)
        else:
            self.save_soon()

    def on_mic_live(self, key, v):
        if self.quiet:
            return
        self.core.state["mic"][key] = v
        self.run("mic-live", self.core.live_mic, lambda _r: None)

    def on_mic_preset(self, idx):
        if self.quiet:
            return
        names = list(presets.MIC_PRESETS) + [CUSTOM]
        if names[idx] == CUSTOM:
            self.core.state["mic"]["eq_preset"] = CUSTOM
            self.save_soon()
            return
        self.core.set_mic_preset(names[idx])
        self.quiet = True
        for sc, g in zip(self.mic_eq_scales, self.core.state["mic"]["eq"]):
            sc.set_value(g)
        self.quiet = False
        self.run("mic-live", self.core.live_mic, lambda _r: None)

    def on_mic_eq(self, i, v):
        if self.quiet:
            return
        m = self.core.state["mic"]
        m["eq"][i] = v
        if m["eq_preset"] != CUSTOM:
            m["eq_preset"] = CUSTOM
            self.quiet = True
            self.cb_mic_eq.set_selected(len(presets.MIC_PRESETS))
            self.quiet = False
        self.run("mic-live", self.core.live_mic, lambda _r: None)

    def on_monitor(self, on):
        if self.quiet:
            return
        self.core.state["mic"]["monitor"] = on
        self.run("monitor", self.core.apply_monitor)

    def on_monitor_volume(self, v):
        if self.quiet:
            return
        self.core.state["mic"]["monitor_volume"] = int(v)
        self.run("monitor-vol", self.core.apply_monitor_volume, lambda _r: None)

    # routing / devices / profiles
    def on_move_stream(self, st, sink_name):
        self.worker.submit(f"move-{st.index}", lambda: audio.move_stream(st.index, sink_name))

    def on_device(self, key, name):
        if self.core.state["devices"][key] == name:
            return
        self.core.state["devices"][key] = name
        self.core.save()

        def redo():
            self.core.refresh()
            return self.core.apply_all(volumes=False)
        self.worker.submit("apply", redo, self._after_apply)

    def on_save_profile(self, *_a):
        name = self.entry_profile.get_text().strip()
        try:
            state.save_profile(name, self.core.state)
        except (ValueError, OSError) as e:
            self.toast(str(e))
            return
        self.entry_profile.set_text("")
        self._update_profiles()
        self.toast(f"Saved “{name}”")

    def on_load_profile(self, name):
        try:
            self.core.state = state.load_profile(name, self.core.state)
        except (ValueError, OSError) as e:
            self.toast(f"Could not load {name}: {e}")
            return
        self.core.save()
        self.meter.stop()
        self.rebuild()
        self.worker.submit("apply", self.core.apply_all,
                           lambda w: self.toast(f"Loaded “{name}”" + (": " + "; ".join(w)
                                                                       if w else "")))

    def on_delete_profile(self, name):
        state.delete_profile(name)
        self._update_profiles()

    def _on_close(self, *_a):
        self.meter.stop()
        if self._save_id:
            self._save_now()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.core = None

    def do_activate(self):
        win = self.get_active_window()
        if not win:
            self.core = self.core or Core()
            win = Window(self, self.core)
        win.present()


def main():
    return App().run([])
