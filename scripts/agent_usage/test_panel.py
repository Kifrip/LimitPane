"""Model and offscreen layout tests. No real T3 or running Limits required."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "macOS Swift required")
class PanelTests(unittest.TestCase):
    def test_projects(self):
        widget = Path(__file__).parent / "widget"
        with tempfile.TemporaryDirectory() as output:
            binary = Path(output) / "PanelTests"
            subprocess.run(["swiftc", "-swift-version", "5", "-D", "LIMITS_TEST",
                            widget.parents[1] / "mac_panel/FloatingPanel.swift",
                            *(widget / f"{name}.swift" for name in
                              ("main", "Localization", "Disk", "Predictions", "ProjectSource", "Projects", "PanelTests")),
                            "-o", binary], check=True)
            subprocess.run([binary, output], check=True, timeout=15)
