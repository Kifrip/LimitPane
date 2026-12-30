import SwiftUI

struct PredictionReport: Decodable {
    struct Stats: Decodable {
        let name: String
        let hits, misses, unknown, unpredicted: Int
        let observed, announced, untracked, timed: Int?
        let leadSeconds: Double?

        var noticeTime: String {
            guard let count = timed, count > 0, let lead = leadSeconds,
                  lead > 0, lead <= Double(count) * 8 * 86400 else { return "—" }
            let minutes = Int(lead / Double(count) / 60)
            if minutes < 1 { return L("predictions_under_minute") }
            if minutes < 60 { return L("time_minutes", minutes) }
            return L("time_hours_minutes", minutes / 60, minutes % 60)
        }
    }

    struct Signal: Decodable {
        let name: String
        let hits, misses, unknown: Int
    }

    struct Forecast: Decodable {
        let name, reason: String
        let from, until: Double
        let outcome: String
    }

    let since: Double
    let stats: [Stats]
    let signals: [Signal]
    let forecasts: [Forecast]
}

struct PredictionRow: View {
    @ObservedObject var model: Model
    let report: PredictionReport

    var body: some View {
        let open = report.forecasts.filter { $0.outcome == "pending" && $0.until > model.now }
        return Button { model.showPredictions.toggle() } label: {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Image(systemName: "chart.xyaxis.line").accessibilityHidden(true)
                    Text(L("predictions_title")).fontWeight(.medium)
                    Spacer(minLength: 0)
                    Text(L("predictions_stats"))
                    Image(systemName: "chevron.right").font(.system(size: 9))
                }
                ForEach(open, id: \.name) { item in
                    Text(L("predictions_possible", item.name, PanelTime.moment(item.until)))
                        .fixedSize(horizontal: false, vertical: true)
                    if !model.compact { Text(item.reason).foregroundStyle(.secondary) }
                }
            }
            .font(.system(size: model.compact ? 10 : 11))
            .foregroundStyle(open.isEmpty ? Color.secondary : .accentColor)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .popover(isPresented: $model.showPredictions, arrowEdge: .leading) {
            PredictionDetails(report: report, now: model.now)
        }
    }
}

struct PredictionDetails: View {
    let report: PredictionReport
    let now: Double
    @State private var contentHeight: CGFloat = 390

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(L("predictions_details")).font(.headline)
                Text(L("predictions_help"))
                    .foregroundStyle(.secondary)
            }
            ScrollView {
                details.onGeometryChange(for: CGFloat.self) { proxy in
                    proxy.size.height.rounded(.up)
                } action: { height in
                    contentHeight = height
                }
            }
            .frame(height: min(contentHeight, 390))
            .scrollBounceBehavior(.basedOnSize)
        }
        .font(.system(size: 12))
        .monospacedDigit()
        .padding(14)
        .frame(width: 365, alignment: .leading)
    }

    private var details: some View {
        let pending = report.forecasts.filter { $0.outcome == "pending" && $0.until > now }
        let recent = report.forecasts.filter { $0.outcome != "pending" || $0.until <= now }.prefix(3)
        return VStack(alignment: .leading, spacing: 10) {
            if pending.isEmpty {
                Text(L("predictions_empty"))
                    .foregroundStyle(.secondary)
            } else {
                ForEach(Array(pending.enumerated()), id: \.offset) { _, forecast in
                    prediction(forecast)
                }
            }
            if report.stats.contains(where: { $0.observed != nil }) {
                Divider()
                observations
            }
            Divider()
            summary
            records
            if !recent.isEmpty {
                Divider()
                VStack(alignment: .leading, spacing: 6) {
                    Text(L("predictions_recent")).fontWeight(.semibold)
                    ForEach(Array(recent.enumerated()), id: \.offset) { _, forecast in
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Text(forecast.name)
                            Text(PanelTime.moment(forecast.from)).foregroundStyle(.secondary)
                            Spacer(minLength: 0)
                            outcome(forecast.outcome)
                        }
                        .help(forecast.reason)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func prediction(_ forecast: PredictionReport.Forecast) -> some View {
        let remaining = forecast.until - now
        return VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(forecast.name).fontWeight(.semibold)
                Spacer(minLength: 4)
                Text(L("predictions_by", PanelTime.moment(forecast.until))).fontWeight(.medium)
            }
            Text(forecast.reason)
            if forecast.from > now {
                Text(L("predictions_starts", PanelTime.moment(forecast.from)))
                    .foregroundStyle(.secondary)
            } else {
                Text(remaining < 60 ? L("predictions_minute") : L("predictions_remaining", PanelTime.span(remaining)))
                    .foregroundStyle(.secondary)
            }
        }
        .padding(9)
        .background(Color.accentColor.opacity(0.09), in: RoundedRectangle(cornerRadius: 8))
    }

    @ViewBuilder private var observations: some View {
        let rows = report.stats.filter { ($0.observed ?? 0) > 0 }
        let unknown = rows.reduce(0) { $0 + ($1.untracked ?? 0) }
        let total = rows.reduce(0) { $0 + ($1.observed ?? 0) }
        let announced = rows.reduce(0) { $0 + ($1.announced ?? 0) }
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline) {
                Text(L("predictions_observations")).fontWeight(.semibold)
                Spacer()
                Text(L("predictions_since", PanelTime.moment(report.since))).foregroundStyle(.secondary)
            }
            if rows.isEmpty {
                Text(L("predictions_no_resets")).foregroundStyle(.secondary)
            } else {
                Grid(alignment: .trailing, horizontalSpacing: 10, verticalSpacing: 5) {
                    GridRow {
                        Text(L("predictions_providers")).frame(maxWidth: .infinity, alignment: .leading)
                            .gridColumnAlignment(.leading)
                        Text(L("predictions_resets"))
                        Text(L("predictions_announced"))
                        Text(L("predictions_lead"))
                    }.foregroundStyle(.secondary)
                    ForEach(rows.indices, id: \.self) { index in
                        let row = rows[index]
                        GridRow {
                            Text(row.name)
                            Text("\(row.observed ?? 0)")
                            Text((row.untracked ?? 0) == row.observed ? "—" : "\(row.announced ?? 0)")
                            Text(row.noticeTime)
                        }
                    }
                    if rows.count > 1 {
                        GridRow {
                            Text(L("predictions_total"))
                            Text("\(total)")
                            Text(unknown == total ? "—" : "\(announced)")
                            Color.clear.frame(width: 0, height: 0)
                        }.fontWeight(.semibold)
                    }
                }
                .font(.system(size: 11))
                .help(L("predictions_lead_help"))
                if unknown > 0 {
                    Text(L("predictions_untracked", unknown)).foregroundStyle(.secondary)
                }
            }
        }
    }

    private var summary: some View {
        // A forecast can have several signals. Only provider totals count it once.
        let hits = report.stats.reduce(0) { $0 + $1.hits }
        let checked = hits + report.stats.reduce(0) { $0 + $1.misses }
        let unknown = report.stats.reduce(0) { $0 + $1.unknown }
        let unpredicted = report.stats.reduce(0) { $0 + $1.unpredicted }
        return VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(L("predictions_accuracy")).fontWeight(.semibold)
                Spacer()
                Text(L("predictions_since", PanelTime.moment(report.since))).foregroundStyle(.secondary)
            }
            if checked > 0 {
                HStack(alignment: .firstTextBaseline) {
                    Text(Double(hits) / Double(checked), format: .percent.precision(.fractionLength(0)).locale(AppLanguage.shared.locale))
                        .font(.system(size: 21, weight: .semibold, design: .rounded))
                    Text(L("predictions_correct", hits, checked))
                }
            } else {
                Text(L("predictions_none_checked")).foregroundStyle(.secondary)
            }
            Text(L("predictions_unverified", unknown))
            Text(L("predictions_unpredicted", unpredicted))
        }
    }

    @ViewBuilder private var records: some View {
        if !report.stats.isEmpty {
            Grid(alignment: .trailing, horizontalSpacing: 10, verticalSpacing: 5) {
                headings(L("predictions_providers"), providers: true)
                ForEach(report.stats.indices, id: \.self) { index in
                    let row = report.stats[index]
                    record(row.name, row.hits, row.misses, row.unknown, row.unpredicted)
                }
            }
            .font(.system(size: 11))
        }
        if !report.signals.isEmpty {
            Grid(alignment: .trailing, horizontalSpacing: 10, verticalSpacing: 5) {
                headings(L("predictions_signals"), providers: false)
                ForEach(report.signals.indices, id: \.self) { index in
                    let row = report.signals[index]
                    record(row.name, row.hits, row.misses, row.unknown)
                }
            }
            .font(.system(size: 11))
        }
    }

    private func headings(_ title: String, providers: Bool) -> some View {
        GridRow {
            Text(title).fontWeight(.semibold).frame(maxWidth: .infinity, alignment: .leading)
                .gridColumnAlignment(.leading)
            Text(L("predictions_hits")).foregroundStyle(.secondary)
            Text(L("predictions_misses")).foregroundStyle(.secondary)
            Text(L("predictions_unknown")).foregroundStyle(.secondary)
            if providers { Text(L("predictions_no_prediction")).foregroundStyle(.secondary).help(L("predictions_no_prediction_help")) }
        }
    }

    private func record(_ name: String, _ hits: Int, _ misses: Int, _ unknown: Int,
                        _ unpredicted: Int? = nil) -> some View {
        GridRow(alignment: .firstTextBaseline) {
            Text(name)
            Text("\(hits)")
            Text("\(misses)")
            Text("\(unknown)")
            if let unpredicted { Text("\(unpredicted)") }
        }
    }

    @ViewBuilder private func outcome(_ value: String) -> some View {
        switch value {
        case "hit": Text(L("predictions_hit")).foregroundStyle(.green)
        case "miss": Text(L("predictions_miss")).foregroundStyle(.orange)
        case "pending": Text(L("predictions_pending")).foregroundStyle(.secondary)
        default: Text(L("predictions_unknown")).foregroundStyle(.secondary)
        }
    }
}
