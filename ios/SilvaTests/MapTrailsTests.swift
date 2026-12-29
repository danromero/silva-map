import CoreLocation
import XCTest
@testable import Silva

@MainActor final class MapTrailsTests: XCTestCase {
    private func point(_ latitude: Double, _ longitude: Double) -> Coordinate { Coordinate(latitude: latitude, longitude: longitude) }

    private func trail(_ id: String, _ line: [Coordinate], potential: Bool = false) -> MapTrail {
        MapTrail(id: id, name: id.capitalized, lengthMeters: TrailGeometry.length(of: line), isPotential: potential, line: line)
    }

    /// Rises 1 m per column to the east, over about 111 m per column at the equator.
    private func slope() throws -> ElevationGrid {
        var data = Data()
        for _ in 0..<3 { for col in 0..<21 { withUnsafeBytes(of: UInt16(1000 + col * 10).littleEndian) { data.append(contentsOf: $0) } } }
        return try XCTUnwrap(ElevationGrid(west: 0, south: 0, east: 0.021, north: 0.003, rows: 3, cols: 21, heights: data))
    }

    func testTheRealMapHasNamedTrailsToTap() throws {
        let catalog = TrailCatalog(package: try HomeMap.package())
        XCTAssertGreaterThan(catalog.trails.count, 30)
        XCTAssertTrue(catalog.trails.allSatisfy { !$0.name.isEmpty && $0.lengthMeters > 0 && $0.line.count > 1 })
        XCTAssertTrue(catalog.trails.contains { $0.isPotential })
        XCTAssertFalse(catalog.places.isEmpty)
    }

    func testADamagedPackageJustHasNoTrails() {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        XCTAssertEqual(TrailCatalog(package: MapPackage(folder: folder)), TrailCatalog())
    }

    func testDistanceToALineIsToItsNearestPart() {
        let line = [point(0, 0), point(0, 0.001)]
        XCTAssertEqual(TrailGeometry.distance(from: point(0.0001, 0.0005), to: line), 11.1, accuracy: 0.2)
        XCTAssertEqual(TrailGeometry.distance(from: point(0, 0.0012), to: line), 22.3, accuracy: 0.3, "Past the end, it's the distance to the end")
    }

    func testPointsAlongALineAreEvenAndIncludeBothEnds() {
        let line = [point(0, 0), point(0, 0.0005), point(0, 0.001)]
        let stations = TrailGeometry.points(along: line, every: 10)
        XCTAssertEqual(stations.first, line.first)
        XCTAssertEqual(stations.last, line.last)
        let gaps = zip(stations, stations.dropFirst()).dropLast().map { $0.0.location.distance(from: $0.1.location) }
        XCTAssertFalse(gaps.isEmpty)
        for gap in gaps { XCTAssertEqual(gap, 10, accuracy: 0.05) }
    }

    func testATrailMeetsOnesTouchingItsEndsOrPartWayAlong() {
        let main = trail("main", [point(0, 0), point(0, 0.002)])
        let atEnd = trail("end", [point(0, 0.002), point(0.001, 0.002)])
        let partWay = trail("branch", [point(0, 0.001), point(0.001, 0.001)])
        let apart = trail("apart", [point(0.0005, 0), point(0.001, 0)])
        let potential = trail("maybe", [point(0, 0), point(-0.001, 0)], potential: true)
        let catalog = TrailCatalog(trails: [main, atEnd, partWay, apart, potential])
        let names = TrailFacts(trail: main, catalog: catalog, zones: [], grid: nil).connections
        XCTAssertEqual(Set(names.map(\.name)), ["End", "Branch"], "Nothing unattached, and no trail that isn't cleared")
        XCTAssertEqual(names.first { $0.name == "End" }?.trailID, "end")
    }

    func testAPlaceAtAnEndIsAConnectionWithNoPageToOpen() {
        let main = trail("main", [point(0, 0), point(0, 0.002)])
        let catalog = TrailCatalog(trails: [main], places: [MapPlaceMark(name: "Barn", coordinate: point(0.0001, 0)), MapPlaceMark(name: "Far", coordinate: point(0.01, 0))])
        XCTAssertEqual(TrailFacts(trail: main, catalog: catalog, zones: [], grid: nil).connections, [.init(name: "Barn", trailID: nil)])
    }

    func testZonesAreListedInTheOrderTheTrailReachesThem() {
        let west = MapZone(name: "3", outline: [point(-1, -1), point(-1, 0.001), point(1, 0.001), point(1, -1), point(-1, -1)])
        let east = MapZone(name: "Cabin Meadow", outline: [point(-1, 0.001), point(-1, 1), point(1, 1), point(1, 0.001), point(-1, 0.001)])
        let main = trail("main", [point(0, 0), point(0, 0.002)])
        XCTAssertEqual(TrailFacts(trail: main, catalog: TrailCatalog(trails: [main]), zones: [east, west], grid: nil).zones, ["3", "Cabin Meadow"])
    }

    func testTerrainGivesTheClimbEachWay() throws {
        let line = [point(0.0015, 0.0005), point(0.0015, 0.0105)]
        let terrain = try XCTUnwrap(TrailTerrain(line: line, grid: try slope()))
        XCTAssertEqual(terrain.climbMeters, 10, accuracy: 2.1, "A last rise under the step isn't counted")
        XCTAssertEqual(terrain.climbBackMeters, 0, accuracy: 0.01)
        XCTAssertEqual(terrain.bigClimbMeters, terrain.climbMeters)
        XCTAssertEqual(terrain.highestMeters - terrain.lowestMeters, 10, accuracy: 0.5)
        XCTAssertEqual(terrain.steepestPercent, 1 / 111.3 * 100, accuracy: 0.3)
    }

    func testATrailOffTheTerrainHasNoTerrainFacts() throws {
        XCTAssertNil(TrailTerrain(line: [point(5, 5), point(5, 5.01)], grid: try slope()))
        XCTAssertNil(TrailTerrain(line: [point(0.0015, 0.0005), point(0.0015, 0.0105)], grid: nil))
    }

    func testChoosingATrailWorksOutItsFactsAndClearingForgetsThem() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: directory) }
        let model = AppModel(directory: directory, startClock: false)
        let first = try XCTUnwrap(model.trailCatalog.trails.first)
        model.selectedTrail = first.id
        XCTAssertEqual(model.displayedTrail?.id, first.id)
        XCTAssertNotNil(model.trailFacts)
        model.selectedTrail = "not a trail"
        XCTAssertNil(model.trailFacts)
        model.selectedTrail = nil
        XCTAssertNil(model.displayedTrail)
    }
}
