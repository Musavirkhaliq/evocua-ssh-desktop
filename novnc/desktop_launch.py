"""Launch Snap apps in their tracking scope while preserving the desktop bus."""

import os
from pathlib import Path
import re
import shutil
import sys
import uuid


def snap_xauthority(snap):
    """Expose the virtual Xauthority file inside a confined Snap."""
    source = os.environ.get("XAUTHORITY")
    display = os.environ.get("DISPLAY", "").removeprefix(":")
    if not source or not display.isdecimal():
        return source
    destination = Path.home() / "snap" / snap / "common" / ("evocua-Xauthority-" + display)
    if not destination.parent.is_dir():
        return source
    try:
        shutil.copyfile(source, destination)
        destination.chmod(0o600)
    except OSError:
        return source
    return str(destination)


def snap_scope(executable):
    executable = shutil.which(executable) or executable
    match = re.fullmatch(r"/snap/bin/([a-z0-9_-]+)(?:\.([a-zA-Z0-9_-]+))?", executable)
    if not match:
        return []
    snap, app = match.groups()
    unit = f"snap.{snap}.{app or snap}-{uuid.uuid4()}.scope"
    # A user systemd manager has the host desktop's environment, not the
    # EvoCUA desktop's.  Pass the virtual display explicitly or a Snap app is
    # silently opened on the host (or exits because it cannot authenticate to
    # the X server).
    snap_authority = snap_xauthority(snap)
    environment = [
        name + "=" + value
        for name in (
            "DISPLAY",
            "XAUTHORITY",
            "DBUS_SESSION_BUS_ADDRESS",
            "XDG_RUNTIME_DIR",
            "XDG_CURRENT_DESKTOP",
            "XDG_SESSION_TYPE",
            "GDK_BACKEND",
            "PULSE_SINK",
        )
        if (value := (snap_authority if name == "XAUTHORITY" else os.environ.get(name)))
    ]
    return [
        "systemd-run",
        "--user",
        "--scope",
        "--quiet",
        "--unit=" + unit,
        *["--setenv=" + value for value in environment],
    ]


def brave_profile(executable):
    path = Path(shutil.which(executable) or executable)
    display = os.environ.get("DISPLAY", "").removeprefix(":")
    if path.name not in {"brave", "brave-browser", "brave-browser-stable"} or not display.isdecimal():
        return None
    if path.parent == Path("/snap/bin"):
        if os.environ.get("EVOCUA_BRAVE_PROFILE") == "host":
            # "current" follows Snap upgrades and is the profile containing
            # the person's existing signed-in Brave sessions.
            profile = Path.home() / "snap/brave/current/.config/BraveSoftware/Brave-Browser"
            if profile.is_dir():
                return profile
        parent = Path.home() / "snap/brave/common"
    else:
        parent = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    profile = parent / "evocua-brave" / ("display-" + display)
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    return profile


def is_vscode(executable):
    """Whether executable is the desktop VS Code Electron binary."""
    path = Path(shutil.which(executable) or executable)
    return path.name == "code" and path.parent == Path("/usr/share/code")


def vscode_profile(executable):
    """Dedicated Code state prevents a remote window owning the host launch."""
    if not is_vscode(executable):
        return None
    display = os.environ.get("DISPLAY", "").removeprefix(":")
    if not display.isdecimal():
        return None
    profile = Path.home() / ".config" / "EvoCUA" / "Code" / ("display-" + display)
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    return profile


def vscode_runtime_dir(executable):
    """An Electron IPC namespace unique to the EvoCUA display."""
    if not is_vscode(executable):
        return None
    display = os.environ.get("DISPLAY", "").removeprefix(":")
    if not display.isdecimal():
        return None
    parent = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    runtime = parent / ("evocua-vscode-" + display)
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    runtime.chmod(0o700)
    return runtime


if __name__ == "__main__":
    command = sys.argv[1:]
    # A terminal attached to VS Code exports this hook.  Reusing it from the
    # separate EvoCUA X11 session sends the launch request to a stale host
    # socket rather than opening a desktop window.
    if is_vscode(command[0]):
        os.environ.pop("VSCODE_IPC_HOOK_CLI", None)
        if not any(arg == "--user-data-dir" or arg.startswith("--user-data-dir=") for arg in command[1:]):
            profile = vscode_profile(command[0])
            if profile is not None:
                command.insert(1, f"--user-data-dir={profile}")
        runtime = vscode_runtime_dir(command[0])
        if runtime is not None:
            os.environ["XDG_RUNTIME_DIR"] = str(runtime)
    prefix = snap_scope(command[0])
    if not any(arg == "--user-data-dir" or arg.startswith("--user-data-dir=") for arg in command[1:]):
        profile = brave_profile(command[0])
        if profile is not None:
            command.insert(1, f"--user-data-dir={profile}")
    os.execvp((prefix or command)[0], prefix + command)
