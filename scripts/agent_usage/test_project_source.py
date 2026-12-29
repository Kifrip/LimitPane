"""Compile the Swift reader once and exercise it against synthetic T3 metadata."""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).parent / "widget/ProjectSource.swift"
HARNESS = """
import Foundation

do {
    let example = ProjectThread(id: "", title: "", project: "", status: "idle",
                                updated: 0, settled: false, needsInput: false, children: 0)
    precondition(example.awaitedTasks == 0)
    let rows = try ProjectSource.read(from: URL(fileURLWithPath: CommandLine.arguments[1]))
    let values = rows.map { t -> [Any] in
        [t.id, t.title, t.project, t.status, t.updated, t.settled,
         t.needsInput, t.children, t.awaitedTasks, t.pinnedAt ?? ""]
    }
    FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: values))
} catch {
    print(error)
}
"""
PREFIX = "orchestration_v2_projection_"


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "macOS Swift required")
class ProjectSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        main = Path(build.name) / "main.swift"
        main.write_text(HARNESS)
        cls.binary = main.with_name("reader")
        subprocess.run(["swiftc", "-swift-version", "5", SOURCE, main, "-o", cls.binary], check=True)

    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.owner = sqlite3.connect(self.root / "server-owner.sqlite")
        self.addCleanup(self.owner.close)
        self.owner.execute("BEGIN EXCLUSIVE")
        self.path = self.root / "statev2.sqlite"

    def read(self):
        return subprocess.check_output([self.binary, self.root], text=True, timeout=5).strip()

    def database(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.executescript(f"""
            PRAGMA journal_mode=WAL;
            CREATE TABLE projection_projects(project_id, title, archived_at, deleted_at);
            INSERT INTO projection_projects VALUES (1,'Project',NULL,NULL),(2,'Old','x',NULL),(3,'Gone',NULL,'x');
            CREATE TABLE {PREFIX}threads(thread_id, title, project_id, active_provider_thread_id,
                updated_at DEFAULT '2026-01-01T00:00:00.125Z', payload_json DEFAULT '{{}}', archived_at, deleted_at);
            CREATE TABLE {PREFIX}runs(thread_id, ordinal, status);
            CREATE TABLE {PREFIX}runtime_requests(thread_id, status, kind);
            CREATE TABLE {PREFIX}subagents(thread_id, status, completed_at);
            CREATE TABLE {PREFIX}provider_threads(provider_thread_id, payload_json);
        """)
        return db

    def test_metadata_and_filters(self):
        db = self.database()
        db.executescript(f"""
            INSERT INTO {PREFIX}threads(thread_id, title, project_id, active_provider_thread_id) VALUES
                ('a','Active',1,5),('b','Waiting',1,NULL),('c','Done',1,NULL),
                ('d','Imported',1,NULL),('e','Approval',1,NULL),('f','Queued',1,NULL),
                ('g','Hidden',2,NULL),('h','Hidden',3,NULL);
            INSERT INTO {PREFIX}threads(thread_id, project_id, archived_at, deleted_at)
                VALUES ('i',1,'x',NULL),('j',1,NULL,'x');
            INSERT INTO {PREFIX}runs VALUES ('a',2,'queued'),('a',1,'running'),('b',1,'waiting'),
                ('c',1,'failed'),('c',2,'completed'),('e',1,'waiting'),('f',1,'queued');
            INSERT INTO {PREFIX}runtime_requests VALUES ('a','pending','user_input'),
                ('b','resolved','user_input'),('e','pending','command');
            INSERT INTO {PREFIX}subagents VALUES ('a','running',NULL),('a','waiting',NULL),
                ('a','completed','x'),('a','failed',NULL),('z','running',NULL);
        """)
        for meta in ({"lineage": {"relationshipToParent": "subagent"}}, {"lineage": {"sideChat": True}},
                     {"lineage": {"workflowStep": True}}, {"delegatedFrom": {}}, {"handoff": {"state": "departed"}}):
            db.execute(f"INSERT INTO {PREFIX}threads(thread_id,project_id,payload_json) VALUES ('hidden',1,?)",
                       (json.dumps(meta),))
        db.execute(f"UPDATE {PREFIX}threads SET payload_json=? WHERE thread_id='c'",
                   (json.dumps({"settledAt": "x", "pinnedAt": "2026-01-02T00:00:00.000Z", "lineage": {"relationshipToParent": "fork"}}),))
        db.execute(f"INSERT INTO {PREFIX}provider_threads VALUES (5,?)", (json.dumps({"pendingBackgroundTasks": [
            {"kind": "command", "awaited": True}, {"kind": "monitor"}, {"kind": "subagent", "awaited": True}
        ]}),))
        db.commit()
        before = db.execute("PRAGMA data_version").fetchone()
        rows = json.loads(self.read())
        self.assertEqual(before, db.execute("PRAGMA data_version").fetchone())
        self.assertEqual([r[0] for r in rows], list("abcdef"))
        self.assertEqual(rows[0][:4], ["a", "Active", "Project", "running"])
        self.assertAlmostEqual(rows[0][4], 1767225600.125, places=3)
        self.assertEqual(rows[0][5:], [False, True, 2, 1, ""])
        self.assertEqual([r[3] for r in rows[1:]], ["waiting", "completed", "idle", "waiting", "queued"])
        self.assertEqual([r[0] for r in rows if r[5]], ["c"])
        self.assertEqual([r[0] for r in rows if r[6]], ["a", "e"])
        self.assertEqual([(r[0], r[9]) for r in rows if r[9]], [("c", "2026-01-02T00:00:00.000Z")])

    def test_stopped_server_and_missing_data(self):
        self.assertEqual(self.read(), "unavailable")
        self.assertFalse(self.path.exists())
        self.path.touch()
        self.assertEqual(self.read(), "invalidData")
        db = self.database()
        self.assertEqual(self.read(), "[]")
        db.execute(f"INSERT INTO {PREFIX}threads(thread_id,title,project_id) VALUES ('a','Stale',1)")
        db.execute(f"INSERT INTO {PREFIX}runs VALUES ('a',1,'running')")
        db.commit()
        self.assertEqual(json.loads(self.read())[0][3], "running")
        self.owner.rollback()
        self.assertEqual(self.read(), "offline")


if __name__ == "__main__":
    unittest.main()
