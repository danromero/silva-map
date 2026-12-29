import Foundation
import MapLibre
import UIKit

/// The 3D view's ground: the package's 5 m heights as a mesh, and its look, which is the flat map itself, photographed by
/// MapLibre's snapshotter with its names and flat trees off and draped over the mesh (plans/native-3d-plan.md). So every
/// background, wash and line the flat map draws shows in 3D with no drawing code of its own.
enum Land3DGround {
    struct Mesh {
        /// East, north and up for each vertex, the up steepened as drawn.
        var vertices: [Float]
        var indices: [UInt32]
    }

    /// How many rings of ever wider cells carry the ground past the grid's edge, easing to its rim: the last is about 10 km out,
    /// so the land doesn't end at a cliff short of the horizon.
    static let apronRings = 11

    /// A grid line's place in cells from the grid's first: the grid's own cells, then each apron ring twice as far out as the last.
    static func gridLines(_ count: Int, rings: Int = apronRings) -> [Double] {
        let before = (1...rings).reversed().map { -(pow(2, Double($0)) - 1) }
        let after = (1...rings).map { Double(count - 1) + pow(2, Double($0)) - 1 }
        return before + (0..<count).map(Double.init) + after
    }

    /// The ground as triangles in a local frame, counterclockwise seen from above.
    static func mesh(grid: HeightGrid, frame: Land3DFrame, rings: Int = apronRings) -> Mesh {
        let info = grid.info, xs = gridLines(info.cols, rings: rings), ys = gridLines(info.rows, rings: rings)
        var vertices = [Float](repeating: 0, count: xs.count * ys.count * 3)
        grid.meters.withUnsafeBufferPointer { cells in
            var at = 0
            for y in ys {
                let latitude = info.north - (y + 0.5) / Double(info.rows) * (info.north - info.south)
                for x in xs {
                    let longitude = info.west + (x + 0.5) / Double(info.cols) * (info.east - info.west)
                    let (east, north) = frame.localOf(longitude: longitude, latitude: latitude)
                    vertices[at] = Float(east); vertices[at + 1] = Float(north)
                    vertices[at + 2] = Float(grid.heightAt(cells, longitude, latitude) * HeightGrid.exaggeration)
                    at += 3
                }
            }
        }
        var indices = [UInt32]()
        indices.reserveCapacity((xs.count - 1) * (ys.count - 1) * 6)
        let across = UInt32(xs.count)
        for row in 0..<UInt32(ys.count - 1) {
            for col in 0..<UInt32(xs.count - 1) {
                let a = row * across + col, b = a + 1, c = a + across, d = c + 1
                indices += [a, c, d, a, d, b]
            }
        }
        return Mesh(vertices: vertices, indices: indices)
    }

    // MARK: The look

    /// The scenery's flat tree drawings, which the 3D trees stand in for (`FLAT_TREES` on the hosted map).
    static let flatTrees: Set<String> = ["scenery-trees", "scenery-crowns", "scenery-shadows"]

    /// Look B's trails while tilted, the hosted map's `trailPaint`: a brown line on a wide sand lane.
    static func trailPaint(dark: Bool) -> [String: [String: Any]] {
        func zoomed(_ stops: [(Double, Double)]) -> [Any] { ["interpolate", ["linear"], ["zoom"]] + stops.flatMap { [$0.0, $0.1] as [Any] } }
        let lane = dark ? "#5c5240" : "#ece3c8", line = dark ? "#ece3c8" : "#5b4a36"
        let stroke: [String: Any] = ["line-color": line, "line-width": zoomed([(14, 2), (16, 2.4), (19, 3.4)])]
        return ["trail-halo": ["line-color": lane, "line-width": zoomed([(14, 8), (16, 12), (19, 22)])], "trail": stroke, "trail-link": stroke]
    }

    /// An image the app lays on the map itself, such as Tractor Slopes' tiers, for the ground to carry too.
    struct Wash { var id: String; var url: URL; var west, south, east, north: Double; var below: String }

    /// What the app itself draws on the flat map, for the ground to carry too: a hike's track, waypoints, a route, the selected
    /// trail, zones' lines and a task's spot, each as longitude and latitude.
    struct Drawn: Equatable {
        var track: [[[Double]]] = []
        var route: [[[Double]]] = []
        var zones: [[[Double]]] = []
        var selected: [[Double]] = []
        var pins: [[Double]] = []
        var spot: [Double]?
        /// The map's ink, for the zones' lines.
        var ink = "#352e27"
        /// The color of a chosen route, a lit trail and a task's spot on the flat map.
        static let lit = "#287bb5"
    }

    private static func collection(lines: [[[Double]]]) -> [String: Any] {
        ["type": "FeatureCollection", "features": lines.filter { $0.count > 1 }.map {
            ["type": "Feature", "properties": [String: Any](), "geometry": ["type": "LineString", "coordinates": $0]] as [String: Any]
        }]
    }

    private static func collection(points: [[Double]]) -> [String: Any] {
        ["type": "FeatureCollection", "features": points.filter { $0.count >= 2 }.map {
            ["type": "Feature", "properties": [String: Any](), "geometry": ["type": "Point", "coordinates": $0]] as [String: Any]
        }]
    }

    /// The flat map's style as the ground wears it: no names or symbols, no flat trees where 3D ones stand, each layer shown as
    /// its switch has it, the trails in look B, and what the app draws on the flat map drawn here too. `style` is the style JSON
    /// the flat map loads, and `boundary` the package's property lines.
    static func groundStyle(_ style: Data, visibility: [String: Bool], dark: Bool, trees: Bool, washes: [Wash] = [], drawn: Drawn = Drawn(), boundary: Data? = nil) -> Data? {
        guard var root = (try? JSONSerialization.jsonObject(with: style)) as? [String: Any], let all = root["layers"] as? [[String: Any]] else { return nil }
        let paint = trailPaint(dark: dark)
        var layers: [[String: Any]] = []
        for var layer in all {
            guard let id = layer["id"] as? String, layer["type"] as? String != "symbol", !(trees && flatTrees.contains(id)) else { continue }
            var layout = layer["layout"] as? [String: Any] ?? [:]
            if let shown = visibility[id] { layout["visibility"] = shown ? "visible" : "none" }
            // A hidden layer is left out, and its source below: MapLibre's snapshotter never finishes while a style holds an
            // image source that no shown layer draws (found December 2, 2026, on MapLibre Native 7.0).
            if layout["visibility"] as? String == "none" { continue }
            if !layout.isEmpty { layer["layout"] = layout }
            if let look = paint[id] {
                var own = layer["paint"] as? [String: Any] ?? [:]
                own.merge(look) { _, new in new }
                layer["paint"] = own
            }
            if id == "site-pond", let own = layer["paint"] as? [String: Any] { layer["paint"] = solid(own, over: backgroundColor(style)) }
            layers.append(layer)
        }
        var sources = root["sources"] as? [String: Any] ?? [:]
        for wash in washes {
            sources[wash.id] = ["type": "image", "url": wash.url.absoluteString,
                                "coordinates": [[wash.west, wash.north], [wash.east, wash.north], [wash.east, wash.south], [wash.west, wash.south]]] as [String: Any]
            let layer: [String: Any] = ["id": wash.id, "type": "raster", "source": wash.id, "paint": ["raster-fade-duration": 0]]
            layers.insert(layer, at: layers.firstIndex { $0["id"] as? String == wash.below } ?? layers.count)
        }
        if sources["boundary"] != nil, let lines = boundary.flatMap(outlines) { sources["boundary"] = ["type": "geojson", "data": lines] as [String: Any] }
        // The style's own track and pins, filled as the flat map fills them.
        if !drawn.track.isEmpty, sources["track"] != nil { sources["track"] = ["type": "geojson", "data": collection(lines: drawn.track)] as [String: Any] }
        if !drawn.pins.isEmpty, sources["pins"] != nil { sources["pins"] = ["type": "geojson", "data": collection(points: drawn.pins)] as [String: Any] }
        // The app's own layers, where the flat map puts them: zones under the trails, a route and a lit trail over them and under
        // a hike's track, a task's spot over everything.
        func add(_ id: String, _ data: [String: Any], _ type: String, _ paint: [String: Any], before: String?) {
            sources[id] = ["type": "geojson", "data": data] as [String: Any]
            var layer: [String: Any] = ["id": id, "type": type, "source": id, "paint": paint]
            if type == "line" { layer["layout"] = ["line-cap": "round", "line-join": "round"] }
            layers.insert(layer, at: before.flatMap { name in layers.firstIndex { $0["id"] as? String == name } } ?? layers.count)
        }
        if !drawn.zones.isEmpty { add("app-zones", collection(lines: drawn.zones), "line", ["line-color": drawn.ink, "line-opacity": 0.7, "line-width": 1.5], before: "trail-halo") }
        if !drawn.route.isEmpty { add("app-route", collection(lines: drawn.route), "line", ["line-color": Drawn.lit, "line-width": 5], before: "track-halo") }
        if drawn.selected.count > 1 { add("app-selected-trail", collection(lines: [drawn.selected]), "line", ["line-color": Drawn.lit, "line-width": 6], before: "track-halo") }
        if let spot = drawn.spot {
            add("app-task-spot", collection(points: [spot]), "circle",
                ["circle-radius": 9, "circle-color": Drawn.lit, "circle-stroke-color": "#ffffff", "circle-stroke-width": 3], before: nil)
        }
        let used = Set(layers.compactMap { $0["source"] as? String })
        root["sources"] = sources.filter { used.contains($0.key) }
        root["layers"] = layers
        return try? JSONSerialization.data(withJSONObject: root)
    }

    /// A see-through fill's paint as the solid color it makes over the map's background. MapLibre's snapshotter can draw a fill twice in
    /// some of its tiles, so a see-through lake came out in squares of two blues (found December 29, 2026, on MapLibre Native 7.0).
    static func solid(_ paint: [String: Any], over background: String?) -> [String: Any] {
        guard let opacity = paint["fill-opacity"] as? Double, let color = paint["fill-color"] as? String, let background,
              let top = channels(color), let under = channels(background) else { return paint }
        let mixed = zip(top, under).map { Int((Double($0) * opacity + Double($1) * (1 - opacity)).rounded()) }
        var out = paint
        out["fill-color"] = String(format: "#%02x%02x%02x", mixed[0], mixed[1], mixed[2])
        out["fill-opacity"] = nil
        // Smoothed edges would show as a line along every tile's edge, as they would on the meadows.
        out["fill-antialias"] = false
        out["fill-outline-color"] = nil
        return out
    }

    /// Areas as the lines around them, each with its properties. MapLibre cuts an area at every tile's edge, and in a photograph a line
    /// layer drew those cuts too, as a dashed grid over the land (found December 29, 2026).
    static func outlines(_ geojson: Data) -> [String: Any]? {
        guard var root = (try? JSONSerialization.jsonObject(with: geojson)) as? [String: Any], let features = root["features"] as? [[String: Any]] else { return nil }
        root["features"] = features.map { feature -> [String: Any] in
            guard let geometry = feature["geometry"] as? [String: Any], let coordinates = geometry["coordinates"] as? [Any] else { return feature }
            var out = feature
            switch geometry["type"] as? String {
            case "Polygon": out["geometry"] = ["type": "MultiLineString", "coordinates": coordinates] as [String: Any]
            case "MultiPolygon": out["geometry"] = ["type": "MultiLineString", "coordinates": coordinates.flatMap { $0 as? [Any] ?? [] }] as [String: Any]
            default: break
            }
            return out
        }
        return root
    }

    /// A `#rrggbb` color's red, green and blue.
    private static func channels(_ hex: String) -> [Int]? {
        guard hex.count == 7, hex.hasPrefix("#"), let value = Int(hex.dropFirst(), radix: 16) else { return nil }
        return [value >> 16, value >> 8 & 255, value & 255]
    }

    /// The map's own background color in a style, for the ground past the photographed part.
    static func backgroundColor(_ style: Data) -> String? {
        guard let root = (try? JSONSerialization.jsonObject(with: style)) as? [String: Any], let layers = root["layers"] as? [[String: Any]] else { return nil }
        return (layers.first { $0["type"] as? String == "background" }?["paint"] as? [String: Any])?["background-color"] as? String
    }

    /// The zoom at which a map this many points across shows this much of Web Mercator's unit square. MapLibre's world is 512
    /// points across at zoom 0.
    static func zoom(showing mercatorWidth: Double, across points: Double) -> Double { log2(points / (512 * mercatorWidth)) }

    /// The zoom a flat map would be at to show the ground at the camera's scale.
    static func zoom(metersPerPoint: Double, frame: Land3DFrame) -> Double { -log2(512 * metersPerPoint * frame.meter) }
}

/// A photograph of the flat map and the part of Web Mercator it covers.
struct Land3DSnapshot {
    var image: CGImage
    /// West and north edges and the width and height, in Web Mercator's 0 to 1.
    var west, north, width, height: Double
    var zoom: Double
}

/// Takes the ground's photographs, one at a time. A newer request for the same slot replaces one still waiting.
@MainActor final class Land3DSnapshotter: NSObject, @preconcurrency MLNMapSnapshotterDelegate {
    struct Request {
        var style: URL
        var images: [String: UIImage]
        /// The middle, in longitude and latitude, the zoom, and the photograph's size in pixels.
        var longitude, latitude, zoom: Double
        var size: CGSize
        var done: (Land3DSnapshot?, TimeInterval) -> Void
    }
    private var waiting: [String: Request] = [:]
    private var order: [String] = []
    private var running: (snapshotter: MLNMapSnapshotter, request: Request, started: Date)?

    func take(_ slot: String, _ request: Request) {
        if waiting[slot] == nil { order.append(slot) }
        waiting[slot] = request
        next()
    }

    func cancelAll() {
        waiting = [:]
        order = []
        running?.snapshotter.cancel()
        running = nil
    }

    private func next() {
        guard running == nil, let slot = order.first, let request = waiting[slot] else { return }
        order.removeFirst()
        waiting[slot] = nil
        let camera = MLNMapCamera(lookingAtCenter: CLLocationCoordinate2D(latitude: request.latitude, longitude: request.longitude), altitude: 1000, pitch: 0, heading: 0)
        let options = MLNMapSnapshotOptions(styleURL: request.style, camera: camera, size: request.size)
        options.zoomLevel = request.zoom
        options.scale = 1
        options.showsLogo = false
        let snapshotter = MLNMapSnapshotter(options: options)
        snapshotter.delegate = self
        running = (snapshotter, request, Date())
        snapshotter.start { [weak self] snapshot, error in
            #if DEBUG
            if let error { NSLog("Land3D: the ground's photograph failed: %@", String(describing: error)) }
            #endif
            Task { @MainActor in self?.finished(snapshotter, snapshot) }
        }
    }

    private func finished(_ snapshotter: MLNMapSnapshotter, _ snapshot: MLNMapSnapshot?) {
        guard let running, running.snapshotter === snapshotter else { return }
        self.running = nil
        let request = running.request, took = Date().timeIntervalSince(running.started)
        var result: Land3DSnapshot?
        if let snapshot, let image = snapshot.image.cgImage {
            // Where the photograph's corners are, asked of the photograph itself rather than worked out again from the zoom.
            let a = snapshot.coordinate(for: .zero), b = snapshot.coordinate(for: CGPoint(x: request.size.width, y: request.size.height))
            let (west, north) = Land3DFrame.mercator(longitude: a.longitude, latitude: a.latitude)
            let (east, south) = Land3DFrame.mercator(longitude: b.longitude, latitude: b.latitude)
            if east > west, south > north { result = Land3DSnapshot(image: image, west: west, north: north, width: east - west, height: south - north, zoom: request.zoom) }
        }
        request.done(result, took)
        next()
    }

    func mapSnapshotter(_ snapshotter: MLNMapSnapshotter, didFinishLoading style: MLNStyle) {
        guard let running, running.snapshotter === snapshotter else { return }
        // The scenery's patterns, such as the paper's grain and the meadows' grass, which the flat map sets the same way.
        for (name, image) in running.request.images { style.setImage(image, forName: name) }
    }

    func mapSnapshotterDidFail(_ snapshotter: MLNMapSnapshotter, withError error: Error) {
        finished(snapshotter, nil)
    }
}
