import AppKit
import SwiftUI

// A completed T3 turn does not close a project. LimitPane adds T3's pins to its own and never writes to T3.
struct ProjectChoices: Codable {
    var pins = Set<String>()
    var hidden = Set<String>()
    var names = [String: String]()
    var notes = [String: String]()
    // T3 pins removed here, by their time, so pinning again in T3 brings the chat back.
    // Optional, because files saved before 1.10 lack it.
    var dismissed: [String: String]?

    func title(_ thread: ProjectThread) -> String { names[thread.id] ?? thread.title }

    func visible(_ thread: ProjectThread, now: Double) -> Bool {
        if pinned(thread) { return true }
        if hidden.contains(thread.id) { return false }
        if thread.phase.busy || thread.needsInput { return true }
        return !thread.settled && thread.phase == .failed && now - thread.updated < 86400
    }

    func pinned(_ thread: ProjectThread) -> Bool {
        pins.contains(thread.id) || (thread.pinnedAt != nil && thread.pinnedAt != dismissed?[thread.id])
    }

    mutating func pin(_ thread: ProjectThread, _ selected: Bool) {
        if selected { pins.insert(thread.id) } else { unpin(thread) }
        hidden.remove(thread.id)
    }

    mutating func hide(_ thread: ProjectThread) {
        unpin(thread)
        hidden.insert(thread.id)
    }

    private mutating func unpin(_ thread: ProjectThread) {
        pins.remove(thread.id)
        var times = dismissed ?? [:]
        times[thread.id] = thread.pinnedAt
        dismissed = times
    }
}

enum Phase: Int {
    case input, failed, running, queued, waiting, paused, idle
    var busy: Bool { self == .running || self == .queued || self == .waiting }
    var label: String {
        switch self {
        case .input: return L("status_input")
        case .failed: return L("status_failed")
        case .running: return L("status_running")
        case .queued: return L("status_queued")
        case .waiting: return L("status_waiting")
        case .paused: return L("status_interrupted")
        case .idle: return L("status_idle")
        }
    }
    var color: Color {
        switch self {
        case .input: return .orange
        case .failed: return .red
        case .running: return .green
        case .queued, .waiting: return .blue
        case .idle, .paused: return .secondary
        }
    }
}

extension ProjectThread {
    var phase: Phase {
        if needsInput { return .input }
        if status == "failed" { return .failed }
        if children > 0 || awaitedTasks > 0 { return .running }
        switch status {
        case "running": return .running
        case "queued", "preparing", "starting": return .queued
        case "waiting": return .waiting
        case "interrupted", "cancelled", "rolled_back": return .paused
        default: return .idle
        }
    }

    // T3's desktop link handler, not the public web relay.
    func destination(environment: String) -> URL? {
        let safe = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
        guard UUID(uuidString: environment) != nil, !id.isEmpty, id != ".", id != "..",
              let encoded = id.addingPercentEncoding(withAllowedCharacters: safe) else { return nil }
        return URL(string: "t3code://threads/\(environment)/\(encoded)")
    }
}

final class Projects: ObservableObject {
    @Published var threads: [ProjectThread] = []
    @Published var choices = ProjectChoices()
    @Published var lastRead: Date?
    @Published var offline = false
    enum ProjectError {
        case load, save, open
        var message: String {
            switch self {
            case .load: return L("projects_load_error")
            case .save: return L("projects_save_error")
            case .open: return L("projects_open_error")
            }
        }
    }
    @Published var error: ProjectError?
    private var reading = false
    private let file: URL

    init(file: URL = folder.appendingPathComponent("projects.json")) {
        self.file = file
        _ = reload()
    }

    // Merge each manual change into the latest valid selection. Never overwrite bad JSON.
    private var original: Data?
    private func reload() -> Bool {
        do {
            let data = try Data(contentsOf: file)
            if original != data {
                choices = try JSONDecoder().decode(ProjectChoices.self, from: data)
                original = data
                error = nil
            }
            return true
        } catch CocoaError.fileReadNoSuchFile where original == nil {
            return true
        } catch {
            self.error = .load
            return false
        }
    }

    func change(_ update: (inout ProjectChoices) -> Void) {
        guard reload() else { return }
        var copy = choices
        update(&copy)
        do {
            let data = try JSONEncoder().encode(copy)
            try data.write(to: file, options: .atomic)
            original = data
            choices = copy
            error = nil
        } catch { self.error = .save }
    }

    func refresh() {
        guard !reading else { return }
        _ = reload()
        reading = true
        DispatchQueue.global(qos: .utility).async {
            let result = try? ProjectSource.read()
            DispatchQueue.main.async {
                self.reading = false
                self.offline = result == nil
                if let result {
                    self.lastRead = Date()
                    if self.threads != result { self.threads = result }
                }
            }
        }
    }

    func open(_ item: ProjectThread) {
        let file = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".t3/userdata/environment-id")
        guard let env = try? String(contentsOf: file, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              let link = item.destination(environment: env), NSWorkspace.shared.open(link) else {
            error = .open
            return
        }
        if error == .open { error = nil }
    }

    func rows(all: Bool, search: String, now: Double) -> [ProjectThread] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return threads.filter { thread in
            if !all { return choices.visible(thread, now: now) }
            return query.isEmpty || [thread.title, thread.project, choices.title(thread), choices.notes[thread.id] ?? ""].contains {
                $0.localizedCaseInsensitiveContains(query)
            }
        }.sorted { a, b in
            if !all, a.phase != b.phase { return a.phase.rawValue < b.phase.rawValue }
            if a.updated != b.updated { return a.updated > b.updated }
            return a.id < b.id
        }
    }
}

struct ProjectList: View {
    @ObservedObject private var language = AppLanguage.shared
    @ObservedObject var projects: Projects
    let compact: Bool
    @Binding var expanded: Bool
    @State private var all = false
    @State private var search = ""
    @State private var editing: String?
    @State private var draft = ""
    @State private var editingNote = false
    @FocusState private var naming: Bool
    private var height: CGFloat { compact ? 29 : 43 }
    private var now: Double { (projects.lastRead ?? Date()).timeIntervalSince1970 }

    private func age(_ item: ProjectThread) -> String {
        let sec = max(0, now - item.updated)
        if sec < 60 { return L("time_now") }
        if sec < 3600 { return L("time_minutes", Int(sec/60)) }
        if sec < 86400 { return L("time_hours", Int(sec/3600)) }
        return L("time_days", Int(sec/86400))
    }

    private func saveName(_ item: ProjectThread) {
        let name = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        projects.change {
            if editingNote { $0.notes[item.id] = name.isEmpty ? nil : name }
            else { $0.names[item.id] = name.isEmpty || name == item.title ? nil : name }
        }
        editing = nil
    }

    static let scroller = NSScroller.scrollerWidth(for: .regular, scrollerStyle: .overlay)

    private func edit(_ item: ProjectThread, note: Bool = false) {
        editingNote = note
        draft = note ? (projects.choices.notes[item.id] ?? "") : projects.choices.title(item)
        editing = item.id
        DispatchQueue.main.async {
            NSApp.windows.first(where: { $0 is FloatingPanel && $0.isVisible })?.makeKey()
            naming = true
        }
    }

    @ViewBuilder private func row(_ item: ProjectThread) -> some View {
        let pinned = projects.choices.pinned(item)
        let hidden = !pinned && projects.choices.hidden.contains(item.id)
        let label = projects.choices.title(item)
        let detail = all && label != item.title ? item.title : projects.choices.notes[item.id] ?? item.project
        let phase = item.phase
        HStack(spacing: 5) {
            if editing == item.id {
                TextField(editingNote ? L("project_note") : L("project_name"), text: $draft).focused($naming)
                    .onSubmit { saveName(item) }.onExitCommand { editing = nil }
                Button { saveName(item) } label: { Image(systemName: "checkmark") }.help(L("save"))
                Button { editing = nil } label: { Image(systemName: "xmark") }.help(L("cancel"))
            } else {
                Button { projects.open(item) } label: {
                    HStack(spacing: 7) {
                        Circle().fill(phase.color).frame(width: 7, height: 7)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: label).fontWeight(.medium).truncationMode(.tail)
                            if !compact {
                                Text(verbatim: detail + (item.settled ? L("project_settled") : ""))
                                    .font(.system(size: 10)).foregroundStyle(.secondary)
                            }
                        }
                        Spacer(minLength: 0)
                        VStack(alignment: .trailing, spacing: 2) {
                            Text(phase.label + (item.children > 0 ? " +\(item.children)" : ""))
                                .fontWeight(.medium).foregroundStyle(phase.color)
                            if !compact { Text(age(item)).monospacedDigit().foregroundStyle(.secondary) }
                        }.font(.system(size: 10)).fixedSize()
                    }.lineLimit(1).contentShape(Rectangle())
                }
                .help(L("project_open_help", item.title, item.project, PanelTime.moment(item.updated)))
                Button { projects.change { $0.pin(item, !pinned) } } label: {
                    Image(systemName: pinned ? "pin.fill" : hidden ? "eye.slash" : "pin")
                        .font(.system(size: 11)).foregroundStyle(pinned ? Color.accentColor : .secondary)
                        .frame(width: 20, height: 24).contentShape(Rectangle())
                }.help(pinned ? L("project_unpin") : L("project_pin_help"))
            }
        }
        .buttonStyle(.plain)
        .frame(height: height)
        .contentShape(Rectangle())
        .contextMenu {
            Button(L("project_open")) { projects.open(item) }
            Button(pinned ? L("project_unpin") : L("project_pin")) { projects.change { $0.pin(item, !pinned) } }
            Button(L("project_rename")) { edit(item) }
            Button(L("project_write_note")) { edit(item, note: true) }
            if hidden {
                Button(L("project_startup")) { projects.change { $0.hidden.remove(item.id) } }
            } else {
                Button(L("project_hide")) { projects.change { $0.hide(item) } }
            }
        }
    }

    var body: some View {
        let rows = projects.rows(all: all, search: search, now: now)
        let desired = height * CGFloat(min(rows.count, compact ? 7 : 9))
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Button {
                    editing = nil
                    all = false
                    search = ""
                    expanded.toggle()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: expanded ? "chevron.down" : "chevron.right")
                            .font(.system(size: 10, weight: .semibold)).frame(width: 11)
                        Text(all ? L("chats_count", rows.count) : L("projects_count", rows.count))
                            .fontWeight(.semibold)
                        Spacer(minLength: 0)
                        if !expanded {
                            let attention = rows.filter { $0.needsInput || $0.phase == .failed }.count
                            if projects.offline {
                                Text(L("projects_offline")).foregroundStyle(.orange)
                            } else if attention > 0 {
                                Text(L("projects_attention", attention)).foregroundStyle(.orange)
                            } else {
                                let busy = rows.filter { $0.phase.busy }.count
                                Text(L("projects_active", busy)).foregroundStyle(busy > 0 ? Color.green : .secondary)
                            }
                        }
                    }.frame(height: 18).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(expanded ? L("projects_collapse") : L("projects_expand"))
                if expanded {
                    Button(all ? L("projects_title") : L("chats_title")) {
                        editing = nil
                        search = ""
                        all.toggle()
                    }.buttonStyle(.link)
                }
            }
            if expanded {
                if all {
                    TextField(L("projects_search"), text: $search)
                        .textFieldStyle(.roundedBorder)
                }
                if let error = projects.error { Text(error.message).foregroundStyle(.orange).font(.caption) }
                if projects.offline {
                    Text(projects.lastRead.map { L("projects_stale", PanelTime.moment($0.timeIntervalSince1970)) } ?? L("projects_no_data"))
                        .foregroundStyle(.orange).font(.caption)
                }
                if !rows.isEmpty {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(rows) { item in
                                row(item).overlay(alignment: .bottom) { Divider().opacity(0.55) }
                            }
                        }
                        // The overlay scroller covers this strip and takes its clicks, so keep the pins out of it.
                        .padding(.trailing, Self.scroller)
                    }
                    .id(all)
                    // Move most of the strip into the panel's own 12 pt margin.
                    .padding(.trailing, -10)
                    .frame(minHeight: height, idealHeight: desired, maxHeight: desired)
                    .opacity(projects.offline ? 0.6 : 1)
                } else if !projects.offline {
                    Text(projects.lastRead == nil ? L("projects_loading") :
                         all ? L("chats_empty") : L("chats_pin"))
                        .font(.caption).foregroundStyle(.secondary)
                }
                if !compact {
                    HStack {
                        Text(all ? L("chats_pin_help") : L("project_open_hint"))
                        Spacer()
                        if let time = projects.lastRead {
                            Text(PanelTime.time(time.timeIntervalSince1970)).monospacedDigit()
                        }
                    }.font(.system(size: 10)).foregroundStyle(.secondary)
                }
            }
        }
        #if !LIMITS_TEST
        .onAppear { projects.refresh() }
        .onReceive(Timer.publish(every: 15, on: .main, in: .common).autoconnect()) { _ in projects.refresh() }
        #endif
    }
}
