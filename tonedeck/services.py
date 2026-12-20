"""Keep filter chains running.

With a systemd user session each chain is a `tonedeck-chain@<name>` unit tied
to pipewire.service, so it survives logout/reboot and PipeWire restarts.
Without systemd, chains run as detached child processes (re-run
`tonedeck apply` at login to bring them back).
"""
import os
import shutil
import signal
import subprocess
from pathlib import Path

from .state import CACHE_DIR, CHAIN_DIR, CONFIG_DIR

UNIT_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user"
UNIT_NAME = "tonedeck-chain@.service"


def _pipewire():
    return shutil.which("pipewire") or "/usr/bin/pipewire"


def _systemctl(*args, check=False):
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                              timeout=15, check=check)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


_SYSTEMD = None


def has_systemd():
    global _SYSTEMD
    if _SYSTEMD is None:
        p = _systemctl("show-environment")
        _SYSTEMD = bool(p and p.returncode == 0)
    return _SYSTEMD


def _unit_text():
    return f"""[Unit]
Description=Tonedeck audio chain (%i)
After=pipewire.service pipewire-pulse.service wireplumber.service
BindsTo=pipewire.service

[Service]
Type=simple
ExecStart={_pipewire()} -c {CHAIN_DIR}/%i.conf
Restart=on-failure
RestartSec=2

[Install]
WantedBy=pipewire.service
"""


def _ensure_unit():
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    path = UNIT_DIR / UNIT_NAME
    text = _unit_text()
    if not path.exists() or path.read_text() != text:
        path.write_text(text)
        _systemctl("daemon-reload")


def _unit(name):
    return f"tonedeck-chain@{name}.service"


# --------------------------------------------------------------------------- fallback

def _pidfile(name):
    return CACHE_DIR / f"{name}.pid"


def _fallback_pid(name):
    try:
        pid = int(_pidfile(name).read_text())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
        if f"{name}.conf" in cmd:
            return pid
    except (OSError, ValueError):
        pass
    return None


def _fallback_stop(name):
    pid = _fallback_pid(name)
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    _pidfile(name).unlink(missing_ok=True)


def _fallback_start(name):
    _fallback_stop(name)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    log = open(CACHE_DIR / f"{name}.log", "ab")
    p = subprocess.Popen([_pipewire(), "-c", str(CHAIN_DIR / f"{name}.conf")],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    _pidfile(name).write_text(str(p.pid))


# --------------------------------------------------------------------------- public

def restart(name):
    if has_systemd():
        _ensure_unit()
        _systemctl("enable", _unit(name))
        p = _systemctl("restart", _unit(name))
        if p is None or p.returncode != 0:
            raise RuntimeError(f"Could not start {_unit(name)}: {(p.stderr if p else '').strip()}")
    else:
        _fallback_start(name)


def stop(name):
    if has_systemd():
        _systemctl("disable", "--now", _unit(name))
    _fallback_stop(name)


def is_running(name):
    if has_systemd():
        p = _systemctl("is-active", _unit(name))
        if p and p.stdout.strip() == "active":
            return True
    return _fallback_pid(name) is not None


def remove_all():
    for name in ("headset", "mic", "monitor"):
        stop(name)
    (UNIT_DIR / UNIT_NAME).unlink(missing_ok=True)
    if has_systemd():
        _systemctl("daemon-reload")
