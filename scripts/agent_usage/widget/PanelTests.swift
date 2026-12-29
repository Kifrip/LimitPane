// Build with -D LIMITS_TEST. No windows are ordered on screen or links opened.
import AppKit
import SwiftUI

func testPanel() throws {
    let dir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
    let file = dir.appendingPathComponent("test-\(UUID().uuidString).json")
    defer { try? FileManager.default.removeItem(at: file) }
    let projects = Projects(file: file)
    let now = Date().timeIntervalSince1970
    func sample(_ id: String, _ state: String, input: Bool = false, settled: Bool = false,
                children: Int = 0, ago: Double = 60) -> ProjectThread {
        ProjectThread(id: id, title: "Topic " + id, project: "Studio", status: state,
                      updated: now - ago, settled: settled, needsInput: input, children: children)
    }
    let fixtures = [sample("a", "completed"), sample("b", "running", children: 2),
                    sample("c", "failed"), sample("d", "waiting", input: true),
                    sample("e", "queued"), sample("f", "completed", settled: true),
                    sample("g", "waiting"), sample("h", "failed", ago: 90000)]
    projects.threads = fixtures
    func visible() -> [String] { projects.rows(all: false, search: "", now: now).map(\.id) }
    precondition(visible() == ["d", "c", "b", "e", "g"])
    precondition(projects.choices.visible(sample("i", "running", settled: true), now: now))
    precondition(projects.choices.visible(sample("j", "waiting", input: true, settled: true), now: now))
    precondition(!projects.choices.visible(sample("k", "failed", settled: true), now: now))
    projects.change {
        $0.pin(fixtures[5], true)
        $0.hide(fixtures[1])
        $0.names["f"] = "Home"
        $0.notes["f"] = "Check links"
    }
    precondition(visible() == ["d", "c", "e", "g", "f"])
    precondition(projects.rows(all: true, search: "hoME", now: now).map(\.id) == ["f"])
    precondition(projects.rows(all: true, search: "link", now: now).map(\.id) == ["f"])
    precondition(projects.rows(all: true, search: "studio", now: now).count == 8)
    let saved = Projects(file: file)
    precondition(saved.choices.pins == ["f"] && saved.choices.hidden == ["b"])
    precondition(saved.choices.names["f"] == "Home" && saved.choices.notes["f"] == "Check links")
    saved.change { $0.names["a"] = "Changed in another window" }
    projects.change { $0.pin(fixtures[5], false); $0.pin(fixtures[1], true) }
    precondition(projects.choices.names["a"] == saved.choices.names["a"])
    precondition(visible() == ["d", "c", "b", "e", "g"])
    let bad = Data("{invalid".utf8)
    try bad.write(to: file)
    projects.change { $0.hide(fixtures[1]) }
    let untouched = try Data(contentsOf: file)
    precondition(untouched == bad && projects.error != nil)
    try JSONEncoder().encode(ProjectChoices()).write(to: file)
    projects.change { $0.pin(fixtures[0], true) }
    precondition(projects.error == nil && projects.choices.pins == ["a"])
    // A pin made in T3 counts too. Removing it here lasts until the chat is pinned in T3 again.
    let older = Data(#"{"pins":[],"hidden":["t"],"names":{},"notes":{}}"#.utf8)
    var choices = try JSONDecoder().decode(ProjectChoices.self, from: older)
    var chat = sample("t", "completed", settled: true)
    precondition(!choices.visible(chat, now: now))
    chat.pinnedAt = "first"
    precondition(choices.pinned(chat) && choices.visible(chat, now: now))
    choices.pin(chat, false)
    precondition(!choices.pinned(chat) && !choices.visible(chat, now: now))
    choices.pin(chat, true)
    precondition(choices.visible(chat, now: now))
    choices.hide(chat)
    choices = try JSONDecoder().decode(ProjectChoices.self, from: JSONEncoder().encode(choices))
    precondition(!choices.visible(chat, now: now))
    chat.pinnedAt = "second"
    precondition(choices.visible(chat, now: now))
    chat.pinnedAt = nil
    precondition(!choices.visible(chat, now: now))
    let env = UUID().uuidString
    precondition(sample("a/b?#", "idle").destination(environment: env)?.absoluteString ==
                 "t3code://threads/\(env)/a%2Fb%3F%23")
    precondition(sample("..", "idle").destination(environment: env) == nil)
    precondition(fixtures[0].destination(environment: "not-an-id") == nil)
    precondition(sample("x", "completed", children: 1).phase == .running)
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let savedDeadline = UserDefaults.standard.object(forKey: "showDeadline")
    defer { UserDefaults.standard.set(savedDeadline, forKey: "showDeadline") }
    UserDefaults.standard.removeObject(forKey: "showDeadline")
    let model = Model(projects: projects)
    try testLanguages(in: dir, model: model)
    try testLiveReadings(in: dir, projects: projects)
    precondition(!model.showDeadline)
    model.showDeadline.toggle()
    precondition(Model(projects: projects).showDeadline)
    model.showDeadline.toggle()
    precondition(!Model(projects: projects).showDeadline)
    model.freeBytes = 21_500_000_000
    let diskData = """
    {"system":{"ts":\(now),"values":{"free":21500000000,"data":750000000000,"swap":18253611008,"used":17000000000,"runs":5},
     "hour":{"since":\(now-1260),"delta":{"free":-2570000000,"swap":2147483648,"used":924000000,"data":422516352},
     "lowest":{"ts":\(now-300),"values":{"free":20000000000,"swap":19327352832,"runs":8}}},
     "day":{"since":\(now-86000),"delta":{"free":7800000000}}},
     "folders":{"ts":\(now-60),"values":{"t3":6800000000,"worktrees":24200000000,"tmp":15500000,"cache":41000000000},
     "hour":{"since":\(now-960),"delta":{"t3":-100000000,"worktrees":333000000,"cache":0}},
     "day":{"since":\(now-85000),"delta":{}}}}
    """
    let disk = try JSONDecoder().decode(DiskReport.self, from: Data(diskData.utf8))
    model.disk = disk
    precondition(diskSize(nil) == "—" && diskSize(0, signed: true) == "0")
    precondition(diskSize(disk.system.hour.delta["free"], signed: true) == "−2.6 GB")
    for day in [false, true] {
        let details = DiskDetails(report: disk, now: now, day: day)
        let host = NSHostingView(rootView: details.background(Color(nsColor: .windowBackgroundColor)))
        host.setFrameSize(host.fittingSize)
        host.layoutSubtreeIfNeeded()
        precondition(host.bounds.width == 354 && host.bounds.height > 260 && host.bounds.height < 625)
        let image = host.bitmapImageRepForCachingDisplay(in: host.bounds)!
        host.cacheDisplay(in: host.bounds, to: image)
        try image.representation(using: .png, properties: [:])!
            .write(to: dir.appendingPathComponent("disk-\(day).png"))
    }
    model.tab = .all
    model.projectsExpanded = true
    let quota = Report.Window(used: 32, reset: now + 7200)
    let estimate = Report.Forecast(level: "ok", text: "About 35% left at reset")
    let plans = ["Alpha", "Beta", "Gamma"].map {
        Report.Sub(name: $0, week: quota, short: quota, ts: now, forecast: estimate, shortForecast: estimate)
    }
    model.report = Report(updated: now, subs: plans, saved: [], news: [], cadence: [], warning: nil)
    model.projects.choices = ProjectChoices()
    model.projects.threads = Array(fixtures.prefix(7))
    model.projects.lastRead = Date()
    for (index, thread) in model.projects.threads.enumerated() {
        model.projects.choices.pin(thread, true)
        model.projects.choices.names[thread.id] = ["Project A", "A long project name", "Project B",
            "Example", "A very long project name to test the width", "Test", "Task"][index]
        model.projects.choices.notes[thread.id] = "Test on phone"
    }
    if CommandLine.arguments.contains("--local") {
        model.load()
        let start = Date()
        model.projects.threads = try ProjectSource.read()
        model.projects.choices = Projects().choices
        let rows = model.projects.rows(all: false, search: "", now: now)
        print("Read", model.projects.threads.count, "threads in", Date().timeIntervalSince(start), "s")
        print("Visible", rows.count, "pins", rows.filter { model.projects.choices.pinned($0) }.count)
        let environment = try String(contentsOf: FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".t3/userdata/environment-id"), encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let link = rows.first!.destination(environment: environment)!
        print("URL handler", NSWorkspace.shared.urlForApplication(toOpen: link)?.lastPathComponent ?? "missing")
    }
    let savedTransparency = UserDefaults.standard.object(forKey: "backgroundTransparency")
    defer { UserDefaults.standard.set(savedTransparency, forKey: "backgroundTransparency") }
    UserDefaults.standard.removeObject(forKey: "backgroundTransparency")
    precondition(Model(projects: projects).transparency == 5)
    UserDefaults.standard.set(80.0, forKey: "backgroundTransparency")
    precondition(Model(projects: projects).transparency == 30)
    model.showsTransparency = true
    for percent in [0.0, 5.0, 5.75, 12.5, 30.0] {
        model.transparency = percent
        let reopened = Model(projects: projects)
        precondition(reopened.transparency == percent && !reopened.showsTransparency)
        let host = NSHostingView(rootView: Panel(model: model))
        host.setFrameSize(host.fittingSize)
        host.layoutSubtreeIfNeeded()
        let image = host.bitmapImageRepForCachingDisplay(in: host.bounds)!
        host.cacheDisplay(in: host.bounds, to: image)
        // The middle of the left padding contains only the panel background.
        let alpha = image.colorAt(x: 5, y: image.pixelsHigh / 2)!.alphaComponent
        precondition(abs(alpha - (1 - percent / 100)) < 0.02, "Background alpha: \(alpha)")
    }
    func scrollView(_ view: NSView) -> NSScrollView? {
        view as? NSScrollView ?? view.subviews.lazy.compactMap(scrollView).first
    }
    model.transparency = 5
    for compact in [false, true] {
        model.compact = compact
        let host = NSHostingView(rootView: Panel(model: model).background(Color(nsColor: .windowBackgroundColor)))
        host.setFrameSize(host.fittingSize)
        host.layoutSubtreeIfNeeded()
        let box = host.bounds
        precondition(box.width == (compact ? 264 : 320) && box.height > 100 && box.height <= model.availableHeight)
        let image = host.bitmapImageRepForCachingDisplay(in: box)!
        host.cacheDisplay(in: box, to: image)
        // The strip under the overlay scroller stays empty, or the pins there cannot be clicked.
        let list = scrollView(host)!
        let area = list.convert(list.bounds, to: host)
        precondition(area.maxX <= box.width && area.height > 100)
        let scale = CGFloat(image.pixelsWide) / box.width
        let blank = image.colorAt(x: 5, y: image.pixelsHigh / 2)!
        for y in stride(from: Int(area.minY * scale) + 1, to: Int(area.maxY * scale) - 1, by: 1) {
            for x in Int((area.maxX - ProjectList.scroller) * scale) + 1 ..< Int(area.maxX * scale) - 1 {
                let color = image.colorAt(x: x, y: y)!
                precondition(abs(color.brightnessComponent - blank.brightnessComponent) < 0.02, "Content under the scroller")
            }
        }
        let destination = dir.appendingPathComponent(compact ? "compact.png" : "panel.png")
        try image.representation(using: .png, properties: [:])!.write(to: destination)
    }
    var urgent = plans[2]
    urgent.earlyReset = now + 900
    let urgentReport = Report(updated: now, subs: [plans[0], urgent], saved: [], news: [], cadence: [], warning: nil)
    model.now = now
    precondition(Panel(model: model).first(urgentReport)?.sub.name == urgent.name)
    precondition(Panel(model: model).first(urgentReport)?.wait == 900)
    precondition(Panel(model: model).first(urgentReport)?.announced == true)
    let quotaPanel = Panel(model: model)
    precondition(quotaPanel.activeAnnouncement(urgent) == now + 900)
    precondition(urgent.week.reset == now + 7200 && urgent.short?.reset == now + 7200)
    for deadline in [nil, now - 1, now, now + 7200, now + 7300] {
        var other = urgent
        other.earlyReset = deadline
        precondition(quotaPanel.activeAnnouncement(other) == nil)
    }
    let onlyUrgent = Report(updated: now, subs: [urgent], saved: [], news: [], cadence: [], warning: nil)
    for elapsed in [601.0, 900.0] {
        model.now = now + elapsed
        precondition(Panel(model: model).first(onlyUrgent) == nil)
        precondition(quotaPanel.activeAnnouncement(urgent) == nil)
    }
    model.now = now
    // Decode the collector's scheduled reset shape, including fields the panel ignores.
    let pace = """
        {"level":"warn","text":"Announced","early":true,"target":\(now + 3600),
        "estimates":[{"hours":0.16666666666666666,"span":600,"perHour":18,"level":"warn","text":"0% ≈Dec 30, 09:30","emptyAt":\(now + 1800)},
        {"hours":1,"span":3600,"perHour":5.5,"level":"bad","text":"0% ≈Dec 30, 09:30"},
        {"hours":4,"span":7370,"perHour":1.1,"level":"ok","text":"≈45%"},
        {"hours":24,"span":7370,"perHour":1.1,"level":"ok","text":"≈45%"}]}
        """
    let subscriptions = plans.map { plan in
        """
        {"name":"\(plan.name)","ts":\(now),"week":{"used":32,"reset":\(now + 7200)},
         "earlyReset":\(now + 3600),"short":{"used":32,"reset":\(now + 7200)},"forecast":\(pace),"shortForecast":\(pace)}
        """
    }.joined(separator: ",")
    let payload = """
    {"uiLanguage":"en","updated":\(now),"subs":[\(subscriptions)],"saved":[],"cadence":[],
     "copilot":{"ts":\(now),"reset":\(now + 86400),"used":28.5,"kind":"chat","forecast":\(pace)},
     "news":[{"id":"scheduled-1","name":"Alpha","level":"soon","scheduled":\(now + 3600),
              "title":"Alpha: reset announced for ~Dec 29","text":"All quotas reset in an hour",
              "url":"https://x.com/example/status/1"}]}
    """
    let scheduled = try JSONDecoder().decode(Report.self, from: Data(payload.utf8))
    precondition(scheduled.uiLanguage == "en")
    precondition(PanelTime.span(90000) == "1d 1h" && PanelTime.span(3900) == "1h 5m")
    let recent = scheduled.subs[0].forecast.estimates![0]
    precondition(recent.period == "10 min" && !recent.partial)
    precondition(Panel(model: model).paceHint(recent, target: now + 3600, early: true).contains("0%"))
    let partial = scheduled.subs[0].forecast.estimates![3]
    precondition(partial.period == "24 h" && partial.partial)
    precondition(Panel(model: model).paceHint(partial, target: now + 3600, early: true).contains("*"))
    precondition(scheduled.copilot?.forecast?.visibleEstimates.map(\.abbreviation) == ["10m", "1h", "24h"])
    precondition(quotaPanel.activeAnnouncement(scheduled.subs[0]) == now + 3600)
    precondition(scheduled.subs.count == 3 && scheduled.news.count == 1 && scheduled.news[0].level == "soon")
    try testForecastRow(dir, model: model)
    if CommandLine.arguments.contains("--quota-preview") {
        let local = Model(projects: projects)
        local.load()
        local.tab = .all
        local.compact = false
        for deadline in [false, true] {
            local.showDeadline = deadline
            let live = Panel(model: local).quotas
                .font(.system(size: 12))
                .padding(12)
                .frame(width: 320)
                .background { PanelBackground(transparency: local.transparency) }
                .fixedSize()
            try captureRow(live, to: dir.appendingPathComponent(deadline ? "deadline.png" : "live.png"))
        }
    }
    let scores = """
    {"since":\(now-172800),"stats":[{"name":"Codex","hits":2,"misses":1,"unknown":0,"unpredicted":1},
    {"name":"Gemini","hits":0,"misses":0,"unknown":1,"unpredicted":0}],
    "signals":[{"name":"Reset intervals","hits":1,"misses":1,"unknown":0}],
    "forecasts":[{"name":"Gemini","reason":"Two resets 23 hours apart","from":\(now-1800),
    "until":\(now+84600),"outcome":"pending"},{"name":"Codex","reason":"Hint on X",
    "from":\(now-100000),"until":\(now-13600),"outcome":"hit"}]}
    """
    let predictions = try JSONDecoder().decode(PredictionReport.self, from: Data(scores.utf8))
    let forecasts = NSHostingView(rootView: PredictionDetails(report: predictions, now: now)
        .background(Color(nsColor: .windowBackgroundColor)))
    forecasts.setFrameSize(forecasts.fittingSize)
    forecasts.layoutSubtreeIfNeeded()
    precondition(forecasts.bounds.width == 365 && forecasts.bounds.height <= 500)
    let bitmap = forecasts.bitmapImageRepForCachingDisplay(in: forecasts.bounds)!
    forecasts.cacheDisplay(in: forecasts.bounds, to: bitmap)
    try bitmap.representation(using: .png, properties: [:])!.write(to: dir.appendingPathComponent("predictions.png"))
    model.report = scheduled
    model.report?.predictions = predictions
    model.showDisk = true
    precondition(model.hasPopover)
    model.showDisk = false
    precondition(!model.hasPopover)
    model.showsTransparency = false
    for tab in Tab.allCases {
        model.tab = tab
        for compact in [false, true] {
            model.compact = compact
            let host = NSHostingView(rootView: Panel(model: model))
            host.setFrameSize(host.fittingSize)
            host.layoutSubtreeIfNeeded()
            let list = scrollView(host)!
            let area = list.convert(list.bounds, to: host)
            precondition(host.bounds.contains(area) && area.height > 100 && host.bounds.height <= model.availableHeight)
            let image = host.bitmapImageRepForCachingDisplay(in: host.bounds)!
            host.cacheDisplay(in: host.bounds, to: image)
            try image.representation(using: .png, properties: [:])!
                .write(to: dir.appendingPathComponent("card-\(tab)-\(compact).png"))
            // Sample inside the card padding, before the project list. Quota bars are only 5 pt tall.
            let scale = CGFloat(image.pixelsWide) / host.bounds.width
            var run = 0, longest = 0
            for y in 0..<Int(area.minY * scale) {
                let color = image.colorAt(x: Int(17 * scale), y: y)!.usingColorSpace(.sRGB)!
                let green = color.greenComponent - max(color.redComponent, color.blueComponent)
                run = green > 0.045 ? run + 1 : 0
                longest = max(longest, run)
            }
            precondition(CGFloat(longest) / scale >= (compact ? 23 : 36),
                         "Missing or clipped green reset card: \(tab), compact=\(compact), run=\(longest)")
        }
    }
    model.showsTransparency = true
    // Fresh readings have no age. Old ones and failed attempts do, in every tab and mode.
    precondition(model.age(plans[0]) == nil)
    func aged(_ ago: Double, updated: Double) -> Report.Sub {
        let sub = Report.Sub(name: "Gemini · AG", week: quota, short: quota, ts: now - ago, forecast: estimate, shortForecast: estimate)
        model.report = Report(updated: updated, subs: [sub], saved: [], news: [], cadence: [], warning: nil)
        return sub
    }
    model.now = now
    precondition(model.age(aged(500, updated: now - 500)) == nil)
    precondition(model.age(aged(1500, updated: now - 1500)) == "Updated 25m ago")
    precondition(model.age(aged(240, updated: now)) == "Updated 4m ago")
    _ = aged(3500, updated: now)
    for tab in Tab.allCases {
        for compact in [false, true] {
            model.tab = tab
            model.compact = compact
            model.refreshing = compact
            let host = NSHostingView(rootView: Panel(model: model).background(Color(nsColor: .windowBackgroundColor)))
            host.setFrameSize(host.fittingSize)
            host.layoutSubtreeIfNeeded()
            let image = host.bitmapImageRepForCachingDisplay(in: host.bounds)!
            host.cacheDisplay(in: host.bounds, to: image)
            try image.representation(using: .png, properties: [:])!
                .write(to: dir.appendingPathComponent("aged-\(tab)-\(compact ? "compact" : "full").png"))
        }
    }
    model.refreshing = false
    model.report = Report(updated: now, subs: plans, saved: [], news: [], cadence: [], warning: nil)
    // Test the same content-size path as the real floating panel without displaying it.
    let panel = FloatingPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                            backing: .buffered, defer: false)
    let host = NSHostingController(rootView: Panel(model: model))
    host.sizingOptions = .preferredContentSize
    panel.contentViewController = host
    host.view.layoutSubtreeIfNeeded()
    panel.setContentSize(host.view.fittingSize)
    // A right click opens the panel menu, a plain click does not.
    panel.menu = NSMenu(title: "LimitPane")
    func click(_ type: NSEvent.EventType) -> NSEvent {
        NSEvent.mouseEvent(with: type, location: NSPoint(x: 30, y: panel.frame.height - 60), modifierFlags: [], timestamp: 0,
                           windowNumber: panel.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
    }
    precondition(panel.panelMenu(for: click(.rightMouseDown)) === panel.menu)
    precondition(panel.panelMenu(for: click(.leftMouseDown)) == nil)
    let initialHeight = panel.frame.height
    model.projectsExpanded = false
    host.view.layoutSubtreeIfNeeded()
    RunLoop.main.run(until: Date().addingTimeInterval(0.1))
    precondition(panel.frame.height < initialHeight && panel.frame.height == host.view.fittingSize.height)
    model.projectsExpanded = true
    for tab in Tab.allCases {
        model.tab = tab
        for compact in [true, false] {
            model.compact = compact
            host.view.layoutSubtreeIfNeeded()
            let size = host.view.fittingSize
            panel.setContentSize(size)
            precondition(!panel.isVisible && size.width == (compact ? 264 : 320))
            model.projectsExpanded = false
            host.view.layoutSubtreeIfNeeded()
            let closed = host.view.fittingSize.height
            model.showsTransparency = false
            host.view.layoutSubtreeIfNeeded()
            precondition(host.view.fittingSize.height < closed)
            model.showsTransparency = true
            model.projectsExpanded = true
            host.view.layoutSubtreeIfNeeded()
            let opened = host.view.fittingSize.height
            model.availableHeight = closed + 150
            host.view.layoutSubtreeIfNeeded()
            let limited = host.view.fittingSize.height
            if CommandLine.arguments.contains("--local") { print(tab.rawValue, compact, closed, opened, limited) }
            precondition(closed > 100 && opened > closed && opened <= 840)
            precondition(limited > closed && limited <= closed + 150)
            model.availableHeight = 840
        }
    }
}


private func testLiveReadings(in dir: URL, projects: Projects) throws {
    let location = dir.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: location, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: location) }
    let final = location.appendingPathComponent("widget.json")
    let live = location.appendingPathComponent("widget-live.json")
    let now = Date().timeIntervalSince1970
    func write(_ file: URL, at: Double, preview: Double? = nil, ready: Bool? = nil, label: String) throws {
        var fields: [String: Any] = ["updated": at, "uiLanguage": "en", "subs": [], "saved": [],
                                     "news": [], "cadence": [], "warning": label]
        fields["previewAt"] = preview
        fields["quotasReady"] = ready
        try JSONSerialization.data(withJSONObject: fields).write(to: file, options: .atomic)
    }
    let model = Model(projects: projects)
    try write(final, at: now - 60, label: "saved")
    try write(live, at: now - 300, preview: now - 250, label: "expired")
    model.loadReports(in: location)
    precondition(model.report?.warning == "saved")
    model.beginRefresh(at: now - 5)
    try write(live, at: now - 60, preview: now - 6, ready: true, label: "earlier")
    model.loadReports(in: location)
    precondition(model.refreshing)
    try write(live, at: now - 60, preview: now - 3, ready: false, label: "partial")
    model.loadReports(in: location)
    precondition(model.refreshing && model.report?.warning == "partial")
    model.watchReports(in: location)
    let start = Date()
    let observation = model.$report.sink { value in
        if value?.warning == "live" { CFRunLoopStop(CFRunLoopGetMain()) }
    }
    try write(live, at: now - 60, preview: now - 1, ready: true, label: "live")
    CFRunLoopRunInMode(.defaultMode, 2, false)
    observation.cancel()
    precondition(model.report?.warning == "live" && model.report?.updated == now - 60)
    precondition(!model.refreshing)
    print("Atomic preview delivery in milliseconds", 1000 * Date().timeIntervalSince(start))
    model.languageChanged()
    precondition(model.report?.previewAt != nil)
    model.beginRefresh(at: now - 0.5)
    try write(final, at: now, label: "final")
    model.loadReports(in: location)
    precondition(!model.refreshing)
    precondition(model.report?.warning == "final" && model.report?.previewAt == nil)
    let reopened = Model(projects: projects)
    reopened.loadReports(in: location)
    precondition(reopened.report?.warning == "final")
}

private func testLanguages(in dir: URL, model: Model) throws {
    let host = App(model: model, anchor: .topRight, interval: 30) { _ in Panel(model: model) }
    let menu = host.languageMenu()
    precondition(menu.title == "Language" && menu.items.first?.title == "System Default")
    precondition(menu.items.contains { $0.title == "English" && $0.state == .on })
    precondition(AppLanguage.render("%2$@ · %1$@%%", [98, "%1$@"]) == "%1$@ · 98%")
    // Test a partial catalog outside the app. No additional language is bundled.
    let root = dir.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    for (code, text) in [("en", #""language_name" = "English"; "missing" = "Fallback";"#),
                         ("fr", #""language_name" = "Example";"#)] {
        let bundle = root.appendingPathComponent(code + ".lproj")
        try FileManager.default.createDirectory(at: bundle, withIntermediateDirectories: true)
        try text.write(to: bundle.appendingPathComponent("Localizable.strings"), atomically: true, encoding: .utf8)
    }
    let languages = AppLanguage(resources: root, selection: "", preferred: ["fr-CA"])
    precondition(languages.resolved == "fr" && languages.string("language_name") == "Example")
    precondition(languages.string("missing") == "Fallback")
    let suite = UUID().uuidString
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }
    languages.choose("en", defaults: defaults)
    precondition(languages.resolved == "en" && defaults.string(forKey: "appLanguage") == "en")
    languages.choose("", defaults: defaults)
    precondition(languages.resolved == "fr" && defaults.string(forKey: "resolvedLanguage") == "fr")
    precondition(AppLanguage(resources: root, selection: "unknown", preferred: ["ja"]).resolved == "en")

    // A poll that started in a different language may finish after the menu switch.
    // Catalog lookups may be nested. User-supplied quotes remain literal.
    let reading = Data(#"""
    {"uiLanguage":"xx","updated":123.25,"saved":[],"cadence":[],
     "subs":[{"name":"Sample","ts":123.25,"week":{"used":43.5,"reset":900},
              "forecast":{"level":"ok","text":"old","messages":{"text":["collector_remaining","42"]}}}],
     "news":[{"level":"soon","title":"old","text":"old","scheduled":700,"messages":{
        "title":["collector_provider_title","Sample",["collector_confirmed"]],
        "text":["collector_estimated","Keep 100% %1$@"]}}],
     "warning":"old","messages":{"warning":[" · ",["collector_feeds_down",[", ","A",["collector_history"]]],
                                             ["collector_prediction_failed"]]}}
    """#.utf8)
    let cached = Model(projects: model.projects)
    cached.accept(reading)
    precondition(cached.report?.news.first?.title == "Sample: confirmed reset announcement")
    precondition(cached.report?.news.first?.text == "Time estimated by tracker. Keep 100% %1$@")
    precondition(cached.report?.warning == "Cannot reach reset feeds: A, reset history · Couldn’t update the prediction log")
    cached.accept(Data("invalid".utf8))
    cached.languageChanged()
    precondition(!cached.refreshing && cached.report?.updated == 123.25)
    precondition(cached.report?.subs.first?.week.used == 43.5 && cached.report?.subs.first?.week.reset == 900)
    precondition(cached.report?.subs.first?.forecast.text == "≈42%" && cached.report?.news.first?.scheduled == 700)
    // Old snapshots still provide usable readings while the normal timer catches up.
    cached.accept(Data(#"{"updated":456,"subs":[],"saved":[],"news":[],"cadence":[],"warning":"Legacy"}"#.utf8))
    cached.languageChanged()
    precondition(!cached.refreshing && cached.report?.updated == 456 && cached.report?.warning == "Legacy")
}

private func captureRow<V: View>(_ view: V, to url: URL) throws {
    let host = NSHostingView(rootView: view)
    host.setFrameSize(host.fittingSize)
    host.layoutSubtreeIfNeeded()
    let image = host.bitmapImageRepForCachingDisplay(in: host.bounds)!
    host.cacheDisplay(in: host.bounds, to: image)
    try image.representation(using: .png, properties: [:])!.write(to: url)
}

private func testForecastRow(_ dir: URL, model: Model) throws {
    let panel = Panel(model: model)
    let now = model.now
    let periods = [1.0 / 6, 1, 4, 24]
    let calendar = Calendar.current
    let today = calendar.startOfDay(for: Date(timeIntervalSince1970: now))
    let days = [0, 1, 7, 28]
    let samples = days.map { day in
        let date = calendar.date(byAdding: .day, value: day, to: today)!
        let empty = calendar.date(bySettingHour: 23, minute: 59, second: 0, of: date)!
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = day == 0 ? "HH:mm" : "MMM d, HH:mm"
        return periods.map { hours in
            Report.Estimate(hours: hours, span: min(hours * 3600, 1900), perHour: 3,
                            level: "warn", text: "0% ≈" + formatter.string(from: empty),
                            emptyAt: empty.timeIntervalSince1970)
        }
    }
    let deadline = now + 31 * 86400
    let missing = Report.Estimate(hours: 1, span: 0, perHour: nil, level: "ok", text: "—")
    let sparse = Report.Forecast(level: "ok", text: "", estimates: [samples[0][0], missing, samples[0][2]])
    precondition(sparse.visibleEstimates.map(\.abbreviation) == ["10m"])
    precondition(sparse.summaryEstimate?.abbreviation == "10m")
    let session = Report.Forecast(level: "warn", text: "", estimates: Array(samples[0].prefix(3)))
    precondition(session.summaryEstimate?.hours == 1)
    let spare = Report.Estimate(hours: 24, span: 86400, perHour: 0, level: "ok", text: "≈42%")
    precondition(spare.summary(target: deadline) == "≈42% left at \(PanelTime.moment(deadline))")
    precondition(Report.Forecast(level: "ok", text: "", estimates: [missing]).summaryEstimate == nil)
    precondition(samples[1][0].brief(at: now) == "0% ≈23:59⁺¹")
    precondition(samples[3][0].brief(at: now) == "0% ≈23:59⁺²⁸")
    precondition(samples[1][0].brief(at: samples[1][0].emptyAt! - 60) == "0% ≈23:59")
    for (day, items) in zip(days, samples) {
        let forecast = Report.Forecast(level: "warn", text: "", target: deadline, early: true, estimates: items)
        let visible = forecast.visibleEstimates
        precondition(visible.map(\.abbreviation) == ["10m", "1h", "24h"])
        precondition(forecast.summaryEstimate?.hours == 24)
        let empty = visible[2].emptyAt!
        precondition(visible[2].summary(target: deadline) == "Runs out around \(PanelTime.moment(empty))")
        model.showDeadline = true
        let summary = NSHostingView(rootView: panel.estimate(forecast).fixedSize()).fittingSize
        precondition(summary.width <= 296 && summary.height > 0 && summary.height <= 15)
        model.showDeadline = false
        let minLine = panel.forecastLine(visible, target: deadline, early: true,
                                         shortDates: day > 0, tight: day > 0)
        let size = NSHostingView(rootView: minLine.fixedSize()).fittingSize
        precondition(size.width <= 296, "Three forecasts overflow the panel: \(size)")
        let row = panel.estimate(forecast)
        let actual = NSHostingView(rootView: row.frame(width: 296).fixedSize()).fittingSize
        precondition(actual.height > 0 && actual.height <= 15, "Expected one line: \(actual)")
    }
    let examples = VStack(spacing: 10) {
        ForEach(samples.indices, id: \.self) { i in
            panel.estimate(Report.Forecast(level: "warn", text: "", target: deadline, early: true, estimates: samples[i]))
        }
    }.frame(width: 296).padding(12).background(Color(nsColor: .windowBackgroundColor))
    try captureRow(examples, to: dir.appendingPathComponent("forecasts.png"))
}
