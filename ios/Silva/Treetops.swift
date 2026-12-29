import Foundation

/// Treetops' card: how tall the trees stand at a spot tapped on the map, by the map's lidar, and the forest plan's stand there.
/// scripts/canopy_package.py writes the heights into the map package, and the hosted map reads the same files with the same
/// rules and words in cloud/src/client/canopy.ts. `TreetopsTests` repeats cloud/test/canopy.test.ts's cases.
struct CanopyGrid {
    struct Info: Decodable {
        var west, south, east, north: Double
        var rows, cols: Int
        var stepMeters: Double
        var none: UInt8
        enum CodingKeys: String, CodingKey { case west, south, east, north, rows, cols, stepMeters = "step_m", none }
    }

    let info: Info
    /// Rows from the north, one byte a cell: the tallest return in `stepMeters` steps, or `none` off Dan's land.
    private let cells: Data

    init?(package: MapPackage) {
        guard let infoURL = package.url("canopy_height.json"), let cellsURL = package.url("canopy_height.bin"),
              let data = try? Data(contentsOf: infoURL), let info = try? JSONDecoder().decode(Info.self, from: data),
              let cells = try? Data(contentsOf: cellsURL) else { return nil }
        self.init(info: info, cells: cells)
    }

    init?(info: Info, cells: Data) {
        guard info.rows > 0, info.cols > 0, cells.count == info.rows * info.cols else { return nil }
        self.info = info
        self.cells = cells
    }

    /// Meters at a point, or nil off the grid or off Dan's land.
    func height(at point: Coordinate) -> Double? {
        let x = (point.longitude - info.west) / (info.east - info.west) * Double(info.cols)
        let y = (info.north - point.latitude) / (info.north - info.south) * Double(info.rows)
        guard x >= 0, y >= 0, x < Double(info.cols), y < Double(info.rows) else { return nil }
        let value = cells[cells.startIndex + Int(y) * info.cols + Int(x)]
        return value == info.none ? nil : Double(value) * info.stepMeters
    }
}

/// A stand from the forest plan's map, `forest.geojson`, as much as the card says of it.
struct ForestStand: Equatable {
    var name: String?
    var coverName: String?
    var sizeClass: String?
    /// Each polygon's outer ring, then its holes.
    var polygons: [[[Coordinate]]] = []

    /// The package's stands, or none for a map from before them, and the card leaves the stand out.
    static func list(in package: MapPackage) -> [ForestStand] {
        guard let url = package.url("forest.geojson"), let data = try? Data(contentsOf: url),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let features = json["features"] as? [[String: Any]] else { return [] }
        return features.compactMap { feature in
            guard let geometry = feature["geometry"] as? [String: Any], let type = geometry["type"] as? String else { return nil }
            func ring(_ value: Any) -> [Coordinate] {
                (value as? [[Double]] ?? []).compactMap { $0.count >= 2 ? Coordinate(latitude: $0[1], longitude: $0[0]) : nil }
            }
            let polygons: [[[Coordinate]]]
            switch type {
            case "Polygon": polygons = [(geometry["coordinates"] as? [Any] ?? []).map(ring)]
            case "MultiPolygon": polygons = (geometry["coordinates"] as? [[Any]] ?? []).map { $0.map(ring) }
            default: return nil
            }
            let p = feature["properties"] as? [String: Any] ?? [:]
            return ForestStand(name: p["name"] as? String, coverName: p["cover_name"] as? String, sizeClass: p["size_class"] as? String,
                               polygons: polygons)
        }
    }

    /// The stand at a point, if any: inside an outer ring and none of its holes.
    static func at(_ point: Coordinate, in stands: [ForestStand]) -> ForestStand? {
        stands.first { stand in
            stand.polygons.contains { rings in
                guard let outer = rings.first else { return false }
                return inside(point, outer) && !rings.dropFirst().contains { inside(point, $0) }
            }
        }
    }

    private static func inside(_ point: Coordinate, _ ring: [Coordinate]) -> Bool {
        var hit = false
        var j = ring.count - 1
        for i in ring.indices {
            let a = ring[i], b = ring[j]
            if (a.latitude > point.latitude) != (b.latitude > point.latitude),
               point.longitude < (b.longitude - a.longitude) * (point.latitude - a.latitude) / (b.latitude - a.latitude) + a.longitude {
                hit.toggle()
            }
            j = i
        }
        return hit
    }

    /// "Stand K · White oak · Pole", leaving out what the plan doesn't give.
    var line: String? {
        let parts = [name, coverName, sizeClass].compactMap { $0 }.filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}

/// The card's words, the hosted map's.
struct CanopyReading: Equatable {
    var headline: String
    var stand: String?

    /// Under this many feet is open ground: the same edge the mockup's Openings used.
    static let openFeet = 6.0

    init(headline: String, stand: String?) {
        self.headline = headline
        self.stand = stand
    }

    /// Heights in feet, to the nearest 5 above 10 ft, since one cell's tallest return isn't exact.
    init(meters: Double?, stand: ForestStand?) {
        guard let meters else { self.init(headline: "No canopy data here", stand: "It covers the property only."); return }
        let feet = meters * 3.28084
        if feet < Self.openFeet { self.init(headline: "Open ground", stand: stand?.line); return }
        let shown = feet >= 10 ? Int((feet / 5).rounded()) * 5 : Int(feet.rounded())
        self.init(headline: "Trees about \(shown) ft", stand: stand?.line)
    }
}
