import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

struct CapturedPhoto {
    var image: UIImage
    /// Taken when the photo comes back from the camera, not when the description is saved.
    var fix: CLLocation?
}

enum AppSheet: Identifiable {
    case photo(CapturedPhoto), waypoint(UUID), trail, note, finish, help, newTask, report
    var id: String {
        switch self {
        case .photo: return "photo"
        case let .waypoint(id): return "waypoint-" + id.uuidString
        case .trail: return "trail"
        case .note: return "note"
        case .finish: return "finish"
        case .help: return "help"
        case .newTask: return "new-task"
        case .report: return "report"
        }
    }
}

/// What the panel over the map shows: Layers, Mine, or the task list, opened at one task when it comes from that task's
/// mark on the map. It rises above the tab bar, which stays put, as Apple Maps' sheets do; a system sheet would cover it.
enum MapPanel: Equatable {
    case layers, mine, tasks(String?)

    var tab: MapTab {
        switch self {
        case .layers: return .layers
        case .mine: return .mine
        case .tasks: return .tasks
        }
    }
}

extension EnvironmentValues {
    /// Closes the panel over the map. Done and the close actions inside it use this, since the panel isn't a presented
    /// sheet and SwiftUI's own dismiss does nothing there.
    @Entry var panelClose: (() -> Void)? = nil
    /// True inside the iPad's card, which its grabber shrinks, so its lists show no Done.
    @Entry var inCard = false
}

/// The tabs along the bottom, in the order Dan ranked them on November 10: Layers, then Tasks, then what's his. There's no
/// Map tab, since the map is always there: no tab is lit while it shows, and tapping the open tab closes its sheet.
enum MapTab: Hashable {
    case layers, tasks, mine

    var title: String {
        switch self {
        case .layers: return "Layers"
        case .tasks: return "Tasks"
        case .mine: return "Mine"
        }
    }

    var symbol: String {
        switch self {
        case .layers: return "square.3.layers.3d"
        case .tasks: return "checklist"
        case .mine: return "folder"
        }
    }

    /// For tests: `tab-` and this.
    var key: String {
        switch self {
        case .layers: return "layers"
        case .tasks: return "tasks"
        case .mine: return "mine"
        }
    }
}

/// What's yours, in the Mine tab: the spots you marked, what you did and what you plan. Trails aren't here: they're the map.
enum MinePage: String, CaseIterable, Hashable {
    case waypoints, hikes, routes

    var title: String {
        switch self {
        case .waypoints: return "Waypoints"
        case .hikes: return "Hikes"
        case .routes: return "Routes"
        }
    }
}

extension AppModel {
    /// Layers needs a map to switch, and Tasks only shows for someone with a part in them.
    var mapTabs: [MapTab] {
        var tabs: [MapTab] = []
        if !recordingWithoutMap { tabs.append(.layers) }
        if taskRole != nil { tabs.append(.tasks) }
        tabs.append(.mine)
        return tabs
    }
}

struct ContentView: View {
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase
    @State private var sheet: AppSheet?
    @State private var panel: MapPanel?
    /// Pairs the panel's glass with the tab bar's, so one grows out of the other.
    @Namespace private var glass
    /// What the panel last showed, kept while it slides away so its content doesn't vanish first.
    @State private var shownPanel: MapPanel = .mine
    /// Whether the panel is at its full height rather than half.
    @State private var panelTall = false
    @State private var minePage: MinePage = .waypoints
    @State private var panelTop: CGFloat = 0
    /// The bottom of the controls at the top, so the map fits and places names below them.
    @State private var topClear: CGFloat = 0
    /// Presses of the round map buttons, each felt as a light tap.
    @State private var mapTaps = 0
    /// Where the tabs and camera sit, so the panel rises from just above them.
    @State private var mapRowFrame: CGRect = .zero
    @State private var cameraOpen = false
    @State private var captured: CapturedPhoto?
    @AppStorage(MapSettings.showZones) private var showZones = false
    @AppStorage(MapSettings.showTractorSlopes) private var showTractorSlopes = false
    @AppStorage(MapSettings.overlayChoices) private var overlayChoices = ""
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.horizontalSizeClass) private var sizeClass
    /// iPad (direction D): how much of the card shows, the list or page in it, and what's typed in its search field.
    @State private var findSize: FindSize = .home
    @State private var findPage: FindPage?
    @State private var findQuery = ""
    /// Where the card was before a trail, waypoint or route took it, which closing that page returns to.
    @State private var findBefore: (size: FindSize, page: FindPage?)?
    /// iPad: whether the Layers card is open beside its button.
    @State private var layersOpen = false
    @State private var screenWidth: CGFloat = 0

    private var slopesOn: Bool { showTractorSlopes && model.mapHasTractorSlopes && !model.recordingWithoutMap }
    /// The tree card answers a tap with Treetops, Tree Height or Openings on and Tractor Slopes off, as on the hosted map.
    private var canopyOn: Bool {
        OverlayChoices(stored: overlayChoices).showsCanopy(in: model.mapOverlays) && !slopesOn && !model.recordingWithoutMap
    }

    var body: some View {
        if model.needsFirstScreen {
            FirstScreen(model: model)
        } else if model.needsMapDownload && model.state.active == nil {
            MapDownloadScreen(model: model)
        } else {
            mainScreen
        }
    }

    private var mainScreen: some View {
        ZStack {
            if model.recordingWithoutMap {
                ContentUnavailableView("No Map Yet", systemImage: "map", description: Text("Your track appears once the map downloads."))
                    .accessibilityIdentifier("no-map-yet")
            } else {
                OfflineMap(model: model, panelTop: panelTop, topClear: topClear,
                           leadingClear: regular && findTall ? Style.gutter + findWidth : 0) { show(.waypoint($0)) }
                    .id(model.mapGeneration)
                    .ignoresSafeArea()
                    .accessibilityIdentifier("offline-map")
                // The land in 3D, over the flat map, which waits under it and gets its camera back (plans/native-3d-plan.md).
                // On the iPad for now: the phone's turn comes once the iPad's frame time is known.
                if regular && model.threeDShown && model.mapHasGround {
                    Land3DView(model: model, leadingClear: findTall ? Style.gutter + findWidth : 0)
                        .id(model.mapGeneration)
                        .ignoresSafeArea()
                        .accessibilityIdentifier("land-3d")
                }
            }
            if regular {
                regularControls
            } else {
                // At the top, the readings and where you are; at the bottom, the tabs and the camera. Design A6, November 10.
                VStack(spacing: 8) {
                    VStack(spacing: 8) {
                        if !model.recordingWithoutMap { topRow }
                        if model.usingSample { sampleLabel }
                        if showZones, let zone = model.currentZone { zoneLabel(zone) }
                    }
                    .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).maxY } action: { topClear = $0 }
                    messages
                    Spacer(minLength: 0)
                    mapCards
                    VStack(spacing: 8) {
                        if showsStrip && panel == nil {
                            HikeBar(model: model, openHikes: { openMine(model.state.active != nil || model.displayedHike != nil ? .hikes : .routes) },
                                    finish: { sheet = .finish })
                                .transition(.move(edge: .bottom).combined(with: .opacity))
                        }
                        // The row's place: the tabs and camera themselves are drawn in the panel layer, so the panel's glass can
                        // grow out of the bar and fold back into it.
                        Color.clear.frame(height: Style.control)
                            .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { mapRowFrame = $0 }
                    }
                    .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).minY } action: { panelTop = $0 }
                }
                .padding(.horizontal, 16).padding(.bottom, 8)
                .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: showsStrip)
                .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.selectedTrail)
                .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.taskSpot)
                .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.mapNote)
                .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.slopeTarget)
                .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.canopySpot)
                PanelLayer(open: panel != nil, tall: $panelTall, close: closePanel, glass: glass) {
                    panelContent(shownPanel)
                } row: {
                    MapTabBar(tabs: model.mapTabs, selected: selectedTab, taskCount: model.taskCount, taskRole: model.taskRole, select: select)
                } camera: {
                    CameraButton(disabled: model.storageIssue != nil, action: takePhoto)
                }
                .environment(\.panelClose, closePanel)
                .padding(.horizontal, 16).padding(.bottom, 8)
                .zIndex(1)
            }
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { screenWidth = $0 }
        .animation(reduceMotion ? .easeInOut(duration: 0.15) : .smooth(duration: 0.32), value: panel)
        .animation(reduceMotion ? .easeInOut(duration: 0.15) : .smooth(duration: 0.3), value: panelTall)
        .onChange(of: showTractorSlopes) { _, on in if !on { model.slopeTarget = nil } }
        // On the iPad a selected trail takes the card, and putting it away on the map takes its page out too.
        .onChange(of: model.selectedTrail) { _, trail in
            guard regular else { return }
            if trail == nil { if findPage == .trail { closeDetail() } }
            else if findPage == .trail { if findSize == .rest { findSize = .home } }
            else { openDetail(.trail) }
        }
        // Recording, the land has the screen: the card shrinks to its search field.
        .onChange(of: model.state.active != nil) { _, active in if active && regular { findSize = .rest } }
        // Someone whose part in tasks has ended has no task list to be on.
        .onChange(of: model.taskRole) { _, role in if role == nil, case .tasks? = findPage { findPage = nil } }
        // Deleting the waypoint open in the card closes its page, since the card isn't a sheet `dismiss()` can close.
        .onChange(of: model.state.waypoints.map(\.id)) { _, ids in
            if case let .waypoint(id)? = findPage, !ids.contains(id) { closeDetail() }
        }
        // Switching the canopy switches off, or Tractor Slopes on, puts the tree card away, so the two cards never show together.
        .onChange(of: canopyOn) { _, on in if !on { model.canopySpot = nil } }
        .tint(.primary)
        .sensoryFeedback(trigger: model.recording) { _, recording in recording ? .start : .stop }
        .sensoryFeedback(.selection, trigger: model.selectedTrail) { _, new in new != nil }
        .sheet(item: $sheet) { route in
            Group {
                switch route {
                case let .photo(photo):
                    PhotoSheet(model: model, image: photo.image, fix: photo.fix)
                case let .waypoint(id):
                    NavigationStack {
                        WaypointDetail(model: model, waypointID: id) { sheet = nil }.toolbar { DoneButton() }
                    }
                case .trail:
                    NavigationStack { TrailDetail(model: model).toolbar { DoneButton() } }
                        .presentationDetents([.medium, .large])
                case .note:
                    if let note = model.mapNote {
                        NavigationStack { MapNoteDetail(note: note).toolbar { DoneButton() } }
                            .presentationDetents([.medium, .large])
                    }
                case .finish:
                    FinishSheet(model: model)
                case .help:
                    NavigationStack { HelpView(model: model).toolbar { DoneButton() } }
                case .newTask:
                    if let store = model.tasks { TaskEditor(model: model, store: store, draft: TaskDraft(store: store), heading: "New Task") }
                case .report:
                    if let store = model.tasks { ReportSheet(model: model, store: store) }
                }
            }.tint(.primary)
        }
        // The sheet can only open once the camera has finished closing.
        .fullScreenCover(isPresented: $cameraOpen, onDismiss: {
            if let captured { sheet = .photo(captured) }
            captured = nil
        }) {
            CameraPicker { image in
                if let image { captured = CapturedPhoto(image: image, fix: model.photoFix) }
                cameraOpen = false
            }
            .ignoresSafeArea()
        }
        .onChange(of: scenePhase) { _, phase in model.sceneChanged(phase) }
        .task {
            if ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] == nil { model.activate() }
        }
        .task(id: model.notice) {
            guard model.notice != nil else { return }
            try? await Task.sleep(for: .seconds(4))
            if !Task.isCancelled { model.notice = nil }
        }
    }

    /// The cards for what was tapped on the map: slope or trees, a trail, a note, a task's spot. Both layouts show them.
    @ViewBuilder private var mapCards: some View {
        if slopesOn, let reading = model.slopeReading {
            SlopeCard(reading: reading, close: { model.slopeTarget = nil })
                .transition(.move(edge: .bottom).combined(with: .opacity))
        } else if canopyOn, let reading = model.canopyReading {
            TreetopsCard(reading: reading, source: model.mapSite.lidarSource, close: { model.canopySpot = nil })
                .transition(.move(edge: .bottom).combined(with: .opacity))
        }
        // On the iPad the trail takes the card instead, so it never shows twice.
        if !regular, let trail = model.displayedTrail {
            TrailCard(trail: trail, facts: model.trailFacts, open: { show(.trail) }, close: { model.selectedTrail = nil })
                .transition(.move(edge: .bottom).combined(with: .opacity))
        }
        if let note = model.mapNote {
            MapNoteCard(note: note, open: { sheet = .note }, close: { model.mapNote = nil })
                .transition(.move(edge: .bottom).combined(with: .opacity))
        }
        if let spot = model.taskSpot, model.taskRole != nil {
            TaskSpotCard(title: spot.title, kind: spot.kind, open: { openPanel(.tasks(spot.taskID)) }, close: { model.taskSpot = nil })
                .transition(.move(edge: .bottom).combined(with: .opacity))
        }
    }

    // MARK: iPad, direction D (plans/ipad-plan.md, the refresh; prototypes/ipad-refresh)

    /// A regular width: an iPad, or a wide iPad window. A compact one, such as a narrow window, gets the phone's layout.
    private var regular: Bool { sizeClass == .regular }

    private var findWidth: CGFloat { screenWidth >= Style.findWideFrom ? Style.findWide : Style.findNarrow }
    private var findTall: Bool { FindCard.isTall(size: findSize, page: findPage, query: findQuery) }

    /// Three islands, one job each, and the land between them. Find, bottom left: the card. View, top right: Layers over
    /// Locate. Capture, bottom right: Record beside the camera, with the hike's strip and the map's cards over and beside it.
    private var regularControls: some View {
        GeometryReader { screen in
            ZStack(alignment: .topTrailing) {
                VStack(spacing: Style.gap) {
                    HStack(alignment: .top, spacing: Style.gap) {
                        VStack(spacing: Style.gap) {
                            if model.usingSample { sampleLabel }
                            if showZones, let zone = model.currentZone { zoneLabel(zone) }
                            messages
                        }
                        .frame(maxWidth: .infinity)
                        if !model.recordingWithoutMap { viewColumn }
                    }
                    .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).maxY } action: { topClear = $0 }
                    Spacer(minLength: 0)
                    VStack(alignment: .trailing, spacing: Style.gap) {
                        VStack(spacing: Style.gap) { mapCards }.frame(maxWidth: Style.mapCardWidth)
                        HStack(spacing: Style.gap) {
                            Group {
                                if model.state.active != nil {
                                    HikeStrip(model: model) { openMine(.hikes) }
                                } else if showsStrip {
                                    HikeBar(model: model, openHikes: { openMine(model.displayedHike != nil ? .hikes : .routes) }, finish: { sheet = .finish })
                                }
                            }
                            .frame(maxWidth: Style.mapCardWidth)
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                            recordButton
                            CameraButton(disabled: model.storageIssue != nil, action: takePhoto)
                        }
                        .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).minY } action: { panelTop = $0 }
                    }
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    // Clear of the card at rest, which sits on the same line.
                    .padding(.leading, findWidth + Style.gutter)
                }
                .padding(.horizontal, Style.gutter).padding(.bottom, Style.gap)
                if layersOpen {
                    // A tap anywhere else puts Layers away, as a popover's does.
                    Color.clear.contentShape(Rectangle()).ignoresSafeArea().onTapGesture { layersOpen = false }
                        .accessibilityHidden(true)
                    LayerTiles(model: model)
                        .frame(width: findWidth)
                        .frame(maxHeight: screen.size.height - Style.gap, alignment: .top)
                        .fixedSize(horizontal: false, vertical: true)
                        .floatingGlass(in: RoundedRectangle(cornerRadius: Style.findRadius, style: .continuous), interactive: false)
                        .padding(.trailing, Style.gutter + Style.control + Style.gap)
                        .transition(.scale(scale: 0.9, anchor: .topTrailing).combined(with: .opacity))
                        .accessibilityAddTraits(.isModal)
                }
                FindCard(model: model, size: $findSize, page: $findPage, query: $findQuery, width: findWidth,
                         tall: screen.size.height - Style.gap, closeDetail: closeDetail, finishHike: { sheet = .finish })
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
                    .padding(.leading, Style.gutter).padding(.bottom, Style.gap)
            }
        }
        .sensoryFeedback(.impact(weight: .light, intensity: 0.5), trigger: mapTaps)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: findSize)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: findPage)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: findTall)
        .animation(reduceMotion ? .easeInOut(duration: 0.15) : .spring(duration: 0.25, bounce: 0), value: layersOpen)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: showsStrip)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.taskSpot)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.mapNote)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.slopeTarget)
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.canopySpot)
    }

    /// View: Layers, 3D and Locate in one capsule (3D where the map has the ground's heights), the compass under it while the
    /// 3D view is turned from north, and Check Slope with Tractor Slopes on.
    private var viewColumn: some View {
        VStack(spacing: Style.gap) {
            VStack(spacing: 0) {
                mapButton(layersOpen ? "Close Layers" : "Layers", system: "square.3.layers.3d", tint: layersOpen ? .silvaSwitch : .primary) {
                    layersOpen.toggle()
                }
                .accessibilityIdentifier("view-layers")
                if model.mapHasGround { threeDButton }
                locateButton
            }
            .overlay {
                // A hairline between each pair of cells.
                VStack(spacing: Style.control - 1) {
                    ForEach(0..<(model.mapHasGround ? 2 : 1), id: \.self) { _ in
                        Rectangle().fill(Color.primary.opacity(0.12)).frame(width: Style.glyph, height: 1) // layout-ok: a hairline
                    }
                }
            }
            .floatingGlass(in: Capsule())
            if model.threeDShown && abs(model.threeDHeading) > 1 && abs(model.threeDHeading - 360) > 1 { compassButton }
            if slopesOn { checkSlopeButton }
        }
        .modifier(slopeWarning)
        .animation(reduceMotion ? .easeInOut(duration: 0.15) : .spring(duration: 0.25, bounce: 0), value: model.threeDHeading == 0)
    }

    /// Capture: Record beside the camera. During a hike it's Stop, which opens Finish; Pause is on the hike's page.
    @ViewBuilder private var recordButton: some View {
        if model.state.active == nil {
            mapButton("Record Hike", system: "circle.fill", font: .title3, tint: .red, tap: false) { model.start() }
                .floatingGlass(in: Circle())
                .disabled(model.storageIssue != nil).accessibilityIdentifier("record-hike")
        } else {
            mapButton("Stop Hike", system: "stop.fill", font: .title3, tint: .red) { sheet = .finish }
                .floatingGlass(in: Circle())
                .disabled(model.storageIssue != nil).accessibilityIdentifier("stop-hike")
        }
    }

    /// A trail, waypoint or route takes the card at its full height, remembering where the card was.
    private func openDetail(_ page: FindPage) {
        if !(findPage?.closes ?? false) { findBefore = (findSize, findPage) }
        findQuery = ""
        findPage = page
        if findSize == .rest { findSize = .home }
    }

    /// Closing it deselects a trail and puts the card back where it was.
    private func closeDetail() {
        let was = findPage
        let before: (size: FindSize, page: FindPage?) = findBefore ?? (.home, nil)
        findBefore = nil
        findPage = before.page
        if findSize != .rest { findSize = before.size }
        if was == .trail { model.selectedTrail = nil }
    }

    /// A trail or waypoint goes to the card on iPad; everything else, and the phone's, is a sheet.
    private func show(_ route: AppSheet) {
        if regular {
            switch route {
            case .trail: openDetail(.trail); return
            case let .waypoint(id): openDetail(.waypoint(id)); return
            default: break
            }
        }
        sheet = route
    }

    /// Always on screen, so the sample can't be mistaken for a real place.
    private var sampleLabel: some View {
        HStack(spacing: 12) {
            Text(model.mapAway ? "You're away from the sample map" : "Sample map, not a real place")
                .font(.footnote).accessibilityIdentifier("sample-label")
            if model.mapAway {
                Button("Show Map") { model.showWholeMap() }
                    .font(.footnote.weight(.semibold)).frame(minHeight: 28).contentShape(Rectangle())
                    .accessibilityIdentifier("show-map")
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 8)
        .floatingGlass(in: Capsule())
    }

    private func zoneLabel(_ zone: MapZone) -> some View {
        Text("You're in \(zone.title)").font(.footnote.weight(.medium))
            .padding(.horizontal, 16).padding(.vertical, 8)
            .floatingGlass(in: Capsule())
            .accessibilityIdentifier("current-zone")
    }

    @ViewBuilder private var messages: some View {
        if let issue = model.storageIssue ?? model.mapIssue ?? model.notice {
            HStack(alignment: .firstTextBaseline) {
                Text(issue).font(.footnote).accessibilityIdentifier(model.storageIssue != nil || model.mapIssue != nil ? "save-error" : "notice")
                if model.storageIssue != nil { Button("Retry") { model.retrySave() }.font(.subheadline.weight(.medium)) }
            }
            .padding(.horizontal, 16).padding(.vertical, 12)
            .background(.regularMaterial, in: Capsule())
        }
    }

    private func takePhoto() {
        // A waypoint is a place, so a photo with no way to get a location can't become one.
        guard !model.gps.denied else { sheet = .help; return }
        model.gps.request()
        #if targetEnvironment(simulator)
        sheet = .photo(CapturedPhoto(image: .simulatedPhoto, fix: model.photoFix))
        #else
        if cameraDenied { sheet = .help }
        else if UIImagePickerController.isSourceTypeAvailable(.camera) { cameraOpen = true }
        else { model.notice = "This device has no camera." }
        #endif
    }

    /// The tab the bar lights: the one whose panel is open. None while the map shows.
    private var selectedTab: MapTab? { panel?.tab }

    /// Tapping the open tab puts its panel away, so the map is one tap from anywhere.
    private func select(_ tab: MapTab) {
        if selectedTab == tab { closePanel(); return }
        switch tab {
        case .layers: openPanel(.layers)
        case .tasks: openPanel(.tasks(nil))
        case .mine: openPanel(.mine)
        }
    }

    private func openMine(_ page: MinePage) {
        minePage = page
        openPanel(.mine)
    }

    /// Opens at half height, or keeps the height it has when switching from another tab.
    private func openPanel(_ next: MapPanel) {
        if regular {
            switch next {
            case .layers: layersOpen = true
            case .mine: openList(minePage == .hikes ? .hikes : minePage == .routes ? .routes : .waypoints)
            case let .tasks(id): openList(.tasks(id))
            }
            return
        }
        if panel == nil { panelTall = false }
        shownPanel = next
        panel = next
    }

    /// A list in the iPad's card, from one of the map's controls.
    private func openList(_ page: FindPage) {
        findBefore = nil
        findQuery = ""
        findPage = page
        if findSize == .rest { findSize = .home }
    }

    private func closePanel() {
        panel = nil
        model.clearUndoableDeletion()
    }

    @ViewBuilder private func panelContent(_ panel: MapPanel) -> some View {
        switch panel {
        case .layers:
            BrowsePanel(model: model, tab: .layers, page: $minePage, finishHike: { sheet = .finish })
        case .mine:
            BrowsePanel(model: model, tab: .mine, page: $minePage, finishHike: { sheet = .finish })
        case let .tasks(id):
            if let store = model.tasks { TasksSheet(model: model, store: store, opening: id).id(id ?? "") }
        }
    }

    /// The strip above the tabs: a hike in progress, or the saved hike or route on the map.
    private var showsStrip: Bool { model.state.active != nil || model.displayedHike != nil || model.displayedRoute != nil }

    /// The top of the map: readings at the left, and where you are over Record at the right, the two exactly the same height.
    /// With Tractor Slopes on, Check Slope sits under them at the right.
    private var topRow: some View {
        HStack(alignment: .top, spacing: 8) {
            ReadingsCard(model: model)
            locateColumn
        }
    }

    /// Where you are over Record, and Check Slope under them with Tractor Slopes on: the phone's top right.
    private var locateColumn: some View {
        VStack(spacing: 8) {
            VStack(spacing: 0) {
                locateButton
                if model.state.active == nil {
                    mapButton("Record Hike", system: "circle.fill", font: .title3, tint: .red, tap: false) { model.start() }
                        .disabled(model.storageIssue != nil).accessibilityIdentifier("record-hike")
                } else {
                    // During a hike, Pause is in the strip above the tabs; this opens the hike, where Finish is.
                    mapButton("Recording, Open Hike", system: "record.circle", font: .title3, tint: .red) { openMine(.hikes) }
                        .accessibilityIdentifier("recording")
                }
            }
            .overlay { Rectangle().fill(Color.primary.opacity(0.12)).frame(width: 26, height: 1) }
            .floatingGlass(in: Capsule())
            if slopesOn { checkSlopeButton }
        }
        .sensoryFeedback(.impact(weight: .light, intensity: 0.5), trigger: mapTaps)
        .modifier(slopeWarning)
    }

    private var locateButton: some View {
        mapButton(model.followingLocation ? "Stop following your location" : "Follow your location",
                  system: locationIcon, tint: model.followingLocation ? .blue : .primary) {
            if model.followingLocation { model.stopFollowingLocation() }
            else if model.gps.denied || model.gps.issue != nil { sheet = .help }
            else { model.locate() }
        }.accessibilityValue(model.locationStatus)
    }

    private var checkSlopeButton: some View {
        mapButton("Check Slope", system: "angle", tint: model.slopeTarget == .here ? .blue : .primary) { checkSlope() }
            .floatingGlass(in: Circle())
            .accessibilityIdentifier("check-slope")
    }

    /// Eyes are on the ground on a tractor, so "Too steep" is felt as well as shown.
    private var slopeWarning: SlopeWarning { SlopeWarning(headline: model.slopeReading?.headline, warning: model.slopeGrid?.warningText) }

    /// 3D, the View capsule's middle cell (the refresh's direction D): the switches' green while the land is in 3D.
    private var threeDButton: some View {
        Button { mapTaps += 1; model.toggleThreeD() } label: {
            Text("3D").font(.body.weight(.semibold)).foregroundStyle(model.threeD ? Color.silvaSwitch : Color.primary)
                .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
                .frame(width: Style.control, height: Style.control).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(model.threeD ? "Turn 3D Off" : "Turn 3D On")
        .accessibilityAddTraits(model.threeD ? .isSelected : [])
        .accessibilityIdentifier("three-d")
    }

    /// Shown under the View capsule once the 3D view is turned from north: a tap turns it back.
    private var compassButton: some View {
        Button { mapTaps += 1; model.faceNorth() } label: {
            CompassNeedle().rotationEffect(.degrees(-model.threeDHeading))
                .frame(width: Style.control, height: Style.control).contentShape(Circle())
        }
        .buttonStyle(.plain).floatingGlass(in: Circle())
        .accessibilityLabel("Face North").accessibilityIdentifier("face-north")
        .transition(.opacity)
    }

    /// The ground where you are. Without location there's nothing to check, so Help explains how to turn it on.
    private func checkSlope() {
        if model.gps.denied { sheet = .help; return }
        model.checkSlopeHere()
    }

    private var locationIcon: String {
        if model.locationTrouble { return model.followingLocation ? "location.slash.fill" : "location.slash" }
        return model.followingLocation ? "location.fill" : "location"
    }

    /// `tap` gives a light haptic, so you feel the press; Record skips it, since starting a hike has its own.
    private func mapButton(_ label: String, system: String, font: Font = .body.weight(.medium), tint: Color = .primary, tap: Bool = true,
                           action: @escaping () -> Void) -> some View {
        Button { if tap { mapTaps += 1 }; action() } label: {
            // Capped like system toolbars: at the largest sizes these would cover the map.
            Image(systemName: system).font(font).foregroundStyle(tint)
                .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
                .frame(width: Style.control, height: Style.control).contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityLabel(label)
    }
}

/// The warning haptic when a slope reading says the ground is too steep.
private struct SlopeWarning: ViewModifier {
    var headline: String?
    var warning: String?

    func body(content: Content) -> some View {
        content.sensoryFeedback(.warning, trigger: headline) { (_: String?, new: String?) -> Bool in
            guard let new, let warning else { return false }
            return new == warning
        }
    }
}
