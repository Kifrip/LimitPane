// Each app using the floating panel keeps its own defaults and Dock icon.
import AppKit
import SwiftUI

enum EdgeMode: String, CaseIterable {
    case sticky
    case autoHide
    case always

    var title: String {
        switch self {
        case .sticky: return L("window_sticky")
        case .autoHide: return L("window_auto_hide")
        case .always: return L("window_standard")
        }
    }
}

class PanelModel: ObservableObject {
    @Published var availableHeight: CGFloat = 840
    @Published var showsTransparency = false
    static let transparencyRange = 0.0...30.0
    @Published var transparency: Double = {
        let saved = UserDefaults.standard.object(forKey: "backgroundTransparency") as? Double ?? 5
        return min(max(saved, PanelModel.transparencyRange.lowerBound), PanelModel.transparencyRange.upperBound)
    }() {
        didSet { UserDefaults.standard.set(transparency, forKey: "backgroundTransparency") }
    }
    @Published var compact = UserDefaults.standard.bool(forKey: "compact") {
        didSet { UserDefaults.standard.set(compact, forKey: "compact") }
    }

    @Published var refreshing = false
    // Keep an edge panel visible while the pointer is over its attached popover.
    var hasPopover: Bool { false }
    func load() {}
    func refresh() {}
    func languageChanged() {}
}

enum PanelTime {
    static func span(_ seconds: Double) -> String {
        let minutes = Int(max(seconds, 0)) / 60
        if minutes >= 1440 { return L("time_days_hours", minutes / 1440, minutes % 1440 / 60) }
        return minutes >= 60 ? L("time_hours_minutes", minutes / 60, minutes % 60) : L("time_minutes", minutes)
    }

    static func time(_ epoch: Double) -> String {
        formatted(epoch, pattern: "HH:mm")
    }

    static func moment(_ epoch: Double) -> String {
        formatted(epoch, pattern: L("date_format"))
    }

    private static func formatted(_ epoch: Double, pattern: String) -> String {
        let format = DateFormatter()
        format.locale = AppLanguage.shared.locale
        format.dateFormat = pattern
        return format.string(from: Date(timeIntervalSince1970: epoch))
    }
}

struct PanelBackground: View {
    let transparency: Double
    var body: some View {
        RoundedRectangle(cornerRadius: 12)
            .fill(Color(nsColor: .windowBackgroundColor))
            .opacity(1 - transparency / 100)
    }
}

struct PanelControlButton: View {
    let icon: String, title: String
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Image(systemName: icon).frame(width: 18, height: 18).contentShape(Rectangle())
        }
        .buttonStyle(.plain).foregroundStyle(.secondary).help(title).accessibilityLabel(title)
    }
}

struct TransparencySliderRow: View {
    @Binding var transparency: Double
    var body: some View {
        let percent = "\(Int(transparency.rounded()))%"
        HStack(spacing: 6) {
            Text(L("transparency")).fixedSize()
            Slider(value: $transparency, in: PanelModel.transparencyRange)
                .controlSize(.small)
                .accessibilityLabel(L("background_transparency"))
                .accessibilityValue(percent)
            Text(percent).monospacedDigit().frame(width: 30, alignment: .trailing)
        }
        .font(.system(size: 11))
    }
}

struct PanelControls: View {
    @ObservedObject var model: PanelModel
    let updated: Double?
    let hide: () -> Void
    let quit: () -> Void

    var body: some View {
        if model.refreshing {
            ProgressView().controlSize(.mini).frame(width: 18, height: 18)
                .help(L("refreshing_progress")).accessibilityLabel(L("refreshing"))
        } else {
            PanelControlButton(icon: "arrow.clockwise", title: L("refresh")
                    + (updated.map { L("refresh_updated", PanelTime.moment($0)) } ?? "")) { model.refresh() }
        }
        PanelControlButton(icon: "circle.lefthalf.filled", title: L("background_transparency")) {
            model.showsTransparency.toggle()
        }
        .background(.primary.opacity(model.showsTransparency ? 0.14 : 0), in: Circle())
        PanelControlButton(icon: model.compact ? "chevron.down" : "chevron.up", title: model.compact ? L("show_details") : L("compact_view")) {
            model.compact.toggle()
        }
        PanelControlButton(icon: "minus", title: L("minimize_to_dock"), action: hide)
        PanelControlButton(icon: "xmark", title: L("quit"), action: quit)
    }
}

// Only allow keyboard focus on explicit interaction with a text field.
final class FloatingPanel: NSPanel {
    convenience init() {
        self.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        becomesKeyOnlyIfNeeded = true
    }

    override var canBecomeKey: Bool { true }

    // NSHostingView ignores its own `menu`, so show the panel menu wherever SwiftUI has none.
    func panelMenu(for event: NSEvent) -> NSMenu? {
        guard event.type == .rightMouseDown || (event.type == .leftMouseDown && event.modifierFlags.contains(.control)),
              contentView?.menu(for: event) == nil else { return nil }
        return menu
    }

    override func sendEvent(_ event: NSEvent) {
        if let menu = panelMenu(for: event), let view = contentView {
            NSMenu.popUpContextMenu(menu, with: event, for: view)
        } else { super.sendEvent(event) }
    }
}

enum HotZone: String, CaseIterable {
    case rightEdge
    case leftEdge
    case topLeft
    case topRight
    case bottomLeft
    case bottomRight

    var title: String {
        switch self {
        case .rightEdge: return L("edge_right")
        case .leftEdge: return L("edge_left")
        case .topLeft: return L("corner_top_left")
        case .topRight: return L("corner_top_right")
        case .bottomLeft: return L("corner_bottom_left")
        case .bottomRight: return L("corner_bottom_right")
        }
    }

    var isRight: Bool {
        switch self {
        case .rightEdge, .topRight, .bottomRight: return true
        case .leftEdge, .topLeft, .bottomLeft: return false
        }
    }

    var anchorsBottom: Bool { self == .bottomLeft || self == .bottomRight }

    func contains(_ point: NSPoint, in screen: NSRect) -> Bool {
        let corner: CGFloat = 14
        let edge: CGFloat = 6
        let inset: CGFloat = 48
        switch self {
        case .topLeft:
            return point.x <= screen.minX + corner && point.y >= screen.maxY - corner
        case .topRight:
            return point.x >= screen.maxX - corner && point.y >= screen.maxY - corner
        case .bottomLeft:
            return point.x <= screen.minX + corner && point.y <= screen.minY + corner
        case .bottomRight:
            return point.x >= screen.maxX - corner && point.y <= screen.minY + corner
        case .leftEdge:
            return point.x <= screen.minX + edge && point.y > screen.minY + inset && point.y < screen.maxY - inset
        case .rightEdge:
            return point.x >= screen.maxX - edge && point.y > screen.minY + inset && point.y < screen.maxY - inset
        }
    }

    func origin(panelSize: NSSize, cursor: NSPoint, visible: NSRect) -> NSPoint {
        let padX: CGFloat = 14
        let padY: CGFloat = 14
        let minY = visible.minY + padY
        let maxY = max(minY, visible.maxY - padY - panelSize.height)
        let leftX = visible.minX + padX
        let rightX = max(leftX, visible.maxX - padX - panelSize.width)
        switch self {
        case .topLeft:
            return NSPoint(x: leftX, y: maxY)
        case .topRight:
            return NSPoint(x: rightX, y: maxY)
        case .bottomLeft:
            return NSPoint(x: leftX, y: minY)
        case .bottomRight:
            return NSPoint(x: rightX, y: minY)
        case .leftEdge:
            let y = min(max(cursor.y - panelSize.height / 2, minY), maxY)
            return NSPoint(x: leftX, y: y)
        case .rightEdge:
            let y = min(max(cursor.y - panelSize.height / 2, minY), maxY)
            return NSPoint(x: rightX, y: y)
        }
    }
}

struct HotZoneTracker {
    enum Action: Equatable { case none, show, hide }
    var dwellDelay: TimeInterval = 0.14
    var hideDelay: TimeInterval = 0.45
    private(set) var enteredAt: TimeInterval?
    private(set) var leftAt: TimeInterval?
    private(set) var awaitingEntry = false
    // Prevents an open/close edge gesture from immediately reversing while cursor stays on the edge.
    private(set) var edgeArmed = true

    mutating func reset(awaitingEntry: Bool = false, armed: Bool = true) {
        enteredAt = nil
        leftAt = nil
        self.awaitingEntry = awaitingEntry
        self.edgeArmed = armed
    }

    mutating func step(now: TimeInterval, visible: Bool, inZone: Bool, inPanel: Bool,
                       holdOpen: Bool, autoHide: Bool = true) -> Action {
        if !inZone {
            edgeArmed = true
            enteredAt = nil
        }

        if !visible {
            leftAt = nil
            awaitingEntry = false
            if inZone && edgeArmed {
                if let since = enteredAt {
                    if now - since >= dwellDelay {
                        enteredAt = nil
                        edgeArmed = false
                        return .show
                    }
                } else {
                    enteredAt = now
                }
            }
            return .none
        }

        if !autoHide {
            // Sticky mode: stay open while working; hovering the edge again (after leaving it) toggles hidden.
            leftAt = nil
            if holdOpen {
                enteredAt = nil
                return .none
            }
            if inZone && edgeArmed {
                if let since = enteredAt {
                    if now - since >= dwellDelay {
                        enteredAt = nil
                        edgeArmed = false
                        return .hide
                    }
                } else {
                    enteredAt = now
                }
            }
            return .none
        }

        enteredAt = nil
        if inPanel { awaitingEntry = false }
        if inZone || inPanel || holdOpen || awaitingEntry {
            leftAt = nil
            return .none
        }
        if let since = leftAt {
            if now - since >= hideDelay {
                leftAt = nil
                return .hide
            }
        } else {
            leftAt = now
        }
        return .none
    }
}

class FloatingPanelHost: NSObject, NSApplicationDelegate, NSMenuDelegate {
    enum Anchor { case topRight, topLeft }
    private let model: PanelModel
    private let anchor: Anchor
    private let defaultHotZone: HotZone
    private let defaultEdgeMode: EdgeMode
    private let interval: TimeInterval
    private let makeHost: (FloatingPanelHost) -> NSViewController
    private var panel: FloatingPanel!
    private var timer: Timer?
    private var hoverTimer: Timer?
    private var tracker = HotZoneTracker()
    private var menuOpen = false
    var extraItems: [(String, Selector)] { [] }

    var edgeMode: EdgeMode {
        get {
            if let saved = UserDefaults.standard.string(forKey: "edgeMode"),
               let parsed = EdgeMode(rawValue: saved) {
                return parsed
            }
            return defaultEdgeMode
        }
        set {
            UserDefaults.standard.set(newValue.rawValue, forKey: "edgeMode")
            applyEdgeMode(initial: false)
        }
    }

    var hotZone: HotZone {
        get {
            if let saved = UserDefaults.standard.string(forKey: "hotZone"),
               let parsed = HotZone(rawValue: saved) {
                return parsed
            }
            return defaultHotZone
        }
        set {
            UserDefaults.standard.set(newValue.rawValue, forKey: "hotZone")
            applyEdgeMode(initial: false)
        }
    }

    init<Content: View>(model: PanelModel, anchor: Anchor,
                        defaultHotZone: HotZone = .rightEdge,
                        defaultEdgeMode: EdgeMode = .always,
                        interval: TimeInterval,
                        content: @escaping (FloatingPanelHost) -> Content) {
        self.model = model
        self.anchor = anchor
        self.defaultHotZone = defaultHotZone
        self.defaultEdgeMode = defaultEdgeMode
        self.interval = interval
        self.makeHost = { delegate in
            let host = NSHostingController(rootView: content(delegate))
            host.sizingOptions = .preferredContentSize
            return host
        }
    }

    func applicationDidFinishLaunching(_: Notification) {
        model.load()
        panel = FloatingPanel()
        let host = makeHost(self)
        panel.contentViewController = host
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isMovableByWindowBackground = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
        if UserDefaults.standard.object(forKey: "onTop") == nil { UserDefaults.standard.set(true, forKey: "onTop") }
        applyLevel()

        installPanelMenu()

        host.view.layoutSubtreeIfNeeded()
        panel.setContentSize(host.view.fittingSize)
        place()
        NotificationCenter.default.addObserver(self, selector: #selector(moved), name: NSWindow.didMoveNotification, object: panel)
        NotificationCenter.default.addObserver(self, selector: #selector(resized), name: NSWindow.didResizeNotification, object: panel)
        NotificationCenter.default.addObserver(self, selector: #selector(place), name: NSApplication.didChangeScreenParametersNotification, object: nil)
        applyEdgeMode(initial: true)
        timer = Timer.scheduledTimer(withTimeInterval: interval, repeats: true) { [weak self] _ in self?.model.load() }
    }

    private func installPanelMenu() {
        let menu = NSMenu()
        menu.delegate = self
        let actions = [(L("menu_refresh"), #selector(refresh)), (L("menu_always_on_top"), #selector(toggleTop))]
            + extraItems
        for (title, action) in actions {
            menu.addItem(withTitle: title, action: action, keyEquivalent: "").target = self
        }
        let modeMenu = NSMenu(title: L("menu_behavior"))
        modeMenu.delegate = self
        for mode in EdgeMode.allCases {
            let item = NSMenuItem(title: mode.title, action: #selector(selectEdgeMode(_:)), keyEquivalent: "")
            item.representedObject = "mode:" + mode.rawValue
            item.target = self
            modeMenu.addItem(item)
        }
        let modeItem = NSMenuItem(title: L("menu_behavior"), action: nil, keyEquivalent: "")
        modeItem.submenu = modeMenu
        menu.addItem(modeItem)

        let zoneMenu = NSMenu(title: L("menu_position"))
        zoneMenu.delegate = self
        for zone in HotZone.allCases {
            let item = NSMenuItem(title: zone.title, action: #selector(selectHotZone(_:)), keyEquivalent: "")
            item.representedObject = "zone:" + zone.rawValue
            item.target = self
            zoneMenu.addItem(item)
        }
        let zoneItem = NSMenuItem(title: L("menu_position"), action: nil, keyEquivalent: "")
        zoneItem.submenu = zoneMenu
        menu.addItem(zoneItem)

        for (title, action) in [(L("menu_minimize"), #selector(hidePanel)), (L("quit"), #selector(quit))] {
            menu.addItem(withTitle: title, action: action, keyEquivalent: "").target = self
        }
        let language = NSMenuItem(title: L("language_title"), action: nil, keyEquivalent: "")
        language.submenu = languageMenu()
        menu.insertItem(language, at: menu.index(of: zoneItem) + 1)
        panel.menu = menu
    }

    func languageMenu() -> NSMenu {
        let languages = AppLanguage.shared
        let menu = NSMenu(title: L("language_title"))
        for code in [""] + languages.available {
            let item = menu.addItem(withTitle: languages.label(code), action: #selector(selectLanguage(_:)), keyEquivalent: "")
            item.representedObject = code
            item.target = self
            item.state = languages.selection == code ? .on : .off
        }
        return menu
    }

    private var appName = ""
    @objc private func selectLanguage(_ sender: NSMenuItem) {
        guard let code = sender.representedObject as? String else { return }
        let previous = AppLanguage.shared.resolved
        AppLanguage.shared.choose(code)
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.installPanelMenu()
            self.installAppMenu()
            if AppLanguage.shared.resolved != previous { self.model.languageChanged() }
        }
    }

    // A click on the Dock icon brings the panel back.
    func applicationShouldHandleReopen(_: NSApplication, hasVisibleWindows _: Bool) -> Bool {
        model.load()
        switch edgeMode {
        case .always:
            panel.orderFrontRegardless()
        case .sticky, .autoHide:
            revealFromEdge(cursor: NSEvent.mouseLocation, awaitingEntry: edgeMode == .autoHide)
        }
        return false
    }

    private func applyEdgeMode(initial: Bool) {
        hoverTimer?.invalidate()
        hoverTimer = nil
        tracker.reset()
        switch edgeMode {
        case .always:
            panel.isMovableByWindowBackground = true
            applyLevel()
            place()
            panel.orderFrontRegardless()
        case .sticky:
            panel.isMovableByWindowBackground = true
            applyLevel()
            if initial {
                panel.orderOut(nil)
            }
            startHoverTimer()
        case .autoHide:
            panel.isMovableByWindowBackground = true
            panel.level = .floating
            panel.orderOut(nil)
            startHoverTimer()
        }
    }

    private func startHoverTimer() {
        let t = Timer.scheduledTimer(withTimeInterval: 0.10, repeats: true) { [weak self] _ in
            self?.pollHover()
        }
        t.tolerance = 0.04
        hoverTimer = t
    }

    private func pollHover() {
        let mode = edgeMode
        guard mode != .always else { return }
        let zone = hotZone
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(mouse) })
            ?? NSScreen.screens.first
        guard let screen else { return }
        let inZone = zone.contains(mouse, in: screen.frame)
        let inPanel = panel.isVisible && panel.frame.insetBy(dx: -20, dy: -20).contains(mouse)
        let typing = panel.isVisible && (panel.firstResponder is NSTextView)
        let dragging = NSEvent.pressedMouseButtons != 0
        let action = tracker.step(
            now: Date().timeIntervalSince1970,
            visible: panel.isVisible,
            inZone: inZone,
            inPanel: inPanel,
            holdOpen: menuOpen || typing || dragging || model.hasPopover,
            autoHide: mode == .autoHide
        )
        switch action {
        case .show:
            model.load()
            revealFromEdge(cursor: mouse, awaitingEntry: false)
        case .hide:
            saveCurrentCorner()
            panel.orderOut(nil)
        case .none:
            break
        }
    }

    private func savedCornerOnScreen() -> NSPoint? {
        guard let saved = UserDefaults.standard.string(forKey: "corner") else { return nil }
        let point = NSPointFromString(saved)
        guard NSScreen.screens.contains(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(point) }) else {
            return nil
        }
        return point
    }

    private func saveCurrentCorner() {
        guard panel.frame.width > 0, panel.frame.height > 0 else { return }
        let candidate = NSPoint(x: anchor == .topRight ? panel.frame.maxX : panel.frame.minX, y: panel.frame.maxY)
        guard NSScreen.screens.contains(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(candidate) }) else { return }
        corner = candidate
        UserDefaults.standard.set(NSStringFromPoint(corner), forKey: "corner")
    }

    private func revealFromEdge(cursor: NSPoint, awaitingEntry: Bool) {
        panel.contentViewController?.view.layoutSubtreeIfNeeded()
        if let size = panel.contentViewController?.view.fittingSize, size.width > 0, size.height > 0 {
            panel.setContentSize(size)
        }
        if let saved = savedCornerOnScreen() {
            corner = saved
            updateHeight()
            resized()
        } else {
            let screen = NSScreen.screens.first(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(cursor) })
                ?? NSScreen.screens.first
            if let visible = screen?.visibleFrame {
                let origin = hotZone.origin(panelSize: panel.frame.size, cursor: cursor, visible: visible)
                panel.setFrameOrigin(origin)
                saveCurrentCorner()
                updateHeight()
                resized()
            }
        }
        tracker.reset(awaitingEntry: awaitingEntry, armed: false)
        panel.orderFrontRegardless()
    }

    @objc func selectEdgeMode(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              raw.hasPrefix("mode:"),
              let mode = EdgeMode(rawValue: String(raw.dropFirst(5))) else { return }
        edgeMode = mode
    }

    @objc func selectHotZone(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              raw.hasPrefix("zone:"),
              let zone = HotZone(rawValue: String(raw.dropFirst(5))) else { return }
        hotZone = zone
    }

    // The selected top corner is the anchor, so collapsing keeps the panel in place.
    var corner = NSPoint.zero

    @objc func place() {
        guard let main = NSScreen.screens.first?.visibleFrame else { return }
        corner = NSPoint(x: anchor == .topRight ? main.maxX - 16 : main.minX + 16, y: main.maxY - 16)
        if let saved = savedCornerOnScreen() {
            corner = saved
        }
        updateHeight()
        resized()
    }

    private func updateHeight() {
        guard let screen = NSScreen.screens.first(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(corner) }) else { return }
        let room = max(0, floor(corner.y - screen.visibleFrame.minY - 8))
        if room != model.availableHeight { model.availableHeight = room }
    }

    @objc func resized() {
        let screen = NSScreen.screens.first(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(corner) })
            ?? NSScreen.screens.first
        let minY = (screen?.visibleFrame.minY ?? 0) + 8
        let bottom = max(minY, corner.y - min(panel.frame.height, model.availableHeight))
        panel.setFrameOrigin(NSPoint(x: anchor == .topRight ? corner.x - panel.frame.width : corner.x, y: bottom))
        panel.invalidateShadow()
    }

    @objc func moved() {
        guard NSEvent.pressedMouseButtons & 1 == 1, NSApp.currentEvent?.type != .leftMouseUp else { return }
        saveCurrentCorner()
        updateHeight()
    }

    func applyLevel() {
        panel.level = (edgeMode == .autoHide || UserDefaults.standard.bool(forKey: "onTop")) ? .floating : .normal
    }

    @objc func toggleTop() {
        UserDefaults.standard.set(!UserDefaults.standard.bool(forKey: "onTop"), forKey: "onTop")
        applyLevel()
    }

    @objc func refresh() { model.refresh() }

    @objc func hidePanel() {
        saveCurrentCorner()
        tracker.reset()
        panel.orderOut(nil)
    }
    @objc func quit() { NSApp.terminate(nil) }

    func menuWillOpen(_: NSMenu) { menuOpen = true }
    func menuDidClose(_: NSMenu) { menuOpen = false }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.item(withTitle: L("menu_always_on_top"))?.state = UserDefaults.standard.bool(forKey: "onTop") ? .on : .off
        let currentMode = "mode:" + edgeMode.rawValue
        let currentZone = "zone:" + hotZone.rawValue
        for item in menu.items {
            if let raw = item.representedObject as? String {
                item.state = (raw == currentMode || raw == currentZone) ? .on : .off
            }
        }
    }

    func run(name: String) {
        let app = NSApplication.shared
        app.delegate = self
        app.setActivationPolicy(.regular)
        appName = name
        AppLanguage.shared.choose(AppLanguage.shared.selection)
        installAppMenu()
        app.run()
    }

    private func installAppMenu() {
        let name = appName
        let bar = NSMenu(), appItem = NSMenuItem(), appMenu = NSMenu()
        appMenu.addItem(withTitle: L("menu_hide_app", name), action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: L("menu_quit_app", name), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        bar.addItem(appItem)
        let editItem = NSMenuItem(), editMenu = NSMenu(title: L("menu_edit"))
        for (title, action, key) in [(L("menu_cut"), #selector(NSText.cut(_:)), "x"),
                                     (L("menu_copy"), #selector(NSText.copy(_:)), "c"),
                                     (L("menu_paste"), #selector(NSText.paste(_:)), "v"),
                                     (L("menu_select_all"), #selector(NSText.selectAll(_:)), "a")] {
            editMenu.addItem(withTitle: title, action: action, keyEquivalent: key)
        }
        editItem.submenu = editMenu
        bar.addItem(editItem)
        NSApplication.shared.mainMenu = bar
    }
}
