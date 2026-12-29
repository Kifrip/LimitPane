"""Private, read-only macOS disk sampler. Only aggregate counts leave this process."""

import contextlib
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from panel_data import DATA, HOME, readonly, write

HOUR = 3600
DAY = 24 * HOUR
FOLDER_INTERVAL = 15 * 60
FOLDERS = {
    "tmp": Path("/private/tmp"),
    "playwright": HOME / "Library/Caches/ms-playwright",
    "brew": HOME / "Library/Caches/Homebrew",
    "t3": HOME / ".t3/userdata",
    "codex": HOME / ".codex",
    "claude": HOME / ".claude",
    "gemini": HOME / ".gemini",
    "opencode": HOME / ".local/share/opencode",
    "npm": HOME / ".npm",
    "worktrees": HOME / ".t3/worktrees",
    "cache": HOME / ".cache",
}
TEMP = Path(os.environ.get("TMPDIR", "/"))
if TEMP.name == "T" and TEMP.resolve().is_relative_to("/private/var/folders"):
    FOLDERS = {"userTemp": TEMP, **FOLDERS}


def run(*args, timeout=10):
    return subprocess.run(
        args, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, timeout=timeout, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
    ).stdout


def swap_used(text):
    # sysctl uses binary units. Keep bytes internally, like df -k and du -k below.
    match = re.search(r"\bused\s*=\s*(\d+(?:\.\d+)?)\s*([KMGT]?)B?\b", text)
    if not match:
        raise ValueError("unrecognized swap reading")
    return round(float(match[1]) * 1024 ** ("", "K", "M", "G", "T").index(match[2]))


def swap_files(root=Path("/System/Volumes/VM")):
    # Active swap is only part of the space occupied by the swap files.
    allocated = 0
    with os.scandir(root) as files:
        for entry in files:
            with contextlib.suppress(FileNotFoundError):
                if re.fullmatch(r"swapfile\d+", entry.name) and entry.is_file(follow_symlinks=False):
                    allocated += entry.stat(follow_symlinks=False).st_blocks * 512
    return allocated


def sample():
    # statvfs reports the APFS container total here. df exposes this volume's use.
    fields = run("/bin/df", "-kP", str(HOME)).splitlines()[-1].split()
    values = {"data": int(fields[2]) * 1024, "free": int(fields[3]) * 1024}
    if fields[5] == "/System/Volumes/Data":
        with contextlib.suppress(OSError):
            values["swap"] = swap_files()
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            values["used"] = swap_used(run("/usr/sbin/sysctl", "-n", "vm.swapusage"))
    with contextlib.suppress(sqlite3.Error):
        with contextlib.closing(readonly(HOME / ".t3/userdata/statev2.sqlite")) as db:
            values["runs"] = db.execute(
                "SELECT count(*) FROM orchestration_v2_projection_runs WHERE status = 'running'"
            ).fetchone()[0]
    return values


def folders(roots=FOLDERS):
    # Timeout or partial du output (permissions, files moving) means unknown, never zero.
    end = time.monotonic() + 40
    result = {}
    for key, path in roots.items():
        remaining = end - time.monotonic()
        if remaining < 1:
            break
        with contextlib.suppress(OSError, ValueError, IndexError, subprocess.SubprocessError):
            if path.is_symlink() or not path.is_dir() or path.stat().st_dev != HOME.stat().st_dev:
                continue
            try:
                size = run("/usr/bin/nice", "-n", "15", "/usr/bin/du", "-Pskx", str(path),
                           timeout=min(remaining, 15))
            except subprocess.CalledProcessError as error:
                # Private system subfolders in temp are expected. Count the accessible portion only.
                if key not in ("tmp", "userTemp") or error.returncode != 1 or not error.stdout:
                    continue
                size = error.stdout
            result[key] = int(size.split()[0]) * 1024
    return result


def compare(points, seconds):
    latest = points[-1]
    # Do not silently include time before a long sleep or show a full day on first run.
    first = next(row for row in points if row["ts"] >= latest["ts"] - seconds)
    result = {"since": first["ts"], "delta": {}}
    if first is not latest:
        result["delta"] = {key: value - first["values"][key] for key, value in latest["values"].items()
                           if key in first["values"] and key != "runs"}
    if "free" in latest["values"]:
        # A burst of swap can disappear again before the owner opens the panel.
        lowest = min((row for row in points if row["ts"] >= first["ts"]),
                     key=lambda row: row["values"]["free"])
        result["lowest"] = lowest
    else:
        # A failed size check at the start of the interval should not mask all later growth.
        for key, size in latest["values"].items():
            earlier = next((r for r in points if first["ts"] <= r["ts"] < latest["ts"]
                            and key in r["values"]), None)
            if earlier:
                result["delta"][key] = size - earlier["values"][key]
    return result


def summary(points):
    return {**points[-1], "hour": compare(points, HOUR), "day": compare(points, DAY)}


def collect(directory=DATA):
    history = directory / "disk-history.jsonl"
    now = int(time.time())
    rows = []
    if history.exists():
        for line in history.read_bytes().splitlines():
            with contextlib.suppress(ValueError, TypeError, KeyError):
                row = json.loads(line)
                if (now - 2 * DAY <= row["ts"] < now and isinstance(row["values"], dict)
                        and all(type(n) is int for n in row["values"].values())):
                    rows.append(row)
    samples = [r for r in rows if "free" in r["values"]]
    scans = [r for r in rows if "free" not in r["values"]]
    reading = {"ts": now, "values": sample()}
    samples.append(reading)
    new = [reading]
    if not scans or now - scans[-1]["ts"] >= FOLDER_INTERVAL:
        scan = {"ts": now, "values": folders()}
        scans.append(scan)
        new.append(scan)
    # Append tiny entries and compact infrequently to bound both writes and storage.
    def encode(points):
        return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in points)

    if history.exists() and history.stat().st_size > 512 * 1024:
        write(history, encode(rows + new))
    else:
        with history.open("a") as out:
            out.write(encode(new))
    valid = [s for s in scans if s["values"]]
    report = {"system": summary(samples), "folders": summary(valid or scans)}
    write(directory / "disk.json", json.dumps(report))


def main():
    os.umask(0o077)
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (DATA / "disk.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        collect()


if __name__ == "__main__":
    main()
