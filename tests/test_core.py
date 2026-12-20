import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()

from tonedeck import audio, chains, presets, spajson, state  # noqa: E402


def dev(name, desc, kind="sink", **props):
    return audio.Device(index=0, name=name, description=desc, kind=kind, props=props)


class Matching(unittest.TestCase):
    def test_game_and_voice_by_label(self):
        sinks = [dev("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in Audio"),
                 dev("alsa_output.usb-Astro_Gaming_Astro_A50-01.analog-stereo", "ASTRO A50 Voice"),
                 dev("alsa_output.usb-Astro_Gaming_Astro_A50-00.analog-stereo", "ASTRO A50 Game")]
        game, voice = audio.find_headset(sinks)
        self.assertEqual(game.description, "ASTRO A50 Game")
        self.assertEqual(voice.description, "ASTRO A50 Voice")

    def test_unlabelled_pair_and_chat_wording(self):
        sinks = [dev("usb-Astro_A50-a", "A50 Analog Stereo"),
                 dev("usb-Astro_A50-b", "A50 Chat")]
        game, voice = audio.find_headset(sinks)
        self.assertEqual(game.name, "usb-Astro_A50-a")
        self.assertEqual(voice.name, "usb-Astro_A50-b")

    def test_overrides_and_ignore_own_nodes(self):
        sinks = [dev(chains.HEADSET_SINK, "A50 Game (Tonedeck EQ)"),
                 dev("x", "ASTRO A50 Game"), dev("y", "Speakers")]
        game, voice = audio.find_headset(sinks)
        self.assertEqual(game.name, "x")
        self.assertIsNone(voice)
        game, voice = audio.find_headset(sinks, "y", "x")
        self.assertEqual((game.name, voice.name), ("y", "x"))

    def test_yeti(self):
        srcs = [dev("alsa_input.usb-Blue_Microphones_Yeti_Stereo_Microphone_REV8-00.analog-stereo",
                    "Yeti Stereo Microphone Analog Stereo", "source")]
        self.assertIsNotNone(audio.find_mic(srcs))
        self.assertIsNone(audio.find_mic([dev("webcam", "C920", "source")]))


class Configs(unittest.TestCase):
    def test_headset_conf(self):
        bands = presets.HEADSET_PRESETS["Bass Boost"]
        text = chains.headset_conf("a50_game", bands)
        self.assertIn('target.object = "a50_game"', text)
        self.assertIn("band10", text)
        self.assertEqual(text.count("{"), text.count("}"))
        self.assertEqual(chains.headset_preamp(bands), -6)
        self.assertEqual(chains.headset_params(bands)["band1:Gain"], 6.0)

    def test_mic_conf_without_plugins(self):
        os.environ["LADSPA_PATH"] = "/nonexistent"
        m = dict(state.DEFAULTS["mic"])
        orig = chains.find_ladspa
        chains.find_ladspa = lambda _f: None
        try:
            text = chains.mic_conf("yeti", m)
            params = chains.mic_params(m)
        finally:
            chains.find_ladspa = orig
        self.assertNotIn("ladspa", text)
        self.assertIn("bq_highpass", text)
        self.assertNotIn("comp:Ratio (1:n)", params)
        self.assertEqual(text.count("["), text.count("]"))

    def test_spajson_quoting(self):
        out = spajson.dumps({"a b": 'x"y', "n": 1.5, "t": True, "l": [1, "z"]})
        self.assertIn('"a b" = "x\\"y"', out)
        self.assertIn("t = true", out)
        self.assertIn('l = [ 1 "z" ]', out)


class State(unittest.TestCase):
    def test_merge_and_profiles(self):
        s = state.load()
        s["headset"]["master"] = 33
        s["devices"]["game_sink"] = "mine"
        state.save_profile("Gaming", s)
        s2 = state.load()
        s2["devices"]["game_sink"] = "other"
        loaded = state.load_profile("Gaming", s2)
        self.assertEqual(loaded["headset"]["master"], 33)
        self.assertEqual(loaded["devices"]["game_sink"], "other")  # devices aren't in profiles
        self.assertIn("Gaming", state.list_profiles())
        state.delete_profile("Gaming")
        self.assertNotIn("Gaming", state.list_profiles())

    def test_balance(self):
        from tonedeck.core import Core
        c = Core()
        c.state["headset"].update(master=80, balance=50)
        self.assertEqual(c.headset_levels(), (80, 40))
        c.state["headset"]["balance"] = -25
        self.assertEqual(c.headset_levels(), (60, 80))


if __name__ == "__main__":
    unittest.main()
