import XCTest
import CoreLocation
import MapLibre
@testable import Silva

/// Timings, not checks, so they're skipped unless asked for: `TEST_RUNNER_SILVA_BENCHMARK=1` before `xcodebuild test-without-building
/// -only-testing:SilvaTests/BenchmarkTests`. Each prints `BENCH` lines. The numbers from December 2 are in the iPhone handoff.
final class BenchmarkTests: XCTestCase {
    override func setUpWithError() throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["SILVA_BENCHMARK"] != nil, "Timings only, run on request")
    }

    private func milliseconds(_ work: () throws -> Void) rethrows -> Double {
        let start = CFAbsoluteTimeGetCurrent()
        try work()
        return (CFAbsoluteTimeGetCurrent() - start) * 1000
    }

    private func report(_ name: String, _ samples: [Double]) {
        let sorted = samples.sorted()
        print(String(format: "BENCH %@: first %.2f ms, median %.2f ms, max %.2f ms over %d", name, samples[0], sorted[sorted.count / 2], sorted.last!, samples.count))
    }

    private var homeMap: MapPackage {
        get throws { try HomeMap.package() }
    }

    // MARK: Launch

    @MainActor private final class Probe: NSObject, @preconcurrency MLNMapViewDelegate {
        var onStyle: ((MLNStyle) -> Void)?
        var onFrame: (() -> Void)?
        func mapView(_ map: MLNMapView, didFinishLoading style: MLNStyle) { onStyle?(style) }
        func mapViewDidFinishRenderingFrame(_ map: MLNMapView, fullyRendered: Bool) { onFrame?() }
    }

    /// What `OfflineMap.didFinishLoading` does for the four layers that start hidden (the slope grid, the forest plan's letters,
    /// the fall line's labels and the study's crossing), against the rest of that call, the style's load and the first frame drawn.
    /// Each loop is a fresh style for one theme, as a launch or a theme switch makes.
    @MainActor func testWhatTheHiddenLayersCostWhenTheStyleLoads() throws {
        let package = try homeMap
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.first as? UIWindowScene)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        var samples: [String: [Double]] = [:]
        func add(_ name: String, _ value: Double) { samples[name, default: []].append(value) }
        for round in 0..<8 {
            let dark = round % 2 == 1
            let probe = Probe()
            let loaded = expectation(description: "style \(round)"), drawn = expectation(description: "frame \(round)")
            var styleAt = 0.0
            let created = CFAbsoluteTimeGetCurrent()
            let map = MLNMapView(frame: window.bounds, styleURL: try XCTUnwrap(package.styleURL(dark: dark)))
            map.delegate = probe
            if let center = package.center { map.setCenter(center, zoomLevel: 15, animated: false) }
            probe.onStyle = { style in
                add("style load (MapLibre)", (CFAbsoluteTimeGetCurrent() - created) * 1000)
                let call = CFAbsoluteTimeGetCurrent()
                // The rest of didFinishLoading, which stays.
                add("rest: layout.json decode", self.milliseconds {
                    _ = try? JSONDecoder().decode(MapLayout.self, from: Data(contentsOf: package.url("layout.json")!))
                })
                add("rest: scenery images", self.milliseconds {
                    for (name, image) in OfflineMap.Coordinator.sceneryImages(package, dark: dark) { style.setImage(image, forName: name) }
                })
                add("rest: place names", self.milliseconds { MapPlaceNames.add(to: style, package: package, dark: dark) })
                // The hidden layers' part.
                var grid: SlopeGrid?
                add("hidden: slope grid read", self.milliseconds { grid = SlopeGrid(package: package) })
                add("hidden: slope layer", self.milliseconds {
                    guard let i = grid?.info, let url = package.url("tractor_slope.png") else { return }
                    let corners = MLNCoordinateQuad(topLeft: CLLocationCoordinate2D(latitude: i.north, longitude: i.west),
                                                    bottomLeft: CLLocationCoordinate2D(latitude: i.south, longitude: i.west),
                                                    bottomRight: CLLocationCoordinate2D(latitude: i.south, longitude: i.east),
                                                    topRight: CLLocationCoordinate2D(latitude: i.north, longitude: i.east))
                    let source = MLNImageSource(identifier: "app-tractor-slope", coordinateQuad: corners, url: url)
                    style.addSource(source)
                    let layer = MLNRasterStyleLayer(identifier: "app-tractor-slope", source: source)
                    layer.isVisible = false
                    style.addLayer(layer)
                })
                add("hidden: forest.geojson parse", self.milliseconds {
                    _ = try? JSONSerialization.jsonObject(with: Data(contentsOf: package.url("forest.geojson")!))
                })
                add("hidden: tractor_trails.geojson parse", self.milliseconds {
                    _ = try? JSONSerialization.jsonObject(with: Data(contentsOf: package.url("tractor_trails.geojson")!))
                })
                let ink = UIColor(hex: dark ? "#f4efe2" : "#1f2a1f"), paper = UIColor(hex: dark ? "#1b1f1b" : "#f7f3e8")
                add("hidden: MapPlans.add (two parses, 14 images: 10 stands, 3 fall-line labels, crossing)", self.milliseconds {
                    MapPlans.add(to: style, package: package, colors: MapPlans.Colors(ink: ink, paper: paper, map: paper, dark: dark))
                })
                styleAt = CFAbsoluteTimeGetCurrent()
                add("whole call as timed here", (styleAt - call) * 1000)
                loaded.fulfill()
            }
            probe.onFrame = {
                guard styleAt > 0 else { return }
                probe.onFrame = nil
                add("map created to first frame after the style", (CFAbsoluteTimeGetCurrent() - created) * 1000)
                drawn.fulfill()
            }
            window.addSubview(map)
            wait(for: [loaded, drawn], timeout: 60)
            map.removeFromSuperview()
        }
        for name in samples.keys.sorted() { report(name, samples[name]!) }
        print(String(format: "BENCH stand images: %d in forest.geojson", MapPlans.notes(in: package).values.filter { $0.kind == .stand }.count))
    }

    // MARK: Recording

    /// A walk: a fix every second about 3 m on, with altitude and speed, as `TrackPoint` keeps them.
    private func longHike(points: Int, start: Date) -> Hike {
        var hike = Hike(name: "Long walk", mapRevision: "v0054", startedAt: start, runningSince: start)
        let track = (0..<points).map { i -> TrackPoint in
            let east = 3 * Double(i), wiggle = 40 * sin(Double(i) / 50)
            let location = CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755 + wiggle / 111_132, longitude: -92.144 + east / (111_320 * cos(36.755 * .pi / 180))),
                                      altitude: 300 + 20 * sin(Double(i) / 300), horizontalAccuracy: 4.7, verticalAccuracy: 8.3,
                                      course: 90, courseAccuracy: 5, speed: 1.31, speedAccuracy: 0.4, timestamp: start.addingTimeInterval(Double(i)))
            return TrackPoint(location)
        }
        hike.segments = [track]
        hike.distanceMeters = 3 * Double(points)
        hike.needsNewSegment = false
        return hike
    }

    private func library(activePoints: Int, start: Date) -> LibraryState {
        let finished = (0..<12).map { i -> Hike in
            let at = start.addingTimeInterval(-86_400 * Double(i + 1))
            return Hike(name: "Walk \(i)", mapRevision: "v0054", startedAt: at, endedAt: at.addingTimeInterval(3600))
        }
        let waypoints = (0..<40).map { i in
            Waypoint(name: "Waypoint \(i)", coordinate: Coordinate(latitude: 36.755 + Double(i) / 10_000, longitude: -92.144), createdAt: start, accuracy: 5, hasPhoto: i % 2 == 0)
        }
        return LibraryState(active: longHike(points: activePoints, start: start), hikes: finished, waypoints: waypoints)
    }

    /// The whole active track goes into the index at every checkpoint: about every 3 m walking and every 15 s. This times what
    /// `AppModel.checkpoint()` costs on the main actor at each length, and splits `DiskStore.save` into its parts.
    @MainActor func testWhatACheckpointCostsOnALongHike() throws {
        for points in [1_000, 3_000, 10_000] {
            let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            defer { try? FileManager.default.removeItem(at: directory) }
            let start = Date().addingTimeInterval(-Double(points) - 60)
            let disk = try DiskStore(directory: directory)
            var state = library(activePoints: points, start: start)
            try disk.save(state)
            // The finished hikes' files are written once, then left alone, as on the phone.
            let size = try Data(contentsOf: disk.primary).count

            // The parts, each by itself.
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.sortedKeys]
            var encode: [Double] = [], decode: [Double] = [], valid: [Double] = [], write: [Double] = [], save: [Double] = []
            for _ in 0..<10 {
                var data = Data()
                encode.append(try milliseconds { data = try encoder.encode(state) })
                decode.append(milliseconds { _ = try? JSONDecoder().decode(LibraryState.self, from: data) })
                valid.append(milliseconds { _ = state.isValid })
                let scratch = directory.appendingPathComponent("scratch.json")
                write.append(try milliseconds { try data.write(to: scratch, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication]) })
                let last = state.active!.segments[0].last!
                state.active?.segments[0].append(last)
                save.append(try milliseconds { try disk.save(state) })
            }
            report("\(points) points: index file \(size / 1024) KB; DiskStore.save", save)
            report("\(points) points: encode the library", encode)
            report("\(points) points: decode the old index", decode)
            report("\(points) points: isValid", valid)
            report("\(points) points: one atomic write", write)

            // The real call, from a model that opened this library, as a checkpoint after a fix runs it.
            let model = AppModel(directory: directory, startClock: false)
            XCTAssertEqual(model.state.active?.pointCount, points + 10)
            model.waitForSaves()
            var onMain: [Double] = [], written: [Double] = []
            for _ in 0..<10 {
                let asked = CFAbsoluteTimeGetCurrent()
                onMain.append(milliseconds { model.checkpoint() })
                model.waitForSaves()
                written.append((CFAbsoluteTimeGetCurrent() - asked) * 1000)
            }
            report("\(points) points: AppModel.checkpoint() on the main actor", onMain)
            report("\(points) points: until that checkpoint is written, on the library's writer", written)
        }
    }
}
