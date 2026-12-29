// Floating panel with subscription limits. Reads widget.json, which widget.py writes.
import AppKit
import SwiftUI

struct Report: Decodable {
    struct Window: Decodable { let used: Double; let reset: Double? }
    struct Estimate: Decodable {
        let hours: Double, span: Double, perHour: Double?
        let level: String, text: String
        var emptyAt: Double?
        var period: String { hours < 1 ? L("period_ten_minutes") : L("period_hours", Int(hours)) }
        var abbreviation: String { hours < 1 ? L("period_ten_short") : L("time_hours", Int(hours)) }

        // If full dates would crowd the row, keep the time and the local day offset.
        func brief(at now: Double) -> String {
            guard let emptyAt else { return text }
            let calendar = Calendar.current
            let from = calendar.startOfDay(for: Date(timeIntervalSince1970: now))
            let to = calendar.startOfDay(for: Date(timeIntervalSince1970: emptyAt))
            let days = calendar.dateComponents([.day], from: from, to: to).day ?? 0
            let value = L("collector_empty_at", PanelTime.time(emptyAt))
            guard days > 0 else { return String(value) }
            let digits = Array("⁰¹²³⁴⁵⁶⁷⁸⁹")
            let offset = String(days).compactMap { $0.wholeNumberValue.map { digits[$0] } }
            return value + "⁺" + String(offset)
        }

        var partial: Bool { perHour != nil && span < hours * 3600 }

        func summary(target: Double) -> String {
            if let emptyAt, emptyAt < target {
                return L("forecast_empty", PanelTime.moment(emptyAt))
            }
            return L("forecast_remaining", text, PanelTime.moment(target))
        }
    }
    struct Forecast: Decodable {
        let level: String, text: String
        var target: Double?
        var early: Bool?
        var estimates: [Estimate]?

        // The collector still uses four hours to limit parallel work.
        var visibleEstimates: [Estimate] {
            (estimates ?? []).filter { $0.hours != 4 && $0.perHour != nil }
        }

        // Prefer the daily trend for long quotas, the hourly one for 5h windows,
        // and the ten-minute reading while the longer estimates warm up.
        var summaryEstimate: Estimate? { visibleEstimates.max { $0.hours < $1.hours } }
    }
    struct Monthly: Decodable {
        let used: Double, reset: Double?, ts: Double
        let forecast: Forecast?
        let kind: String?
    }
    struct Sub: Decodable, Identifiable {
        let name: String; let week: Window; let short: Window?; let ts: Double; let forecast: Forecast
        let shortForecast: Forecast?
        var earlyReset: Double?
        var id: String { name }
    }
    struct Saved: Decodable { let name: String; let count: Int; let until: Double?; let sure: Bool; let url: String? }
    struct News: Decodable { let level: String; let title: String; let text: String; let url: String?; var scheduled: Double? }
    struct Cadence: Decodable { let name: String; let ago: Double; let typical: Double; let url: String? }
    let updated: Double
    var uiLanguage: String?
    var previewAt: Double?
    var quotasReady: Bool?
    let subs: [Sub], saved: [Saved], news: [News], cadence: [Cadence]
    let warning: String?
    var predictions: PredictionReport?
    var copilot: Monthly?
}

let folder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/share/agent-usage")

enum Tab: String, CaseIterable {
    case week = "Week", hours = "5 hours", all = "All"
    var title: String {
        switch self {
        case .week: return L("quota_week")
        case .hours: return L("quota_five_hours")
        case .all: return L("quota_all")
        }
    }
}

final class Model: PanelModel {
    let projects: Projects

    init(projects: Projects = Projects()) { self.projects = projects }
    private var watcher: DispatchSourceFileSystemObject?
    deinit { watcher?.cancel() }

    // Both files arrive by atomic rename. Watch their directory, not the old inode.
    func watchReports(in directory: URL) {
        guard watcher == nil else { return }
        let fd = open(directory.path, O_EVTONLY | O_CLOEXEC)
        guard fd >= 0 else { return }  // The normal timer remains a fallback.
        let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: .write, queue: .main)
        source.setEventHandler { [weak self] in self?.loadReports(in: directory) }
        source.setCancelHandler { close(fd) }
        watcher = source
        source.resume()
    }
    @Published var projectsExpanded = UserDefaults.standard.object(forKey: "projectsExpanded") as? Bool ?? true {
        didSet { UserDefaults.standard.set(projectsExpanded, forKey: "projectsExpanded") }
    }
    @Published var report: Report?
    @Published var freeBytes: Int?
    @Published var disk: DiskReport?
    @Published var showDisk = false
    @Published var showPredictions = false
    override var hasPopover: Bool { showDisk || showPredictions }
    @Published var now = Date().timeIntervalSince1970
    @Published var showDeadline = UserDefaults.standard.bool(forKey: "showDeadline") {
        didSet { UserDefaults.standard.set(showDeadline, forKey: "showDeadline") }
    }
    @Published var tab = Tab(rawValue: UserDefaults.standard.string(forKey: "tab") ?? "") ?? .all {
        didSet { UserDefaults.standard.set(tab.rawValue, forKey: "tab") }
    }

    // Keep the original reading even when the collector is offline or still polling
    // in the previous language. Only a scheduled or manual refresh requests quotas.
    private var snapshot: Data?
    func accept(_ data: Data) {
        let decoder = JSONDecoder()
        guard let reading = try? decoder.decode(Report.self, from: data) else { return }
        snapshot = data
        let language = AppLanguage.shared
        if reading.uiLanguage != language.resolved,
           let translated = language.translatedReport(data),
           let localized = try? decoder.decode(Report.self, from: translated) {
            report = localized
        } else {
            report = reading
        }
    }

    override func languageChanged() {
        if let snapshot { accept(snapshot) }
        else { objectWillChange.send() }
    }

    private var completed: Data?
    private var completedAt: Double = 0
    private var lastPreview: Data?
    private var refreshStarted: Double?

    func beginRefresh(at time: Double) {
        refreshStarted = time
        refreshing = true
    }

    func loadReports(in directory: URL) {
        let time = Date().timeIntervalSince1970
        if let data = try? Data(contentsOf: directory.appendingPathComponent("widget.json")), data != completed {
            accept(data)
            if snapshot == data {
                completed = data
                completedAt = report?.updated ?? 0
                now = time
            }
        }
        let preview = try? Data(contentsOf: directory.appendingPathComponent("widget-live.json"))
        if let data = preview, data != lastPreview {
            lastPreview = data
            if let date = try? JSONDecoder().decode(Report.self, from: data).previewAt,
               date > completedAt, time - date >= 0, time - date < 200 {
                accept(data)
                now = time
            }
        }
        if let date = report?.previewAt, preview == nil || time - date >= 200 {
            if let completed { accept(completed) }
        }
        if preview == nil { lastPreview = nil }
        // Quota requests can finish before the terminal closes and news feeds return.
        if let started = refreshStarted {
            let ready = report?.quotasReady == true && (report?.previewAt ?? 0) > started
            if ready || completedAt > started || time - started > 200 {
                refreshStarted = nil
                refreshing = false
            }
        }
    }

    override func load() {
        now = Date().timeIntervalSince1970
        // Read the volume holding the user's projects even if the quota collector is offline.
        let home = FileManager.default.homeDirectoryForCurrentUser
        freeBytes = try? home.resourceValues(forKeys: [.volumeAvailableCapacityKey]).volumeAvailableCapacity
        if let data = try? Data(contentsOf: folder.appendingPathComponent("disk.json")),
           let fresh = try? JSONDecoder().decode(DiskReport.self, from: data) { disk = fresh }
        loadReports(in: folder)
    }

    // Starts the collector and waits for its next result. If it is already running, that run counts.
    override func refresh() {
        guard !refreshing else { return }
        let started = Date().timeIntervalSince1970
        beginRefresh(at: started)
        projects.refresh()
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        task.arguments = ["kickstart", "gui/\(getuid())/local.agent-usage.widget"]
        try? task.run()
        Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            guard let self, self.refreshStarted == started else { return timer.invalidate() }
            self.loadReports(in: folder)
            if self.refreshStarted != started { timer.invalidate() }
        }
    }

    // Age of a reading worth pointing out: over ten minutes old, or the latest attempt failed.
    func age(_ sub: Report.Sub) -> String? {
        guard let report, now - sub.ts > 600 || sub.ts < report.updated - 1 else { return nil }
        return L("updated_ago", PanelTime.span(now - sub.ts))
    }
}

struct Bar: View {
    let left: Double, color: Color
    var body: some View {
        GeometryReader { box in
            ZStack(alignment: .leading) {
                Capsule().fill(.primary.opacity(0.12))
                Capsule().fill(color).frame(width: max(box.size.width * left / 100, 3))
            }
        }.frame(height: 5)
    }
}

struct Panel: View {
    @ObservedObject var model: Model
    @State private var quotaHeight: CGFloat = 0
    var hide = {}
    var quit = {}

    func color(_ level: String) -> Color { level == "bad" ? .red : level == "warn" ? .orange : .green }

    @ViewBuilder func estimate(_ forecast: Report.Forecast) -> some View {
        if forecast.estimates != nil, let target = forecast.target {
            let ready = forecast.visibleEstimates
            if target > model.now && !ready.isEmpty {
                let early = forecast.early == true
                if model.showDeadline, let item = forecast.summaryEstimate {
                    let hint = paceHint(item, target: target, early: early)
                    HStack(spacing: 6) {
                        Text(item.summary(target: target))
                            .foregroundStyle(item.level == "ok" ? Color.primary : color(item.level))
                        Text("· \(item.abbreviation)" + (item.partial ? "*" : ""))
                            .foregroundStyle(.secondary)
                    }
                    .font(.system(size: 11)).monospacedDigit().lineLimit(1)
                    .help(hint)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(hint)
                } else {
                    ViewThatFits(in: .horizontal) {
                        forecastLine(ready, target: target, early: early)
                        forecastLine(ready, target: target, early: early, shortDates: true)
                        forecastLine(ready, target: target, early: early, shortDates: true, tight: true)
                    }
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        } else {
            Text(forecast.text).font(.system(size: 10))
                .foregroundStyle(forecast.level == "ok" ? .secondary : color(forecast.level))
        }
    }

    func forecastLine(_ items: [Report.Estimate], target: Double, early: Bool,
                      shortDates: Bool = false, tight: Bool = false) -> some View {
        HStack(spacing: tight ? 4 : 9) {
            if items.count < 3 {
                Text(early ? L("announced") : L("at_reset")).foregroundStyle(.secondary)
            }
            ForEach(items, id: \.hours) { item in
                let hint = paceHint(item, target: target, early: early)
                HStack(spacing: tight ? 1 : 3) {
                    let period = items.count < 3 ? item.period : item.abbreviation
                    Text(period + (item.partial ? "*" : "")).foregroundStyle(.secondary)
                    Text(shortDates ? item.brief(at: model.now) : item.text)
                        .fontWeight(.medium).monospacedDigit()
                        .foregroundStyle(item.level == "ok" ? Color.primary : color(item.level))
                }
                .fixedSize()
                .help(hint)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(hint)
            }
        }.font(.system(size: 11))
    }

    func paceHint(_ item: Report.Estimate, target: Double, early: Bool) -> String {
        guard let rate = item.perHour else {
            return item.hours < 1 ? L("forecast_needs_dense") : L("forecast_needs_history")
        }
        let source = early ? L("announced") : L("reset")
        let period = item.partial ? L("forecast_partial", PanelTime.span(item.span)) : L("forecast_over", item.period)
        let speed = String(format: "%.2f", locale: AppLanguage.shared.locale, rate)
        let result = item.emptyAt.map { L("forecast_depletion", PanelTime.moment($0)) }
            ?? L("forecast_spare", item.text)
        return L("forecast_hint", period, speed, source, PanelTime.moment(target)) + result
    }

    func monthlyRow(_ month: Report.Monthly) -> some View {
        let old = model.now - month.ts > 600 || month.ts < (model.report?.updated ?? month.ts) - 1
            || (month.reset ?? 0) <= model.now
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(month.kind == "chat" ? L("monthly_copilot_chat") : L("monthly_copilot")).fontWeight(.medium)
                Spacer()
                if !model.compact, !old, let reset = month.reset {
                    if month.forecast?.early == true, let at = month.forecast?.target,
                       model.now < at, at < reset {
                        announcedCountdown(at, normal: reset)
                    } else {
                        Text(L("resets_in", PanelTime.span(reset - model.now))).font(.system(size: 10)).foregroundStyle(.secondary)
                    }
                }
                Text("\(Int((100 - month.used).rounded()))%").fontWeight(.semibold).monospacedDigit()
            }
            Bar(left: 100 - month.used, color: color(month.forecast?.level ?? "ok"))
            if !model.compact {
                if old {
                    Text(L("updated", PanelTime.moment(month.ts))).font(.system(size: 10)).foregroundStyle(.secondary)
                } else if let value = month.forecast { estimate(value) }
            }
        }.opacity(old ? 0.5 : 1)
    }

    @ViewBuilder func age(_ sub: Report.Sub) -> some View {
        if let text = model.age(sub) {
            Text(text).font(.system(size: 10)).foregroundStyle(.orange).lineLimit(1)
        }
    }

    func activeAnnouncement(_ sub: Report.Sub) -> Double? {
        guard model.age(sub) == nil, let at = sub.earlyReset, let normal = sub.week.reset,
              model.now < at, at < normal else { return nil }
        return at
    }

    func announcementLabel(_ at: Double) -> some View {
        Text(L("announced_at", PanelTime.span(at - model.now)))
            .font(.system(size: 10)).foregroundStyle(.secondary).fixedSize()
    }

    func announcedCountdown(_ at: Double, normal: Double) -> some View {
        announcementLabel(at)
            .help(L("announced_help", PanelTime.moment(at), PanelTime.moment(normal)))
    }

    func row(_ sub: Report.Sub) -> some View {
        let left = 100 - sub.week.used
        // A passed reset means the reading describes the previous window.
        let old = model.age(sub) != nil || (sub.week.reset ?? .infinity) <= model.now
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(sub.name).fontWeight(.medium)
                Spacer()
                age(sub)
                if !model.compact, !old, let reset = sub.week.reset {
                    if let at = activeAnnouncement(sub) {
                        announcedCountdown(at, normal: reset)
                    } else {
                        Text(L("resets_in", PanelTime.span(reset - model.now)))
                            .font(.system(size: 10)).foregroundStyle(.secondary)
                    }
                }
                Text("\(Int(left.rounded()))%").fontWeight(.semibold).monospacedDigit()
            }
            Bar(left: left, color: color(sub.forecast.level))
            if !model.compact {
                if old {
                    Text(L("updated", PanelTime.moment(sub.ts))).font(.system(size: 10)).foregroundStyle(.secondary)
                } else {
                    estimate(sub.forecast)
                }
                if let short = sub.short, short.used > 0 {
                    Text(L("quota_short_remaining", Int((100 - short.used).rounded()))
                         + (short.reset.map { $0 > model.now ? L("quota_short_countdown", PanelTime.span($0 - model.now)) : "" } ?? ""))
                        .font(.system(size: 10)).foregroundStyle(short.used >= 80 ? .orange : .secondary)
                }
            }
        }
        .opacity(old ? 0.5 : 1)
    }

    func hourColor(_ used: Double) -> Color { color(used >= 95 ? "bad" : used >= 80 ? "warn" : "ok") }

    func line(_ title: String, _ window: Report.Window, _ tint: Color, announced: Double? = nil) -> some View {
        let left = 100 - window.used
        let wait = window.reset.map { $0 - model.now }
        // Google moves the reset of an unused window, so it says nothing yet.
        let idle = wait == nil || window.used == 0
        return HStack(spacing: 6) {
            Text(title).foregroundStyle(.secondary).frame(width: 40, alignment: .leading)
            Bar(left: left, color: tint)
            Text("\(Int(left.rounded()))%").monospacedDigit().frame(width: 32, alignment: .trailing)
            if !model.compact {
                ZStack(alignment: .trailing) {
                    // Align every percentage with the widest current announcement.
                    ForEach(model.report?.subs ?? []) { sub in
                        if let at = activeAnnouncement(sub) { announcementLabel(at).hidden() }
                    }
                    if let announced, let reset = window.reset {
                        announcedCountdown(announced, normal: reset)
                    } else {
                        Text(idle ? L("quota_idle") : wait! > 0 ? L("quota_in", PanelTime.span(wait!)) : L("reset"))
                            .foregroundStyle(.secondary)
                    }
                }
                .frame(minWidth: 82, alignment: .trailing)
            }
        }
        .font(.system(size: 10))
        .opacity((wait ?? 1) <= 0 ? 0.5 : 1)
    }

    // Both windows together. Work stops when either of them runs out.
    func bothRow(_ sub: Report.Sub) -> some View {
        let old = model.age(sub) != nil
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(sub.name).fontWeight(.medium)
                Spacer()
                age(sub)
            }
            if let short = sub.short {
                line(Tab.hours.title, short, hourColor(short.used))
                if !model.compact, !old, let reset = short.reset, reset > model.now,
                   let forecast = sub.shortForecast {
                    estimate(forecast)
                }
            }
            line(Tab.week.title, sub.week, color(sub.forecast.level), announced: activeAnnouncement(sub))
            if !model.compact {
                if old || (sub.week.reset ?? .infinity) <= model.now {
                    Text(L("updated", PanelTime.moment(sub.ts))).font(.system(size: 10)).foregroundStyle(.secondary)
                } else if sub.week.used > 0 || sub.forecast.level != "ok" {
                    estimate(sub.forecast)
                }
            }
        }
        .opacity(old ? 0.5 : 1)
    }

    // The quota that would lose the most per hour if left unused, among those usable right now.
    func first(_ report: Report) -> (sub: Report.Sub, wait: Double, announced: Bool)? {
        // Claude/GPT through Antigravity is too small for real work, so it is never suggested.
        let usable = report.subs.filter { sub in
            sub.name != "Claude · AG" && sub.week.used < 100 && (sub.short?.used ?? 0) < 100 &&
                model.age(sub) == nil && (sub.week.reset ?? 0) > model.now
        }
        let announced = usable.compactMap { sub -> (sub: Report.Sub, wait: Double, announced: Bool)? in
            guard let at = activeAnnouncement(sub) else { return nil }
            return (sub, at - model.now, true)
        }
        if let nearest = announced.min(by: { $0.wait < $1.wait }) { return nearest }
        return report.subs.filter { $0.name != "Claude · AG" }.compactMap { sub -> (sub: Report.Sub, wait: Double, announced: Bool)? in
            guard let reset = sub.week.reset, reset > model.now, model.age(sub) == nil,
                  sub.forecast.level == "ok" else { return nil }
            let blocked = (sub.short?.used ?? 0) >= 95 && (sub.short?.reset ?? 0) > model.now
            return sub.week.used > 95 || blocked ? nil : (sub, reset - model.now, false)
        }.max { (100 - $0.sub.week.used) / $0.wait < (100 - $1.sub.week.used) / $1.wait }
    }

    // The five-hour window. Not every subscription has one.
    func hourRow(_ sub: Report.Sub) -> some View {
        let used = sub.short?.used ?? 0
        let old = model.age(sub) != nil || (sub.short?.reset ?? .infinity) <= model.now
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(sub.name).fontWeight(.medium)
                Spacer()
                age(sub)
                Text(sub.short == nil ? "—" : "\(Int((100 - used).rounded()))%").fontWeight(.semibold).monospacedDigit()
            }
            if sub.short != nil { Bar(left: 100 - used, color: hourColor(used)) }
            if !model.compact {
                HStack {
                    if sub.short == nil {
                        Text(L("quota_no_short"))
                    } else if old {
                        Text(L("updated", PanelTime.moment(sub.ts)))
                    } else if used > 0, let reset = sub.short?.reset {
                        Text(L("quota_resets_in", PanelTime.span(reset - model.now)))
                        Spacer()
                        Text(L("quota_reset_time", PanelTime.time(reset)))
                    } else {
                        Text(L("quota_not_started"))
                    }
                }.font(.system(size: 10)).foregroundStyle(.secondary)
                if !old, let forecast = sub.shortForecast {
                    estimate(forecast)
                }
            }
        }
        .opacity(old ? 0.5 : 1)
    }

    func button(_ tab: Tab) -> some View {
        let chosen = model.tab == tab
        return Button { model.tab = tab } label: {
            Text(tab.title).fontWeight(chosen ? .semibold : .regular)
                .foregroundStyle(chosen ? .primary : .secondary)
                .fixedSize().padding(.horizontal, model.compact ? 3 : 7).padding(.vertical, 3)
                .background(.primary.opacity(chosen ? 0.14 : 0), in: RoundedRectangle(cornerRadius: 5))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    @ViewBuilder func linked(_ url: String?, @ViewBuilder _ content: () -> some View) -> some View {
        if let url, url.hasPrefix("https://x.com/"), let target = URL(string: url) {
            Link(destination: target) { content().contentShape(Rectangle()) }.buttonStyle(.plain)
        } else { content() }
    }

    func alert(_ title: String, _ text: String, _ tint: Color, _ url: String?) -> some View {
        linked(url) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).fontWeight(.medium)
                if !model.compact { Text(text).font(.system(size: 10)).foregroundStyle(.secondary).lineLimit(3) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(7)
            .background(tint.opacity(0.18), in: RoundedRectangle(cornerRadius: 7))
        }
    }

    func resets(_ report: Report) -> some View {
        let saved = report.saved.filter { ($0.until ?? .infinity) > model.now }
        return VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(saved.enumerated()), id: \.offset) { _, item in
                alert(L("banked_title", item.name) + (item.count > 1 ? " ×\(item.count)" : ""),
                      (item.until.map { L("banked_expires", PanelTime.span($0 - model.now), PanelTime.moment($0)) } ?? L("banked_no_expiry"))
                          + (item.sure ? "" : L("banked_unused")), .orange, item.url)
            }
            if !model.compact && model.tab == .week {
                if saved.isEmpty { Text(L("banked_none")).foregroundStyle(.secondary) }
                VStack(alignment: .leading, spacing: 2) {
                    Text(L("cadence_title")).foregroundStyle(.secondary)
                    ForEach(report.cadence, id: \.name) { item in
                        linked(item.url) {
                            HStack {
                                Text(item.name)
                                Spacer()
                                Text(L("cadence_value", Int(item.ago.rounded()), Int(item.typical.rounded())))
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                }.font(.system(size: 10))
            }
        }
    }

    var quotas: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: model.compact ? 0 : 2) {
                ForEach(Tab.allCases, id: \.self) { button($0) }
                Spacer(minLength: 0)
                if !model.compact {
                    PanelControlButton(icon: model.showDeadline ? "clock.fill" : "clock",
                                       title: model.showDeadline ? L("forecast_compare")
                                           : L("forecast_deadline")) {
                        model.showDeadline.toggle()
                    }
                    .background(.primary.opacity(model.showDeadline ? 0.14 : 0), in: Circle())
                }
                PanelControls(model: model, updated: model.report?.updated, hide: hide, quit: quit)
            }.font(.system(size: model.compact ? 10 : 11))
            if model.showsTransparency {
                TransparencySliderRow(transparency: $model.transparency)
            }
            DiskRow(model: model)
            if let report = model.report {
                if model.tab == .all, let best = first(report) {
                    HStack(spacing: 0) {
                        Text(best.sub.forecast.level == "ok" ? L("recommend_first") : L("recommend_risk"))
                            .foregroundStyle(best.sub.forecast.level == "ok" ? .secondary : Color.orange)
                        Text(best.sub.name).fontWeight(.semibold)
                        if !model.compact {
                            Spacer()
                            Text(best.announced ? L("announced_at", PanelTime.moment(model.now + best.wait))
                                 : L("resets_in", PanelTime.span(best.wait))).foregroundStyle(.secondary)
                        }
                    }.font(.system(size: 11))
                }
                ForEach(report.subs) { sub in
                    switch model.tab {
                    case .week: row(sub)
                    case .hours: hourRow(sub)
                    case .all: bothRow(sub)
                    }
                }
                if model.tab != .hours, let month = report.copilot { monthlyRow(month) }
                let activeNews = report.news.filter { ($0.scheduled ?? .infinity) > model.now }
                let hasResets = model.tab == .week || report.saved.contains { ($0.until ?? .infinity) > model.now }
                if hasResets || !activeNews.isEmpty {
                    Divider()
                    ForEach(Array(activeNews.enumerated()), id: \.offset) { _, item in
                        alert(item.title, item.text, item.level == "soon" ? .green : .yellow, item.url)
                    }
                    if hasResets { resets(report) }
                }
                if let predictions = report.predictions {
                    PredictionRow(model: model, report: predictions)
                }
                if model.now - report.updated > 3600 || (report.warning != nil && model.tab == .week) {
                    Text(model.now - report.updated > 3600
                         ? L("last_updated_ago", PanelTime.span(model.now - report.updated)) : report.warning ?? "")
                        .font(.system(size: 10)).foregroundStyle(.orange)
                }
            } else { Text(L("collecting")) }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            quotas
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { quotaHeight = $0 }
            Divider()
            ProjectList(projects: model.projects, compact: model.compact, expanded: $model.projectsExpanded)
        }
        .font(.system(size: 12))
        .padding(12)
        .frame(width: model.compact ? 264 : 320)
        // Even when dragged low, reserve space for the controls and a scrollable row.
        .frame(maxHeight: max(model.availableHeight, quotaHeight + (model.projectsExpanded ? 175 : 64)), alignment: .top)
        .background { PanelBackground(transparency: model.transparency) }
        .fixedSize()
    }
}

final class App: FloatingPanelHost {
    let reportURL = folder.appendingPathComponent("index.html")
    override var extraItems: [(String, Selector)] {
        FileManager.default.isReadableFile(atPath: reportURL.path)
            ? [(L("menu_report"), #selector(openReport))] : []
    }
    @objc func openReport() { NSWorkspace.shared.open(reportURL) }
}

#if LIMITS_TEST
try testPanel()
#else
let model = Model()
model.watchReports(in: folder)
let delegate = App(model: model, anchor: .topRight, defaultHotZone: .rightEdge, defaultEdgeMode: .sticky, interval: 30) { host in
    Panel(model: model, hide: host.hidePanel, quit: host.quit)
}
delegate.run(name: "LimitPane")
#endif
