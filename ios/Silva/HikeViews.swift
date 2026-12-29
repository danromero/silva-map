import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

/// Larger readings shown when the sheet is pulled up during a hike.
struct HikeReadings: View {
    var hike: Hike?
    var now: Date
    var muted = false
    var grid: ElevationGrid?
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .lastTextBaseline, spacing: 16) {
                distance.frame(maxWidth: .infinity, alignment: .leading)
                time.frame(maxWidth: .infinity, alignment: .leading)
            }
            VStack(alignment: .leading, spacing: 12) { distance; time }
        }
        .monospacedDigit()
        if let hike, let profile = ElevationProfile(hike: hike, grid: grid) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .lastTextBaseline, spacing: 16) {
                    climb(profile).frame(maxWidth: .infinity, alignment: .leading)
                    elevation(profile).frame(maxWidth: .infinity, alignment: .leading)
                }
                VStack(alignment: .leading, spacing: 12) { climb(profile); elevation(profile) }
            }
            .monospacedDigit()
        }
    }

    private func climb(_ profile: ElevationProfile) -> some View { reading(HikeFormat.feet(profile.gainMeters), "Elevation Gain") }

    @ViewBuilder private func elevation(_ profile: ElevationProfile) -> some View {
        if let height = profile.latestMeters { reading(HikeFormat.feet(height), "Elevation") }
    }

    private func reading(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(value).font(.title2.weight(.medium)).lineLimit(1).fixedSize()
                    .foregroundStyle(muted ? .secondary : .primary)
                Text("ft").font(.subheadline).foregroundStyle(.secondary).lineLimit(1).fixedSize()
            }
            Text(label).font(.footnote).foregroundStyle(.secondary)
        }
    }

    private var distance: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                // A reading never wraps: one that doesn't fit stacks the layout instead.
                Text(HikeFormat.distance(hike?.distanceMeters ?? 0)).font(.largeTitle.weight(.medium))
                    .lineLimit(1).fixedSize()
                    .foregroundStyle(muted ? .secondary : .primary)
                Text("mi").font(.subheadline).foregroundStyle(.secondary).lineLimit(1).fixedSize()
            }
            Text("Distance").font(.footnote).foregroundStyle(.secondary)
        }
    }

    private var time: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(HikeFormat.time(hike?.duration(at: now) ?? 0)).font(.title2.weight(.medium))
                .lineLimit(1).fixedSize()
                .foregroundStyle(muted ? .secondary : .primary)
            Text("Time").font(.footnote).foregroundStyle(.secondary)
        }
    }
}

struct FinishSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var activity = Activity.hike
    @State private var confirmDiscard = false
    @FocusState private var focused: Bool

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Name", text: $name)
                        .focused($focused).submitLabel(.done).onSubmit(save)
                        .onChange(of: name) { _, value in if value.count > 80 { name = String(value.prefix(80)) } }
                        .accessibilityIdentifier("save-name")
                        .accessibilityLabel("Hike name")
                    ActivityPicker(selection: $activity).accessibilityIdentifier("save-activity")
                        .onChange(of: activity) { old, new in
                            // An untouched name follows the choice, so "Hike, Nov 7" becomes "Drive, Nov 7".
                            guard let start = model.state.active?.startedAt,
                                  name == HikeFormat.defaultName(at: start, activity: old) else { return }
                            name = HikeFormat.defaultName(at: start, activity: new)
                        }
                }
                if let issue = model.storageIssue {
                    Section {
                        Text(issue)
                        Button("Retry Save") { model.retrySave() }
                    }
                }
                Section {
                    Button("Discard Hike", role: .destructive) { confirmDiscard = true }.foregroundStyle(.red)
                }
            }
            .navigationTitle("Finish Hike").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save", action: save).accessibilityIdentifier("save-record")
                }
            }
        }
        .presentationDetents([.medium, .large])
        .onAppear { name = model.state.active?.name ?? ""; focused = true }
        .confirmationDialog("Discard this hike?", isPresented: $confirmDiscard, titleVisibility: .visible) {
            Button("Discard Hike", role: .destructive) { model.discard(); if model.storageIssue == nil { dismiss() } }
            Button("Keep Hike", role: .cancel) { }
        }
    }

    private func save() {
        if model.finish(name: name, activity: activity) { dismiss() }
    }
}

struct ActivityPicker: View {
    @Binding var selection: Activity
    var body: some View {
        // A menu picker opens only from its value, so this menu is labelled by the whole row.
        Menu {
            Picker("Activity", selection: $selection) {
                ForEach(Activity.allCases) { Text($0.title).tag($0) }
            }
        } label: {
            HStack(spacing: 4) {
                Text("Activity").foregroundStyle(Color.primary)
                Spacer(minLength: 12)
                Text(selection.title)
                Image(systemName: "chevron.up.chevron.down").font(.footnote.weight(.medium)).accessibilityHidden(true)
            }
            .foregroundStyle(.secondary)
            .contentShape(Rectangle())
        }
    }
}

struct RouteDetail: View {
    @ObservedObject var model: AppModel
    let routeID: String
    var collapse: () -> Void

    var body: some View {
        if let route = model.places.routes.first(where: { $0.id == routeID }) {
            let following = model.following?.routeID == routeID
            List {
                Section {
                    Text(route.name).font(.headline)
                    LabeledContent("Distance", value: "\(HikeFormat.distance(route.distanceMeters)) mi")
                    if following, let readout = model.followReadout { LabeledContent("Now", value: readout.text).accessibilityIdentifier("route-page-readout") }
                }.monospacedDigit()
                if !model.recordingWithoutMap {
                    Section {
                        if following {
                            Button("Stop Following") { model.stopFollowing() }.accessibilityIdentifier("route-page-stop")
                        } else if RouteFollower.canFollow(route) {
                            Button("Follow Route") { model.startFollowing(route); collapse() }.accessibilityIdentifier("follow-route")
                        }
                        Button("Show on Map") { model.selectedRoute = route.id; collapse() }.accessibilityIdentifier("route-show-on-map")
                    } footer: {
                        Text("Counts what you've walked on it, in any order or direction.")
                    }
                }
            }
            .navigationTitle("Route").navigationBarTitleDisplayMode(.inline)
            .accessibilityIdentifier("route-page")
        }
    }
}

struct HikeDetail: View {
    @ObservedObject var model: AppModel
    let hikeID: UUID
    var collapse: () -> Void

    var body: some View {
        if let hike = model.state.hikes.first(where: { $0.id == hikeID }) {
            let profile = ElevationProfile(hike: hike, grid: model.elevationGrid)
            List {
                Section {
                    // Long names wrap here instead of truncating in the title.
                    Text(hike.name).font(.headline)
                    ActivityPicker(selection: Binding(get: { hike.kind }, set: { model.setActivity(hike.id, to: $0) }))
                        .accessibilityIdentifier("hike-activity")
                    LabeledContent("Distance", value: "\(HikeFormat.distance(hike.distanceMeters)) mi")
                    LabeledContent("Time", value: HikeFormat.time(hike.activeSeconds))
                    if let profile {
                        LabeledContent("Elevation Gain", value: "\(HikeFormat.feet(profile.gainMeters)) ft").accessibilityIdentifier("hike-gain")
                    }
                    LabeledContent("Date", value: hike.startedAt.formatted(date: .abbreviated, time: .shortened))
                }.monospacedDigit()
                if let profile, profile.points.count > 1 {
                    Section {
                        ElevationChart(profile: profile)
                    } header: {
                        Text("Elevation")
                    } footer: {
                        Text(profile.fromTerrain ? "From the map's terrain." : "From GPS altitude.")
                    }
                }
                Section {
                    Button("Show on Map") { model.selectedHike = hike.id; collapse() }
                        .disabled(model.state.active != nil)
                } footer: {
                    if model.state.active != nil { Text("Finish recording to open another hike.") }
                }
            }
            .navigationTitle("Hike").navigationBarTitleDisplayMode(.inline)
        }
    }
}

/// Height along a hike. Each stretch of track is its own line, so a gap in the recording shows as a gap.
struct ElevationChart: View {
    let profile: ElevationProfile

    private var domain: ClosedRange<Double> {
        let heights = profile.points.map(\.feet)
        let low = heights.min() ?? 0, high = heights.max() ?? 1
        let margin = max(10, (high - low) * 0.1)
        return (low - margin)...(high + margin)
    }

    private var summary: String {
        let heights = profile.points.map(\.feet)
        return "From \(Int(heights.min() ?? 0)) to \(Int(heights.max() ?? 0)) feet over \(HikeFormat.distance((profile.points.last?.miles ?? 0) * 1609.344)) miles"
    }

    var body: some View {
        Chart(profile.points) { point in
            LineMark(x: .value("Distance", point.miles), y: .value("Elevation", point.feet), series: .value("Section", point.section))
                .foregroundStyle(.primary)
                .lineStyle(StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
        }
        .chartYScale(domain: domain)
        .chartXScale(domain: 0...max(profile.points.last?.miles ?? 1, 0.01))
        .chartXAxis {
            AxisMarks(values: .automatic(desiredCount: 4)) { value in
                AxisValueLabel { if let miles = value.as(Double.self) { Text("\(miles, format: .number.precision(.fractionLength(0...1))) mi") } }
            }
        }
        .chartYAxis {
            AxisMarks(values: .automatic(desiredCount: 3)) { value in
                AxisGridLine()
                AxisValueLabel { if let feet = value.as(Double.self) { Text("\(Int(feet)) ft") } }
            }
        }
        .frame(height: 160)
        .accessibilityElement()
        .accessibilityLabel("Elevation")
        .accessibilityValue(summary)
        .accessibilityIdentifier("elevation-chart")
    }
}
