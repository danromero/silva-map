import XCTest
@testable import Silva

/// The iPad card's search follows the hosted map's rules (`findMatches` in cloud/src/client/find.ts).
final class FindIndexTests: XCTestCase {
    private func entry(_ name: String, _ group: FindEntry.Group, aliases: [String] = []) -> FindEntry {
        FindEntry(id: "\(group)-\(name)", name: name, group: group, aliases: aliases, target: .trail(name))
    }

    func testNothingTypedFindsNothing() {
        XCTAssertTrue(FindIndex.matches([entry("Elm Trail", .trails)], query: "  ").isEmpty)
    }

    func testFindsByAnyPartOfTheNameWhateverTheCase() {
        let found = FindIndex.matches([entry("Elm Trail", .trails), entry("Bison Way", .trails)], query: "LM TR")
        XCTAssertEqual(found.map(\.name), ["Elm Trail"])
    }

    func testGroupsComeInOrderThenNamesStartingWithItThenByName() {
        let entries = [entry("Old Bear Den", .waypoints), entry("Brown Bear Way", .trails), entry("Bear Path 10", .trails),
                       entry("Bear Path 2", .trails), entry("Bear Meadow", .places)]
        XCTAssertEqual(FindIndex.matches(entries, query: "bear").map(\.name),
                       ["Bear Path 2", "Bear Path 10", "Brown Bear Way", "Bear Meadow", "Old Bear Den"])
    }

    func testAnEarlierNameOrANoteStillFindsIt() {
        let entries = [entry("Opossum Trail", .trails, aliases: ["Lower Loop"]), entry("Mow the meadow", .tasks, aliases: ["Bring the brush hog"])]
        XCTAssertEqual(FindIndex.matches(entries, query: "lower").map(\.name), ["Opossum Trail"])
        XCTAssertEqual(FindIndex.matches(entries, query: "brush").map(\.name), ["Mow the meadow"])
    }

    func testSectionsHoldOnlyGroupsWithMatches() {
        let entries = [entry("Bear Den", .waypoints), entry("Bear Way", .trails), entry("House", .places)]
        let sections = FindIndex.sections(entries, query: "bear")
        XCTAssertEqual(sections.map(\.group), [.trails, .waypoints])
        XCTAssertEqual(sections.map { $0.entries.count }, [1, 1])
    }

    func testATrailReadsItsEarlierNamesFromThePackage() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("find-index-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder.appendingPathComponent("native"), withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let trails = #"{"type":"FeatureCollection","features":[{"type":"Feature","geometry":{"type":"LineString","coordinates":[[-92.13,36.78],[-92.14,36.79]]},"properties":{"id":"t1","name":"Opossum Trail","length_m":300,"earlier_names":["Lower Loop"]}}]}"#
        try Data(trails.utf8).write(to: folder.appendingPathComponent("native/trails.geojson"))
        let catalog = TrailCatalog(package: MapPackage(folder: folder))
        XCTAssertEqual(catalog.trails.first?.earlierNames, ["Lower Loop"])
    }
}
