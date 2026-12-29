"""Check installation paths without touching any running jobs."""
import plistlib
import re
import tempfile
import unittest
from pathlib import Path

import install_widget


class InstallWidgetTests(unittest.TestCase):
    def test_catalogs_cover_the_panel_and_collector(self):
        source = install_widget.HERE
        tables = install_widget.catalogs(source / "widget/Resources")
        english = tables["en"]
        keys = set()
        for path in [*source.glob("widget/*.swift"), source.parent / "mac_panel/FloatingPanel.swift"]:
            keys.update(re.findall(r'\bL\("(\w+)"', path.read_text()))
        for path in [source / "widget.py", source / "reset_predictions.py"]:
            keys.update(re.findall(r'"(collector_[a-z_]+)"', path.read_text()))
        keys.discard("collector_month_")
        keys.update("collector_month_" + m for m in "jan feb mar apr may jun jul aug sep oct nov dec".split())
        keys.update({"language_name", "language_system"})
        self.assertEqual(keys, set(english))

    def test_partial_catalog_can_reorder_but_not_lose_arguments(self):
        with tempfile.TemporaryDirectory() as output:
            root = Path(output)
            for code in ("en", "xx"):
                (root / f"{code}.lproj").mkdir()
            name = '"language_name" = "Test";\n'
            (root / "en.lproj/Localizable.strings").write_text(
                name + '"message" = "%1$@ is %2$@%%";\n"other" = "Extra";\n')
            sample = root / "xx.lproj/Localizable.strings"
            sample.write_text(name + '"message" = "%2$@%% · %1$@";\n')
            self.assertIn("xx", install_widget.catalogs(root))
            for invalid in ('"message" = "%2$@";', '"message" = "%1$@ %2$@ %d";',
                            '"unexpected" = "x";', '"language_name" = "Duplicate";'):
                sample.write_text(name + invalid + "\n")
                with self.assertRaises(ValueError):
                    install_widget.catalogs(root)

    def test_existing_install_preserves_its_dock_path(self):
        with tempfile.TemporaryDirectory() as directory:
            apps = Path(directory)
            job = apps / "panel.plist"
            self.assertEqual(install_widget.destination(apps, job), apps / "LimitPane.app")
            jobs = install_widget.jobs(app=apps / "LimitPane.app")
            self.assertEqual(jobs[install_widget.PANEL]["ProgramArguments"],
                             [str(apps / "LimitPane.app/Contents/MacOS/LimitPane")])
            old = apps / "Limits.app"
            job.write_bytes(plistlib.dumps({"ProgramArguments": [str(old / "Contents/MacOS/Limits")]}))
            self.assertEqual(install_widget.destination(apps, job), old)
            job.write_bytes(plistlib.dumps({"ProgramArguments": ["/different/app"]}))
            self.assertEqual(install_widget.destination(apps, job), apps / "LimitPane.app")

    def test_external_sources(self):
        def env(**options):
            return install_widget.jobs(**options)[install_widget.COLLECTOR]["EnvironmentVariables"]
        self.assertEqual(env()["LIMITS_GITHUB_FALLBACK"], "0")
        self.assertEqual(env()["LIMITS_RESET_NEWS"], "1")
        self.assertEqual(env(github_fallback=True)["LIMITS_GITHUB_FALLBACK"], "1")
        self.assertEqual(env(reset_news=False)["LIMITS_RESET_NEWS"], "0")

    def test_only_update_our_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "Limits.app"
            install_widget.check_destination(app)
            info = app / "Contents/Info.plist"
            info.parent.mkdir(parents=True)
            with self.assertRaises(SystemExit):
                install_widget.check_destination(app)
            info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.example.other"}))
            with self.assertRaises(SystemExit):
                install_widget.check_destination(app)
            info.write_bytes(plistlib.dumps({"CFBundleIdentifier": install_widget.PANEL}))
            install_widget.check_destination(app)
            link = Path(directory) / "Link.app"
            link.symlink_to(app)
            with self.assertRaises(SystemExit):
                install_widget.check_destination(link)

    def test_jobs_use_files_in_this_checkout(self):
        jobs = install_widget.jobs()
        self.assertEqual(set(jobs), {install_widget.PANEL, install_widget.COLLECTOR, install_widget.DISK})
        for label in (install_widget.COLLECTOR, install_widget.DISK):
            script = Path(jobs[label]["ProgramArguments"][-1])
            self.assertTrue(script.is_file())
            self.assertEqual(script.parent, Path(__file__).resolve().parent)
