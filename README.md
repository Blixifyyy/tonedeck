# Tonedeck

A G Hub-style control panel for Linux, built for an **Astro A50** headset and a
**Blue Yeti** mic. It runs on PipeWire, the default sound server on current
Fedora, Ubuntu, Arch, Mint, Pop!_OS and others.

![Headset page](docs/headset.png)

## What it does

| G Hub feature | Tonedeck |
|---|---|
| Headset EQ & presets | 10-band EQ (Flat, Bass Boost, FPS Footsteps, Music, Movie, Voice Clarity, Treble Boost, Custom), adjusted live with automatic anti-clipping preamp |
| Game / Chat mix | Master volume + Chat/Game balance across the A50's two outputs |
| Blue VO!CE-style mic effects | High-pass filter, AI noise suppression (RNNoise), 3-band voice EQ with presets, compressor, output gain, all live |
| Mic monitoring | Hear your (processed) mic in the A50 voice channel, with its own level |
| Mic gain / mute / meter | Yeti hardware gain, mute, live level meter, Yeti headphone-jack volume |
| App routing | Send each playing app to any output (e.g. game → A50 Game, Discord → A50 Voice) |
| Profiles | Save/load named setups (Gaming, Music, Streaming…) |
| Battery, sidetone | Via [HeadsetControl](https://github.com/Sapd/HeadsetControl), *if* it supports your A50 generation |

The effects show up as ordinary audio devices: **“A50 Game (Tonedeck EQ)”** and
**“Yeti (Tonedeck processed)”**. Tonedeck can make them your defaults, or you
can pick them in Discord, OBS, Steam, etc. They run as systemd user services
tied to PipeWire, so they keep working after you close the window and come
back after a reboot.

## Install

1. Dependencies:

   ```bash
   # Fedora
   sudo dnf install python3-gobject gtk4 libadwaita pipewire-utils pulseaudio-utils ladspa-swh-plugins
   # Arch
   sudo pacman -S python-gobject gtk4 libadwaita pipewire libpulse swh-plugins
   # Debian / Ubuntu (24.04+)
   sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pipewire-bin pulseaudio-utils swh-plugins
   ```

2. **Noise suppression (optional, recommended):** install
   `noise-suppression-for-voice` from your distro/AUR if it's packaged. If not, grab
   `linux-rnnoise.zip` from its
   [GitHub releases](https://github.com/werman/noise-suppression-for-voice/releases)
   and copy `ladspa/librnnoise_ladspa.so` to `~/.ladspa/`.

3. **Battery/sidetone (optional):** install `headsetcontrol`.

4. Install Tonedeck itself (per-user, no root):

   ```bash
   ./install.sh
   ```

   Launch **Tonedeck** from your app menu or run `tonedeck`. Uninstall with
   `./install.sh --uninstall`.

## Command line

```
tonedeck                 # open the window
tonedeck status          # detected devices and what's running
tonedeck apply           # re-apply saved settings
tonedeck eq "Bass Boost" # switch headset EQ preset
tonedeck profile list|save|load|delete NAME
tonedeck uninstall-services
```

## Notes and limitations

* **Detection:** Tonedeck looks for outputs named "A50"/"Astro" (split into Game
  vs Voice by name) and an input named "Yeti". The names differ between A50
  generations and distros. If it picks the wrong one, set it on the
  **Devices** page.
* **A50 onboard features** (the base station's own EQ presets, Dolby, the
  headset-mic noise gate) use Astro's private USB protocol, which only
  HeadsetControl partly implements. Tonedeck's EQ runs in software on your PC,
  which works on every A50 generation. Leave the A50's own EQ preset on its
  most neutral setting so the two don't stack.
* The Yeti's **pattern knob** and **headphone-monitor mix** are analogue and
  can't be controlled from software on any OS.
* For the A50's physical Game/Chat buttons to work as intended, route voice apps
  (Discord, TeamSpeak) to **A50 Voice** on the App Routing page, or in the app's
  own settings.
* Generated configs: `~/.config/tonedeck/chains/*.conf`. Logs:
  `journalctl --user -u 'tonedeck-chain@*'`.

## Tests

```bash
python3 -m unittest discover -s tests
```
