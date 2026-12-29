// Each language lives in a standard .lproj bundle. Load only packaged resources.
import Foundation
import Combine

final class AppLanguage: ObservableObject {
    static let shared: AppLanguage = {
        #if LIMITS_TEST
        return AppLanguage(resources: URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("Resources"), selection: "en")
        #else
        return AppLanguage(resources: Bundle.main.resourceURL!,
                           selection: UserDefaults.standard.string(forKey: "appLanguage") ?? "")
        #endif
    }()

    private let bundles: [String: Bundle]
    private let system: String
    let available: [String]
    @Published private(set) var selection: String
    var resolved: String { selection.isEmpty ? system : selection }
    var locale: Locale { Locale(identifier: resolved == "en" ? "en_US_POSIX" : resolved) }

    init(resources: URL, selection: String, preferred: [String] = Locale.preferredLanguages) {
        let entries = (try? FileManager.default.contentsOfDirectory(at: resources, includingPropertiesForKeys: nil)) ?? []
        var catalogs: [String: Bundle] = [:]
        for folder in entries where folder.pathExtension == "lproj" {
            let code = folder.deletingPathExtension().lastPathComponent
            guard code != "Base", let bundle = Bundle(url: folder),
                  bundle.url(forResource: "Localizable", withExtension: "strings") != nil else { continue }
            catalogs[code] = bundle
        }
        bundles = catalogs
        available = ["en"] + catalogs.keys.filter { $0 != "en" }.sorted()
        system = Bundle.preferredLocalizations(from: available, forPreferences: preferred).first ?? "en"
        self.selection = catalogs[selection] == nil ? "" : selection
    }

    func choose(_ language: String, defaults: UserDefaults = .standard) {
        guard language.isEmpty || bundles[language] != nil else { return }
        selection = language
        defaults.set(language, forKey: "appLanguage")
        // The separate collector needs the resolved code even in System Default mode.
        defaults.set(resolved, forKey: "resolvedLanguage")
    }

    func label(_ code: String) -> String {
        if code.isEmpty { return string("language_system") }
        return bundles[code]?.localizedString(forKey: "language_name", value: code, table: nil) ?? code
    }

    func string(_ key: String) -> String {
        let english = bundles["en"]?.localizedString(forKey: key, value: key, table: nil) ?? key
        if resolved == "en" { return english }
        return bundles[resolved]?.localizedString(forKey: key, value: english, table: nil) ?? english
    }

    // The collector keeps ordinary strings for notifications and older clients.
    // A lookup is [catalog key, arguments...]. A string argument is always literal.
    private func message(_ value: Any) -> String? {
        if let literal = value as? String { return literal }
        guard let lookup = value as? [Any], let key = lookup.first as? String else { return nil }
        let args = lookup.dropFirst().compactMap(message)
        guard args.count == lookup.count - 1 else { return nil }
        if key == " · " || key == ", " { return args.joined(separator: key) }
        guard key.hasPrefix("collector_") else { return nil }
        let template = string(key)
        return template == key ? nil : Self.render(template, args)
    }

    private func translated(_ value: Any) -> Any {
        if let rows = value as? [Any] { return rows.map(translated) }
        guard var row = value as? [String: Any] else { return value }
        let messages = row.removeValue(forKey: "messages") as? [String: Any] ?? [:]
        for (field, lookup) in messages where row[field] is String {
            if let text = message(lookup) { row[field] = text }
        }
        return row.mapValues(translated)
    }

    func translatedReport(_ data: Data) -> Data? {
        guard var fields = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        // Avoid traversing or re-encoding the collector's history and routing state.
        let visible = ["updated", "previewAt", "subs", "saved", "news", "cadence", "warning", "predictions", "copilot", "messages"]
        fields = fields.filter { visible.contains($0.key) }
        fields["uiLanguage"] = resolved
        return try? JSONSerialization.data(withJSONObject: translated(fields))
    }

    // Only substitute numbered strings. Never interpret a translation or user text as a printf program.
    private static let token = try! NSRegularExpression(pattern: #"%([1-9][0-9]*)\$@|%%"#)
    static func render(_ format: String, _ values: [Any]) -> String {
        guard format.contains("%") else { return format }
        let result = NSMutableString(string: format)
        for match in token.matches(in: format, range: NSRange(location: 0, length: result.length)).reversed() {
            if match.range(at: 1).location == NSNotFound {
                result.replaceCharacters(in: match.range, with: "%")
            } else if let i = Int(result.substring(with: match.range(at: 1))), i <= values.count {
                result.replaceCharacters(in: match.range, with: String(describing: values[i - 1]))
            }
        }
        return result as String
    }
}

func L(_ key: String, _ values: Any...) -> String {
    AppLanguage.render(AppLanguage.shared.string(key), values)
}
