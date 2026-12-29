import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

/// Layers, or Mine, in the panel over the map. Mine has three pages: Waypoints, Hikes and Routes. Help, sync and the account
/// are behind the button at the top left.
struct BrowsePanel: View {
    @ObservedObject var model: AppModel
    var tab: MapTab
    @Binding var page: MinePage
    var finishHike: () -> Void
    @Environment(\.panelClose) private var panelClose
    /// Set on the iPad's card, where each of Mine's pages is its own list from the home list, so there's no picker.
    @Environment(\.panelBack) private var panelBack
    @State private var rename: Rename?
    @State private var newName = ""

    var body: some View {
        // Each tab and page has its own stack, so a switch starts at its top level rather than inside whatever was open.
        // One container, not a Group, whose modifiers would land on each tab and run onDisappear at every switch.
        ZStack {
            if tab == .layers {
                stack(picker: false) { LayersView(model: model) }
            } else {
                switch page {
                case .waypoints: stack(picker: true) { waypoints }
                case .hikes: stack(picker: true) { hikes }
                case .routes: stack(picker: true) { routes }
                }
            }
        }
        .tint(.primary)
        .alert("Rename", isPresented: Binding(get: { rename != nil }, set: { if !$0 { rename = nil } })) {
            TextField("Name", text: $newName)
            Button("Cancel", role: .cancel) { }
            Button("Save") { commitRename() }
        }
    }

    private func stack<Content: View>(picker: Bool, @ViewBuilder _ content: () -> Content) -> some View {
        let root = content()
        return NavigationStack {
            Group {
                if picker && panelBack == nil {
                    // Mine's three pages, on their own row under the title, so the bar's buttons never crowd them.
                    root
                        .navigationTitle("Mine").navigationBarTitleDisplayMode(.inline)
                        .safeAreaInset(edge: .top, spacing: 0) {
                            Picker("Mine", selection: $page) {
                                ForEach(MinePage.allCases, id: \.self) { Text($0.title).tag($0) }
                            }
                            .pickerStyle(.segmented)
                            .padding(.horizontal, 16).padding(.bottom, 8)
                            .accessibilityIdentifier("mine-page")
                        }
                } else if picker {
                    root.navigationTitle(page.title).navigationBarTitleDisplayMode(.inline)
                } else {
                    root
                }
            }
                .panelPage()
                .toolbar {
                    PanelLead(model: model) { panelClose?() }
                    DoneButton()
                }
        }
    }

    private var hikes: some View {
        List {
            if model.state.active != nil {
                // Tapping the readout during a hike opens this, so ending the hike belongs here too.
                Section {
                    HikeReadings(hike: model.displayedHike, now: model.now, muted: !model.recording, grid: model.elevationGrid)
                    HStack(spacing: 12) {
                        Button { model.togglePause() } label: {
                            Label(model.recording ? "Pause" : "Resume", systemImage: model.recording ? "pause.fill" : "play.fill")
                                .frame(maxWidth: .infinity)
                        }
                        .accessibilityIdentifier("sheet-pause-resume")
                        Button(action: finishHike) {
                            Text("Finish Hike").frame(maxWidth: .infinity)
                        }
                        .accessibilityIdentifier("sheet-finish-hike")
                    }
                    .buttonStyle(.bordered).controlSize(.large).font(.headline)
                    .disabled(model.storageIssue != nil)
                }
            }
            undoSection
            if model.state.hikes.isEmpty && model.state.active == nil && model.undoableDeletion == nil {
                ContentUnavailableView("No Hikes Yet", systemImage: "figure.hiking", description: Text("Hikes you record appear here."))
            }
            if !model.state.hikes.isEmpty {
                Section("Hikes") {
                    ForEach(model.state.hikes) { hike in
                        NavigationLink {
                            HikeDetail(model: model, hikeID: hike.id) { panelClose?() }.panelPage()
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(hike.name)
                                Text("\(hike.kind.title) · \(HikeFormat.distance(hike.distanceMeters)) mi · \(HikeFormat.time(hike.activeSeconds))")
                                    .font(.subheadline).monospacedDigit().foregroundStyle(.secondary)
                            }
                        }
                        .swipeActions { rowActions(rename: .hike(hike.id), name: hike.name) { model.deleteHike(hike.id) } }
                        .contextMenu { rowActions(rename: .hike(hike.id), name: hike.name) { model.deleteHike(hike.id) } }
                    }
                }
            }
        }
        .refreshable { await model.cloud?.sync(userAsked: true) }
    }

    private var routes: some View {
        List {
            if let route = model.displayedRoute, let readout = model.followReadout {
                Section {
                    LabeledContent(route.name, value: readout.text).monospacedDigit().accessibilityIdentifier("following-summary")
                    Button { model.stopFollowing() } label: {
                        Text("Stop Following").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered).controlSize(.large).font(.headline)
                    .accessibilityIdentifier("stop-following")
                }
            }
            if model.places.routes.isEmpty {
                ContentUnavailableView("No Routes Yet", systemImage: "point.topleft.down.to.point.bottomright.curvepath",
                                       description: Text("Routes you save on the web map appear here."))
            }
            if !model.places.routes.isEmpty {
                Section {
                    ForEach(model.places.routes) { route in
                        NavigationLink {
                            RouteDetail(model: model, routeID: route.id) { panelClose?() }.panelPage()
                        } label: {
                            HStack {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(route.name)
                                    Text("\(HikeFormat.distance(route.distanceMeters)) mi").font(.subheadline).monospacedDigit().foregroundStyle(.secondary)
                                }
                                Spacer()
                                if model.following?.routeID == route.id { Text("Following").font(.subheadline).foregroundStyle(.secondary) }
                                else if model.selectedRoute == route.id { Image(systemName: "checkmark").accessibilityLabel("On the map") }
                            }
                        }
                        .accessibilityIdentifier("route-row")
                    }
                }
            }
        }
        .refreshable { await model.cloud?.sync(userAsked: true) }
    }

    private var waypoints: some View {
        List {
            undoSection
            if model.state.waypoints.isEmpty && model.undoableDeletion == nil {
                ContentUnavailableView("No Waypoints Yet", systemImage: "mappin.and.ellipse",
                                       description: Text("Take a photo on the map to save one where you are."))
            }
            if !model.state.waypoints.isEmpty {
                Section {
                    ForEach(model.state.waypoints) { waypoint in
                        NavigationLink {
                            WaypointDetail(model: model, waypointID: waypoint.id) { panelClose?() }.panelPage()
                        } label: {
                            HStack(spacing: 12) {
                                if let url = model.photoURL(for: waypoint) {
                                    WaypointPhoto(url: url, maxPixels: 132, fill: true)
                                        .frame(width: 44, height: 44).clipShape(RoundedRectangle(cornerRadius: 4))
                                        .accessibilityHidden(true)
                                }
                                Text(waypoint.name).lineLimit(2)
                            }
                        }
                        .swipeActions { rowActions(rename: .waypoint(waypoint.id), name: waypoint.name) { model.deleteWaypoint(waypoint.id) } }
                        .contextMenu { rowActions(rename: .waypoint(waypoint.id), name: waypoint.name) { model.deleteWaypoint(waypoint.id) } }
                    }
                }
            }
        }
        .refreshable { await model.cloud?.sync(userAsked: true) }
    }

    /// A delete from either list, or from a pin's page, waits here until the sheet next closes.
    @ViewBuilder private var undoSection: some View {
        if let deletion = model.undoableDeletion {
            Section {
                Button { model.undoDeletion() } label: {
                    Label("Undo Delete “\(deletion.name)”", systemImage: "arrow.uturn.backward")
                }.accessibilityIdentifier("undo-delete")
            }
        }
    }

    @ViewBuilder private func rowActions(rename target: Rename.Target, name: String, delete: @escaping () -> Void) -> some View {
        Button("Delete", systemImage: "trash", role: .destructive, action: delete)
        Button("Rename", systemImage: "pencil") { newName = name; rename = Rename(target: target, name: name) }
    }

    private func commitRename() {
        guard let rename else { return }
        switch rename.target {
        case let .hike(id): model.renameHike(id, to: newName)
        case let .waypoint(id): model.renameWaypoint(id, to: newName)
        }
    }
}
