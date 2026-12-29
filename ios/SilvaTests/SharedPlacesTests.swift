import CoreLocation
import XCTest
@testable import Silva

@MainActor final class SharedPlacesTests: XCTestCase {
    /// A square, with its top and left edges as a second line walked backward.
    private let document = ZoneDocument(
        lines: [.init(coords: [[-92.13, 36.78], [-92.12, 36.78], [-92.12, 36.79]]), .init(coords: [[-92.13, 36.78], [-92.13, 36.79], [-92.12, 36.79]])],
        zones: [.init(name: "3", ring: [0, ~1]), .init(name: "Cabin Meadow", ring: [0, 9])])

    private func route(_ id: String = "r1") -> SavedRoute {
        SavedRoute(id: id, name: "North Loop", segments: [.init(name: "A", traversals: 2, length_m: 100, geometry: .init(coordinates: [[-92.13, 36.78], [-92.12, 36.78]]))])
    }

    private func model(_ cloud: FakeCloud, directory: URL? = nil) throws -> AppModel {
        let folder = directory ?? FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        addTeardownBlock { if directory == nil { try? FileManager.default.removeItem(at: folder) } }
        return AppModel(directory: folder, startClock: false, cloudAPI: cloud)
    }

    func testARingFollowsItsLinesAndLeavesOutABadZone() {
        let zones = document.mapZones
        XCTAssertEqual(zones.map(\.name), ["3"], "A zone naming a line that doesn't exist is left out")
        XCTAssertEqual(zones[0].outline.first, zones[0].outline.last)
        XCTAssertEqual(zones[0].title, "Zone 3")
        XCTAssertEqual(MapZone(name: "Cabin Meadow", outline: []).title, "Cabin Meadow")
    }

    func testAZoneKnowsWhatIsInsideIt() throws {
        let zone = try XCTUnwrap(document.mapZones.first)
        XCTAssertTrue(zone.contains(Coordinate(latitude: 36.785, longitude: -92.125)))
        XCTAssertFalse(zone.contains(Coordinate(latitude: 36.785, longitude: -92.11)))
        XCTAssertFalse(zone.contains(Coordinate(latitude: 36.80, longitude: -92.125)))
    }

    func testALabelLandsInsideABentZone() {
        // A C shape, whose center is outside it.
        let points: [[Double]] = [[0, 0], [10, 0], [10, 2], [2, 2], [2, 8], [10, 8], [10, 10], [0, 10], [0, 0]]
        let zone = MapZone(name: "C", outline: points.map { Coordinate(latitude: $0[1], longitude: $0[0]) })
        XCTAssertFalse(zone.contains(Coordinate(latitude: 5, longitude: 5)))
        XCTAssertTrue(zone.contains(zone.labelPoint))
    }

    func testARouteCountsTrailsWalkedTwice() {
        XCTAssertEqual(route().distanceMeters, 200)
    }

    func testARouteDecodesFromWhatTheServiceSends() throws {
        let json = #"{"id":"a","name":"Loop","map_revision":"v0037","created_at":1,"updated_at":2,"deleted":false,"version":1,"segments":[{"feature_id":"x","name":"Bison Way","traversals":1,"length_m":321.5,"geometry":{"type":"LineString","coordinates":[[-92.13,36.78],[-92.12,36.78]]}}]}"#
        let decoded = try JSONDecoder().decode(SavedRoute.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.distanceMeters, 321.5)
        XCTAssertEqual(decoded.segments[0].geometry.coordinates.count, 2)
    }

    func testSyncBringsZonesAndRoutesAndKeepsThemOffline() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: folder) }
        let cloud = FakeCloud()
        cloud.zonesReply = document
        cloud.routesReply = [route()]
        let first = try model(cloud, directory: folder)
        await first.cloud?.sync()
        XCTAssertEqual(first.zones.count, 1)
        XCTAssertEqual(first.places.routes.map(\.id), ["r1"])
        XCTAssertEqual(first.zone(at: Coordinate(latitude: 36.785, longitude: -92.125))?.name, "3")

        let again = try model(FakeCloud(), directory: folder)
        XCTAssertEqual(again.places.routes.map(\.id), ["r1"], "What was fetched is there at the next launch, with no signal")
        XCTAssertEqual(again.zones.count, 1)
    }

    func testAFailedFetchKeepsWhatThePhoneHas() async throws {
        let cloud = FakeCloud()
        cloud.zonesReply = document
        cloud.routesReply = [route()]
        let model = try model(cloud)
        await model.cloud?.sync(userAsked: true)
        cloud.zonesReply = nil
        cloud.routesReply = nil
        await model.cloud?.sync(userAsked: true)
        XCTAssertEqual(model.zones.count, 1)
        XCTAssertEqual(model.places.routes.count, 1)
    }

    func testZonesAndRoutesAreNotFetchedOnEverySync() async throws {
        let cloud = FakeCloud()
        cloud.zonesReply = document
        cloud.routesReply = []
        let model = try model(cloud)
        await model.cloud?.sync()
        await model.cloud?.sync()
        XCTAssertEqual(cloud.placesFetches, 1)
        await model.cloud?.sync(userAsked: true)
        XCTAssertEqual(cloud.placesFetches, 2, "Pull to refresh always fetches")
    }

    func testChoosingARouteClosesAHikeAndARemovedRouteLeavesTheMap() async throws {
        let cloud = FakeCloud()
        cloud.routesReply = [route()]
        let model = try model(cloud)
        await model.cloud?.sync()
        model.selectedHike = UUID()
        model.selectedRoute = "r1"
        XCTAssertNil(model.selectedHike)
        XCTAssertEqual(model.displayedRoute?.name, "North Loop")
        cloud.routesReply = []
        await model.cloud?.sync(userAsked: true)
        XCTAssertNil(model.selectedRoute)
    }

    func testDisconnectingForgetsThem() async throws {
        let cloud = FakeCloud()
        cloud.zonesReply = document
        cloud.routesReply = [route()]
        let model = try model(cloud)
        await model.cloud?.sync()
        model.cloud?.disconnect()
        XCTAssertTrue(model.places.routes.isEmpty)
        XCTAssertTrue(model.zones.isEmpty)
    }

    private func point(_ altitude: Double?, accuracy: Double? = 5) -> TrackPoint {
        var value = TrackPoint(CLLocation(latitude: 36.78, longitude: -92.13))
        value.altitude = altitude
        value.verticalAccuracy = accuracy
        return value
    }

    private func hike(_ segments: [[TrackPoint]]) -> Hike {
        Hike(name: "Test", mapRevision: "v0037", startedAt: Date(), segments: segments)
    }

    func testGainCountsRealClimbsAndIgnoresWander() throws {
        let climb = hike([[100, 102, 101, 103, 106, 105, 112, 108, 104, 110].map { point($0) }])
        XCTAssertEqual(try XCTUnwrap(climb.elevationGainMeters), 18, accuracy: 0.01)
        XCTAssertEqual(try XCTUnwrap(hike([[100, 101, 102, 101, 100].map { point($0) }]).elevationGainMeters), 0)
    }

    func testGainDoesNotClimbAcrossAGapOrUseBadReadings() throws {
        let split = hike([[100, 110].map { point($0) }, [200, 210].map { point($0) }])
        XCTAssertEqual(try XCTUnwrap(split.elevationGainMeters), 20, accuracy: 0.01)
        let noisy = hike([[point(100), point(500, accuracy: 60), point(101)]])
        XCTAssertEqual(try XCTUnwrap(noisy.elevationGainMeters), 0)
    }

    func testARecordingWithNoAltitudeShowsNoGain() {
        XCTAssertNil(hike([[point(nil, accuracy: nil), point(nil, accuracy: nil)]]).elevationGainMeters)
        XCTAssertNil(hike([]).latestAltitudeMeters)
    }

    /// Heights rising evenly to the east: 100 m on the west edge, up by 1 m a column.
    private func grid(rows: Int = 3, cols: Int = 21, hole: Bool = false) throws -> ElevationGrid {
        var data = Data()
        for row in 0..<rows {
            for col in 0..<cols {
                let tenths: UInt16 = hole && row == 1 && col == 10 ? 65535 : UInt16(1000 + col * 10)
                withUnsafeBytes(of: tenths.littleEndian) { data.append(contentsOf: $0) }
            }
        }
        return try XCTUnwrap(ElevationGrid(west: 0, south: 0, east: 21, north: 3, rows: rows, cols: cols, heights: data))
    }

    private func walk(_ longitudes: [Double], latitude: Double = 1.5) -> [TrackPoint] {
        longitudes.map { longitude in
            var value = TrackPoint(CLLocation(latitude: latitude, longitude: longitude))
            value.altitude = nil
            value.verticalAccuracy = nil
            return value
        }
    }

    func testTheSampleMapHasGroundHeights() throws {
        let package = try XCTUnwrap(MapPackage.sample)
        let grid = try XCTUnwrap(ElevationGrid(package: package))
        let height = try XCTUnwrap(grid.meters(at: Coordinate(latitude: 44.52, longitude: -114.63)))
        XCTAssertGreaterThan(height, 1200)
        XCTAssertLessThan(height, 1800)
        let model = try self.model(FakeCloud())
        XCTAssertNotNil(model.elevationGrid, "The app finds the heights in the map it's showing")
        let track = walk([-114.64, -114.635, -114.63], latitude: 44.52)
        XCTAssertNotNil(ElevationProfile(hike: self.hike([track]), grid: model.elevationGrid))
    }

    func testAGridBlendsBetweenCellsAndStopsAtItsEdge() throws {
        let grid = try grid()
        XCTAssertEqual(try XCTUnwrap(grid.meters(at: Coordinate(latitude: 1.5, longitude: 5.5))), 105, accuracy: 0.01)
        XCTAssertEqual(try XCTUnwrap(grid.meters(at: Coordinate(latitude: 1.5, longitude: 6.0))), 105.5, accuracy: 0.01)
        XCTAssertNil(grid.meters(at: Coordinate(latitude: 1.5, longitude: 30)))
    }

    func testAGridHasNoAnswerNextToAMissingReading() throws {
        XCTAssertNil(try grid(hole: true).meters(at: Coordinate(latitude: 1.5, longitude: 10.5)))
    }

    func testAMalformedGridIsRefused() {
        XCTAssertNil(ElevationGrid(west: 0, south: 0, east: 1, north: 1, rows: 4, cols: 4, heights: Data(count: 3)))
    }

    func testTerrainGivesAClimbEvenWithNoGPSAltitude() throws {
        let profile = try XCTUnwrap(ElevationProfile(hike: hike([walk([0.5, 2.5, 4.5, 6.5, 8.5, 10.5])]), grid: grid()))
        XCTAssertTrue(profile.fromTerrain)
        XCTAssertEqual(profile.gainMeters, 10, accuracy: 0.01)
        XCTAssertEqual(try XCTUnwrap(profile.latestMeters), 110, accuracy: 0.01)
        XCTAssertEqual(profile.points.count, 6)
    }

    func testAHikeMostlyOffTheTerrainUsesGPSRatherThanMixingTheTwo() throws {
        var fixes = walk([0.5, 2.5]) + walk(Array(repeating: 40, count: 8))
        for index in fixes.indices { fixes[index].altitude = 300 + Double(index) * 5; fixes[index].verticalAccuracy = 5 }
        let profile = try XCTUnwrap(ElevationProfile(hike: hike([fixes]), grid: grid()))
        XCTAssertFalse(profile.fromTerrain)
        XCTAssertEqual(profile.gainMeters, 45, accuracy: 0.01)
    }

    func testAProfileKeepsSectionsApartAndStaysSmallEnoughToDraw() throws {
        let long = walk(stride(from: 0.5, to: 20, by: 0.01).map { $0 })
        let profile = try XCTUnwrap(ElevationProfile(hike: hike([long, long]), grid: grid()))
        XCTAssertEqual(Set(profile.points.map(\.section)), [0, 1])
        XCTAssertLessThanOrEqual(profile.points.count, ElevationProfile.chartPoints + 2)
        XCTAssertEqual(profile.points.map(\.miles), profile.points.map(\.miles).sorted())
    }

    func testNoHeightsAtAllMeansNoProfile() {
        XCTAssertNil(ElevationProfile(hike: hike([walk([40, 41, 42])]), grid: nil))
    }

    func testLatestAltitudeIsTheLastUsableEndOfATrack() {
        XCTAssertEqual(hike([[point(100), point(120)]]).latestAltitudeMeters, 120)
    }
}
