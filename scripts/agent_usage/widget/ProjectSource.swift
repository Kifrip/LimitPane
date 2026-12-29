import Foundation
import SQLite3

struct ProjectThread: Identifiable, Equatable {
    let id: String
    let title: String
    let project: String
    let status: String
    let updated: Double
    let settled: Bool
    let needsInput: Bool
    let children: Int
    var awaitedTasks = 0
    var pinnedAt: String?  // T3's own Pin thread
}

enum ProjectSource {
    enum Failure: Error { case offline, unavailable, invalidData }

    static func read() throws -> [ProjectThread] {
        try read(from: FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".t3/userdata"))
    }

    // T3 holds an exclusive SQLite lock throughout its lifetime. F_GETLK only
    // inspects the lock. A file left behind after a crash is not a live server.
    private static func serverPID(in directory: URL) throws -> pid_t {
        let fd = open(directory.appendingPathComponent("server-owner.sqlite").path, O_RDONLY)
        guard fd >= 0 else { throw Failure.offline }
        defer { close(fd) }
        var lock = flock()
        lock.l_type = Int16(F_RDLCK)
        lock.l_whence = Int16(SEEK_SET)
        guard fcntl(fd, F_GETLK, &lock) == 0, lock.l_type == F_WRLCK else {
            throw Failure.offline
        }
        return lock.l_pid
    }

    static func read(from directory: URL) throws -> [ProjectThread] {
        let pid = try serverPID(in: directory)
        let path = directory.appendingPathComponent("statev2.sqlite").path
        var handle: OpaquePointer?
        defer { sqlite3_close(handle) }
        guard sqlite3_open_v2(path, &handle, SQLITE_OPEN_READONLY, nil) == SQLITE_OK,
              let db = handle else { throw Failure.unavailable }
        sqlite3_busy_timeout(db, 250)
        var statement: OpaquePointer?
        defer { sqlite3_finalize(statement) }
        guard sqlite3_prepare_v2(db, query, -1, &statement, nil) == SQLITE_OK,
              let row = statement else { throw Failure.invalidData }

        func string(_ column: Int32) throws -> String {
            guard let value = sqlite3_column_text(row, column) else { throw Failure.invalidData }
            return String(cString: value)
        }
        var result: [ProjectThread] = []
        while true {
            switch sqlite3_step(row) {
            case SQLITE_ROW:
                guard sqlite3_column_type(row, 4) != SQLITE_NULL else { throw Failure.invalidData }
                result.append(try ProjectThread(
                    id: string(0), title: string(1), project: string(2), status: string(3),
                    updated: sqlite3_column_double(row, 4),
                    settled: sqlite3_column_int(row, 5) != 0,
                    needsInput: sqlite3_column_int(row, 6) != 0,
                    children: Int(sqlite3_column_int(row, 7)),
                    awaitedTasks: Int(sqlite3_column_int(row, 8)),
                    pinnedAt: sqlite3_column_text(row, 9).map { String(cString: $0) }))
            case SQLITE_DONE:
                guard try serverPID(in: directory) == pid else { throw Failure.offline }
                return result
            default:
                throw Failure.unavailable
            }
        }
    }

    // Prefer a live run over a newer queued follow-up. A wait alone does
    // not imply user action. Only pending runtime requests require input.
    private static let query = """
        SELECT t.thread_id, t.title, p.title,
               coalesce(
                   (SELECT status FROM orchestration_v2_projection_runs
                    WHERE thread_id = t.thread_id
                      AND status IN ('queued','preparing','starting','running','waiting')
                    ORDER BY status = 'queued', ordinal DESC LIMIT 1),
                   (SELECT status FROM orchestration_v2_projection_runs
                    WHERE thread_id = t.thread_id ORDER BY ordinal DESC LIMIT 1),
                   'idle'),
               round((julianday(t.updated_at) - 2440587.5) * 86400, 3),
               json_extract(t.payload_json, '$.settledAt') IS NOT NULL,
               EXISTS (SELECT 1 FROM orchestration_v2_projection_runtime_requests q
                       WHERE q.thread_id = t.thread_id AND q.status = 'pending'),
               (SELECT count(*) FROM orchestration_v2_projection_subagents a
                WHERE a.thread_id = t.thread_id AND a.completed_at IS NULL
                  AND a.status IN ('pending','queued','preparing','starting','running','waiting')),
               (SELECT count(*) FROM json_each(pt.payload_json, '$.pendingBackgroundTasks') task
                WHERE json_extract(task.value, '$.awaited') = 1
                  AND json_extract(task.value, '$.kind') <> 'subagent'),
               json_extract(t.payload_json, '$.pinnedAt')
        FROM orchestration_v2_projection_threads t
        JOIN projection_projects p ON p.project_id = t.project_id
        LEFT JOIN orchestration_v2_projection_provider_threads pt
               ON pt.provider_thread_id = t.active_provider_thread_id
        WHERE t.archived_at IS NULL AND t.deleted_at IS NULL
          AND p.archived_at IS NULL AND p.deleted_at IS NULL
          AND json_extract(t.payload_json, '$.lineage.relationshipToParent') IS NOT 'subagent'
          AND json_extract(t.payload_json, '$.lineage.sideChat') IS NOT 1
          AND json_extract(t.payload_json, '$.lineage.workflowStep') IS NOT 1
          AND json_type(t.payload_json, '$.delegatedFrom') IS NOT 'object'
          AND json_extract(t.payload_json, '$.handoff.state') IS NOT 'departed'
        ORDER BY t.updated_at DESC, t.thread_id
        """
}
