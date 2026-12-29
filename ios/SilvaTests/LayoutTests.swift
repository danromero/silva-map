import XCTest
import SwiftUI
@testable import Silva

final class LayoutTests: XCTestCase {
    @MainActor func testLongReadingsAtPhoneWidthsInBothAppearances() throws {
        let date = Date()
        let hike = Hike(name: "Layout test", mapRevision: "v0022", startedAt: date, endedAt: date,
                        distanceMeters: 12.84 * 1609.344, activeSeconds: 12 * 3600 + 59 * 60 + 59)
        for width in [320.0, 390.0] {
            for dark in [false, true] {
                let scheme: ColorScheme = dark ? .dark : .light
                let traits = UITraitCollection(userInterfaceStyle: dark ? .dark : .light)
                var output: UIImage?
                traits.performAsCurrent {
                    let content = HikeReadings(hike: hike, now: date)
                        .frame(width: width - 48).padding(24).foregroundStyle(.primary)
                        .background(Color(.systemBackground)).environment(\.colorScheme, scheme)
                    let renderer = ImageRenderer(content: content)
                    renderer.scale = 3
                    output = renderer.uiImage
                }
                let image = try XCTUnwrap(output)
                XCTAssertEqual(image.size.width, width, accuracy: 0.1)
                XCTAssertGreaterThan(image.size.height, 60)
                XCTAssertLessThan(image.size.height, 180)
                let attachment = XCTAttachment(image: image)
                attachment.name = "ios-long-readings-\(Int(width))-\(dark ? "dark" : "light")"
                attachment.lifetime = .keepAlways
                add(attachment)
            }
        }
    }

    @MainActor func testLongReadingsAtIPadWidthsInBothAppearances() throws {
        let date = Date()
        let hike = Hike(name: "Layout test", mapRevision: "v0022", startedAt: date, endedAt: date,
                        distanceMeters: 12.84 * 1609.344, activeSeconds: 12 * 3600 + 59 * 60 + 59)
        // 820 pt portrait uses the 320 pt card; 1180 pt landscape uses the 360 pt card.
        for (screenWidth, cardWidth) in [(820, Style.findNarrow), (1180, Style.findWide)] {
            for dark in [false, true] {
                let scheme: ColorScheme = dark ? .dark : .light
                let traits = UITraitCollection(userInterfaceStyle: dark ? .dark : .light)
                var output: UIImage?
                traits.performAsCurrent {
                    let content = HikeReadings(hike: hike, now: date)
                        .frame(width: cardWidth - 2 * Style.rowInset).padding(Style.rowInset).foregroundStyle(.primary)
                        .background(Color(.systemBackground)).environment(\.colorScheme, scheme)
                    let renderer = ImageRenderer(content: content)
                    renderer.scale = 2
                    output = renderer.uiImage
                }
                let image = try XCTUnwrap(output)
                XCTAssertEqual(image.size.width, cardWidth, accuracy: 0.1)
                XCTAssertGreaterThan(image.size.height, 60)
                XCTAssertLessThan(image.size.height, 180)
                let attachment = XCTAttachment(image: image)
                attachment.name = "ipad-long-readings-\(screenWidth)-\(dark ? "dark" : "light")"
                attachment.lifetime = .keepAlways
                add(attachment)
            }
        }
    }

    func planner(_ layout: MapLayout) -> LabelPlanner {
        LabelPlanner(layout: layout) { text, size in
            let lines = text.split(separator: "\n")
            return CGSize(width: CGFloat(lines.map(\.count).max() ?? 1) * size * 0.56 + 8, height: CGFloat(lines.count) * size * 1.2 + 2)
        }
    }

    /// A phone's screen of the map around `middle`, or around the middle of the map's fit.
    func worldPlan(_ planner: LabelPlanner, _ layout: MapLayout, zoom: Double, overviewZoom: Double = 15, middle: [Double]? = nil) -> (plan: [LabelPlanner.Placement], world: CGFloat) {
        let world = 512 * CGFloat(pow(2, zoom))
        let middle = middle ?? [(layout.fit[0] + layout.fit[2]) / 2, (layout.fit[1] + layout.fit[3]) / 2]
        let unit = LabelPlanner.unit(middle)
        let center = CGPoint(x: unit.x * world, y: unit.y * world)
        return (planner.plan(zoom: zoom, overviewZoom: overviewZoom, worldSize: world, visible: CGRect(x: center.x - 195, y: center.y - 360, width: 390, height: 720)), world)
    }

    private struct PlacementFixture: Decodable {
        struct Expected: Decodable { let id: String; let offset: [Double]; let leaderEnd: [Double]? }
        struct Step: Decodable {
            let zoom: Double, overviewZoom: Double, worldSize: Double
            let visible: [Double], controls: [[Double]]
            let expected: [Expected]
        }
        struct Case: Decodable { let name: String; let steps: [Step] }
        let boxes: [String: [Double]]
        let layout: MapLayout
        let cases: [Case]
    }

    /// The same fixtures as cloud/test/labels.test.ts, so this planner and the hosted map's labels.ts can't drift apart.
    /// cloud/test/build-label-fixture.ts rebuilds them, and only a repository with a map
    /// of its own has the `land` one. A thousandth of a point only absorbs rounding: names sit on a 4 point grid, so a
    /// different rule can't hide in it.
    func testPlacesNamesLikeTheHostedMap() throws {
        let folder = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("../../cloud/test").standardizedFileURL
        try checkPlacements(folder.appendingPathComponent("label-placement/sample.json"))
        let land = folder.appendingPathComponent("label-placement/land.json")
        if FileManager.default.fileExists(atPath: land.path) { try checkPlacements(land) }
    }

    private func checkPlacements(_ url: URL) throws {
        let fixture = try JSONDecoder().decode(PlacementFixture.self, from: Data(contentsOf: url))
        let rect = { (r: [Double]) in CGRect(x: r[0], y: r[1], width: r[2], height: r[3]) }
        for test in fixture.cases {
            let planner = LabelPlanner(layout: fixture.layout) { text, _ in
                let box = fixture.boxes[text, default: [0, 0]]
                return CGSize(width: box[0], height: box[1])
            }
            for (index, step) in test.steps.enumerated() {
                let plan = planner.plan(zoom: step.zoom, overviewZoom: step.overviewZoom, worldSize: step.worldSize, visible: rect(step.visible), controls: step.controls.map(rect))
                let place = "\(test.name), step \(index) at zoom \(step.zoom)"
                XCTAssertEqual(plan.map(\.id), step.expected.map(\.id), place)
                guard plan.count == step.expected.count else { continue }
                for (placement, expected) in zip(plan, step.expected) {
                    XCTAssertEqual(placement.offset.dx, expected.offset[0], accuracy: 0.001, "\(place): \(placement.id)")
                    XCTAssertEqual(placement.offset.dy, expected.offset[1], accuracy: 0.001, "\(place): \(placement.id)")
                    XCTAssertEqual(placement.leaderEnd == nil, expected.leaderEnd == nil, "\(place): \(placement.id) leader")
                    if let end = placement.leaderEnd, let wanted = expected.leaderEnd {
                        XCTAssertEqual(end.dx, wanted[0], accuracy: 0.001, "\(place): \(placement.id) leader end")
                        XCTAssertEqual(end.dy, wanted[1], accuracy: 0.001, "\(place): \(placement.id) leader end")
                    }
                }
            }
        }
    }

    func testTheSampleMapPlacesItsNames() throws {
        let url = try XCTUnwrap(MapPackage.sample?.url("layout.json"))
        let layout = try JSONDecoder().decode(MapLayout.self, from: Data(contentsOf: url))
        let plan = worldPlan(planner(layout), layout, zoom: 16.2).plan
        XCTAssertFalse(plan.filter { !$0.id.hasPrefix("distance:") }.isEmpty, "Names appear on zooming in")
    }

    @MainActor func testLabelsNeverWrapMidWordAsTextGrows() {
        let annotation = LabelAnnotation(id: "test", text: "Cottonwood\nCrossing", kind: "crossing")
        let view = LabelView(annotation: annotation)
        for size in [CGFloat(11), 12, 13, 14] {
            view.apply(LabelPlanner.Placement(id: "test", offset: .zero, leaderEnd: nil), textSize: size, duration: 0)
            let sizes = view.labelSizes
            XCTAssertGreaterThanOrEqual(sizes.actual.width, sizes.needed.width, "Size \(size)")
            XCTAssertGreaterThanOrEqual(sizes.actual.height, sizes.needed.height, "Size \(size)")
        }
    }

    func testTerrainCoverZoomFillsTheScreen() {
        let terrain = [-92.1485, 36.7441, -92.1271, 36.7613]
        let size = CGSize(width: 390, height: 844)
        let zoom = MapLimits.coverZoom(terrain: terrain, size: size)
        let world = 512 * pow(2, zoom)
        let mercator = { (latitude: Double) in log(tan(.pi / 4 + latitude * .pi / 360)) / (2 * .pi) }
        // The taller side decides: the terrain just matches the screen's height and exceeds its width.
        XCTAssertEqual((mercator(terrain[3]) - mercator(terrain[1])) * world, 844, accuracy: 0.01)
        XCTAssertGreaterThan((terrain[2] - terrain[0]) / 360 * world, 390)
    }
}
