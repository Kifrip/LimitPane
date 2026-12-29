"""Build the floating panel and register it with its collector for this user."""

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from panel_data import DATA

HERE = Path(__file__).resolve().parent
AGENTS = Path.home() / "Library/LaunchAgents"
COLLECTOR = "local.agent-usage.widget"
PANEL = "local.agent-usage.panel"
DISK = "local.agent-usage.disk"


def destination(applications, plist):
    # Keep an existing login item and Dock shortcut working after the rename.
    legacy = applications / "Limits.app"
    if plist.is_file():
        args = plistlib.loads(plist.read_bytes()).get("ProgramArguments")
        if args == [str(legacy / "Contents/MacOS/Limits")]:
            return legacy
    return applications / "LimitPane.app"


def jobs(*, app=Path.home() / "Applications/LimitPane.app", github_fallback=False, reset_news=True):
    path = ":".join(
        [f"{Path.home()}/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin:/bin:/usr/sbin:/sbin"]
    )
    return {
        COLLECTOR: {
            "ProgramArguments": [sys.executable, "-B", str(HERE / "widget.py")],
            "RunAtLoad": True,
            "StartInterval": 180,
            # Background jobs are throttled on a busy Mac, and the readings time out.
            "ProcessType": "Interactive",
            "WorkingDirectory": str(DATA),
            "EnvironmentVariables": {
                "PATH": path,
                "LIMITS_GITHUB_FALLBACK": "1" if github_fallback else "0",
                "LIMITS_RESET_NEWS": "1" if reset_news else "0",
            },
            "StandardErrorPath": str(DATA / "widget.err"),
        },
        # No KeepAlive: closing the panel keeps it closed until the next login.
        PANEL: {
            "ProgramArguments": [str(app / "Contents/MacOS" / app.stem)],
            "RunAtLoad": True,
            "ProcessType": "Interactive",
        },
        DISK: {
            "ProgramArguments": [sys.executable, "-B", str(HERE / "disk.py")],
            "RunAtLoad": True,
            "StartInterval": 60,
            "ProcessType": "Standard",
            "LowPriorityIO": True,
            "WorkingDirectory": str(DATA),
            "StandardErrorPath": str(DATA / "disk.err"),
        },
    }


def catalogs(root):
    """Validate translation keys and argument positions before signing the app."""
    result = {}
    for folder in sorted(root.glob("*.lproj")):
        code = folder.stem
        path = folder / "Localizable.strings"
        if (not re.fullmatch(r"[a-z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", code)
                or folder.is_symlink() or path.is_symlink() or not path.is_file()):
            raise ValueError(f"Invalid translation folder {folder.name}")
        table = json.loads(subprocess.check_output(
            ["/usr/bin/plutil", "-convert", "json", "-o", "-", str(path)]))
        keys = re.findall(r'^\s*"([a-z0-9_]+)"\s*=', path.read_text(encoding="utf-8"), re.M)
        if len(keys) != len(table) or set(keys) != set(table) or not table.get("language_name"):
            raise ValueError(f"Check duplicate keys, syntax and language_name in {path}")
        result[code] = table
    if "en" not in result:
        raise ValueError("Missing English catalog")

    def slots(value):
        return sorted(re.findall(r"%([1-9][0-9]*)\$@", value.replace("%%", "")))

    for code, table in result.items():
        for key, value in table.items():
            english = result["en"].get(key)
            if (not isinstance(value, str) or not value.strip() or english is None
                    or slots(value) != slots(english)
                    or "%" in re.sub(r"%%|%[1-9][0-9]*\$@", "", value)):
                raise ValueError(f"Check translation and placeholders for {code}/{key}")
    return result


def build_bundle(target, name, label, version, widget, sources):
    """Build a signed panel from the shared Swift shell and its app-specific sources."""
    macos = target / "Contents/MacOS"
    macos.mkdir(parents=True)
    subprocess.run(
        ["swiftc", "-swift-version", "5", "-O",
         str(HERE.parent / "mac_panel/FloatingPanel.swift"),
         *(str(widget / source) for source in sources),
         "-o", str(macos / name)],
        check=True,
    )  # fmt: skip
    resources = target / "Contents/Resources"
    resources.mkdir()
    root = widget / "Resources"
    for code in catalogs(root):
        folder = resources / f"{code}.lproj"
        folder.mkdir()
        shutil.copyfile(root / folder.name / "Localizable.strings", folder / "Localizable.strings")
    with tempfile.TemporaryDirectory(suffix=".iconset") as icons:
        subprocess.run(["swift", str(widget / "icon.swift"), icons], check=True)
        subprocess.run(
            ["iconutil", "-c", "icns", icons, "-o", str(resources / f"{name}.icns")],
            check=True,
        )
    info = {
        "CFBundleIdentifier": label,
        "CFBundleDevelopmentRegion": "en",
        "CFBundleName": name,
        "CFBundleExecutable": name,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleIconFile": name,
    }
    (target / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(["codesign", "--force", "--sign", "-", str(target)], check=True)


def build(target):
    build_bundle(target, target.stem, PANEL, "1.21", HERE / "widget",
                 ("main.swift", "Localization.swift", "Disk.swift", "Predictions.swift",
                  "ProjectSource.swift", "Projects.swift"))


def check_destination(target):
    """Only update a previous installation of this panel."""
    if not target.is_symlink() and not target.exists():
        return
    try:
        info = plistlib.loads((target / "Contents/Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException):
        info = {}
    if target.is_symlink() or info.get("CFBundleIdentifier") != PANEL:
        raise SystemExit(f"Another application or link already occupies {target}.")


def main():
    from launch_jobs import is_loaded, start, stop, write_atomic

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-fallback", action="store_true",
                        help="Allow the signed-in gh CLI to check Copilot if CodexBar cannot.")
    parser.add_argument("--no-reset-news", action="store_true",
                        help="Skip public reset trackers and X feeds. Provider usage checks continue.")
    args = parser.parse_args()
    app = destination(Path.home() / "Applications", AGENTS / f"{PANEL}.plist")
    services = jobs(app=app, github_fallback=args.github_fallback, reset_news=not args.no_reset_news)
    if not shutil.which("codexbar", path=services[COLLECTOR]["EnvironmentVariables"]["PATH"]):
        raise SystemExit("Install the CodexBar CLI in ~/.local/bin, /opt/homebrew/bin or /usr/local/bin first.")
    check_destination(app)
    os.umask(0o077)
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    AGENTS.mkdir(parents=True, exist_ok=True)
    for label, job in services.items():
        existing = AGENTS / f"{label}.plist"
        if existing.exists():
            arguments = plistlib.loads(existing.read_bytes()).get("ProgramArguments", [])
            if not arguments or arguments[-1] != job["ProgramArguments"][-1]:
                raise SystemExit(f"{label} points elsewhere. Install from the original checkout.")
    domain = f"gui/{os.getuid()}"
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp) / app.name
        build(fresh)  # A failed build leaves the running version untouched.
        for label in (PANEL, COLLECTOR):
            if is_loaded(f"{domain}/{label}"):
                stop(f"{domain}/{label}")
        if app.exists():
            shutil.rmtree(app)
        app.parent.mkdir(exist_ok=True)
        shutil.move(fresh, app)
    for label, job in services.items():
        plist = AGENTS / f"{label}.plist"
        if label == DISK and is_loaded(f"{domain}/{label}"):
            stop(f"{domain}/{label}")
        write_atomic(plist, plistlib.dumps({"Label": label, **job}))
        start(domain, f"{domain}/{label}", plist)
        print(plist)


if __name__ == "__main__":
    main()
