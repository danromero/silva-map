import CoreLocation
import CryptoKit
import XCTest
@testable import Silva

/// Asked from several tasks at once, like the real source, so its log takes a lock.
private final class FakeMaps: MapFileSource, @unchecked Sendable {
    var files: [String: Data]
    var error: Error?
    var requests = 0
    var requested: [String] = []
    /// How long each file takes, and the most requests that were waiting at once.
    var delay: Duration?
    private(set) var mostAtOnce = 0
    private var inFlight = 0
    private let lock = NSLock()
    init(revision: String) { files = Self.package(revision) }

    static func package(_ revision: String, layout: String = #"{"fit":[1,2,3,4]}"#, format: Int? = nil) -> [String: Data] {
        var files = ["woodland.png": Data("day".utf8), "woodland-dark.png": Data("night".utf8), "native/layout.json": Data(layout.utf8),
                     "native/style-light.json": Data(#"{"url":"asset://Map/woodland.png"}"#.utf8), "native/style-dark.json": Data("{}".utf8),
                     "revision.txt": Data(revision.utf8)]
        files["manifest.json"] = try! JSONEncoder().encode(MapManifest(revision: revision, format: format, files: files.mapValues {
            MapManifest.File(sha256: SHA256.hash(data: $0).map { String(format: "%02x", $0) }.joined(), size: $0.count)
        }))
        return files
    }

    func mapFile(_ path: String) async throws -> Data {
        lock.withLock {
            requests += 1
            requested.append(path)
            inFlight += 1
            mostAtOnce = max(mostAtOnce, inFlight)
        }
        defer { lock.withLock { inFlight -= 1 } }
        if let delay { try await Task.sleep(for: delay) }
        if let error { throw error }
        guard let data = files[path] else { throw CloudError.refused(404) }
        return data
    }
}

/// A connected phone: sync does nothing here, and the map comes from `maps`.
private final class FakeConnection: CloudAPI, MapFileSource {
    func zones() async throws -> ZoneDocument { throw CloudError.refused(503) }
    func routes() async throws -> [SavedRoute] { throw CloudError.refused(503) }
    let maps: FakeMaps
    init(_ maps: FakeMaps) { self.maps = maps }
    func pull(since: Int) async throws -> PullPage { PullPage(changes: [], cursor: since, more: false) }
    func push(_ changes: [OutgoingWaypoint]) async throws -> [PushResult] { [] }
    func upload(_ data: Data, hash: String) async throws {}
    func download(hash: String) async throws -> Data { throw CloudError.unreadable }
    func pullHikes(since: Int) async throws -> HikePullPage { HikePullPage(changes: [], cursor: since, more: false) }
    func pushHikes(_ changes: [OutgoingHike]) async throws -> [PushResult] { [] }
    func uploadTrack(_ data: Data, hash: String) async throws {}
    func mapFile(_ path: String) async throws -> Data { try await maps.mapFile(path) }
}

final class MapStoreTests: XCTestCase {
    var directory: URL!
    override func setUpWithError() throws { directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString) }
    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: directory) }
    @MainActor private var store: MapStore { MapStore(directory: directory) }

    @MainActor func testTheAppContainsOnlyTheSample() throws {
        for folder in ["HomeMap", "Map"] {
            XCTAssertNil(Bundle.main.url(forResource: folder, withExtension: nil), "The home map must never be in the app")
            XCTAssertNil(Bundle.main.url(forResource: "revision", withExtension: "txt", subdirectory: folder))
        }
        let sample = try XCTUnwrap(MapPackage.sample)
        XCTAssertNotNil(sample.url("layout.json"))
        let center = try XCTUnwrap(sample.center)
        XCTAssertEqual(center.latitude, 44.52, accuracy: 0.02)
    }

    /// The sample carries the same switch table as the home map, with the phone's two canopy washes after Treetops, and its style
    /// draws every layer the table names.
    @MainActor func testTheSampleListsItsLayerSwitchesAndItsStyleDrawsThem() throws {
        let sample = try XCTUnwrap(MapPackage.sample)
        let overlays = MapOverlay.list(in: sample)
        XCTAssertEqual(overlays.map(\.key), ["hillshade", "slope", "treetops", "treeHeight", "openings", "tractor", "fallLine", "tractorTrails", "potential",
                                             "names", "distances", "water", "contours", "walls", "forest"])
        XCTAssertEqual(overlays.filter(\.drawnByApp).map(\.label), ["Tractor Slopes", "Potential Trails", "Place Names", "Distances"])
        XCTAssertTrue(overlays.filter(\.drawnByApp).allSatisfy(\.layers.isEmpty))
        XCTAssertEqual(MapOverlay.groups(overlays).map(\.name), ["Terrain", "Plans", "Details"])
        XCTAssertEqual(overlays.first { $0.key == "walls" }?.label, "Stone Walls")
        // The phone's canopy washes carry their keys; the other switches have none.
        XCTAssertEqual(overlays.first { $0.key == "treeHeight" }?.legend?.map(\.text), ["6–25", "25–50", "50–75", "75+ ft"])
        XCTAssertEqual(overlays.first { $0.key == "openings" }?.legend, [.init(text: "Under 6 ft", light: "#f4cf5d", dark: "#d6b04a")])
        XCTAssertEqual(overlays.filter { $0.legend != nil }.map(\.key), ["treeHeight", "openings"])
        struct Style: Decodable { struct Layer: Decodable { let id: String }; let layers: [Layer] }
        let style = try JSONDecoder().decode(Style.self, from: Data(contentsOf: try XCTUnwrap(sample.url("style-light.json"))))
        let drawn = Set(style.layers.map(\.id))
        for overlay in overlays { for layer in overlay.layers { XCTAssertTrue(drawn.contains(layer), layer) } }
        XCTAssertTrue(MapOverlay.list(in: MapPackage(folder: URL(fileURLWithPath: "/nowhere"))).isEmpty, "A map from before the list has no switches")
    }

    /// Neighbors' names from the package's parcels, as the hosted map's `parcelLabels`: a named parcel gets one at zoom 16, one
    /// with no name or named as Dan's field on it gets none, and the planner places them after every other name.
    func testNeighborsNamesComeFromTheParcelsAndArePlacedLast() throws {
        let url = try XCTUnwrap(MapPackage.sample?.url("layout.json"))
        let layout = try JSONDecoder().decode(MapLayout.self, from: Data(contentsOf: url))
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("parcels-\(UUID().uuidString).geojson")
        defer { try? FileManager.default.removeItem(at: file) }
        guard let near = layout.places.first(where: { $0.minZoom >= 16 }) ?? layout.places.first else { return XCTFail("The sample has places") }
        let parcel = { (id: String, name: String?, field: String?) in
            """
            {"type": "Feature", "geometry": null, "properties": {"id": "\(id)", "name": \(name.map { "\"\($0)\"" } ?? "null"),
             "field_name": \(field.map { "\"\($0)\"" } ?? "null"), "owner": null, "address": null, "acres": null, "town": "Fairview",
             "parcel_id": "1", "anchor": [\(near.anchor[0]), \(near.anchor[1])], "area": [\(near.anchor[0] - 0.001), \(near.anchor[1] - 0.001), \(near.anchor[0] + 0.001), \(near.anchor[1] + 0.001)]}}
            """
        }
        try Data("""
            {"type": "FeatureCollection", "features": [\(parcel("parcel-a", "Tansley", nil)), \(parcel("parcel-b", "", nil)),
             \(parcel("parcel-c", "Orrick", "Orrick")), \(parcel("parcel-d", nil, nil))]}
            """.utf8).write(to: file)
        let neighbors = layout.withNeighbors(from: file).places.filter { $0.kind == "parcel" }
        XCTAssertEqual(neighbors.map(\.id), ["parcel-a"])
        XCTAssertEqual(neighbors.first?.minZoom, 16)
        XCTAssertEqual(layout.withNeighbors(from: nil).places.count, layout.places.count, "No file, no neighbors")
        // At a close zoom with the whole map in view, the neighbor's name is placed after every other name.
        let planner = LabelPlanner(layout: layout.withNeighbors(from: file)) { text, size in CGSize(width: CGFloat(text.count) * size * 0.56 + 8, height: size * 1.2 + 2) }
        let worldSize = 512 * pow(2, 18.0)
        let plan = planner.plan(zoom: 18, overviewZoom: 14, worldSize: worldSize, visible: CGRect(x: 0, y: 0, width: worldSize, height: worldSize))
        let names = plan.map(\.id).filter { !$0.hasPrefix("distance:") }
        if let index = names.firstIndex(of: "parcel-a") { XCTAssertEqual(index, names.count - 1, "\(names)") }
    }

    /// A package from before November 11 lists only its style's switches, so the app's four go where the table puts them now; a
    /// table switch nobody draws, such as one a later package adds for the web, is left out.
    func testOlderAndNewerTablesGiveTheSameOrder() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder.appendingPathComponent("native"), withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let write = { (json: String) in try Data(json.utf8).write(to: folder.appendingPathComponent("native/layout.json")) }
        let style = """
            {"key": "hillshade", "title": "Hillshade", "group": "Terrain", "layers": ["hillshade"], "on": false},
            {"key": "treeHeight", "title": "Tree height", "group": "Terrain", "layers": ["tree-height"], "on": false},
            {"key": "fallLine", "title": "Fall line", "group": "Plans", "layers": ["fall-line"], "on": false},
            {"key": "water", "title": "Water", "group": "Details", "layers": ["water"], "on": true}
            """
        try write("{\"overlays\": [\(style)]}")
        let older = MapOverlay.list(in: MapPackage(folder: folder)).map(\.key)
        XCTAssertEqual(older, ["hillshade", "treeHeight", "tractor", "fallLine", "potential", "names", "distances", "water"])
        try write("""
            {"overlays": [\(style)], "switches": [
            {"key": "hillshade", "title": "Hillshade", "group": "Terrain", "layers": ["hillshade"], "on": false},
            {"key": "tractor", "title": "Tractor slopes", "group": "Terrain", "on": false},
            {"key": "fallLine", "title": "Fall line", "group": "Plans", "layers": ["fall-line"], "on": false},
            {"key": "potential", "title": "Potential trails", "group": "Plans", "on": false},
            {"key": "webOnly", "title": "Web only", "group": "Plans", "on": false},
            {"key": "names", "title": "Place names", "group": "Details", "on": true},
            {"key": "distances", "title": "Distances", "group": "Details", "on": true},
            {"key": "water", "title": "Water", "group": "Details", "layers": ["water"], "on": true}]}
            """)
        XCTAssertEqual(MapOverlay.list(in: MapPackage(folder: folder)).map(\.key), older)
    }

    func testLayerChoicesOpenAsTheMapSaysUntilSwitched() {
        let hillshade = MapOverlay(key: "hillshade", title: "Hillshade", group: "Terrain", layers: ["hillshade"], on: false)
        let contours = MapOverlay(key: "contours", title: "Contours", group: "Details", layers: ["contours-index", "contours-detail"], on: true)
        var choices = OverlayChoices(stored: "")
        XCTAssertEqual(choices.visibility([hillshade, contours]), ["hillshade": false, "contours-index": true, "contours-detail": true])
        choices.set(hillshade, on: true)
        choices.set(contours, on: false)
        let reread = OverlayChoices(stored: choices.stored)
        XCTAssertEqual(reread, choices)
        XCTAssertEqual(reread.visibility([hillshade, contours]), ["hillshade": true, "contours-index": false, "contours-detail": false])
        XCTAssertEqual(OverlayChoices(stored: "not json").visibility([hillshade]), ["hillshade": false], "A damaged choice opens as the map says")
    }

    /// As on the hosted map: the scenery's trees and marks step back for Slope, Treetops, Forest Stands and Tractor Slopes, and on the
    /// phone for Tree Height and Openings. Only the canopy switches open the tree card.
    func testTheSceneryStepsBackForAWash() {
        let overlay = { (key: String, layers: [String], on: Bool) in MapOverlay(key: key, title: key, group: "Terrain", layers: layers, on: on) }
        let overlays = [overlay("hillshade", ["hillshade"], false), overlay("slope", ["slope"], false), overlay("treetops", ["treetops"], false),
                        overlay("treeHeight", ["tree-height"], false), overlay("openings", ["openings"], false),
                        overlay("forest", ["forest-fill"], false), overlay("scenery", ["scenery-trees", "scenery-marks"], true)]
        var choices = OverlayChoices(stored: "")
        XCTAssertEqual(choices.visibility(overlays)["scenery-trees"], true)
        XCTAssertEqual(choices.visibility(overlays, tractorSlopes: true)["scenery-marks"], false, "Tractor Slopes")
        choices.set(overlays[0], on: true)
        XCTAssertEqual(choices.visibility(overlays)["scenery-trees"], true, "Hillshade is shading, not a wash")
        XCTAssertFalse(choices.showsCanopy(in: overlays))
        for wash in overlays[1...5] {
            var washed = choices
            washed.set(wash, on: true)
            XCTAssertTrue(washed.isOn(wash.key, in: overlays))
            XCTAssertEqual(washed.visibility(overlays)["scenery-trees"], false, wash.key)
            XCTAssertEqual(washed.visibility(overlays)["scenery-marks"], false, wash.key)
            XCTAssertEqual(washed.showsCanopy(in: overlays), ["treetops", "treeHeight", "openings"].contains(wash.key), wash.key)
        }
        XCTAssertFalse(choices.isOn("wetlands", in: overlays), "A switch the map doesn't have is off")
    }

    /// The November 10 audit: a downloaded map replaced the working one with no check that this build could read it.
    @MainActor func testAMapInALaterFormatWaitsForAnAppUpdate() async throws {
        let store = self.store
        try await store.update(from: FakeMaps(revision: "v1"))
        let later = FakeMaps(revision: "v2")
        later.files = FakeMaps.package("v2", format: MapManifest.readableFormat + 1)
        try await store.update(from: later)
        XCTAssertEqual(later.requests, 1, "Only the manifest was fetched")
        XCTAssertFalse(store.adoptStaged(), "Nothing waits to replace the map")
        XCTAssertEqual(store.revision, "v1")
        let current = FakeMaps(revision: "v3")
        current.files = FakeMaps.package("v3", format: MapManifest.readableFormat)
        try await store.update(from: current)
        XCTAssertTrue(store.adoptStaged(), "This build's own format, and manifests from before formats, still arrive")
        XCTAssertEqual(store.revision, "v3")
    }

    @MainActor func testAStylePointsAtWhereThePackageIsKept() async throws {
        let store = self.store
        try await store.update(from: FakeMaps(revision: "v1"))
        let package = try XCTUnwrap(store.package)
        let style = try String(contentsOf: try XCTUnwrap(package.styleURL(dark: false)), encoding: .utf8)
        XCTAssertFalse(style.contains("asset://"))
        XCTAssertTrue(style.contains(URL(fileURLWithPath: package.folder.path, isDirectory: true).absoluteString + "woodland.png"), style)
        XCTAssertEqual(try XCTUnwrap(package.center).latitude, 3, accuracy: 0.001)
    }

    @MainActor func testAFirstDownloadIsReadyAtOnceAndKeptFromBackups() async throws {
        let store = self.store
        XCTAssertNil(store.package)
        try await store.update(from: FakeMaps(revision: "v1"))
        XCTAssertEqual(store.revision, "v1")
        XCTAssertEqual(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    @MainActor func testAChangedFileIsRejectedAndNothingIsInstalled() async throws {
        let store = self.store, maps = FakeMaps(revision: "v1")
        maps.files["native/layout.json"] = Data(#"{"fit":[9,9,9,9]}"#.utf8)
        do { try await store.update(from: maps); XCTFail("Should reject") } catch { XCTAssertEqual(error as? CloudError, .corrupted) }
        XCTAssertNil(store.package)
    }

    @MainActor func testAnInterruptedDownloadLeavesTheCurrentMap() async throws {
        let store = self.store
        try await store.update(from: FakeMaps(revision: "v1"))
        let maps = FakeMaps(revision: "v2")
        // A file the new revision changed: unchanged ones come from the map already on the phone.
        maps.files["revision.txt"] = nil
        try? await store.update(from: maps)
        XCTAssertEqual(store.revision, "v1")
        XCTAssertEqual(self.store.revision, "v1", "A relaunch has nothing half-finished to promote")
    }

    /// The December 1 audit: every revision downloaded the whole package, though most of it is the same as the last one's.
    @MainActor func testANewRevisionDownloadsOnlyWhatChanged() async throws {
        let store = self.store
        try await store.update(from: FakeMaps(revision: "v1"))
        let maps = FakeMaps(revision: "v2")
        var shown: [Double] = []
        try await store.update(from: maps) { shown.append($0) }
        XCTAssertEqual(maps.requested, ["manifest.json", "revision.txt"], "Only the manifest and the one file that changed")
        XCTAssertEqual(shown, shown.sorted())
        XCTAssertEqual(try XCTUnwrap(shown.last), 1, accuracy: 0.0001)
        let next = MapStore(directory: directory)
        XCTAssertEqual(next.revision, "v2")
        let folder = try XCTUnwrap(next.package?.folder)
        for (path, data) in maps.files where path != "manifest.json" {
            XCTAssertEqual(try Data(contentsOf: folder.appendingPathComponent(path)), data, path)
        }
    }

    /// The second December 1 audit: files came one at a time, since `LiveCloudAPI`'s lazily made session wasn't safe from two tasks.
    @MainActor func testFilesDownloadFourAtATime() async throws {
        let store = self.store, maps = FakeMaps(revision: "v1")
        maps.delay = .milliseconds(30)
        try await store.update(from: maps)
        XCTAssertEqual(maps.mostAtOnce, 4)
        XCTAssertEqual(maps.requested.count, maps.files.count, "The manifest and each of the six files, once")
        XCTAssertEqual(store.revision, "v1")
    }

    @MainActor func testADamagedFileOnThePhoneIsDownloadedAgain() async throws {
        let store = self.store
        try await store.update(from: FakeMaps(revision: "v1"))
        try Data("chewed".utf8).write(to: directory.appendingPathComponent("current/woodland.png"))
        let maps = FakeMaps(revision: "v2")
        try await store.update(from: maps)
        XCTAssertEqual(maps.requested.first, "manifest.json")
        XCTAssertEqual(Set(maps.requested.dropFirst()), ["revision.txt", "woodland.png"], "Fetched at once, so in any order")
        XCTAssertEqual(maps.requested.count, 3)
        XCTAssertEqual(try Data(contentsOf: XCTUnwrap(MapStore(directory: directory).package?.folder).appendingPathComponent("woodland.png")),
                       Data("day".utf8))
    }

    @MainActor func testAManifestCantWriteOutsideTheFolder() {
        let file = MapManifest.File(sha256: "", size: 1)
        let base = ["woodland.png": file, "woodland-dark.png": file, "native/layout.json": file, "native/style-light.json": file, "native/style-dark.json": file]
        XCTAssertTrue(MapManifest(revision: "v1", files: base).isUsable)
        for path in ["../escape", "native/../../escape", "/etc/passwd", ".hidden", "native//x"] {
            XCTAssertFalse(MapManifest(revision: "v1", files: base.merging([path: file]) { a, _ in a }).isUsable, path)
        }
        XCTAssertFalse(MapManifest(revision: "v1", files: ["woodland.png": file]).isUsable, "Required files")
    }

    @MainActor func testANewRevisionWaitsForTheNextLaunch() async throws {
        let store = self.store
        try await store.update(from: FakeMaps(revision: "v1"))
        try await store.update(from: FakeMaps(revision: "v2"))
        XCTAssertEqual(store.revision, "v1", "A map in use never changes under it")
        XCTAssertEqual(MapStore(directory: directory).revision, "v2")
    }

    @MainActor func testTheSameRevisionDownloadsNothing() async throws {
        let store = self.store, maps = FakeMaps(revision: "v1")
        try await store.update(from: maps)
        maps.requests = 0
        try await store.update(from: maps)
        XCTAssertEqual(maps.requests, 1, "Only the manifest")
    }

    @MainActor func testACorrectedPackageOfTheSameRevisionArrives() async throws {
        let store = self.store, maps = FakeMaps(revision: "v1")
        try await store.update(from: maps)
        maps.files = FakeMaps.package("v1", layout: #"{"fit":[5,6,7,8]}"#)
        try await store.update(from: maps)
        XCTAssertEqual(try XCTUnwrap(MapStore(directory: directory).package?.center).latitude, 7, accuracy: 0.001)
    }

    @MainActor func testOnlyTheServiceRefusingCountsAsAccessEnding() {
        for status in [401, 403, 302] { XCTAssertTrue(CloudError.refused(status).accessEnded, "\(status)") }
        for status in [0, 404, 429, 500, 503] { XCTAssertFalse(CloudError.refused(status).accessEnded, "\(status)") }
        XCTAssertFalse(CloudError.unreadable.accessEnded)
        XCTAssertFalse(CloudError.corrupted.accessEnded)
    }

    /// No real Live Activity: one started here outlives the test run, and iOS then opens Silva Dev at every boot of the
    /// simulator, which every project shares.
    @MainActor private func connected(_ maps: FakeMaps) -> AppModel {
        AppModel(directory: directory, startClock: false, cloudAPI: FakeConnection(maps), hikeActivity: HikeActivityController(live: false))
    }

    @MainActor func testAConnectedPhoneDownloadsTheMapThenLeavesThatScreen() async throws {
        let model = connected(FakeMaps(revision: "v1"))
        XCTAssertFalse(model.needsFirstScreen)
        XCTAssertTrue(model.needsMapDownload)
        await model.downloadHomeMap()
        XCTAssertFalse(model.needsMapDownload)
        XCTAssertEqual(model.revision, "v1")
        XCTAssertNotEqual(model.mapPackage, MapPackage.sample)
    }

    @MainActor func testNoSignalKeepsTheConnectionAndOffersARetry() async throws {
        let maps = FakeMaps(revision: "v1")
        maps.error = URLError(.notConnectedToInternet)
        let model = connected(maps)
        await model.downloadHomeMap()
        XCTAssertEqual(model.mapDownload, .failed)
        XCTAssertEqual(model.cloud?.isConnected, true)
        XCTAssertTrue(model.needsMapDownload)
        maps.error = nil
        await model.downloadHomeMap()
        XCTAssertFalse(model.needsMapDownload)
    }

    @MainActor func testRefusalDeletesTheMapAndDisconnectsButKeepsSavedData() async throws {
        let maps = FakeMaps(revision: "v1")
        let model = connected(maps)
        await model.downloadHomeMap()
        XCTAssertTrue(model.addWaypoint(name: "Kept", coordinate: Coordinate(latitude: 44.52, longitude: -114.63), accuracy: 5))
        maps.error = CloudError.refused(403)
        model.activate()
        for _ in 0..<50 where model.homeMapInstalled { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertFalse(model.homeMapInstalled)
        XCTAssertEqual(model.cloud?.isConnected, false)
        XCTAssertTrue(model.needsFirstScreen)
        XCTAssertNotNil(model.signInMessage)
        XCTAssertFalse(FileManager.default.fileExists(atPath: directory.appendingPathComponent("home-map").path))
        XCTAssertEqual(model.state.waypoints.map(\.name), ["Kept"])
    }

    // MARK: Recording before the map has arrived

    private func fix(metersNorth: Double = 0, in seconds: Double = 0) -> CLLocation {
        CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755 + metersNorth / 111_132, longitude: -92.144), altitude: 300,
                   horizontalAccuracy: 4.7, verticalAccuracy: 10, timestamp: Date().addingTimeInterval(seconds))
    }

    /// Connected, with the download already failed.
    @MainActor private func noSignal() async -> (AppModel, FakeMaps) {
        let maps = FakeMaps(revision: "v1")
        maps.error = URLError(.notConnectedToInternet)
        let model = connected(maps)
        await model.downloadHomeMap()
        return (model, maps)
    }

    /// Waits for the requests a background retry is sending to have come and gone.
    @MainActor private func settle(_ maps: FakeMaps) async throws {
        for _ in 0..<50 where maps.requests == 0 { try await Task.sleep(for: .milliseconds(20)) }
        try await Task.sleep(for: .milliseconds(100))
    }

    @MainActor func testNoSignalStillRecordsWithoutShowingAMadeUpMap() async throws {
        let (model, _) = await noSignal()
        XCTAssertEqual(model.mapDownload, .failed)
        XCTAssertFalse(model.recordingWithoutMap, "Nothing is recording yet")
        model.start()
        XCTAssertTrue(model.recording)
        XCTAssertTrue(model.recordingWithoutMap)
        XCTAssertNil(model.mapPackage, "Never the sample, which is a made-up place")
        XCTAssertNil(model.elevationGrid, "Nor its ground heights")
        XCTAssertEqual(model.state.active?.mapRevision, "unknown")
        model.receive([fix()])
        XCTAssertEqual(model.state.active?.pointCount, 1)
        XCTAssertEqual(try DiskStore(directory: directory).load().0.active?.pointCount, 1, "Saved like any recording")
    }

    @MainActor func testTheMapArrivingDuringAHikeLeavesItRecordingWithItsTrack() async throws {
        let (model, maps) = await noSignal()
        model.start()
        model.receive([fix()])
        try await settle(maps)
        maps.error = nil
        // On returning to the app it asks at once, without waiting out the minute.
        model.sceneChanged(.active)
        for _ in 0..<100 where !model.homeMapInstalled { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertTrue(model.homeMapInstalled)
        XCTAssertFalse(model.recordingWithoutMap)
        XCTAssertTrue(model.recording, "The hike goes on")
        XCTAssertEqual(model.revision, "v1")
        XCTAssertNotEqual(model.mapPackage, MapPackage.sample)
        XCTAssertEqual(model.displayedHike?.pointCount, 1, "So the map draws what was recorded")
        model.receive([fix(metersNorth: 10, in: 2)])
        XCTAssertEqual(model.state.active?.pointCount, 2)
    }

    @MainActor func testAHikeWithNoMapAsksForItOnceAMinuteNotOnEveryFix() async throws {
        let (model, maps) = await noSignal()
        maps.requests = 0
        model.start()
        model.receive([fix()])
        try await settle(maps)
        XCTAssertEqual(maps.requests, 1)
        for meters in [10.0, 20, 30, 40] { model.receive([fix(metersNorth: meters, in: meters / 10)]) }
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(maps.requests, 1, "A fix a second would otherwise ask every second")
        XCTAssertEqual(model.state.active?.pointCount, 5)
    }

    @MainActor func testAMapArrivingWithTheScreenLockedWaitsForTheReturn() async throws {
        let (model, maps) = await noSignal()
        model.start()
        model.sceneChanged(.background)
        maps.error = nil
        model.receive([fix()])
        let manifest = directory.appendingPathComponent("home-map/current/manifest.json").path
        for _ in 0..<100 where !FileManager.default.fileExists(atPath: manifest) { try await Task.sleep(for: .milliseconds(20)) }
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertTrue(FileManager.default.fileExists(atPath: manifest))
        XCTAssertFalse(model.homeMapInstalled, "No map view starts in the background")
        XCTAssertTrue(model.recordingWithoutMap)
        model.sceneChanged(.active)
        XCTAssertTrue(model.homeMapInstalled)
        XCTAssertFalse(model.recordingWithoutMap)
        XCTAssertTrue(model.recording)
    }

    @MainActor func testFinishingWithoutTheMapSavesTheHikeAndGoesBackToWaiting() async throws {
        let (model, _) = await noSignal()
        model.start()
        model.receive([fix()])
        model.receive([fix(metersNorth: 10, in: 2)])
        XCTAssertTrue(model.finish(name: "No signal"))
        XCTAssertFalse(model.recordingWithoutMap)
        XCTAssertTrue(model.needsMapDownload, "The screen with Try Again, which can record again")
        let saved = try DiskStore(directory: directory).load().0.hikes[0]
        XCTAssertEqual(saved.pointCount, 2)
        XCTAssertEqual(saved.distanceMeters, 10, accuracy: 0.5)
        XCTAssertEqual(saved.breakRule, Hike.currentBreakRule)
    }

    @MainActor func testARecordingCutOffBeforeTheMapCameReopensPausedWithNoMap() async throws {
        let begin = Date().addingTimeInterval(-300)
        let hike = Hike(name: "Unfinished walk", mapRevision: "unknown", startedAt: begin, activeSeconds: 120, runningSince: begin)
        try DiskStore(directory: directory).save(LibraryState(active: hike))
        let maps = FakeMaps(revision: "v1")
        maps.error = URLError(.notConnectedToInternet)
        let model = connected(maps)
        XCTAssertFalse(model.recording)
        XCTAssertTrue(model.recordingWithoutMap, "Reachable to resume or finish, not stuck behind the download screen")
        XCTAssertEqual(model.state.active?.activeSeconds, 120)
        model.togglePause()
        XCTAssertTrue(model.recording)
    }

    @MainActor func testAPhoneTakenOffTheListKeepsItsHikeAndDoesntAskRepeatedly() async throws {
        let (model, maps) = await noSignal()
        maps.requests = 0
        maps.error = CloudError.refused(403)
        model.start()
        model.receive([fix()])
        try await settle(maps)
        XCTAssertEqual(maps.requests, 1)
        XCTAssertEqual(model.cloud?.isConnected, true, "Never during a hike")
        for meters in [10.0, 20] { model.receive([fix(metersNorth: meters)]) }
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(maps.requests, 1, "A refusal doesn't start a loop")
        XCTAssertTrue(model.recording)
    }

    @MainActor func testAPhoneThatHasTheMapIsUntouchedByAllThis() async throws {
        let maps = FakeMaps(revision: "v1")
        let model = connected(maps)
        await model.downloadHomeMap()
        maps.requests = 0
        model.start()
        XCTAssertFalse(model.recordingWithoutMap)
        XCTAssertEqual(model.revision, "v1")
        model.receive([fix()])
        model.sceneChanged(.background)
        model.sceneChanged(.active)
        try await Task.sleep(for: .milliseconds(100))
        XCTAssertEqual(maps.requests, 1, "Only the hourly check")
        XCTAssertEqual(model.mapGeneration, 0)
    }

    @MainActor private func waitForDownloadedMap() async throws {
        let manifest = directory.appendingPathComponent("home-map/staged/manifest.json").path
        for _ in 0..<100 where !FileManager.default.fileExists(atPath: manifest) { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertTrue(FileManager.default.fileExists(atPath: manifest))
    }

    @MainActor func testADownloadedMapTakesOverOnReturningToTheApp() async throws {
        let maps = FakeMaps(revision: "v1")
        let model = connected(maps)
        await model.downloadHomeMap()
        maps.files = FakeMaps.package("v2")
        model.activate()
        try await waitForDownloadedMap()
        XCTAssertEqual(model.revision, "v1", "Not in front of anyone")
        model.sceneChanged(.active)
        XCTAssertEqual(model.revision, "v2")
        XCTAssertEqual(model.mapGeneration, 1)
    }

    @MainActor func testADownloadedMapWaitsForAHikeToFinish() async throws {
        let maps = FakeMaps(revision: "v1")
        let model = connected(maps)
        await model.downloadHomeMap()
        maps.files = FakeMaps.package("v2")
        model.activate()
        try await waitForDownloadedMap()
        model.start()
        XCTAssertNotNil(model.state.active)
        model.sceneChanged(.active)
        XCTAssertEqual(model.revision, "v1")
        XCTAssertEqual(model.mapGeneration, 0)
    }

    @MainActor func testAnInterruptedCheckTriesAgainOnReturningToTheApp() async throws {
        let maps = FakeMaps(revision: "v1")
        let model = connected(maps)
        await model.downloadHomeMap()
        maps.error = URLError(.networkConnectionLost)
        maps.requests = 0
        model.activate()
        for _ in 0..<50 where maps.requests == 0 { try await Task.sleep(for: .milliseconds(20)) }
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertGreaterThan(maps.requests, 0)
        maps.error = nil
        maps.requests = 0
        model.sceneChanged(.active)
        for _ in 0..<50 where maps.requests == 0 { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertGreaterThan(maps.requests, 0, "Not an hour later")
    }

    @MainActor func testAMapWithoutPotentialTrailsHasNoSwitch() async throws {
        let store = FakeMaps(revision: "v1")
        let model = connected(store)
        await model.downloadHomeMap()
        XCTAssertFalse(model.mapHasPotentialTrails)
        let file = directory.appendingPathComponent("home-map/current/native/potential.geojson")
        try Data(#"{"type":"FeatureCollection","features":[]}"#.utf8).write(to: file)
        XCTAssertTrue(model.mapHasPotentialTrails)
    }

    @MainActor func testRefusalWaitsWhileAHikeIsRecording() async throws {
        let maps = FakeMaps(revision: "v1")
        let model = connected(maps)
        await model.downloadHomeMap()
        model.start()
        XCTAssertNotNil(model.state.active)
        maps.error = CloudError.refused(403)
        maps.requests = 0
        model.activate()
        for _ in 0..<50 where maps.requests == 0 { try await Task.sleep(for: .milliseconds(20)) }
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertGreaterThan(maps.requests, 0)
        XCTAssertTrue(model.homeMapInstalled)
        XCTAssertEqual(model.cloud?.isConnected, true)
    }
}
