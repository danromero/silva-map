import SwiftUI
import CoreLocation
import Combine

@MainActor final class AppModel: ObservableObject {
    @Published private(set) var state = LibraryState()
    @Published var latestFix: CLLocation?
    @Published var storageIssue: String?
    @Published var mapIssue: String?
    @Published var notice: String?
    @Published var selectedHike: UUID? { didSet { if selectedHike != nil { selectedRoute = nil } } }
    /// A route stays on the map during a hike, since walking one is the point.
    @Published var selectedRoute: String? {
        didSet {
            if selectedRoute != nil { selectedHike = nil }
            if following != nil, selectedRoute != following?.routeID { stopFollowing() }
        }
    }
    /// The route being followed and how much of it has been walked. It reads the same fixes as the recorder and never changes a hike.
    @Published private(set) var following: RouteFollower?
    private var lastFollowingSave = Date.distantPast
    private static let followingSaveInterval: TimeInterval = 15
    /// The trail tapped on the map, and what's known about it.
    @Published var selectedTrail: String? { didSet { refreshTrailFacts() } }
    /// A tapped brook crossing or forest stand, shown as a card like a trail's.
    @Published var mapNote: MapNote?
    @Published private(set) var trailFacts: TrailFacts?
    /// The hosted map's zones and this person's routes, as last fetched.
    @Published private(set) var places = SharedPlaces()
    private(set) var zones: [MapZone] = []
    /// Goes up when `places` changes, so the map redraws only then.
    private(set) var placesGeneration = 0
    @Published var focusCoordinate: Coordinate?
    @Published var focusToken = 0
    @Published var followingLocation = false
    private(set) var focusFollowsLocation = false
    /// Someone who isn't on the list uses the made-up map, with everything staying on the phone.
    @Published private(set) var usingSample = false
    /// The sample is out of view, because the person or something they saved is somewhere else.
    @Published var mapAway = false
    @Published private(set) var fitToken = 0
    /// Whether the map is in 3D (Land3DView), kept between launches as the hosted map keeps it.
    @Published var threeD = UserDefaults.standard.bool(forKey: Land3DSettings.on) {
        didSet { if threeD != oldValue { UserDefaults.standard.set(threeD, forKey: Land3DSettings.on) } }
    }
    /// Whether the 3D view is up. It outlasts `threeD` by the moment the view takes to settle back to flat.
    @Published var threeDShown = UserDefaults.standard.bool(forKey: Land3DSettings.on)
    /// Which way the 3D view faces, in degrees clockwise from north, as of when it last came to rest, for the compass.
    @Published var threeDHeading = 0.0
    /// Goes up when the compass is tapped: the 3D view turns back to north.
    @Published private(set) var northToken = 0
    /// The flat map's camera, which the 3D view starts from and hands back.
    weak var flatMapCamera: FlatMapCamera?
    /// 3D needs the ground's heights, which maps from before November 8 don't have.
    var mapHasGround: Bool { mapPackage?.url("elevation.bin") != nil && mapPackage?.url("elevation.json") != nil }

    func toggleThreeD() {
        threeD.toggle()
        if threeD { threeDShown = true }
    }

    func faceNorth() { northToken += 1 }
    /// Keeps the home map, which isn't in the app and arrives only after connecting.
    private var homeMap: MapStore?
    @Published private(set) var homeMapInstalled = false
    /// Goes up when a downloaded map takes over, so the map view starts again from it.
    @Published private(set) var mapGeneration = 0
    enum MapDownload: Equatable { case idle, downloading(Double), failed }
    @Published private(set) var mapDownload = MapDownload.idle
    /// Shown on the first screen after access ends.
    @Published private(set) var signInMessage: String?
    private var mapCheckRunning = false
    private var lastMapCheck = Date.distantPast
    private static let mapCheckInterval: TimeInterval = 3600
    /// How often a hike with no map yet asks for it. Not from the first screen, which has a button.
    private static let missingMapInterval: TimeInterval = 60
    /// The home map once it's here. Without it, only tests and a damaged install reach the map at all, and they get the sample.
    /// A hike recording before its map arrives gets nothing rather than a made-up place.
    var mapPackage: MapPackage? { usingSample ? .sample : homeMap?.package ?? (recordingWithoutMap ? nil : .sample) }
    /// Maps from before potential trails have nothing for the switch to show.
    var mapHasPotentialTrails: Bool { !usingSample && mapPackage?.url("potential.geojson") != nil }
    /// Maps from before Tractor Slopes have nothing for the switch to show.
    var mapHasTractorSlopes: Bool { mapPackage?.url("tractor_slope.png") != nil && slopeGrid != nil }
    /// The time the screens show. Each change redraws every screen that watches the model, so the clock moves it every second
    /// only while something shown counts seconds (see `tick`). Anything that acts on the time sets it first.
    @Published var now = Date()
    /// The longest a fix counts as current in any readout: a report's spot, Check Slope and the readings card's elevation.
    private static let longestFixWindow: TimeInterval = 600
    /// The most recent deletion, restorable until the saved list closes.
    @Published private(set) var undoableDeletion: Deletion?
    enum Deletion: Equatable {
        case hike(Hike, index: Int), waypoint(Waypoint, index: Int)
        var name: String { switch self { case let .hike(hike, _): return hike.name; case let .waypoint(waypoint, _): return waypoint.name } }
    }
    let gps = LocationService()
    var revision: String { usingSample ? "sample" : homeMap?.revision ?? "unknown" }
    private var disk: DiskStore?
    private var canWrite = false
    /// Counts saves, so only the newest one's outcome counts: a later save holds the same points and more.
    private var saveNumber = 0
    private let checkpointOutcome = CheckpointOutcome()
    private var foreground = true
    private var clock: AnyCancellable?
    private var gpsChanges: AnyCancellable?
    /// Copies waypoints and finished hikes to and from the cloud. Nil only if saved data can't be opened.
    private(set) var cloud: CloudSync?
    private var cloudChanges: AnyCancellable?
    /// Work assigned on the property, kept on the phone. Nil only if saved data can't be opened.
    private(set) var tasks: TaskStore?
    private var taskChanges: AnyCancellable?
    /// A task's spot marked on the map, from its Show on Map.
    @Published var taskSpot: TaskSpot?
    /// What the slope card is checking, while Tractor Slopes is on.
    @Published var slopeTarget: SlopeTarget?
    /// The spot Treetops' card reads, tapped on the map while Treetops is on and Tractor Slopes is off.
    @Published var canopySpot: Coordinate?
    /// The lock screen and Dynamic Island. Made once the app is on screen, because the system won't start one before then.
    private(set) var hikeActivity: HikeActivityController?
    var addressCheck = AddressCheck.live
    /// Names photos saved without a description, and backs Suggest Name.
    var photoNamer: PhotoNaming = OnDevicePhotoNamer()
    /// The latest guess for a photo saved without a description, so tests can wait for it.
    private(set) var photoNaming: Task<Void, Never>?
    /// Someone with no connection yet starts at the email screen, and nothing else runs until they're past it.
    var needsFirstScreen: Bool {
        #if DEBUG
        if ProcessInfo.processInfo.arguments.contains("-SilvaSkipFirstScreen") { return false }
        #endif
        return cloud?.isConnected == false && !usingSample
    }

    /// Connected, with the map still to come. The first launch after connecting needs signal.
    var needsMapDownload: Bool {
        #if DEBUG
        if ProcessInfo.processInfo.arguments.contains("-SilvaSkipFirstScreen") { return false }
        #endif
        return cloud?.isConnected == true && !homeMapInstalled && !usingSample
    }

    /// A hike started before the map arrived. There's nothing to draw it on yet, and the track appears once the map does.
    var recordingWithoutMap: Bool { needsMapDownload && state.active != nil }

    func downloadHomeMap() async {
        guard !mapCheckRunning, let homeMap, let source = cloud?.mapSource else { return }
        mapCheckRunning = true
        defer { mapCheckRunning = false }
        mapDownload = .downloading(0)
        do {
            try await homeMap.update(from: source) { [weak self] in self?.mapDownload = .downloading($0) }
            let arrived = homeMap.package != nil
            // Landing with the screen locked, it waits for the return, so the map view doesn't start in the background.
            if !arrived || foreground { homeMapInstalled = arrived }
            mapDownload = arrived ? .idle : .failed
        } catch {
            mapDownload = .failed
            endAccessIfRefused(error)
        }
    }

    /// A clock tick or a GPS fix asks, so this also runs with the screen locked. The wait is set again afterward, because a refusal clears it.
    private func fetchMissingMapIfDue() {
        guard recordingWithoutMap, Date().timeIntervalSince(lastMapCheck) >= Self.missingMapInterval else { return }
        lastMapCheck = Date()
        Task {
            await downloadHomeMap()
            lastMapCheck = Date()
        }
    }

    /// At launch and on returning to the app, at most hourly: a new map for next time, or the news that access has ended.
    private func checkHomeMapIfDue() {
        guard !mapCheckRunning, homeMapInstalled, let homeMap, let source = cloud?.mapSource,
              Date().timeIntervalSince(lastMapCheck) >= Self.mapCheckInterval else { return }
        lastMapCheck = Date()
        mapCheckRunning = true
        Task {
            defer { mapCheckRunning = false }
            do { try await homeMap.update(from: source) } catch {
                // Locking the phone partway through a download lands here, so the next return tries again.
                lastMapCheck = .distantPast
                endAccessIfRefused(error)
            }
        }
    }

    /// A map that finished downloading takes over on returning to the app, so it doesn't change in front of anyone or during a hike.
    private func adoptDownloadedMap() {
        guard state.active == nil, homeMap?.adoptStaged() == true else { return }
        selectedTrail = nil
        mapGeneration += 1
    }

    /// Someone taken off the list loses the map the next time their phone hears so. Saved hikes and photos stay.
    /// Never during a hike: the check runs again when they next return to the app.
    private func endAccessIfRefused(_ error: Error) {
        guard (error as? CloudError)?.accessEnded == true else { return }
        guard state.active == nil else { lastMapCheck = .distantPast; return }
        homeMap?.remove()
        homeMapInstalled = false
        mapDownload = .idle
        selectedHike = nil
        cloud?.disconnect()
        signInMessage = "This iPhone is no longer connected."
    }

    private var sampleMarker: URL? { disk?.directory.appendingPathComponent("using-sample") }

    func useSample() {
        if let sampleMarker { try? Data().write(to: sampleMarker, options: .atomic) }
        usingSample = true
    }

    /// Back to the first screen, to try another address. What's saved on the phone stays.
    func leaveSample() {
        if let sampleMarker { try? FileManager.default.removeItem(at: sampleMarker) }
        usingSample = false
        mapAway = false
    }

    /// Back from wherever the map went to the whole of it.
    func showWholeMap() {
        selectedHike = nil
        selectedRoute = nil
        followingLocation = false
        requestFocus(nil, follow: false)
        fitToken += 1
    }

    #if DEBUG
    private static var forgotAccounts = false
    #endif
    /// Set when the library is the signed-in account's, which is always except in tests that name a folder.
    private var accountsRoot: URL?
    /// Asks the service whose token this is. Replaced in tests.
    var emailLookup: (CloudToken) async throws -> String = { try await LiveCloudAPI(token: $0).email() }
    var saveToken: (CloudToken) -> Bool = { $0.save() }
    /// Whose library is open, once known.
    @Published private(set) var accountEmail: String?

    /// Signs in with a token from the Connect page, opening that person's own library. The first person to sign in on a phone
    /// keeps the library that was already here.
    func signIn(with token: CloudToken) async -> Bool {
        guard let accountsRoot, let disk else { return cloud?.connect(with: token) == true }
        guard let email = try? await emailLookup(token) else { return false }
        var accounts = Accounts(root: accountsRoot)
        guard accounts.signIn(as: email) else { return false }
        if accounts.directory.standardizedFileURL == disk.directory.standardizedFileURL {
            accountEmail = email
            return cloud?.connect(with: token) == true
        }
        // Another person's library. The screens start again on it, and find the token waiting.
        guard saveToken(token) else { return false }
        AppSession.shared.restart()
        return true
    }

    /// Signs out, leaving this person's hikes, waypoints and unsent changes in their library for when they sign in again.
    /// Returns what to tell the person if it can't.
    func signOut() async -> String? {
        guard let accountsRoot, let disk else { return nil }
        guard state.active == nil else { return "Finish recording first." }
        var accounts = Accounts(root: accountsRoot)
        if accounts.record.rootOwner == nil && disk.directory.standardizedFileURL == accountsRoot.standardizedFileURL {
            // This library predates accounts, so learn whose it is before leaving it, or it couldn't be found again.
            guard let token = CloudToken.load() ?? testToken, let email = try? await emailLookup(token), accounts.signIn(as: email) else {
                return "Signing out needs a connection the first time. Try again when you're online."
            }
        }
        guard accounts.signOut() else { return "Couldn't sign out. Try again." }
        cloud?.disconnect()
        AppSession.shared.restart()
        return nil
    }
    var testToken: CloudToken?

    /// Learns whose library this is while there's a connection, so signing out later works offline.
    private func learnAccount() {
        guard let accountsRoot, cloud?.isConnected == true, !usingSample else { return }
        let accounts = Accounts(root: accountsRoot)
        accountEmail = accounts.record.currentEmail
        guard accounts.record.currentEmail == nil, !accounts.record.signedOut, let token = CloudToken.load() ?? testToken else { return }
        Task {
            guard let email = try? await emailLookup(token) else { return }
            var latest = Accounts(root: accountsRoot)
            // Only if nothing changed while asking.
            guard latest.record.currentEmail == nil, !latest.record.signedOut, latest.signIn(as: email) else { return }
            accountEmail = email
        }
    }

    init(directory: URL? = nil, accountsRoot: URL? = nil, startClock: Bool = true, cloudAPI: CloudAPI? = nil, hikeActivity: HikeActivityController? = nil, tasks: TaskStore? = nil) {
        self.hikeActivity = hikeActivity
        do {
            let root = directory == nil ? accountsRoot ?? Accounts.defaultRoot : nil
            #if DEBUG
            // A UI test starts from a phone nobody has signed out of. The libraries themselves are left alone.
            // Once per launch, since signing out makes this model again in the same process.
            if let root, !Self.forgotAccounts, ProcessInfo.processInfo.arguments.contains("-SilvaForgetAccounts") {
                Self.forgotAccounts = true
                try? FileManager.default.removeItem(at: root.appendingPathComponent("accounts.json"))
            }
            #endif
            self.accountsRoot = root
            let store = try DiskStore(directory: directory ?? root.map { Accounts(root: $0).directory })
            disk = store
            #if DEBUG
            // -SilvaForgetHomeMap: a UI test drawn on the sample map starts without the home map an earlier test downloaded.
            if ProcessInfo.processInfo.environment["SILVA_TEST_MAP_FILES"] != nil || ProcessInfo.processInfo.arguments.contains("-SilvaForgetHomeMap") {
                try? FileManager.default.removeItem(at: (root ?? store.directory).appendingPathComponent("home-map", isDirectory: true))
            }
            #endif
            // The map is the same for everyone, so every account on this phone shares one copy.
            let maps = MapStore(directory: (root ?? store.directory).appendingPathComponent("home-map", isDirectory: true))
            homeMap = maps
            homeMapInstalled = maps.package != nil
            #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("-SilvaForgetSample") { leaveSample() }
            #endif
            usingSample = sampleMarker.map { FileManager.default.fileExists(atPath: $0.path) } ?? false
            #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("-SilvaSkipFirstScreen") { usingSample = false }
            if let name = ProcessInfo.processInfo.environment["SILVA_TEST_PHOTO_NAME"] { photoNamer = FixedPhotoNamer(name: name) }
            if let email = ProcessInfo.processInfo.environment["SILVA_TEST_ACCOUNT"] {
                // For trying sign-out in the simulator, where there's no real token to ask the service about.
                testToken = CloudToken(client_id: "stand-in", client_secret: "stand-in")
                emailLookup = { _ in email }
                saveToken = { _ in true }
            }
            #endif
            loadPlaces()
            restoreFollowing()
            var api = cloudAPI
            #if DEBUG
            if api == nil, let files = ProcessInfo.processInfo.environment["SILVA_TEST_MAP_FILES"] { api = TestMapConnection(folder: URL(fileURLWithPath: files)) }
            #endif
            let sync = CloudSync(disk: store, api: api)
            cloud = sync
            sync.model = self
            cloudChanges = sync.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }
            // The app's own store when this is the app, so a launch in the background with no screens shares it.
            let work = tasks ?? Self.standInTasks(in: store) ?? (directory == nil && api == nil && !AppDelegate.underTest ? TaskStore.live : nil)
                ?? TaskStore(directory: store.directory, uploads: NoTaskUploads())
            if tasks == nil, !work.isStandIn { work.connection = { [weak sync] in sync?.taskAPI } }
            self.tasks = work
            taskChanges = work.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }
            sync.alsoSync = { [weak work] asked in Task { await work?.sync(userAsked: asked) } }
            let loaded = try store.load()
            state = loaded.0
            canWrite = true
            repairOldTracks(in: store)
            store.pruneDeletedHikes()
            store.pruneDeletedPhotos()
            if loaded.recoveredBackup { notice = "Recovered the previous save." }
            if !loaded.setAside.isEmpty {
                // Its file is kept beside the library, and a copy on the hosted map is untouched.
                notice = loaded.setAside.count == 1 ? "One saved hike couldn’t be opened, so it was set aside. Everything else is here."
                    : "\(loaded.setAside.count) saved hikes couldn’t be opened, so they were set aside. Everything else is here."
            }
            if state.active?.runningSince != nil {
                // Only count checkpointed time. Time while terminated is unknown.
                state.active?.runningSince = nil
                state.active?.needsNewSegment = true
                notice = loaded.recoveredBackup ? "Recovered the previous save. Hike is paused." : "Recovered hike is paused."
                checkpoint()
            }
        } catch {
            storageIssue = "Saved data couldn’t be opened. Reopen the app to retry. Your files weren’t replaced."
        }
        gps.onLocations = { [weak self] fixes in self?.receive(fixes) }
        gpsChanges = gps.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }
        if startClock {
            clock = Timer.publish(every: 1, on: .main, in: .common).autoconnect().sink { [weak self] date in
                guard let self else { return }
                self.tick(date)
                self.cloud?.requestIfDue(at: date)
                self.fetchMissingMapIfDue()
                if self.recording, let checkpoint = self.state.active?.runningSince, date.timeIntervalSince(checkpoint) >= 15 {
                    self.checkpoint()
                }
            }
        }
    }

    /// The clock's tick. `now` moves every second while a recording's time, a followed route or a fix's freshness is shown, the
    /// last including the tick that takes the fix past `longestFixWindow`, so "GPS unavailable" and the rest still turn on time.
    /// Otherwise it moves once a minute, enough for the weather's age and the day, and an idle screen isn't redrawn every second.
    func tick(_ date: Date) {
        if countingSeconds || abs(date.timeIntervalSince(now)) >= 60 { now = date }
    }

    private var countingSeconds: Bool {
        if recording || following != nil { return true }
        guard let fix = latestFix else { return false }
        return now.timeIntervalSince(fix.timestamp) <= Self.longestFixWindow
    }

    /// Finished hikes from before November 7, 2026 were split wherever a fix implied over 6 m/s. Each is joined once, then marked.
    /// If the save fails, nothing changes and it runs again next launch.
    private func repairOldTracks(in store: DiskStore) {
        let old = state.hikes.filter { $0.breakRule == nil }.map(\.id)
        guard !old.isEmpty else { return }
        var candidate = state
        for index in candidate.hikes.indices where candidate.hikes[index].breakRule == nil { candidate.hikes[index].joinShortBreaks() }
        if (try? store.save(candidate, rewriting: Set(old))) != nil { state = candidate }
    }

    /// For looking at the task screens without a service: `SILVA_TEST_TASKS` names a file holding a role and stand-in tasks.
    /// Changes made there queue up as they would with no signal.
    private static func standInTasks(in store: DiskStore) -> TaskStore? {
        #if DEBUG
        guard let path = ProcessInfo.processInfo.environment["SILVA_TEST_TASKS"], let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
              let standIn = try? JSONDecoder().decode(TaskState.self, from: data) else { return nil }
        let folder = store.directory.appendingPathComponent("task-stand-in", isDirectory: true)
        try? FileManager.default.removeItem(at: folder)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let tasks = TaskStore(directory: folder, uploads: NoTaskUploads(), standIn: standIn)
        let noSignal = NoSignalTasks()
        tasks.connection = { noSignal }
        tasks.isStandIn = true
        return tasks
        #else
        return nil
        #endif
    }

    /// This person's part in tasks, when they have one. A guest, the sample map and a phone that isn't connected get nil and see nothing.
    var taskRole: TaskRole? { usingSample ? nil : tasks.flatMap { $0.isOn ? $0.role : nil } }

    /// What the map's button counts: for a worker what's due today, and for an assigner the reports waiting for an answer.
    var taskCount: Int {
        guard let tasks, let role = taskRole else { return 0 }
        return role == .worker ? tasks.board.today(for: tasks.me, on: tasks.today).count : tasks.board.tasks.values.filter { $0.status == .reported }.count
    }

    /// Where a report or a task made here is. A phone that hasn't moved sends no new fix, so someone standing over what they
    /// found still has their spot after the minute a photo allows.
    var taskFix: CLLocation? {
        guard let fix = latestFix, abs(now.timeIntervalSince(fix.timestamp)) <= 600 else { return nil }
        return fix
    }

    /// Whether a task has somewhere this map can show: its trail, its zone, or a spot.
    func canShowOnMap(_ task: WorkTask) -> Bool {
        guard !recordingWithoutMap else { return false }
        let place = task.place
        return place.coordinate != nil || (place.kind == "trail" && trailCatalog.trails.contains { $0.id == place.id })
            || (place.kind == "zone" && zones.contains { $0.name == place.id })
    }

    /// Lights the task's trail, outlines its zone, or marks its spot, and moves the map there.
    func showOnMap(_ task: WorkTask) {
        let place = task.place
        if place.kind == "trail", let trail = trailCatalog.trails.first(where: { $0.id == place.id }) {
            taskSpot = nil
            selectedTrail = trail.id
            focus(on: place.coordinate ?? trail.line[trail.line.count / 2])
        } else if place.kind == "zone", let zone = zones.first(where: { $0.name == place.id }) {
            taskSpot = nil
            selectedTrail = nil
            UserDefaults.standard.set(true, forKey: MapSettings.showZones)
            focus(on: place.coordinate ?? zone.labelPoint)
        } else if let coordinate = place.coordinate {
            selectedTrail = nil
            taskSpot = TaskSpot(taskID: task.id, title: task.title, kind: task.status == .reported || task.status == .dismissed ? "Report" : "Task", coordinate: coordinate)
            focus(on: coordinate)
        }
    }

    private var placesFile: URL? { disk?.directory.appendingPathComponent("shared-places.json") }

    private func loadPlaces() {
        var file = placesFile
        #if DEBUG
        if let path = ProcessInfo.processInfo.environment["SILVA_TEST_PLACES"] { file = URL(fileURLWithPath: path) }
        #endif
        guard let file, let data = try? Data(contentsOf: file), let saved = try? JSONDecoder().decode(SharedPlaces.self, from: data) else { return }
        apply(saved)
    }

    private func apply(_ value: SharedPlaces) {
        places = value
        zones = value.zones?.mapZones ?? []
        placesGeneration += 1
        if let selectedRoute, !value.routes.contains(where: { $0.id == selectedRoute }) { self.selectedRoute = nil }
        // Edited on the web, so what's been walked no longer lines up with it.
        if let current = following, let route = value.routes.first(where: { $0.id == current.routeID }), !current.matches(route) {
            if let fresh = RouteFollower(route: route, at: Date()) {
                following = fresh
                saveFollowing()
                notice = "The route changed, so distance left started over."
            } else { stopFollowing() }
        }
    }

    /// From the cloud. A failed write only means fetching again next launch.
    func updatePlaces(_ value: SharedPlaces) {
        guard value != places else { return }
        apply(value)
        if let file = placesFile, let data = try? JSONEncoder().encode(value) {
            try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        }
    }

    private var followingFile: URL? { disk?.directory.appendingPathComponent("route-following.json") }

    /// A relaunch mid-walk carries on. Anything missing, unreadable, stale or for a changed route just means no follow, and the file goes.
    private func restoreFollowing() {
        guard let followingFile, FileManager.default.fileExists(atPath: followingFile.path) else { return }
        defer { if following == nil { try? FileManager.default.removeItem(at: followingFile) } }
        guard let data = try? Data(contentsOf: followingFile),
              let saved = try? JSONDecoder().decode(RouteFollower.Saved.self, from: data),
              let route = places.routes.first(where: { $0.id == saved.routeID }),
              let restored = RouteFollower(route: route, restoring: saved, now: Date()) else { return }
        following = restored
        selectedRoute = route.id
    }

    /// Only ever this one small file, apart from the library. If a write fails, progress goes back to the last one that didn't.
    private func saveFollowing() {
        guard let following, let followingFile, let data = try? JSONEncoder().encode(following.saved(at: Date())) else { return }
        lastFollowingSave = Date()
        try? data.write(to: followingFile, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    var followReadout: RouteFollower.Readout? { following?.readout(at: now) }

    /// Draws the route and starts counting what's walked from here on.
    func startFollowing(_ route: SavedRoute) {
        guard !gps.denied else { notice = "Enable location access in Help to follow a route."; return }
        guard let fresh = RouteFollower(route: route, at: Date()) else { return }
        selectedRoute = route.id
        following = fresh
        saveFollowing()
        gps.request()
        configureGPS()
    }

    func stopFollowing() {
        following = nil
        if let followingFile { try? FileManager.default.removeItem(at: followingFile) }
        configureGPS()
    }

    private var loadedCatalog: (folder: URL, catalog: TrailCatalog)?

    /// The current map's trails and places, read once per map.
    var trailCatalog: TrailCatalog {
        guard let package = mapPackage else { return TrailCatalog() }
        if loadedCatalog?.folder != package.folder { loadedCatalog = (package.folder, TrailCatalog(package: package)) }
        return loadedCatalog?.catalog ?? TrailCatalog()
    }

    var displayedTrail: MapTrail? { trailCatalog.trails.first { $0.id == selectedTrail } }

    private func refreshTrailFacts() {
        trailFacts = displayedTrail.map { TrailFacts(trail: $0, catalog: trailCatalog, zones: zones, grid: elevationGrid) }
    }

    private var loadedGrid: (folder: URL, grid: ElevationGrid?)?

    /// The current map's ground heights, read once per map. Nil on a map from before they were packaged.
    var elevationGrid: ElevationGrid? {
        guard let package = mapPackage else { return nil }
        if loadedGrid?.folder != package.folder { loadedGrid = (package.folder, ElevationGrid(package: package)) }
        return loadedGrid?.grid
    }

    private var loadedSite: (folder: URL, site: MapSite)?

    /// The current map's credits and the names of its lidar and elevation model, read once per map.
    var mapSite: MapSite {
        guard let package = mapPackage else { return MapSite() }
        if loadedSite?.folder != package.folder { loadedSite = (package.folder, package.site) }
        return loadedSite?.site ?? MapSite()
    }

    private var loadedNotes: (folder: URL, notes: [String: MapNote])?

    /// The cards the current map's crossing and stands open, by the ID their markers carry, read once per map.
    var mapNotes: [String: MapNote] {
        guard let package = mapPackage else { return [:] }
        if loadedNotes?.folder != package.folder { loadedNotes = (package.folder, MapPlans.notes(in: package, site: mapSite)) }
        return loadedNotes?.notes ?? [:]
    }

    private var loadedOverlays: (folder: URL, overlays: [MapOverlay])?

    /// The current map's own layer switches, read once per map. None on a map from before the package listed them.
    var mapOverlays: [MapOverlay] {
        guard let package = mapPackage else { return [] }
        if loadedOverlays?.folder != package.folder { loadedOverlays = (package.folder, MapOverlay.list(in: package)) }
        return loadedOverlays?.overlays ?? []
    }

    private var loadedSlopes: (folder: URL, grid: SlopeGrid?)?

    /// The current map's slopes for Tractor Slopes, read once per map.
    var slopeGrid: SlopeGrid? {
        guard let package = mapPackage else { return nil }
        if loadedSlopes?.folder != package.folder { loadedSlopes = (package.folder, SlopeGrid(package: package)) }
        return loadedSlopes?.grid
    }

    private var loadedCanopy: (folder: URL, grid: CanopyGrid?, stands: [ForestStand])?

    /// The current map's tree heights and forest stands for Treetops' card, read once per map, when first needed.
    private var canopy: (grid: CanopyGrid?, stands: [ForestStand]) {
        guard let package = mapPackage else { return (nil, []) }
        if loadedCanopy?.folder != package.folder {
            loadedCanopy = (package.folder, CanopyGrid(package: package), ForestStand.list(in: package))
        }
        return (loadedCanopy?.grid, loadedCanopy?.stands ?? [])
    }

    /// Maps from before Treetops have no heights for its card.
    var mapHasCanopyHeights: Bool { canopy.grid != nil }

    /// Treetops' card: the trees' height at the tapped spot and the forest plan's stand there.
    var canopyReading: CanopyReading? {
        guard let spot = canopySpot else { return nil }
        let (grid, stands) = canopy
        guard let grid else { return nil }
        return CanopyReading(meters: grid.height(at: spot), stand: ForestStand.at(spot, in: stands))
    }

    /// The card's reading. Where you are follows GPS, allowing for its accuracy; until there's a fix it says it's looking.
    var slopeReading: SlopeReading? {
        guard let target = slopeTarget, let grid = slopeGrid else { return nil }
        switch target {
        case let .spot(point):
            return grid.reading(grid.check(point, radius: SlopeGrid.pickedRadius))
        case .here:
            guard let fix = slopeFix else { return SlopeReading(headline: "Finding your location…", here: "Checks the ground where you are.", nearby: nil, color: nil) }
            let point = Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude)
            return grid.reading(grid.check(point, radius: SlopeGrid.gpsRadius(fix.horizontalAccuracy)))
        }
    }

    /// A stopped tractor gets no new fixes, since GPS reports only moves of 3 m or more, so the last good one stands for
    /// several minutes rather than the 15 seconds a waypoint allows.
    var slopeFix: CLLocation? {
        guard let fix = latestFix, fix.horizontalAccuracy >= 0, fix.horizontalAccuracy <= 35,
              now.timeIntervalSince(fix.timestamp) <= 600, fix.timestamp.timeIntervalSince(now) <= 5 else { return nil }
        return fix
    }

    /// Check Slope: the ground where you are, with the map following you.
    func checkSlopeHere() {
        slopeTarget = .here
        gps.request()
        if let fix = slopeFix, !followingLocation {
            requestFocus(Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude), follow: true)
        }
    }

    func zone(at point: Coordinate) -> MapZone? { zones.first { $0.contains(point) } }
    var currentZone: MapZone? {
        guard let fix = photoFix else { return nil }
        return zone(at: Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude))
    }
    var displayedRoute: SavedRoute? { places.routes.first { $0.id == selectedRoute } }

    var recording: Bool { state.active?.isRecording == true }
    var displayedHike: Hike? { state.active ?? state.hikes.first { $0.id == selectedHike } }
    var freshFix: CLLocation? {
        guard let fix = latestFix, fix.horizontalAccuracy >= 0, fix.horizontalAccuracy <= 35,
              now.timeIntervalSince(fix.timestamp) <= 15,
              fix.timestamp.timeIntervalSince(now) <= 5 else { return nil }
        return fix
    }
    /// Where a photo was taken. A weak fix is kept with its accuracy, because under
    /// tree cover the alternative is not saving the photo at all.
    var photoFix: CLLocation? {
        guard let fix = latestFix, abs(now.timeIntervalSince(fix.timestamp)) <= 60 else { return nil }
        return fix
    }
    var locationStatus: String {
        if let issue = gps.issue { return issue }
        if gps.denied { return "Location access is off" }
        guard let fix = latestFix else { return "Finding location…" }
        if now.timeIntervalSince(fix.timestamp) > 15 || fix.timestamp.timeIntervalSince(now) > 5 { return "GPS unavailable" }
        if fix.horizontalAccuracy > 35 { return "Weak GPS signal" }
        return "GPS ±\(Int(ceil(fix.horizontalAccuracy * 3.28084))) ft"
    }
    var locationTrouble: Bool {
        gps.denied || gps.issue != nil || (latestFix != nil && freshFix == nil)
    }
    var recordingStatus: String {
        if state.active != nil { return recording ? (freshFix == nil ? "Waiting for GPS" : "Recording") : "Paused" }
        return selectedHike == nil ? "Ready" : "Saved hike"
    }

    func checkAddress(_ email: String) async throws -> Bool {
        #if DEBUG
        if let answer = ProcessInfo.processInfo.environment["SILVA_TEST_CHECK"] { return answer == "approved" }
        #endif
        return try await addressCheck.isApproved(email)
    }

    func activate() {
        foreground = true
        configureGPS()
        // The email screen asks for nothing; the map asks once it opens. On the sample, a feature asks when it needs it.
        if !usingSample && !needsFirstScreen { gps.request() }
        cloud?.start()
        learnAccount()
        // The app's own sync reads tasks whenever it runs. A stand-in has no sync behind it, so it's read here.
        if let tasks, tasks.isStandIn { Task { await tasks.sync() } }
        checkHomeMapIfDue()
        if hikeActivity == nil { hikeActivity = HikeActivityController() }
        hikeActivity?.launched(with: state.active)
    }

    func sceneChanged(_ phase: ScenePhase) {
        foreground = phase == .active
        if phase != .active { checkpoint(); hikeActivity?.show(state.active, atOnce: true); saveFollowing() }
        // A suspended app could be closed with its last checkpoint still waiting to be written.
        if phase == .background { waitForSaves() }
        // So new work is fetched before the app is next opened.
        if phase == .background { TaskRefresh.schedule() }
        configureGPS()
        // Pulling down Control Center also passes through here, so a quick return doesn't sync again.
        if phase == .active {
            now = Date()
            adoptDownloadedMap()
            cloud?.requestIfDue(at: now, every: 10)
            checkHomeMapIfDue()
            if !homeMapInstalled, homeMap?.package != nil { homeMapInstalled = true }
            // Someone looking at the screen shouldn't wait out the minute.
            if recordingWithoutMap { lastMapCheck = .distantPast; fetchMissingMapIfDue() }
        }
    }

    private func configureGPS() {
        let forRoute = following?.wantsBackgroundGPS(at: Date()) == true
        gps.configure(foreground: foreground, inBackground: (recording && storageIssue == nil) || forRoute)
    }

    func start() {
        guard storageIssue == nil, state.active == nil else { return }
        guard !gps.denied else { notice = "Enable location access in Help to record."; return }
        now = Date()
        var candidate = state
        candidate.active = Hike(name: HikeFormat.defaultName(at: now), mapRevision: revision,
                                startedAt: now, runningSince: now)
        if save(candidate) {
            selectedHike = nil
            notice = nil
            gps.request()
            configureGPS()
        }
    }

    func togglePause() {
        guard state.active != nil, storageIssue == nil else { return }
        now = Date()
        if recording { state.active?.pause(at: now) }
        else { state.active?.resume(at: now); notice = nil }
        checkpoint()
        configureGPS()
    }

    @discardableResult func finish(name: String, activity: Activity = .hike) -> Bool {
        guard var hike = state.active, storageIssue == nil else { return false }
        now = Date()
        hike.pause(at: now)
        hike.endedAt = now
        hike.activity = activity
        hike.name = cleanName(name, fallback: HikeFormat.defaultName(at: hike.startedAt, activity: activity))
        var candidate = state
        candidate.hikes.insert(hike, at: 0)
        candidate.active = nil
        guard save(candidate) else { return false }
        cloud?.markHikeChanged(hike.cloudID)
        cloud?.request()
        // Back to the idle map. The hike is first in Saved, with Show on Map.
        selectedHike = nil
        notice = nil
        configureGPS()
        return true
    }

    func discard() {
        var candidate = state
        candidate.active = nil
        if save(candidate) { selectedHike = nil; notice = nil; configureGPS() }
    }

    @discardableResult func addWaypoint(name: String, coordinate: Coordinate, accuracy: Double?, photo: Data? = nil) -> Bool {
        guard coordinate.isValid, storageIssue == nil else { return false }
        var waypoint = Waypoint(name: cleanName(name, fallback: "Waypoint \(state.waypoints.count + 1)", limit: Waypoint.maxNameLength),
                                coordinate: coordinate, createdAt: Date(), accuracy: accuracy)
        if let photo {
            do { try disk?.savePhoto(photo, for: waypoint.id); waypoint.hasPhoto = true }
            catch { storageIssue = "Couldn’t save. Free space, then retry."; return false }
        }
        var candidate = state
        candidate.waypoints.append(waypoint)
        guard save(candidate) else { return false }
        cloud?.markChanged(waypoint.cloudID)
        cloud?.request()
        if waypoint.hasPhoto == true && name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            nameFromPhoto(waypoint.id, replacing: waypoint.name)
        }
        return true
    }

    /// Saving doesn't wait for this. The guess replaces the numbered name only if nobody has renamed it meanwhile, then syncs like a rename.
    private func nameFromPhoto(_ id: UUID, replacing placeholder: String) {
        guard photoNamer.isAvailable, let url = disk?.photoURL(id) else { return }
        let namer = photoNamer
        photoNaming = Task { [weak self] in
            guard let guess = await namer.guess(url), let self,
                  self.state.waypoints.first(where: { $0.id == id })?.name == placeholder else { return }
            self.renameWaypoint(id, to: guess)
        }
    }

    /// Takes in changes made elsewhere. False means nothing was saved, so the same ones should come again.
    func applyCloudChanges(upserts: [Waypoint], removed: Set<UUID>) -> Bool {
        guard !upserts.isEmpty || !removed.isEmpty else { return true }
        var candidate = state
        candidate.waypoints.removeAll { removed.contains($0.id) }
        for waypoint in upserts {
            if let index = candidate.waypoints.firstIndex(where: { $0.id == waypoint.id }) { candidate.waypoints[index] = waypoint }
            else { candidate.waypoints.append(waypoint) }
        }
        return save(candidate)
    }

    /// Hikes changed or added elsewhere. A track never changes, so only a hike's name and kind get edited here.
    func applyCloudHikes(added: [Hike], edits: [UUID: CloudHikeEdit], removed: Set<UUID>) -> Bool {
        var candidate = state
        candidate.hikes.removeAll { removed.contains($0.id) }
        var changed = candidate.hikes.count != state.hikes.count
        var rewriting: Set<UUID> = []
        for index in candidate.hikes.indices {
            let hike = candidate.hikes[index]
            guard let edit = edits[hike.id], hike.name != edit.name || hike.kind != edit.activity else { continue }
            candidate.hikes[index].name = edit.name
            candidate.hikes[index].activity = edit.activity
            rewriting.insert(hike.id)
            changed = true
        }
        // Newest first, as Saved lists them.
        for hike in added where !candidate.hikes.contains(where: { $0.id == hike.id }) && state.active?.id != hike.id {
            candidate.hikes.insert(hike, at: candidate.hikes.firstIndex { $0.startedAt < hike.startedAt } ?? candidate.hikes.count)
            changed = true
        }
        guard changed else { return true }
        guard save(candidate, rewriting: rewriting) else { return false }
        if let selectedHike, removed.contains(selectedHike) { self.selectedHike = nil }
        return true
    }

    func photoURL(for waypoint: Waypoint) -> URL? {
        waypoint.hasPhoto == true ? disk?.photoURL(waypoint.id) : nil
    }

    @discardableResult func renameHike(_ id: UUID, to name: String) -> Bool {
        guard let index = state.hikes.firstIndex(where: { $0.id == id }) else { return false }
        var candidate = state
        candidate.hikes[index].name = cleanName(name, fallback: state.hikes[index].name)
        guard save(candidate, rewriting: [id]) else { return false }
        cloud?.markHikeChanged(candidate.hikes[index].cloudID)
        cloud?.request()
        return true
    }

    /// A name still at its default follows the new kind, so "Hike, Nov 7" becomes "Drive, Nov 7".
    @discardableResult func setActivity(_ id: UUID, to activity: Activity) -> Bool {
        guard let index = state.hikes.firstIndex(where: { $0.id == id }) else { return false }
        var candidate = state
        let hike = candidate.hikes[index]
        guard hike.activity != activity else { return true }
        if hike.name == HikeFormat.defaultName(at: hike.startedAt, activity: hike.kind) {
            candidate.hikes[index].name = HikeFormat.defaultName(at: hike.startedAt, activity: activity)
        }
        candidate.hikes[index].activity = activity
        guard save(candidate, rewriting: [id]) else { return false }
        cloud?.markHikeChanged(candidate.hikes[index].cloudID)
        cloud?.request()
        return true
    }

    @discardableResult func renameWaypoint(_ id: UUID, to name: String) -> Bool {
        guard let index = state.waypoints.firstIndex(where: { $0.id == id }) else { return false }
        var candidate = state
        candidate.waypoints[index].name = cleanName(name, fallback: state.waypoints[index].name, limit: Waypoint.maxNameLength)
        guard save(candidate) else { return false }
        cloud?.markChanged(candidate.waypoints[index].cloudID)
        cloud?.request()
        return true
    }

    @discardableResult func deleteHike(_ id: UUID) -> Bool {
        guard let index = state.hikes.firstIndex(where: { $0.id == id }) else { return false }
        var candidate = state
        let removed = candidate.hikes.remove(at: index)
        guard save(candidate) else { return false }
        undoableDeletion = .hike(removed, index: index)
        if selectedHike == id { selectedHike = nil }
        cloud?.markHikeDeleted(removed)
        cloud?.request()
        return true
    }

    @discardableResult func deleteWaypoint(_ id: UUID) -> Bool {
        guard let index = state.waypoints.firstIndex(where: { $0.id == id }) else { return false }
        var candidate = state
        let removed = candidate.waypoints.remove(at: index)
        guard save(candidate) else { return false }
        undoableDeletion = .waypoint(removed, index: index)
        cloud?.markDeleted(removed)
        cloud?.request()
        return true
    }

    @discardableResult func undoDeletion() -> Bool {
        guard let deletion = undoableDeletion else { return false }
        var candidate = state
        switch deletion {
        // A delete another device refused can already have brought it back.
        case let .hike(hike, index) where !candidate.hikes.contains { $0.id == hike.id }: candidate.hikes.insert(hike, at: min(index, candidate.hikes.count))
        case .hike: break
        case let .waypoint(waypoint, index): candidate.waypoints.insert(waypoint, at: min(index, candidate.waypoints.count))
        }
        guard save(candidate) else { return false }
        undoableDeletion = nil
        switch deletion {
        case let .waypoint(waypoint, _): cloud?.markRestored(waypoint)
        case let .hike(hike, _): cloud?.markHikeRestored(hike)
        }
        cloud?.request()
        return true
    }

    func clearUndoableDeletion() { undoableDeletion = nil }

    func locate() {
        gps.request()
        guard let fix = freshFix else { notice = "Waiting for an accurate location."; return }
        requestFocus(Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude), follow: true)
    }

    func stopFollowingLocation() { requestFocus(nil, follow: false) }

    func focus(on coordinate: Coordinate) { requestFocus(coordinate, follow: false) }

    private func requestFocus(_ coordinate: Coordinate?, follow: Bool) {
        focusFollowsLocation = follow
        focusCoordinate = coordinate
        focusToken += 1
    }

    func receive(_ fixes: [CLLocation]) {
        now = Date()
        // Also how a hike's photos go up with the screen locked, whenever there's signal.
        cloud?.requestIfDue(at: now)
        fetchMissingMapIfDue()
        var changed = false
        for fix in fixes.sorted(by: { $0.timestamp < $1.timestamp }) {
            if CLLocationCoordinate2DIsValid(fix.coordinate), fix.horizontalAccuracy >= 0,
               latestFix == nil || fix.timestamp >= latestFix!.timestamp {
                latestFix = fix
            }
            if state.active?.accept(fix, now: now) == true { changed = true }
            following?.observe(TrackPoint(fix), now: now)
        }
        if changed { checkpoint() }
        if let following {
            if now.timeIntervalSince(lastFollowingSave) >= Self.followingSaveInterval { saveFollowing() }
            if !foreground && !recording && !following.wantsBackgroundGPS(at: now) { configureGPS() }
        }
    }

    /// After an accepted fix, every 15 s while recording, and on leaving the app. Written off the main actor (`DiskStore.writer`);
    /// a failure arrives a moment later and pauses the hike as before, with its points still here for Retry.
    func checkpoint() {
        guard canWrite, let disk else { return }
        defer { hikeActivity?.show(state.active) }
        state.active?.checkpoint(at: Date())
        saveNumber += 1
        let number = saveNumber, outcome = checkpointOutcome
        disk.saveInBackground(state) { [weak self] error in
            outcome.record(number, error)
            Task { @MainActor in self?.applyCheckpointOutcome() }
        }
    }

    /// The newest checkpoint's outcome. One that a later save has overtaken doesn't count, failed or not.
    private func applyCheckpointOutcome() {
        guard let (number, error) = checkpointOutcome.take(), number == saveNumber else { return }
        if error == nil { storageIssue = nil } else { checkpointFailed() }
    }

    private func checkpointFailed() {
        state.active?.pause(at: Date())
        storageIssue = "Couldn’t save. Recording is paused. Free space, then retry."
        configureGPS()
        hikeActivity?.show(state.active)
    }

    /// Returns once every checkpoint is written, with the newest one's outcome acted on.
    func waitForSaves() {
        disk?.waitForSaves()
        applyCheckpointOutcome()
    }

    /// Retry writes at once and waits, so its answer shows straight away.
    func retrySave() {
        guard canWrite, let disk else { return }
        saveNumber += 1
        state.active?.checkpoint(at: Date())
        do { try disk.save(state); storageIssue = nil; hikeActivity?.show(state.active) } catch { checkpointFailed() }
        configureGPS()
    }

    @discardableResult private func save(_ candidate: LibraryState, rewriting: Set<UUID> = []) -> Bool {
        guard canWrite else { return false }
        saveNumber += 1
        defer { hikeActivity?.show(state.active) }
        var checkpointed = candidate
        checkpointed.active?.checkpoint(at: Date())
        do { try disk?.save(checkpointed, rewriting: rewriting); state = checkpointed; storageIssue = nil; return true }
        catch { storageIssue = "Couldn’t save. Free space, then retry."; state.active?.pause(at: Date()); configureGPS(); return false }
    }

    private func cleanName(_ value: String, fallback: String, limit: Int = 80) -> String {
        let clean = value.trimmingCharacters(in: .whitespacesAndNewlines).clipped(utf16: limit)
        return clean.isEmpty ? fallback : clean
    }
}

/// The newest background checkpoint's outcome, handed from the library's writer to the main actor.
private final class CheckpointOutcome: @unchecked Sendable {
    private let lock = NSLock()
    private var newest: (number: Int, error: Error?)?
    func record(_ number: Int, _ error: Error?) { lock.withLock { newest = (number, error) } }
    func take() -> (number: Int, error: Error?)? { lock.withLock { defer { newest = nil }; return newest } }
}
