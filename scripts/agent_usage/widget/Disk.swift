import SwiftUI

struct DiskReport: Decodable {
    struct Point: Decodable {
        let ts: Double
        let values: [String: Int]
    }
    struct Change: Decodable {
        let since: Double
        let delta: [String: Int]
        let lowest: Point?
    }
    struct Summary: Decodable {
        let ts: Double
        let values: [String: Int]
        let hour, day: Change
    }
    let system, folders: Summary
}

func diskSize(_ bytes: Int?, signed: Bool = false) -> String {
    guard let bytes else { return "—" }
    if bytes == 0 { return signed ? "0" : L("disk_size_gb", 0) }
    let value = abs(Double(bytes))
    let sign = !signed ? "" : bytes < 0 ? "−" : "+"
    let locale = AppLanguage.shared.locale
    if signed && value < 1_000_000 { return sign + L("disk_size_mb", "<1") }
    if signed && value < 1_000_000_000 {
        return sign + L("disk_size_mb", String(format: "%.0f", locale: locale, value / 1e6))
    }
    let amount = value < 1e8 ? "<" + String(format: "%.1f", locale: locale, 0.1)
                             : String(format: "%.1f", locale: locale, value / 1e9)
    return sign + L("disk_size_gb", amount)
}

struct DiskRow: View {
    @ObservedObject var model: Model

    var body: some View {
        Button { model.showDisk.toggle() } label: {
            HStack(spacing: 4) {
                Image(systemName: "internaldrive").accessibilityHidden(true)
                Text(L("disk_free"))
                if let free = model.freeBytes, free >= 0 {
                    Text(diskSize(free)).fontWeight(.semibold)
                        .foregroundStyle(free < 10_000_000_000 ? Color.red : free < 30_000_000_000 ? .orange : .primary)
                } else { Text(L("disk_no_data")) }
                Spacer(minLength: 2)
                if let disk = model.disk {
                    if model.now - disk.system.ts > 300 {
                        Text(L("disk_stale")).foregroundStyle(.orange)
                    } else if let swap = disk.system.values["swap"] {
                        Text(L("disk_swap", diskSize(swap)))
                    }
                }
                Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold))
            }
            .font(.system(size: model.compact ? 10 : 11)).monospacedDigit()
            .foregroundStyle(.secondary).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(L("disk_help"))
        .popover(isPresented: $model.showDisk, arrowEdge: .leading) {
            if let report = model.disk {
                DiskDetails(report: report, now: model.now)
            } else {
                Text(L("disk_no_history")).padding()
            }
        }
    }
}

struct DiskDetails: View {
    let report: DiskReport
    let now: Double
    @State var day = false

    private let names = [
        "worktrees": L("disk_worktrees"), "t3": L("disk_t3"), "codex": "Codex", "claude": "Claude",
        "gemini": "Gemini", "opencode": "OpenCode", "tmp": L("disk_tmp"),
        "npm": L("disk_npm"), "cache": "~/.cache", "userTemp": L("disk_mac_tmp"),
        "playwright": L("disk_playwright"), "brew": L("disk_brew")
    ]

    private func interval(_ summary: DiskReport.Summary) -> DiskReport.Change {
        day ? summary.day : summary.hour
    }

    private func heading(_ title: String, _ summary: DiskReport.Summary) -> some View {
        let start = interval(summary).since
        return HStack {
            Text(title).fontWeight(.semibold)
            Spacer()
            Text(start == summary.ts ? L("disk_initial") : L("disk_last", PanelTime.span(summary.ts - start)))
                .foregroundStyle(.secondary)
        }.font(.system(size: 11))
    }

    private func row(_ title: String, _ key: String, _ summary: DiskReport.Summary) -> some View {
        let change = interval(summary).delta[key]
        let loss = key == "free" ? (change ?? 0) < 0 : (change ?? 0) > 0
        return HStack(spacing: 4) {
            Text(title)
            Spacer(minLength: 0)
            Text(diskSize(summary.values[key])).frame(width: 76, alignment: .trailing)
            Text(diskSize(change, signed: true)).frame(width: 80, alignment: .trailing)
                .foregroundStyle(change == nil || change == 0 ? Color.secondary : loss ? .orange : .green)
        }.monospacedDigit()
    }

    private var orderedFolders: [String] {
        let changes = interval(report.folders).delta
        return names.keys.sorted { a, b in
            let x = changes[a] ?? 0, y = changes[b] ?? 0
            if x != y { return x > y }
            return (report.folders.values[a] ?? -1) > (report.folders.values[b] ?? -1)
        }
    }

    var body: some View {
        let system = report.system
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text(L("disk_title")).font(.headline)
                Spacer()
                Picker(L("disk_period"), selection: $day) {
                    Text(L("disk_hour")).tag(false)
                    Text(L("disk_day")).tag(true)
                }.labelsHidden().pickerStyle(.segmented).frame(width: 126)
            }
            if now - system.ts > 300 {
                Text(L("disk_reading", PanelTime.moment(system.ts))).foregroundStyle(.orange)
            }
            heading(L("disk_volume"), system)
            row(L("disk_free"), "free", system)
            row(L("disk_data"), "data", system)
            row(L("disk_swap_files"), "swap", system)
            row(L("disk_swap_used"), "used", system).foregroundStyle(.secondary)
            if let low = interval(system).lowest {
                let runs = low.values["runs"].map { " · " + L("disk_t3_count", $0) } ?? ""
                Text(L("disk_low_free", diskSize(low.values["free"]), PanelTime.moment(low.ts))
                     + "\n" + L("disk_swap_low", diskSize(low.values["swap"])) + runs)
                    .foregroundStyle(.secondary).font(.system(size: 11)).fixedSize(horizontal: false, vertical: true)
            }
            Divider()
            heading(L("disk_folders"), report.folders)
            ForEach(orderedFolders, id: \.self) { key in
                row(names[key]!, key, report.folders)
            }
            Text(L("disk_folder_frequency", PanelTime.moment(report.folders.ts)))
                .foregroundStyle(now - report.folders.ts > 1800 ? Color.orange : .secondary)
            Text(L("disk_note"))
                .foregroundStyle(.secondary).font(.system(size: 11)).fixedSize(horizontal: false, vertical: true)
        }
        .font(.system(size: 12)).padding(15).frame(width: 354)
    }
}
