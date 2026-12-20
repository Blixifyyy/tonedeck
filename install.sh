#!/usr/bin/env bash
# Install Tonedeck for the current user (no root needed).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/tonedeck"
BIN="$HOME/.local/bin"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

if [[ "${1:-}" == "--uninstall" ]]; then
    "$BIN/tonedeck" uninstall-services 2>/dev/null || true
    rm -rf "$PREFIX" "$BIN/tonedeck" "$APPS/io.github.tonedeck.Tonedeck.desktop"
    echo "Removed Tonedeck. Settings are kept in ~/.config/tonedeck (delete it to reset)."
    exit 0
fi

# Use a system Python that has the distro's GTK bindings.
GTKCHECK='import gi; gi.require_version("Gtk","4.0"); gi.require_version("Adw","1"); from gi.repository import Gtk, Adw'
PY=""
for cand in /usr/bin/python3 /usr/bin/python3.*; do
    [[ "$cand" == *-config ]] && continue
    if [[ -x "$cand" ]] && "$cand" -c "$GTKCHECK" 2>/dev/null; then PY="$cand"; break; fi
done
missing=()
[[ -n "$PY" ]] || missing+=("GTK4 + libadwaita Python bindings")
command -v pactl    >/dev/null || missing+=("pactl")
command -v pw-cli   >/dev/null || missing+=("pw-cli / pw-dump")
command -v pipewire >/dev/null || missing+=("pipewire")
pactl info 2>/dev/null | grep -qi pipewire || echo "warning: your sound server doesn't look like PipeWire; EQ and mic effects need PipeWire."

if ((${#missing[@]})); then
    echo "Missing: ${missing[*]}"
    echo
    echo "  Fedora:        sudo dnf install python3-gobject gtk4 libadwaita pipewire-utils pulseaudio-utils"
    echo "  Arch:          sudo pacman -S python-gobject gtk4 libadwaita pipewire libpulse"
    echo "  Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pipewire-bin pulseaudio-utils"
    exit 1
fi

mkdir -p "$PREFIX" "$BIN" "$APPS"
rm -rf "$PREFIX/tonedeck"
cp -r "$SRC/tonedeck" "$PREFIX/"
find "$PREFIX" -name __pycache__ -prune -exec rm -rf {} +

cat > "$BIN/tonedeck" <<EOF
#!/bin/sh
PYTHONPATH="$PREFIX\${PYTHONPATH:+:\$PYTHONPATH}" exec $PY -m tonedeck "\$@"
EOF
chmod +x "$BIN/tonedeck"

cat > "$APPS/io.github.tonedeck.Tonedeck.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Tonedeck
Comment=Headset EQ, mic effects and audio routing
Exec=$BIN/tonedeck
Icon=audio-headphones
Categories=AudioVideo;Audio;Settings;
Keywords=headset;eq;equalizer;microphone;astro;yeti;
EOF

echo "Installed. Launch “Tonedeck” from your app menu, or run: tonedeck"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "(add $BIN to your PATH to use the tonedeck command)";; esac

echo
for opt in librnnoise_ladspa.so:"noise suppression (noise-suppression-for-voice)" \
           sc4m_1916.so:"compressor (swh-plugins)"; do
    f="${opt%%:*}"; what="${opt#*:}"
    found=""
    for d in ${LADSPA_PATH:+${LADSPA_PATH//:/ }} "$HOME/.ladspa" /usr/lib/ladspa /usr/lib64/ladspa \
             /usr/local/lib/ladspa /usr/lib/x86_64-linux-gnu/ladspa; do
        [[ -f "$d/$f" ]] && found="$d/$f" && break
    done
    [[ -n "$found" ]] && echo "  ✓ $what" || echo "  – optional: $what not found"
done
command -v headsetcontrol >/dev/null && echo "  ✓ HeadsetControl" \
    || echo "  – optional: HeadsetControl (battery/sidetone, if your A50 generation is supported)"
