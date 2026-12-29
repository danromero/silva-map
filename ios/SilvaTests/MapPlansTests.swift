import XCTest
@testable import Silva

/// The fall line's labels and the crossing's and stands' cards say what the hosted map says. These repeat the cases in
/// `cloud/test/fall-line.test.ts`, `tractor-trails.test.ts` and `forest.test.ts`.
final class MapPlansTests: XCTestCase {
    private func stand(_ overrides: [String: Any] = [:]) -> [String: Any] {
        var p: [String: Any] = [
            "id": "sample-stand-g-1", "name": "Stand G", "stand_id": "G", "stand_piece": NSNull(), "stand_cover": "hardwood", "cover_name": "Hardwood",
            "mapped_acres": 18.2, "plan_acres": 18, "area_acres": 18, "land_use": "Forest, Hardwood", "size_class": "Pole sawlog",
            "basal_area": 88, "trees_per_acre": 210, "mean_stand_diameter_in": 8, "volume_mbf_per_acre": 2,
            "species": [["species": "White oak", "basal_area": 45, "percent": 51], ["species": "Hickory", "basal_area": 19, "percent": 22]],
            "treatments": [["year": 2031, "type": "Upkeep", "subtype": "Weeding", "acres": 18, "description": "Pull the thistles."],
                           ["year": 2032, "type": "Opening", "subtype": "Wildlife opening", "acres": NSNull(), "description": "Clear 1 small opening."]],
            "stand_summary": "A made-up stand.", "label_coordinates": [-92.138, 36.753],
        ]
        for (key, value) in overrides { p[key] = value }
        // As JSONSerialization reads them: numbers come back as NSNumber.
        return try! JSONSerialization.jsonObject(with: JSONSerialization.data(withJSONObject: p)) as! [String: Any]
    }

    func testLabelsEachEndOfTheFallLineAndTheDropBetween() throws {
        let file = #"{"type":"FeatureCollection","features":[{"type":"Feature","geometry":{"type":"LineString","coordinates":[[-92.1402,36.7581],[-92.133,36.754]]},"properties":{"high_ft":1310,"low_ft":1010,"drop_ft":300,"length_m":787,"grade_pct":11.6}}]}"#
        let line = try XCTUnwrap(MapPlans.fallLine(Data(file.utf8)))
        XCTAssertEqual(line.highText, "High point · 1,310 ft")
        XCTAssertEqual(line.lowText, "Low point · 1,010 ft")
        XCTAssertEqual(line.summary, "300 ft drop · 0.49 mi · 12% grade")
        XCTAssertEqual(line.high, [-92.1402, 36.7581])
    }

    func testLabelsEachStandWithItsCoverAndSize() {
        XCTAssertEqual(MapPlans.standLine(stand()), "Hardwood · 18.2 ac")
        XCTAssertEqual(MapPlans.standLine(stand(["mapped_acres": 50])), "Hardwood · 50 ac")
    }

    func testGivesThePlansFiguresAndWhatsNext() throws {
        let note = try XCTUnwrap(MapPlans.standNote(stand(), year: 2031))
        XCTAssertEqual(note.title, "Stand G · Hardwood")
        XCTAssertEqual(note.paragraphs, ["18.2 ac on the map, 18 ac in the plan. Forest, Hardwood.",
                                         "Pole sawlog, 88 sq ft basal area, 210 trees an acre, 8.0 in mean diameter, 2 MBF sawlog an acre.",
                                         "White oak 51%, hickory 22% of basal area.", "A made-up stand."])
        XCTAssertEqual(note.bullets, ["2031: Weeding, 18 ac. Pull the thistles.", "2032: Wildlife opening. Clear 1 small opening."])
        XCTAssertNil(note.footnote, "A stand with no credit shows none")
        XCTAssertEqual(MapPlans.standNote(stand(["source": "From the plan."]), year: 2031)?.footnote, "From the plan.")
        XCTAssertEqual(MapPlans.standNote(stand(), year: 2032)?.bullets.count, 1, "A treatment whose year has passed drops off")
        XCTAssertEqual(MapPlans.standNote(stand(), year: 2035)?.bullets.count, 2, "Unless all have")
    }

    func testAStandInTwoPiecesSharesThePlansFigures() throws {
        let note = try XCTUnwrap(MapPlans.standNote(stand(["stand_id": "H", "stand_piece": "west side", "cover_name": "White pine",
                                                           "stand_cover": "white_pine", "mapped_acres": 9, "area_acres": 24]), year: 2031))
        XCTAssertEqual(note.title, "Stand H · White pine (west side)")
        XCTAssertTrue(note.paragraphs[0].hasPrefix("9 ac on the map. The plan's Area H is 24 ac in two pieces"), note.paragraphs[0])
    }

    func testFieldsAndHouseLotsHaveNoTimberFigures() throws {
        let note = try XCTUnwrap(MapPlans.standNote(stand(["stand_id": "K", "stand_cover": "field", "cover_name": "Fields", "basal_area": NSNull(),
                                                           "species": [Any](), "treatments": [Any]()]), year: 2031))
        XCTAssertEqual(note.paragraphs.count, 2, "Size and summary only")
        XCTAssertEqual(note.bullets, ["No treatments recommended."])
    }

    func testDescribesTheBrookCrossingAndLinksToItInMaps() throws {
        let written: [String: Any] = ["type": "Feature", "geometry": ["type": "Point", "coordinates": [-92.138514, 36.748993]],
                                      "properties": ["kind": "crossing", "id": "C1", "brook": "Mill Creek", "elevation_ft": 905, "banks_m": [0.3, 0.6], "drainage_acres": 340,
                                                     "where": "just below the mill", "note": "A made-up crossing."]]
        let feature = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONSerialization.data(withJSONObject: written)) as? [String: Any])
        let found = try XCTUnwrap(MapPlans.crossingNote(feature, site: MapSite(elevationYear: 2019)))
        XCTAssertEqual(found.note.title, "Potential brook crossing")
        XCTAssertEqual(found.note.paragraphs[0], "Mill Creek at 905 ft, just below the mill.")
        XCTAssertEqual(found.note.paragraphs[1], "Banks under 1 m high in the 2019 elevation model. The brook drains about 340 acres here.")
        XCTAssertEqual(found.note.paragraphs[2], "A made-up crossing.")
        XCTAssertEqual(found.note.coordinates, "36.74899, -92.13851")
        XCTAssertEqual(found.note.maps?.absoluteString, "https://maps.apple.com/?ll=36.748993,-92.138514&q=Potential%20brook%20crossing")
        var taller = feature
        taller["properties"] = (feature["properties"] as! [String: Any]).merging(["banks_m": [NSNumber(value: 0.5), NSNumber(value: 1.4)]]) { $1 }
        XCTAssertTrue(try XCTUnwrap(MapPlans.crossingNote(taller)).note.paragraphs[1].hasPrefix("Banks about 1.5 m high"))
        // A map without the owner's words or the model's year says less, and nothing of Dan's.
        var plain = feature
        plain["properties"] = (feature["properties"] as! [String: Any]).filter { !["where", "note"].contains($0.key) }
        XCTAssertEqual(try XCTUnwrap(MapPlans.crossingNote(plain)).note.paragraphs,
                       ["Mill Creek at 905 ft.", "Banks under 1 m high in the elevation model. The brook drains about 340 acres here."])
    }

    /// The sample carries the files, empty, so it opens no cards.
    @MainActor func testTheSampleHasNoCardsToOpen() throws {
        XCTAssertTrue(MapPlans.notes(in: try XCTUnwrap(MapPackage.sample)).isEmpty)
    }
}
