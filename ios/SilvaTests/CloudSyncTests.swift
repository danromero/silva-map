import AuthenticationServices
import XCTest
@testable import Silva

/// Behaves as the service does for what the phone relies on, and can be made to fail.
@MainActor final class FakeCloud: CloudAPI {
    var rows: [String: RemoteWaypoint] = [:]
    var files: [String: Data] = [:]
    var seq = 0
    var failPush = false
    var failPull = false
    var failUpload = false
    var pushed: [OutgoingWaypoint] = []
    var pageSize = 100
    var duringPush: (() -> Void)?
    var duringPull: (() -> Void)?
    var pulls = 0
    var hikeRows: [String: RemoteHike] = [:]
    var pushedHikes: [OutgoingHike] = []
    var failHikePull = false
    var failHikePush = false
    var failDownload: Int?
    var duringTrackUpload: (() -> Void)?
    var trackUploads = 0
    var hikePageSize = 100
    var zonesReply: ZoneDocument?
    var routesReply: [SavedRoute]?
    var placesFetches = 0
    /// Records the service turns down with a 400, as it does a request it can't take, failing the whole request they're in.
    var refuse: Set<String> = []
    var refusedRequests = 0

    func zones() async throws -> ZoneDocument {
        placesFetches += 1
        guard let zonesReply else { throw CloudError.refused(503) }
        return zonesReply
    }

    func routes() async throws -> [SavedRoute] {
        guard let routesReply else { throw CloudError.refused(503) }
        return routesReply
    }

    /// A hike saved elsewhere, as the service would list it. With `points`, its track is stored too.
    @discardableResult func addRemoteHike(id: String = UUID().uuidString.lowercased(), name: String, activity: String = "hike", deleted: Bool = false,
                                          started: Double = 1_800_000_000_000, segments: [[TrackPoint]]? = nil, hash: String? = nil) throws -> String {
        seq += 1
        var trackHash = hash ?? hikeRows[id]?.track_hash
        if let segments {
            let file = try CloudTrack.encode(segments)
            trackHash = CloudSync.sha256(file)
            files[trackHash!] = file
        }
        hikeRows[id] = RemoteHike(id: id, name: name, activity: activity, map_revision: "v0034", started_at: started, ended_at: started + 600_000,
                                  distance_m: 1200, active_seconds: 600, track_hash: trackHash, deleted: deleted, seq: seq)
        return id
    }

    func pullHikes(since: Int) async throws -> HikePullPage {
        if failHikePull { throw CloudError.refused(503) }
        let later = hikeRows.values.filter { $0.seq > since }.sorted { $0.seq < $1.seq }
        let page = Array(later.prefix(hikePageSize))
        return HikePullPage(changes: page, cursor: page.last?.seq ?? since, more: later.count > page.count)
    }

    func pushHikes(_ changes: [OutgoingHike]) async throws -> [PushResult] {
        if failHikePush { throw CloudError.refused(503) }
        if changes.contains(where: { refuse.contains($0.id) }) { refusedRequests += 1; throw CloudError.refused(400) }
        pushedHikes += changes
        return changes.map { change in
            let current = hikeRows[change.id]
            if current == nil && change.deleted { return PushResult(id: change.id, seq: 0, status: "unchanged") }
            if !change.deleted, let hash = change.track_hash, files[hash] == nil { return PushResult(id: change.id, seq: 0, status: "missing_file") }
            if let current, change.deleted, !current.deleted, change.base_seq < current.seq { return PushResult(id: change.id, seq: current.seq, status: "kept") }
            if let current, change.base_seq == 0 { return PushResult(id: change.id, seq: current.seq, status: "exists") }
            seq += 1
            hikeRows[change.id] = RemoteHike(id: change.id, name: change.name, activity: change.activity, map_revision: change.map_revision, started_at: change.started_at, ended_at: change.ended_at,
                                             distance_m: change.distance_m, active_seconds: change.active_seconds, track_hash: current?.track_hash ?? change.track_hash, deleted: change.deleted, seq: seq)
            return PushResult(id: change.id, seq: seq, status: "applied")
        }
    }

    func uploadTrack(_ data: Data, hash: String) async throws {
        if failUpload { throw CloudError.refused(503) }
        XCTAssertEqual(CloudSync.sha256(data), hash)
        trackUploads += 1
        duringTrackUpload?()
        duringTrackUpload = nil
        files[hash] = data
    }

    func addRemote(id: String = UUID().uuidString.lowercased(), name: String, deleted: Bool = false, photo: Data? = nil) -> String {
        seq += 1
        var hash: String?
        if let photo { hash = CloudSync.sha256(photo); files[hash!] = photo }
        rows[id] = RemoteWaypoint(id: id, name: name, latitude: 36.755, longitude: -92.144, accuracy: nil, photo_hash: hash, thumb_hash: nil, created_at: 1_800_000_000_000, deleted: deleted, seq: seq)
        return id
    }

    func pull(since: Int) async throws -> PullPage {
        pulls += 1
        duringPull?()
        duringPull = nil
        if failPull { throw CloudError.refused(503) }
        let later = rows.values.filter { $0.seq > since }.sorted { $0.seq < $1.seq }
        let page = Array(later.prefix(pageSize))
        return PullPage(changes: page, cursor: page.last?.seq ?? since, more: later.count > page.count)
    }

    func push(_ changes: [OutgoingWaypoint]) async throws -> [PushResult] {
        if failPush { throw CloudError.refused(503) }
        if changes.contains(where: { refuse.contains($0.id) }) { refusedRequests += 1; throw CloudError.refused(400) }
        duringPush?()
        duringPush = nil
        pushed += changes
        return changes.map { change in
            if let hash = change.photo_hash, !change.deleted, files[hash] == nil { return PushResult(id: change.id, seq: 0, status: "missing_file") }
            if let current = rows[change.id], change.deleted, !current.deleted, change.base_seq < current.seq {
                return PushResult(id: change.id, seq: current.seq, status: "kept")
            }
            seq += 1
            rows[change.id] = RemoteWaypoint(id: change.id, name: change.name, latitude: change.latitude, longitude: change.longitude, accuracy: change.accuracy, photo_hash: change.photo_hash, thumb_hash: change.thumb_hash, created_at: change.created_at, deleted: change.deleted, seq: seq)
            return PushResult(id: change.id, seq: seq, status: "applied")
        }
    }

    func upload(_ data: Data, hash: String) async throws {
        if failUpload { throw CloudError.refused(503) }
        XCTAssertEqual(CloudSync.sha256(data), hash)
        files[hash] = data
    }

    func download(hash: String) async throws -> Data {
        if let failDownload { throw CloudError.refused(failDownload) }
        guard let data = files[hash] else { throw CloudError.refused(404) }
        return data
    }
}

@MainActor final class CloudSyncTests: XCTestCase {
    var directory: URL!
    var cloud: FakeCloud!
    let place = Coordinate(latitude: 36.755, longitude: -92.144)
    let jpeg = UIGraphicsImageRenderer(size: CGSize(width: 600, height: 800)).jpegData(withCompressionQuality: 0.8) { context in
        UIColor.green.setFill(); context.fill(CGRect(x: 0, y: 0, width: 600, height: 800))
    }

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        cloud = FakeCloud()
    }

    override func tearDown() async throws { try? FileManager.default.removeItem(at: directory) }

    /// With location allowed the simulator delivers real fixes, and each can start a sync, so these tests take fixes only from themselves.
    func app() -> AppModel {
        let model = AppModel(directory: directory, startClock: false, cloudAPI: cloud)
        model.gps.onLocations = nil
        return model
    }

    func testPhotoIsStoredBeforeTheRecordAndCarriesItsHash() async throws {
        let model = app()
        XCTAssertTrue(model.addWaypoint(name: "Fallen birch", coordinate: place, accuracy: 5, photo: jpeg))
        await model.cloud!.sync()
        let change = try XCTUnwrap(cloud.pushed.first)
        XCTAssertEqual(change.name, "Fallen birch")
        XCTAssertEqual(change.photo_hash, CloudSync.sha256(jpeg))
        XCTAssertNotNil(cloud.files[change.photo_hash!])
        let thumb = try XCTUnwrap(cloud.files[try XCTUnwrap(change.thumb_hash)])
        XCTAssertLessThan(thumb.count, jpeg.count + 1)
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        XCTAssertEqual(change.id, change.id.lowercased(), "The service only accepts lowercase IDs")
    }

    func testOfflinePhotoStaysLocalAndUploadsWhenTheNetworkReturns() async throws {
        let model = app()
        cloud.failUpload = true
        cloud.failPush = true
        cloud.failPull = true
        XCTAssertTrue(model.addWaypoint(name: "Offline", coordinate: place, accuracy: 5, photo: jpeg))
        await model.cloud!.sync()
        XCTAssertEqual(model.cloud!.status, .waiting)
        XCTAssertEqual(model.state.waypoints.map(\.name), ["Offline"], "Failing to sync changes nothing here")
        XCTAssertEqual(model.cloud!.waitingCount, 1)
        XCTAssertTrue(cloud.rows.isEmpty)
        cloud.failUpload = false
        cloud.failPush = false
        cloud.failPull = false
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows.values.map(\.name), ["Offline"])
        XCTAssertEqual(model.cloud!.waitingCount, 0)
    }

    func testUnsentWorkSurvivesRestart() async throws {
        do {
            cloud.failPush = true
            let model = app()
            model.addWaypoint(name: "Before restart", coordinate: place, accuracy: 5)
            await model.cloud!.sync()
        }
        cloud.failPush = false
        let model = app()
        XCTAssertEqual(model.cloud!.waitingCount, 1)
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows.values.map(\.name), ["Before restart"])
    }

    func testExistingWaypointsUploadOnFirstSync() async throws {
        let pin = Waypoint(name: "Old", coordinate: place, createdAt: Date())
        try DiskStore(directory: directory).save(LibraryState(waypoints: [pin]))
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows[pin.cloudID]?.name, "Old")
    }

    func testWebPinAppearsAndSurvivesRestart() async throws {
        let id = cloud.addRemote(name: "From the web")
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.map(\.name), ["From the web"])
        XCTAssertEqual(model.state.waypoints.first?.cloudID, id)
        let again = app()
        XCTAssertEqual(again.state.waypoints.map(\.name), ["From the web"])
        await again.cloud!.sync()
        XCTAssertEqual(again.state.waypoints.count, 1, "Pulling again doesn't duplicate it")
        XCTAssertTrue(cloud.pushed.isEmpty, "A pin from the cloud isn't sent back")
    }

    func testRemoteRenameAndDeleteApply() async throws {
        let id = cloud.addRemote(name: "First")
        let model = app()
        await model.cloud!.sync()
        _ = cloud.addRemote(id: id, name: "Renamed on the web")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.map(\.name), ["Renamed on the web"])
        _ = cloud.addRemote(id: id, name: "Renamed on the web", deleted: true)
        await model.cloud!.sync()
        XCTAssertTrue(model.state.waypoints.isEmpty)
        XCTAssertTrue(try DiskStore(directory: directory).load().0.waypoints.isEmpty)
    }

    func testUnsentLocalEditWinsOverARemoteChange() async throws {
        let id = cloud.addRemote(name: "Original")
        let model = app()
        await model.cloud!.sync()
        let local = try XCTUnwrap(model.state.waypoints.first)
        XCTAssertTrue(model.renameWaypoint(local.id, to: "Edited on the phone"))
        _ = cloud.addRemote(id: id, name: "Edited on the web")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.first?.name, "Edited on the phone")
        XCTAssertEqual(cloud.rows[id]?.name, "Edited on the phone")
        XCTAssertEqual(cloud.pushed.last?.base_seq, 1, "The service sees this was based on an older version")
    }

    func testEditDuringAPushIsSentNextAndNotLost() async throws {
        let model = app()
        model.addWaypoint(name: "First", coordinate: place, accuracy: 5)
        let id = try XCTUnwrap(model.state.waypoints.first).id
        cloud.duringPush = { _ = model.renameWaypoint(id, to: "Second") }
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.first?.name, "Second", "The edit survives the pull")
        XCTAssertEqual(model.cloud!.waitingCount, 1)
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows[model.state.waypoints[0].cloudID]?.name, "Second")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
    }

    func testLocalDeleteReachesTheServiceAndUndoRestores() async throws {
        let model = app()
        model.addWaypoint(name: "Going", coordinate: place, accuracy: 5)
        await model.cloud!.sync()
        let pin = try XCTUnwrap(model.state.waypoints.first)
        XCTAssertTrue(model.deleteWaypoint(pin.id))
        XCTAssertEqual(model.cloud!.waitingCount, 1)
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows[pin.cloudID]?.deleted, true)
        XCTAssertTrue(model.state.waypoints.isEmpty, "It doesn't come back from the pull")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        XCTAssertTrue(model.undoDeletion())
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows[pin.cloudID]?.deleted, false)
        XCTAssertEqual(model.state.waypoints.map(\.id), [pin.id])
    }

    func testDeleteRefusedForALaterEditBringsTheEditBack() async throws {
        let id = cloud.addRemote(name: "Original")
        let model = app()
        await model.cloud!.sync()
        let pin = try XCTUnwrap(model.state.waypoints.first)
        _ = cloud.addRemote(id: id, name: "Edited on the web")
        model.deleteWaypoint(pin.id)
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows[id]?.deleted, false)
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.map(\.name), ["Edited on the web"], "Nothing is lost")
        XCTAssertTrue(model.cloud!.state.tombstones.isEmpty)
    }

    func testMissingFileIsSentAgain() async throws {
        let model = app()
        model.addWaypoint(name: "Photo", coordinate: place, accuracy: 5, photo: jpeg)
        await model.cloud!.sync()
        let pin = try XCTUnwrap(model.state.waypoints.first)
        cloud.files.removeAll()
        model.renameWaypoint(pin.id, to: "Renamed")
        await model.cloud!.sync()
        XCTAssertEqual(model.cloud!.waitingCount, 1, "The service asked for its file")
        await model.cloud!.sync()
        XCTAssertNotNil(cloud.files[CloudSync.sha256(jpeg)])
        XCTAssertEqual(model.cloud!.waitingCount, 0)
    }

    func testRemotePhotoIsFetchedAndCheckedAgainstItsHash() async throws {
        _ = cloud.addRemote(name: "Photo elsewhere", photo: jpeg)
        let model = app()
        await model.cloud!.sync()
        let pin = try XCTUnwrap(model.state.waypoints.first)
        XCTAssertEqual(try Data(contentsOf: try XCTUnwrap(model.photoURL(for: pin))), jpeg)
        let before = model.cloud!.status
        let badID = cloud.addRemote(name: "Corrupt", photo: jpeg + Data([1]))
        cloud.files[cloud.rows[badID]!.photo_hash!] = Data([9, 9])
        await model.cloud!.sync()
        let bad = try XCTUnwrap(model.state.waypoints.first { $0.cloudID == badID })
        XCTAssertFalse(FileManager.default.fileExists(atPath: try XCTUnwrap(model.photoURL(for: bad)).path), "A bad download isn't kept")
        XCTAssertEqual(model.cloud!.status, before, "With nothing to send, the row keeps the last success")
    }

    func testPagingReachesEverythingAndPositionIsKept() async throws {
        for index in 0..<7 { _ = cloud.addRemote(name: "Pin \(index)") }
        cloud.pageSize = 3
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.count, 7)
        XCTAssertEqual(model.cloud!.state.cursor, 7)
        XCTAssertEqual(app().cloud!.state.cursor, 7)
    }

    func testPullFailureDoesNotAdvanceOrChangeAnything() async throws {
        _ = cloud.addRemote(name: "Later")
        cloud.failPull = true
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(model.cloud!.state.cursor, 0)
        XCTAssertTrue(model.state.waypoints.isEmpty)
    }

    func testRecordingInProgressIsUntouchedAndNeverSent() async throws {
        let model = app()
        model.start()
        XCTAssertNotNil(model.state.active)
        let active = model.state.active
        _ = cloud.addRemote(name: "During a hike")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.active?.id, active?.id)
        XCTAssertEqual(model.state.waypoints.map(\.name), ["During a hike"])
        XCTAssertTrue(cloud.pushed.isEmpty)
    }

    func testDamagedStateOnlyMeansResending() async throws {
        let model = app()
        model.addWaypoint(name: "Pin", coordinate: place, accuracy: 5)
        await model.cloud!.sync()
        try Data("not json".utf8).write(to: directory.appendingPathComponent("sync-state.json"))
        let again = app()
        XCTAssertEqual(again.state.waypoints.map(\.name), ["Pin"])
        await again.cloud!.sync()
        XCTAssertEqual(again.state.waypoints.count, 1)
    }

    /// Lets a sync started by request() run, since it goes through a Task.
    func settle() async {
        for _ in 0..<20 { await Task.yield(); try? await Task.sleep(for: .milliseconds(10)) }
    }

    /// On November 7 the phone synced every 3 s as it moved between Wi-Fi and cellular addresses.
    func testNetworkChangesSyncOnlyWhenComingBackOnline() async throws {
        let model = app()
        let sync = try XCTUnwrap(model.cloud)
        sync.networkChanged(usable: true)
        sync.networkChanged(usable: true)
        sync.networkChanged(usable: true)
        await settle()
        XCTAssertEqual(cloud.pulls, 0, "Changing between usable networks isn't a reason to sync")
        sync.networkChanged(usable: false)
        await settle()
        XCTAssertEqual(cloud.pulls, 0)
        sync.networkChanged(usable: true)
        await settle()
        XCTAssertEqual(cloud.pulls, 1, "Coming back online is")
    }

    func testReturningToTheAppSyncsAtMostEveryTenSeconds() async throws {
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(cloud.pulls, 1)
        model.sceneChanged(.active)
        await settle()
        XCTAssertEqual(cloud.pulls, 1, "Control Center passes through the app becoming active")
        model.cloud!.requestIfDue(at: Date().addingTimeInterval(11), every: 10)
        await settle()
        XCTAssertEqual(cloud.pulls, 2)
    }

    func testRoutineCheckLeavesTheRowAloneAndSendingShowsSyncing() async throws {
        let model = app()
        await model.cloud!.sync()
        let first = model.cloud!.status
        guard case .synced = first else { return XCTFail("Status \(first)") }
        var during: CloudSync.Status?
        cloud.duringPull = { during = model.cloud!.status }
        await model.cloud!.sync()
        XCTAssertEqual(during, first, "Nothing to send, so no Syncing")
        // Saving also starts a sync of its own, so whichever sends it records what the row said.
        cloud.duringPush = { during = model.cloud!.status }
        model.addWaypoint(name: "New", coordinate: place, accuracy: 5)
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(during, .syncing, "Something to send shows Syncing")
        cloud.duringPull = { during = model.cloud!.status }
        await model.cloud!.sync(userAsked: true)
        XCTAssertEqual(during, .syncing, "Pull to refresh shows it too")
    }

    func testFailedCheckWithSomethingWaitingSaysSoAndTheLastSyncSurvivesRestart() async throws {
        let model = app()
        await model.cloud!.sync()
        guard case .synced = app().cloud!.status else { return XCTFail("A restart starts at the last success") }
        cloud.failPush = true
        model.addWaypoint(name: "Waiting", coordinate: place, accuracy: 5)
        await model.cloud!.sync()
        XCTAssertEqual(model.cloud!.status, .waiting)
        XCTAssertEqual(model.cloud!.waitingCount, 1)
    }

    func testWithoutATokenNothingHappens() async throws {
        let model = AppModel(directory: directory, startClock: false)
        model.addWaypoint(name: "Local only", coordinate: place, accuracy: 5)
        await model.cloud?.sync()
        XCTAssertEqual(model.cloud?.status, .off)
        XCTAssertEqual(model.state.waypoints.map(\.name), ["Local only"])
    }

    func testCallbackGivesATokenOnlyFromTheRightAddress() {
        let good = CloudToken(callback: URL(string: "\(Deployment.urlScheme)://connected#id=abc.access&secret=s%2F3%2Bcret%3D")!)
        XCTAssertEqual(good, CloudToken(client_id: "abc.access", client_secret: "s/3+cret="))
        for bad in ["https://connected#id=a&secret=b", "\(Deployment.urlScheme)://other#id=a&secret=b", "\(Deployment.urlScheme)://connected", "\(Deployment.urlScheme)://connected#id=a", "\(Deployment.urlScheme)://connected#secret=b", "\(Deployment.urlScheme)://connected#id=&secret="] {
            XCTAssertNil(CloudToken(callback: URL(string: bad)!), bad)
        }
    }

    func testFirstScreenShowsOnlyWithoutAConnection() {
        XCTAssertTrue(AppModel(directory: directory, startClock: false).needsFirstScreen)
        XCTAssertFalse(AppModel(directory: directory, startClock: false, cloudAPI: cloud).needsFirstScreen)
    }

    func testACanceledSignInStillSaysSomething() {
        XCTAssertEqual(WebSignIn.message(for: ASWebAuthenticationSessionError(.canceledLogin)), "Sign-in didn't finish. Tap Continue to try again.")
        XCTAssertEqual(WebSignIn.message(for: CloudError.unreadable), "Couldn't finish signing in. Try again.")
    }

    func testAddressCheckAnswerComesThroughAndErrorsSurface() async throws {
        let model = AppModel(directory: directory, startClock: false)
        model.addressCheck = AddressCheck { $0 == "yes@example.com" }
        let yes = try await model.checkAddress("yes@example.com")
        let no = try await model.checkAddress("no@example.com")
        XCTAssertTrue(yes)
        XCTAssertFalse(no)
        model.addressCheck = AddressCheck { _ in throw CloudError.refused(429) }
        do { _ = try await model.checkAddress("yes@example.com"); XCTFail("Should throw") } catch { }
    }

    // MARK: Hikes

    let hikeStart = Date(timeIntervalSince1970: 1_800_000_000)

    /// Five fixes in two pieces, with everything a fix can carry on all but the last, which has only time and accuracy.
    func points() -> [[TrackPoint]] {
        var fixes = (0..<5).map { TrackPoint(Track.moving(hikeStart, Double($0) * 2.125, metersNorth: Double($0) * 6.5, speed: 3.25)) }
        fixes[4].altitude = nil
        fixes[4].verticalAccuracy = nil
        fixes[4].speed = nil
        return [Array(fixes[0..<3]), Array(fixes[3...])]
    }

    func finishedHike(_ name: String = "Drive, Sep", activity: Activity? = .drive) -> Hike {
        var hike = Hike(name: name, activity: activity, mapRevision: "v0034", startedAt: hikeStart, endedAt: hikeStart.addingTimeInterval(120), segments: points())
        hike.distanceMeters = 26
        hike.activeSeconds = 120
        return hike
    }

    /// An app launched with these hikes already saved, as on a phone updating to the build with hike sync.
    func app(saved hikes: [Hike]) throws -> AppModel {
        try DiskStore(directory: directory).save(LibraryState(hikes: hikes))
        return app()
    }

    func testFinishedHikeUploadsItsTrackThenItsDetails() async throws {
        let hike = finishedHike()
        let model = try app(saved: [hike])
        XCTAssertEqual(model.cloud!.waitingCount, 1, "A hike saved before this build counts as unsent")
        await model.cloud!.sync()
        let sent = try XCTUnwrap(cloud.pushedHikes.first)
        XCTAssertEqual(sent.id, hike.cloudID)
        XCTAssertEqual(sent.id, sent.id.lowercased(), "The service only accepts lowercase IDs")
        XCTAssertEqual(sent.name, "Drive, Sep")
        XCTAssertEqual(sent.activity, "drive")
        XCTAssertEqual(sent.map_revision, "v0034")
        XCTAssertEqual(sent.started_at, 1_800_000_000_000)
        XCTAssertEqual(sent.ended_at, 1_800_000_120_000)
        XCTAssertEqual(sent.distance_m, 26)
        XCTAssertEqual(sent.active_seconds, 120)
        XCTAssertEqual(sent.point_count, 5)
        XCTAssertEqual(sent.segment_count, 2)
        XCTAssertFalse(sent.deleted)
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        await model.cloud!.sync()
        XCTAssertEqual(cloud.pushedHikes.count, 1, "It isn't sent again")
        XCTAssertEqual(cloud.trackUploads, 1)
    }

    func testUploadedTrackKeepsEveryFixAsSaved() async throws {
        let model = try app(saved: [finishedHike()])
        await model.cloud!.sync()
        let file = try XCTUnwrap(cloud.files[try XCTUnwrap(cloud.pushedHikes.first?.track_hash)])
        let track = try CloudTrack.decode(file)
        let original = points()
        XCTAssertEqual(track.map(\.count), [3, 2], "Pieces stay separate")
        for (got, want) in zip(track.flatMap { $0 }, original.flatMap { $0 }) {
            XCTAssertEqual(got.coordinate, want.coordinate)
            XCTAssertEqual(got.timestamp.timeIntervalSince1970, want.timestamp.timeIntervalSince1970, accuracy: 0.000_001)
            XCTAssertEqual(got.accuracy, want.accuracy)
            XCTAssertEqual(got.altitude, want.altitude)
            XCTAssertEqual(got.verticalAccuracy, want.verticalAccuracy)
            XCTAssertEqual(got.speed, want.speed)
        }
        XCTAssertNil(track[1][1].altitude, "What wasn't saved stays absent")
        XCTAssertEqual(track[0][0].speed, 3.25)
    }

    func testTrackFileIsStandardGzipOfReadableJSON() throws {
        XCTAssertEqual(CloudTrack.crc32(Data("123456789".utf8)), 0xcbf4_3926, "The published check value")
        let file = try CloudTrack.encode(points())
        XCTAssertEqual(Array(file.prefix(4)), [0x1f, 0x8b, 8, 0])
        let json = try JSONSerialization.jsonObject(with: try CloudTrack.gunzip(file)) as? [String: Any]
        XCTAssertEqual(json?["format"] as? Int, 1)
        let first = try XCTUnwrap(((json?["segments"] as? [[[String: Any]]])?.first?.first))
        XCTAssertEqual(first["timestamp"] as? Double, 1_800_000_000, "Unix seconds")
        XCTAssertEqual((first["coordinate"] as? [String: Double])?["latitude"], 36.755)
        XCTAssertEqual(try CloudTrack.encode(points()), file, "The same track always makes the same file")
        // Set this to check the file with other tools.
        if let path = ProcessInfo.processInfo.environment["TRACK_SAMPLE_OUT"] { try file.write(to: URL(fileURLWithPath: path)) }
    }

    func testAnOlderHikeReadsAsAHike() async throws {
        let model = try app(saved: [finishedHike(activity: nil)])
        await model.cloud!.sync()
        XCTAssertEqual(cloud.pushedHikes.first?.activity, "hike")
    }

    func testAClockThatMovedBackCannotJamTheUpload() async throws {
        var hike = finishedHike()
        hike.endedAt = hike.startedAt.addingTimeInterval(-3600)
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        XCTAssertEqual(cloud.pushedHikes.first?.ended_at, cloud.pushedHikes.first?.started_at)
    }

    func testRepairedTrackIsWhatUploads() async throws {
        let old = Track.oldRide(hikeStart)
        let model = try app(saved: [old])
        await model.cloud!.sync()
        let file = try XCTUnwrap(cloud.files[try XCTUnwrap(cloud.pushedHikes.first?.track_hash)])
        XCTAssertEqual(try CloudTrack.decode(file).count, 2, "Launch repairs it before anything syncs")
        XCTAssertEqual(cloud.pushedHikes.first?.segment_count, 2)
        XCTAssertEqual(cloud.pushedHikes.first?.distance_m, model.state.hikes[0].distanceMeters)
    }

    func testRecordingInProgressNeverGoesUpAndFinishingSendsIt() async throws {
        let model = app()
        model.start()
        await model.cloud!.sync()
        XCTAssertTrue(cloud.pushedHikes.isEmpty)
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        XCTAssertTrue(model.finish(name: "Done", activity: .run))
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.pushedHikes.map(\.name), ["Done"])
        XCTAssertEqual(cloud.pushedHikes.first?.activity, "run")
    }

    func testWebRenameReachesThePhoneAndSurvivesRestart() async throws {
        let hike = finishedHike("Drive, Sep")
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        try cloud.addRemoteHike(id: hike.cloudID, name: "UTV ride", activity: "drive")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.map(\.name), ["UTV ride"])
        XCTAssertEqual(model.state.hikes[0].segments, hike.segments, "The track doesn't change")
        XCTAssertEqual(app().state.hikes.map(\.name), ["UTV ride"], "It's saved")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        XCTAssertEqual(cloud.pushedHikes.count, 1, "A rename from the cloud isn't sent back")
    }

    func testKindSyncsBothWays() async throws {
        let hike = finishedHike(activity: nil)
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        try cloud.addRemoteHike(id: hike.cloudID, name: hike.name, activity: "ruck")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes[0].kind, .ruck)
        XCTAssertTrue(model.setActivity(hike.id, to: .walk))
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.activity, "walk")
        try cloud.addRemoteHike(id: hike.cloudID, name: hike.name, activity: "unicycle")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes[0].kind, .hike, "A kind from a later version reads as a hike")
    }

    func testRenameOnThePhoneReachesTheService() async throws {
        let hike = finishedHike()
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        XCTAssertTrue(model.renameHike(hike.id, to: "Renamed here"))
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.name, "Renamed here")
        XCTAssertEqual(cloud.trackUploads, 1, "The track isn't sent again for a rename")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
    }

    func testUnsentRenameWinsOverARemoteOne() async throws {
        let hike = finishedHike("Original")
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        cloud.failHikePush = true
        XCTAssertTrue(model.renameHike(hike.id, to: "On the phone"))
        await model.cloud!.sync()
        await settle()
        cloud.failHikePush = false
        try cloud.addRemoteHike(id: hike.cloudID, name: "On the web")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes[0].name, "On the phone")
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.name, "On the phone")
    }

    func testRenameDuringTheUploadStaysUnsent() async throws {
        let hike = finishedHike("First")
        let model = try app(saved: [hike])
        cloud.duringTrackUpload = { _ = model.renameHike(hike.id, to: "Second") }
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes[0].name, "Second", "The edit survives the pull")
        XCTAssertEqual(model.cloud!.waitingCount, 1)
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.name, "Second")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
    }

    func testFailingToSyncChangesNothingAndUnsentWorkSurvivesRestart() async throws {
        let hike = finishedHike()
        cloud.failUpload = true
        do {
            let model = try app(saved: [hike])
            await model.cloud!.sync()
            XCTAssertEqual(model.cloud!.status, .waiting)
            XCTAssertEqual(model.state.hikes.map(\.id), [hike.id])
            XCTAssertTrue(cloud.hikeRows.isEmpty, "Details wait for the track")
        }
        cloud.failUpload = false
        let model = app()
        XCTAssertEqual(model.cloud!.waitingCount, 1)
        await model.cloud!.sync()
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.name, hike.name)
    }

    func testMissingTrackIsSentAgain() async throws {
        let hike = finishedHike()
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        cloud.files.removeAll()
        XCTAssertTrue(model.renameHike(hike.id, to: "Renamed"))
        await model.cloud!.sync()
        await settle()
        await model.cloud!.sync()
        XCTAssertEqual(cloud.trackUploads, 2)
        XCTAssertEqual(model.cloud!.waitingCount, 0)
    }

    func testRemoteDeleteRemovesTheHikeHere() async throws {
        let hike = finishedHike()
        let model = try app(saved: [hike])
        model.selectedHike = hike.id
        await model.cloud!.sync()
        try cloud.addRemoteHike(id: hike.cloudID, name: hike.name, deleted: true)
        await model.cloud!.sync()
        XCTAssertTrue(model.state.hikes.isEmpty)
        XCTAssertNil(model.selectedHike)
        XCTAssertTrue(try DiskStore(directory: directory).load().0.hikes.isEmpty)
    }

    func testHikeDeleteReachesTheServiceAndUndoRestores() async throws {
        let hike = finishedHike()
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        XCTAssertTrue(model.deleteHike(hike.id))
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.deleted, true)
        XCTAssertTrue(model.state.hikes.isEmpty, "It doesn't come back from the pull")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        XCTAssertTrue(model.undoDeletion())
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.deleted, false)
        XCTAssertEqual(model.state.hikes.map(\.id), [hike.id])
    }

    func testDeletingAHikeThatNeverWentUpFinishesQuietly() async throws {
        let hike = finishedHike()
        cloud.failHikePush = true
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        XCTAssertTrue(model.deleteHike(hike.id))
        await settle()
        cloud.failHikePush = false
        cloud.hikeRows.removeAll()
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        XCTAssertTrue(model.cloud!.state.hikeTombstones.isEmpty)
        XCTAssertTrue(cloud.hikeRows.isEmpty)
    }

    func testDeleteRefusedForALaterEditBringsItBack() async throws {
        let hike = finishedHike("Original")
        let model = try app(saved: [hike])
        await model.cloud!.sync()
        try cloud.addRemoteHike(id: hike.cloudID, name: "Edited on the web")
        XCTAssertTrue(model.deleteHike(hike.id))
        await model.cloud!.sync()
        await settle()
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.map(\.name), ["Edited on the web"], "Nothing is lost")
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.deleted, false)
        XCTAssertTrue(model.undoDeletion(), "Undo after it came back doesn't add a second copy")
        XCTAssertEqual(model.state.hikes.count, 1)
        XCTAssertNil(model.storageIssue)
    }

    func testAHikeFromElsewhereDownloadsWithItsWholeTrack() async throws {
        let older = finishedHike("Already here")
        let model = try app(saved: [older])
        let newer = hikeStart.addingTimeInterval(86_400).timeIntervalSince1970 * 1000
        let id = try cloud.addRemoteHike(name: "From the other phone", activity: "walk", started: newer, segments: points())
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.map(\.name), ["From the other phone", "Already here"], "Newest first")
        let hike = model.state.hikes[0]
        XCTAssertEqual(hike.cloudID, id)
        XCTAssertEqual(hike.kind, .walk)
        XCTAssertEqual(hike.segments.map(\.count), [3, 2])
        XCTAssertEqual(hike.distanceMeters, 1200)
        XCTAssertEqual(hike.activeSeconds, 600)
        XCTAssertNotNil(hike.endedAt)
        XCTAssertEqual(app().state.hikes.map(\.name), ["From the other phone", "Already here"], "It's saved")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.count, 2, "Pulling again doesn't duplicate it")
        XCTAssertEqual(cloud.pushedHikes.map(\.name), ["Already here"], "A hike from the cloud isn't sent back")
    }

    func testAnOverlongNameFromElsewhereCannotBreakTheLibrary() async throws {
        try cloud.addRemoteHike(name: String(repeating: "x", count: 200), segments: points())
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.first?.name.count, 80)
        XCTAssertNil(model.storageIssue)
    }

    func testAMissingTrackIsSkippedButATemporaryFailureIsRetried() async throws {
        try cloud.addRemoteHike(name: "Track gone", hash: String(repeating: "a", count: 64))
        let kept = try cloud.addRemoteHike(name: "Later", segments: points())
        cloud.failDownload = 503
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(model.cloud!.state.hikeCursor, 0, "Tried again next time")
        XCTAssertTrue(model.state.hikes.isEmpty)
        cloud.failDownload = nil
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.map(\.cloudID), [kept], "One that can't be fetched doesn't hold up the rest")
        XCTAssertEqual(model.cloud!.state.hikeCursor, cloud.seq)
    }

    func testACorruptDownloadIsNotKept() async throws {
        let id = try cloud.addRemoteHike(name: "Corrupt", segments: points())
        cloud.files[cloud.hikeRows[id]!.track_hash!] = Data([9, 9])
        let model = app()
        await model.cloud!.sync()
        XCTAssertTrue(model.state.hikes.isEmpty)
        XCTAssertEqual(model.cloud!.state.hikeCursor, 0)
    }

    func testAFirstCopyDoesNotUndoARename() async throws {
        let hike = finishedHike("Old name")
        let model = try app(saved: [hike])
        try cloud.addRemoteHike(id: hike.cloudID, name: "Renamed on the web", segments: points())
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.map(\.name), ["Renamed on the web"], "The phone takes the service's details")
        XCTAssertEqual(cloud.hikeRows[hike.cloudID]?.name, "Renamed on the web")
    }

    func testPagingReachesEveryHike() async throws {
        for index in 0..<7 { try cloud.addRemoteHike(name: "Hike \(index)", segments: points()) }
        cloud.hikePageSize = 3
        let model = app()
        await model.cloud!.sync()
        XCTAssertEqual(model.state.hikes.count, 7)
        XCTAssertEqual(app().cloud!.state.hikeCursor, 7)
    }

    func testTroubleWithHikesDoesNotHoldUpWaypoints() async throws {
        let model = try app(saved: [finishedHike()])
        cloud.failHikePush = true
        cloud.failHikePull = true
        model.addWaypoint(name: "Pin", coordinate: place, accuracy: 5)
        _ = cloud.addRemote(name: "From the web")
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows.count, 2)
        XCTAssertEqual(model.state.waypoints.count, 2)
    }

    // MARK: What the service turns down, November 11 (the November 10 audit: one rejected record stopped every sync pass)

    func testOneWaypointTheServiceRefusesHoldsUpNothingElse() async throws {
        let model = app()
        model.addWaypoint(name: "Good", coordinate: place, accuracy: 5)
        model.addWaypoint(name: "Refused", coordinate: place, accuracy: 5)
        let refused = try XCTUnwrap(model.state.waypoints.first { $0.name == "Refused" })
        cloud.refuse = [refused.cloudID]
        _ = cloud.addRemote(name: "From the web")
        await model.cloud!.sync()
        XCTAssertEqual(Set(cloud.rows.values.map(\.name)), ["Good", "From the web"], "The other pin still went")
        XCTAssertEqual(model.state.waypoints.count, 3, "The pull still ran")
        XCTAssertEqual(model.cloud!.waitingCount, 0, "It isn't shown as waiting forever")
        if case .synced = model.cloud!.status {} else { XCTFail("The pass finished") }
        let tries = cloud.refusedRequests
        await model.cloud!.sync()
        XCTAssertEqual(cloud.refusedRequests, tries, "Not sent again unchanged")
        XCTAssertEqual(app().cloud!.state.records[refused.cloudID]?.waiting, false, "Remembered across a restart")
        cloud.refuse = []
        model.renameWaypoint(refused.id, to: "Fixed")
        await model.cloud!.sync()
        XCTAssertEqual(cloud.rows[refused.cloudID]?.name, "Fixed", "A change here sends it again")
    }

    func testOneHikeTheServiceRefusesHoldsUpNothingElse() async throws {
        let good = finishedHike("Good"), refused = finishedHike("Refused")
        let model = try app(saved: [good, refused])
        cloud.refuse = [refused.cloudID]
        try cloud.addRemoteHike(name: "From the web", segments: points())
        await model.cloud!.sync()
        XCTAssertEqual(cloud.hikeRows[good.cloudID]?.name, "Good")
        XCTAssertNil(cloud.hikeRows[refused.cloudID])
        XCTAssertEqual(model.state.hikes.count, 3, "The pull still ran")
        XCTAssertEqual(model.cloud!.waitingCount, 0)
        let tries = cloud.refusedRequests
        await model.cloud!.sync()
        XCTAssertEqual(cloud.refusedRequests, tries, "Not sent again unchanged")
        cloud.refuse = []
        XCTAssertTrue(model.renameHike(refused.id, to: "Fixed"))
        await model.cloud!.sync()
        await settle()
        XCTAssertEqual(cloud.hikeRows[refused.cloudID]?.name, "Fixed")
    }

    func testAFailedPushStillLetsThePullAndHikesRun() async throws {
        let model = try app(saved: [finishedHike()])
        cloud.failPush = true
        model.addWaypoint(name: "Waits", coordinate: place, accuracy: 5)
        _ = cloud.addRemote(name: "From the web")
        await model.cloud!.sync()
        XCTAssertEqual(model.state.waypoints.count, 2, "The pull ran")
        XCTAssertEqual(cloud.hikeRows.count, 1, "The hike went")
        XCTAssertEqual(model.cloud!.status, .waiting)
        XCTAssertEqual(model.cloud!.waitingCount, 1)
    }

    func testAPhotoThatFailedToDownloadIsTriedAgain() async throws {
        _ = cloud.addRemote(name: "Photo elsewhere", photo: jpeg)
        cloud.failDownload = 503
        let model = app()
        await model.cloud!.sync()
        let pin = try XCTUnwrap(model.state.waypoints.first)
        XCTAssertFalse(FileManager.default.fileExists(atPath: try XCTUnwrap(model.photoURL(for: pin)).path))
        XCTAssertEqual(model.cloud!.state.cursor, cloud.seq, "The position has moved past it")
        cloud.failDownload = nil
        await model.cloud!.sync()
        XCTAssertEqual(try Data(contentsOf: try XCTUnwrap(model.photoURL(for: pin))), jpeg)
    }

    func testAPhotoTheServiceNoLongerHasDoesNotFailEverySync() async throws {
        let id = cloud.addRemote(name: "Photo gone", photo: jpeg)
        cloud.files[cloud.rows[id]!.photo_hash!] = nil
        let model = app()
        await model.cloud!.sync()
        if case .synced = model.cloud!.status {} else { XCTFail("A missing photo isn't a failed sync") }
    }

    func testSyncStateFromBeforeHikesKeepsItsPlace() async throws {
        let id = "00000000-0000-4000-8000-abcdef003301"
        let old = #"{"cursor":12,"lastSynced":700000000,"records":{"\#(id)":{"seq":12,"revision":3,"pushed":3}},"tombstones":{}}"#
        let disk = try DiskStore(directory: directory)
        try disk.save(LibraryState())
        try Data(old.utf8).write(to: directory.appendingPathComponent("sync-state.json"))
        let model = app()
        XCTAssertEqual(model.cloud!.state.cursor, 12)
        XCTAssertEqual(model.cloud!.state.records[id]?.seq, 12)
        XCTAssertEqual(model.cloud!.state.hikeCursor, 0)
        XCTAssertNotNil(model.cloud!.state.lastSynced)
        await model.cloud!.sync()
        let saved = try JSONDecoder().decode(SyncState.self, from: Data(contentsOf: directory.appendingPathComponent("sync-state.json")))
        XCTAssertEqual(saved.cursor, model.cloud!.state.cursor)
    }

    func testFilesFromTheCurrentBuildStillLoad() throws {
        let json = #"{"schemaVersion":2,"hikeIDs":[],"waypoints":[{"id":"00000000-0000-4000-8000-ABCDEF003301","name":"Old","coordinate":{"latitude":36.75,"longitude":-92.14},"createdAt":0}]}"#
        let disk = try DiskStore(directory: directory)
        try Data(json.utf8).write(to: disk.primary)
        XCTAssertEqual(AppModel(directory: directory, startClock: false, cloudAPI: cloud).state.waypoints.map(\.name), ["Old"])
    }

    /// Against the real service, with a device token passed in. Skipped otherwise. See cloud/README.md.
    func testRoundTripThroughTheRealService() async throws {
        let environment = ProcessInfo.processInfo.environment
        guard let id = environment["CLOUD_TEST_ID"], let secret = environment["CLOUD_TEST_SECRET"] else { throw XCTSkip("No test token") }
        let api = LiveCloudAPI(token: CloudToken(client_id: id, client_secret: secret))
        let phone = AppModel(directory: directory, startClock: false, cloudAPI: api)
        await phone.cloud!.sync()
        let name = "temp round trip \(UUID().uuidString)"
        XCTAssertTrue(phone.addWaypoint(name: name, coordinate: place, accuracy: 5, photo: jpeg))
        await phone.cloud!.sync()
        guard case .synced = phone.cloud!.status else { return XCTFail("Status \(phone.cloud!.status)") }
        XCTAssertEqual(phone.cloud!.waitingCount, 0)
        let pin = try XCTUnwrap(phone.state.waypoints.first { $0.name == name })

        let otherDirectory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: otherDirectory) }
        let other = AppModel(directory: otherDirectory, startClock: false, cloudAPI: api)
        await other.cloud!.sync()
        let copy = try XCTUnwrap(other.state.waypoints.first { $0.name == name }, "A second device gets it")
        XCTAssertEqual(try Data(contentsOf: try XCTUnwrap(other.photoURL(for: copy))), jpeg, "With the identical photo")
        XCTAssertEqual(copy.coordinate, pin.coordinate)

        XCTAssertTrue(phone.deleteWaypoint(pin.id))
        await phone.cloud!.sync()
        XCTAssertEqual(phone.cloud!.waitingCount, 0)
        await other.cloud!.sync()
        XCTAssertNil(other.state.waypoints.first { $0.name == name }, "The delete reaches the second device")
        print("CLOUD_ROUND_TRIP_ID=\(pin.cloudID) HASH=\(CloudSync.sha256(jpeg))")
    }
}
