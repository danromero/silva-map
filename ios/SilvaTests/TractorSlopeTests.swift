import XCTest
@testable import Silva

/// The same cases as cloud/test/tractor-slope.test.ts, so a check reads the same on the phone and the hosted map.
final class TractorSlopeTests: XCTestCase {
    private let tiers = [
        SlopeGrid.Tier(from: 0, text: "Gentle ground", color: nil),
        SlopeGrid.Tier(from: 10, text: "Drive straight up or down", color: "#f0cd46"),
        SlopeGrid.Tier(from: 15, text: "Steep: don't cross or turn", color: "#eb8228"),
        SlopeGrid.Tier(from: 20, text: "Too steep: stay off", color: "#c81e1e"),
    ]

    /// 21 by 21 cells of 2 m, all 8° falling east, with one 22° cell falling south three cells east of the middle and a hole in a corner.
    private func grid() throws -> SlopeGrid {
        let rows = 21, cols = 21
        let latitudeSpan = Double(rows * 2) / 110_574, longitudeSpan = Double(cols * 2) / (111_320 * cos(36.75 * .pi / 180))
        let info = SlopeGrid.Info(west: -92.13, south: 36.75, east: -92.13 + longitudeSpan, north: 36.75 + latitudeSpan,
                                  rows: rows, cols: cols, scale: 4, none: 255, tiers: tiers)
        var cells = [UInt8](repeating: 0, count: rows * cols * 2)
        for i in 0..<(rows * cols) { cells[i * 2] = 32; cells[i * 2 + 1] = 64 }
        cells[(10 * cols + 13) * 2] = 88
        cells[(10 * cols + 13) * 2 + 1] = 128
        cells[0] = 255
        return try XCTUnwrap(SlopeGrid(info: info, cells: Data(cells)))
    }

    private func at(_ grid: SlopeGrid, _ row: Int, _ col: Int) -> Coordinate {
        let i = grid.info
        return Coordinate(latitude: i.north - (Double(row) + 0.5) / Double(i.rows) * (i.north - i.south),
                          longitude: i.west + (Double(col) + 0.5) / Double(i.cols) * (i.east - i.west))
    }

    func testReadsTheSlopeAndWhichWayTheGroundFalls() throws {
        let grid = try grid()
        let check = try XCTUnwrap(grid.check(at(grid, 5, 5), radius: SlopeGrid.pickedRadius))
        XCTAssertEqual(check.slope, 8)
        XCTAssertEqual(check.downhill, 90)
        XCTAssertEqual(check.tier, 0)
        XCTAssertEqual(grid.reading(check), SlopeReading(headline: "Gentle ground", here: "8° here, downhill east", nearby: nil, color: nil))
    }

    func testTakesItsAdviceFromTheSteepestGroundInReach() throws {
        let grid = try grid()
        XCTAssertEqual(grid.check(at(grid, 10, 10), radius: SlopeGrid.pickedRadius)?.tier, 0)
        let check = try XCTUnwrap(grid.check(at(grid, 10, 10), radius: 8))
        XCTAssertEqual(check.tier, 3)
        XCTAssertEqual(check.steepest, 22)
        XCTAssertEqual(check.distance, 6, accuracy: 0.5)
        XCTAssertEqual(grid.reading(check), SlopeReading(headline: "Too steep: stay off", here: "8° here, downhill east", nearby: "22° 20 ft east", color: "#c81e1e"))
    }

    func testOnTheSteepCellSaysSoWithoutPointingElsewhere() throws {
        let grid = try grid()
        let check = try XCTUnwrap(grid.check(at(grid, 10, 13), radius: 8))
        XCTAssertEqual(grid.reading(check), SlopeReading(headline: "Too steep: stay off", here: "22° here, downhill south", nearby: nil, color: "#c81e1e"))
    }

    func testSaysWhenThereIsNothingToGoOn() throws {
        let grid = try grid()
        XCTAssertNil(grid.check(at(grid, 0, 0), radius: 8))
        XCTAssertNil(grid.check(Coordinate(latitude: grid.info.south, longitude: grid.info.west - 0.01), radius: 8))
        XCTAssertEqual(grid.reading(nil).headline, "No slope data here")
        XCTAssertNil(SlopeGrid(info: grid.info, cells: Data(count: 10)), "A file of the wrong size isn't used")
    }

    func testAllowsForGPSByItsAccuracyWithinLimits() {
        XCTAssertEqual(SlopeGrid.gpsRadius(3), 5)
        XCTAssertEqual(SlopeGrid.gpsRadius(9), 9)
        XCTAssertEqual(SlopeGrid.gpsRadius(65), 15)
        XCTAssertEqual(SlopeGrid.gpsRadius(nil), 15)
    }

    func testTheSampleHasItsOwn() throws {
        XCTAssertNotNil(SlopeGrid(package: try XCTUnwrap(MapPackage.sample)))
    }
}
