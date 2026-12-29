import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

/// Everything known about a tapped trail. A connected trail opens in place, so it's possible to walk the network from here.
struct TrailDetail: View {
    @ObservedObject var model: AppModel
    @State private var newTask: TaskDraft?

    var body: some View {
        if let trail = model.displayedTrail, let facts = model.trailFacts {
            List {
                Section {
                    Text(trail.name).font(.headline)
                    if trail.isPotential { Text("Potential trail, not cleared.").foregroundStyle(.secondary) }
                    LabeledContent("Length", value: "\(HikeFormat.distance(trail.lengthMeters)) mi")
                    if let terrain = facts.terrain {
                        LabeledContent("Climb", value: climb(terrain))
                        LabeledContent("High Point", value: "\(HikeFormat.feet(terrain.highestMeters)) ft")
                        LabeledContent("Low Point", value: "\(HikeFormat.feet(terrain.lowestMeters)) ft")
                        LabeledContent("Steepest", value: "\(Int(terrain.steepestPercent.rounded()))%")
                    }
                    if !facts.zones.isEmpty {
                        LabeledContent(facts.zones.count == 1 ? "Zone" : "Zones", value: facts.zones.joined(separator: ", "))
                    }
                }
                .monospacedDigit()
                if let terrain = facts.terrain, terrain.profile.points.count > 1 {
                    Section {
                        ElevationChart(profile: terrain.profile)
                    } header: {
                        Text("Elevation")
                    } footer: {
                        Text("From the map's terrain.")
                    }
                }
                if !facts.connections.isEmpty {
                    Section("Connects To") {
                        ForEach(facts.connections) { connection in
                            if let id = connection.trailID {
                                Button { model.selectedTrail = id } label: {
                                    HStack {
                                        Text(connection.name)
                                        Spacer()
                                        Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary).accessibilityHidden(true)
                                    }
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                            } else {
                                Text(connection.name)
                            }
                        }
                    }
                }
                if model.taskRole == .assigner, let store = model.tasks {
                    Section {
                        Button("Add Task") { newTask = TaskDraft(trail: trail, for: store) }.accessibilityIdentifier("trail-add-task")
                    }
                }
            }
            .navigationTitle("Trail").navigationBarTitleDisplayMode(.inline)
            .accessibilityIdentifier("trail-detail")
            .sheet(item: $newTask) { draft in
                if let store = model.tasks { TaskEditor(model: model, store: store, draft: draft, heading: "New Task") }
            }
        }
    }

    private func climb(_ terrain: TrailTerrain) -> String {
        let one = HikeFormat.feet(terrain.climbMeters), other = HikeFormat.feet(terrain.climbBackMeters)
        return one == other ? "\(one) ft each way" : "\(one) ft one way, \(other) ft the other"
    }
}
