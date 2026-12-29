import XCTest
@testable import Silva

/// The same cases as cloud/test/canopy.test.ts, so Treetops' card reads the same on the phone and the hosted map.
final class TreetopsTests: XCTestCase {
    /// A 2 x 2 grid, a degree on a side: open ground, 18 m, off the land, 0.5 m.
    private func grid() throws -> CanopyGrid {
        let info = CanopyGrid.Info(west: 0, south: 0, east: 2, north: 2, rows: 2, cols: 2, stepMeters: 0.5, none: 255)
        return try XCTUnwrap(CanopyGrid(info: info, cells: Data([0, 36, 255, 1])))
    }

    private func at(_ longitude: Double, _ latitude: Double) -> Coordinate { Coordinate(latitude: latitude, longitude: longitude) }

    func testReadsTheCellUnderItInMetersRowsFromTheNorth() throws {
        let grid = try grid()
        XCTAssertEqual([grid.height(at: at(0.5, 1.5)), grid.height(at: at(1.5, 1.5)), grid.height(at: at(0.5, 0.5)), grid.height(at: at(1.5, 0.5))],
                       [0, 18, nil, 0.5])
    }

    func testHasNothingOffTheGrid() throws {
        let grid = try grid()
        XCTAssertNil(grid.height(at: at(-0.1, 1)))
        XCTAssertNil(grid.height(at: at(1, 2.1)))
        XCTAssertNil(CanopyGrid(info: grid.info, cells: Data(count: 3)), "A file of the wrong size isn't used")
    }

    func testSaysItInFeetRoundedTo5Above10FtOpenUnder6Ft() {
        XCTAssertEqual(CanopyReading(meters: 18, stand: nil), CanopyReading(headline: "Trees about 60 ft", stand: nil))
        XCTAssertEqual(CanopyReading(meters: 2.5, stand: nil).headline, "Trees about 8 ft")
        XCTAssertEqual(CanopyReading(meters: 1.5, stand: nil).headline, "Open ground")
        XCTAssertEqual(CanopyReading(meters: nil, stand: nil), CanopyReading(headline: "No canopy data here", stand: "It covers the property only."))
    }

    func testNamesTheForestPlansStand() {
        XCTAssertEqual(CanopyReading(meters: 21, stand: ForestStand(name: "Stand K", coverName: "White oak", sizeClass: "Pole")).stand,
                       "Stand K · White oak · Pole")
        XCTAssertEqual(CanopyReading(meters: 0, stand: ForestStand(name: "Stand L", coverName: "Fields", sizeClass: nil)).stand, "Stand L · Fields")
    }

    func testFindsTheStandOutsideItsHoles() {
        func square(_ size: Double) -> [Coordinate] { [at(-size, -size), at(size, -size), at(size, size), at(-size, size), at(-size, -size)] }
        let ring = ForestStand(name: "Ring", polygons: [[square(2), square(1)]])
        let middle = ForestStand(name: "Middle", polygons: [[square(0.5)]])
        XCTAssertEqual(ForestStand.at(at(1.5, 0), in: [ring, middle])?.name, "Ring")
        XCTAssertEqual(ForestStand.at(at(0, 0), in: [ring, middle])?.name, "Middle", "The hole isn't the ring's")
        XCTAssertNil(ForestStand.at(at(3, 0), in: [ring, middle]))
    }

    func testAMapThatNamesNoSourcesStillReads() throws {
        let sample = try XCTUnwrap(MapPackage.sample).site
        XCTAssertEqual([sample.lidar, sample.elevationData, MapSite().elevationModel], ["lidar", "elevation data", "elevation model"])
        XCTAssertNil(MapSite().creditText)
    }

    /// The sample's stand-in is open ground with no stands, so the card works there without naming anyone else's.
    func testTheSampleIsOpenGround() throws {
        let sample = try XCTUnwrap(MapPackage.sample)
        let grid = try XCTUnwrap(CanopyGrid(package: sample))
        let middle = at((grid.info.west + grid.info.east) / 2, (grid.info.south + grid.info.north) / 2)
        XCTAssertEqual(CanopyReading(meters: grid.height(at: middle), stand: ForestStand.at(middle, in: ForestStand.list(in: sample))),
                       CanopyReading(headline: "Open ground", stand: nil))
    }
}
