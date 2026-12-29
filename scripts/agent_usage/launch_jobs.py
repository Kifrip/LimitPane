"""Manage per-user LaunchAgents without administrator privileges."""

import os
import subprocess
import tempfile
import time

DELAY = 0.5
STOP_ATTEMPTS = 50  # launchd allows a running job 20 seconds to exit
START_ATTEMPTS = 10


def is_loaded(service):
    return (
        subprocess.run(
            ["launchctl", "print", service], capture_output=True, check=False
        ).returncode
        == 0
    )


def stop(service):
    """Boot the job out and wait: launchd can finish the teardown after returning."""
    result = subprocess.run(
        ["launchctl", "bootout", service], capture_output=True, text=True, check=False
    )
    for _ in range(STOP_ATTEMPTS):
        if not is_loaded(service):
            return
        time.sleep(DELAY)
    raise RuntimeError(f"Job is still loaded after bootout: {result.stderr.strip()}")


def start(domain, service, plist):
    """Bootstrap a job known to be unloaded, retrying while launchd settles."""
    for attempt in range(START_ATTEMPTS):
        if attempt:
            time.sleep(DELAY)
        result = subprocess.run(
            ["launchctl", "bootstrap", domain, str(plist)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0 or is_loaded(service):
            return
    raise RuntimeError(f"Bootstrap failed for {plist}: {result.stderr.strip()}")


def write_atomic(path, content):
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(content)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
