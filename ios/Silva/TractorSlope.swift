import Foundation

/// How steep the ground is across the property, for the Tractor Slopes switch: scripts/tractor_slope.py writes it into the
/// map package, and the hosted map reads the same files with the same rules in cloud/src/client/tractor-slope.ts.
/// Rows run from the north, two bytes a cell: slope in 1/scale degrees, or `none` off the property, then the downhill bearing
/// in 256ths of a turn.
struct SlopeGrid {
    struct Tier: Decodable, Equatable {
        var from: Double
        var text: String
        var color: String?
    }
    struct Info: Decodable {
        var west, south, east, north: Double
        var rows, cols: Int
        var scale: Double
        var none: UInt8
        var tiers: [Tier]
    }

    /// A spot picked on the map is exact, so only the cells touching it count.
    static let pickedRadius = 3.0
    /// A location also covers how far off GPS can be.
    static func gpsRadius(_ accuracy: Double?) -> Double { min(15, max(5, accuracy ?? 15)) }

    let info: Info
    private let cells: Data

    init?(package: MapPackage) {
        guard let infoURL = package.url("tractor_slope.json"), let cellsURL = package.url("tractor_slope.bin"),
              let data = try? Data(contentsOf: infoURL), let info = try? JSONDecoder().decode(Info.self, from: data),
              let cells = try? Data(contentsOf: cellsURL) else { return nil }
        self.init(info: info, cells: cells)
    }

    init?(info: Info, cells: Data) {
        guard info.rows > 0, info.cols > 0, !info.tiers.isEmpty, cells.count == info.rows * info.cols * 2 else { return nil }
        self.info = info
        self.cells = cells
    }

    private func byte(_ row: Int, _ col: Int, _ offset: Int) -> UInt8 {
        guard row >= 0, col >= 0, row < info.rows, col < info.cols else { return offset == 0 ? info.none : 0 }
        return cells[cells.startIndex + (row * info.cols + col) * 2 + offset]
    }

    /// The cell under a point and the steepest one within the radius, which sets the advice, so a check errs steep.
    /// Nil where there's no reading: off the grid or off the property.
    /// The steepest tier's advice, "Too steep: stay off", which gets a warning haptic.
    var warningText: String? { info.tiers.last?.text }

    func check(_ point: Coordinate, radius: Double) -> SlopeCheck? {
        let middle = (info.south + info.north) / 2 * .pi / 180
        let cellX = (info.east - info.west) / Double(info.cols) * 111_320 * cos(middle)
        let cellY = (info.north - info.south) / Double(info.rows) * 110_574
        let x = (point.longitude - info.west) / (info.east - info.west) * Double(info.cols)
        let y = (info.north - point.latitude) / (info.north - info.south) * Double(info.rows)
        guard x.isFinite, y.isFinite else { return nil }
        let col = Int(x.rounded(.down)), row = Int(y.rounded(.down))
        let here = byte(row, col, 0)
        guard here != info.none else { return nil }
        var best = (value: here, distance: 0.0, bearing: 0.0)
        let reachX = Int((radius / cellX).rounded(.up)), reachY = Int((radius / cellY).rounded(.up))
        for r in (row - reachY)...(row + reachY) {
            for c in (col - reachX)...(col + reachX) {
                let value = byte(r, c, 0)
                guard value != info.none, value >= best.value else { continue }
                let east = (Double(c) + 0.5 - x) * cellX, north = (y - (Double(r) + 0.5)) * cellY
                let distance = r == row && c == col ? 0 : hypot(east, north)
                guard distance <= radius, value > best.value || distance < best.distance else { continue }
                best = (value, distance, (atan2(east, north) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360))
            }
        }
        let steepest = Double(best.value) / info.scale
        let tier = info.tiers.lastIndex { steepest >= $0.from } ?? 0
        return SlopeCheck(slope: Double(here) / info.scale, downhill: Double(byte(row, col, 1)) * 360 / 256,
                          steepest: steepest, distance: best.distance, bearing: best.bearing, tier: tier)
    }

    /// The hosted map's wording: the tier's advice, the slope here and which way it falls, and anything steeper nearby.
    func reading(_ check: SlopeCheck?) -> SlopeReading {
        guard let check else { return SlopeReading(headline: "No slope data here", here: "It covers the property only.", nearby: nil, color: nil) }
        let tier = info.tiers[min(check.tier, info.tiers.count - 1)]
        let here = "\(Int(check.slope.rounded()))° here, downhill \(Self.compass(check.downhill))"
        let steeper = check.steepest.rounded() > check.slope.rounded() && check.distance > 0
        let feet = max(5, Int((check.distance * 3.28084 / 5).rounded()) * 5)
        return SlopeReading(headline: tier.text, here: here,
                            nearby: steeper ? "\(Int(check.steepest.rounded()))° \(feet) ft \(Self.compass(check.bearing))" : nil,
                            color: tier.color)
    }

    static func compass(_ bearing: Double) -> String {
        ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][Int((bearing / 45).rounded()) % 8]
    }
}

struct SlopeCheck: Equatable {
    /// Degrees at the spot, and the compass bearing the ground falls toward.
    var slope: Double
    var downhill: Double
    /// The steepest ground within reach: its degrees, and how far and which way it is.
    var steepest: Double
    var distance: Double
    var bearing: Double
    var tier: Int
}

struct SlopeReading: Equatable {
    var headline: String
    var here: String
    var nearby: String?
    /// The tier's color on the map, as `#rrggbb`. Nil for gentle ground and where there's no reading.
    var color: String?
}

/// What a slope check is about: where you are, which follows GPS, or a spot tapped on the map.
enum SlopeTarget: Equatable {
    case here
    case spot(Coordinate)
}
