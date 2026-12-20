"""Optional HeadsetControl integration (battery, sidetone).

https://github.com/Sapd/HeadsetControl talks the vendor HID protocol. Whether
your A50 generation is supported depends on your HeadsetControl version; if it
isn't, these features are simply hidden.
"""
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field


@dataclass
class HeadsetInfo:
    name: str = ""
    battery: int = -1             # %, -1 = unknown
    charging: bool = False
    capabilities: set = field(default_factory=set)

    @property
    def sidetone(self):
        return "sidetone" in self.capabilities


def available():
    return shutil.which("headsetcontrol") is not None


def _run(*args):
    try:
        return subprocess.run(["headsetcontrol", *args], capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def status():
    """Return HeadsetInfo, or None when no supported headset is connected."""
    if not available():
        return None
    p = _run("-o", "json")
    if p and p.returncode == 0 and p.stdout.lstrip().startswith("{"):
        try:
            data = json.loads(p.stdout)
        except ValueError:
            data = {}
        devs = data.get("devices") or []
        if not devs:
            return None
        d = devs[0]
        caps = {str(c).lower().replace("cap_", "") for c in
                (d.get("capabilities_str") or []) + (d.get("capabilities") or [])}
        bat = d.get("battery") or {}
        level = bat.get("level", -1)
        return HeadsetInfo(name=d.get("product") or d.get("device") or "Headset",
                           battery=level if isinstance(level, int) else -1,
                           charging="CHARGING" in str(bat.get("status", "")).upper(),
                           capabilities=caps)
    # Older HeadsetControl without JSON output.
    p = _run("-b")
    if not p or p.returncode != 0:
        return None
    info = HeadsetInfo(name="Headset", capabilities={"battery"})
    m = re.search(r"Battery:\s*(\d+)%", p.stdout)
    if m:
        info.battery = int(m.group(1))
    info.charging = "charging" in p.stdout.lower()
    caps = _run("-?")
    if caps and "sidetone" in (caps.stdout or "").lower():
        info.capabilities.add("sidetone")
    return info


def set_sidetone(level):
    p = _run("-s", str(max(0, min(128, int(level)))))
    if not p or p.returncode != 0:
        raise RuntimeError((p.stderr if p else "headsetcontrol failed").strip())
