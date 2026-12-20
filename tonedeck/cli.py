"""Command line entry point."""
import argparse
import sys

from . import __version__


def main(argv=None):
    p = argparse.ArgumentParser(prog="tonedeck",
                                description="Headset & mic control for Linux (PipeWire).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="open the window (default)")
    sub.add_parser("apply", help="re-apply saved settings (filters, volumes)")
    sub.add_parser("status", help="show detected devices and running filters")
    eq = sub.add_parser("eq", help="set the headset EQ preset")
    eq.add_argument("preset", nargs="?")
    pr = sub.add_parser("profile", help="list, load or save profiles")
    pr.add_argument("action", choices=["list", "load", "save", "delete"])
    pr.add_argument("name", nargs="?")
    sub.add_parser("uninstall-services", help="stop all filters and remove the systemd unit")
    a = p.parse_args(argv)

    if a.cmd in (None, "gui"):
        from .ui import main as gui
        return gui()

    from . import headsetctl, presets, services, state
    from .core import Core
    core = Core()

    if a.cmd == "apply":
        warnings = core.apply_all()
        for w in warnings:
            print("warning:", w, file=sys.stderr)
        return 0

    if a.cmd == "status":
        core.refresh()
        if core.error:
            print("error:", core.error)
            return 1
        show = lambda d: f"{d.description}  [{d.name}]" if d else "not found"
        print("A50 game   :", show(core.game))
        print("A50 voice  :", show(core.voice))
        print("Yeti input :", show(core.mic))
        print("Yeti jack  :", show(core.mic_jack))
        print("EQ sink    :", "running" if core.eq_running else "off")
        print("Mic effects:", "running" if core.mic_running else "off")
        print("Monitor    :", "running" if services.is_running("monitor") else "off")
        info = headsetctl.status()
        if info and info.battery >= 0:
            print("Battery    :", f"{info.battery}%", "(charging)" if info.charging else "")
        return 0

    if a.cmd == "eq":
        if a.preset not in presets.HEADSET_PRESETS:
            print("presets:", ", ".join(presets.HEADSET_PRESETS))
            return 0 if a.preset is None else 1
        core.refresh()
        core.set_eq_preset(a.preset)
        core.state["headset"]["eq_enabled"] = True
        core.save()
        if core.eq_running:
            core.live_headset_eq()
        else:
            core.apply_headset_eq()
        return 0

    if a.cmd == "profile":
        if a.action == "list":
            print("\n".join(state.list_profiles()) or "(no profiles)")
            return 0
        if not a.name:
            p.error("profile name required")
        if a.action == "save":
            state.save_profile(a.name, core.state)
        elif a.action == "delete":
            state.delete_profile(a.name)
        else:
            core.state = state.load_profile(a.name, core.state)
            core.save()
            for w in core.apply_all():
                print("warning:", w, file=sys.stderr)
        return 0

    if a.cmd == "uninstall-services":
        services.remove_all()
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
