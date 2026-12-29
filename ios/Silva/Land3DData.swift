import Foundation
import simd

/// The 3D view's trees and buildings, read from the map package and made ready for the GPU: the hosted map's
/// `cloud/src/client/trees3d.ts` ported with the same names, so the two draw the same files the same way
/// (plans/native-3d-plan.md). The files are scripts/trees_3d.py's, in the package as `native/trees3d-*`. No Metal or UIKit here,
/// so it's tested alone (`Land3DDataTests`), against the numbers `cloud/test/trees3d.test.ts` checks on the web.

/// The trees' index, `trees3d-index.json`.
struct TreesIndex: Decodable, Equatable {
    struct Mercator: Decodable, Equatable { var x: [Double]; var y: [Double]; var meter: Double }
    struct Measured: Decodable, Equatable { var file: String; var trees: Int; var lumps: Int }
    struct Template: Decodable, Equatable { var group: String; var lumps: Int; var majors: Int; var radius: Double; var base: Double }
    struct Templates: Decodable, Equatable { var file: String; var scale: Double; var radius_scale: Double; var list: [Template] }
    struct Generic: Decodable, Equatable { var file: String; var count: Int; var span_m: [Double] }
    struct Building: Decodable, Equatable { var name: String; var middle: [Double]; var vertices: Int }
    struct Roofs: Decodable, Equatable { var file: String; var vertex_bytes: Int; var vertices: Int; var triangles: Int; var buildings: [Building] }
    var mercator: Mercator
    var measured: Measured
    var templates: Templates
    var generic: Generic
    var roofs: Roofs

    var frame: Land3DFrame { Land3DFrame(x: mercator.x, y: mercator.y, meter: mercator.meter) }
    var span: (Double, Double) { (generic.span_m[0], generic.span_m[1]) }
}

/// The local frame everything in 3D is drawn in: meters east, north and up from an origin, tied to Web Mercator (0 to 1) by
/// an affine. The trees' index brings its own; a package without trees gets one around its ground's middle.
struct Land3DFrame: Equatable {
    var x: [Double]
    var y: [Double]
    /// One meter in Web Mercator units at the frame's origin.
    var meter: Double

    init(x: [Double], y: [Double], meter: Double) { self.x = x; self.y = y; self.meter = meter }

    /// A frame with its origin at a place, east along the parallel and north along the meridian there.
    init(originLongitude: Double, latitude: Double) {
        let (mx, my) = Self.mercator(longitude: originLongitude, latitude: latitude)
        let meter = 1 / (40_075_016.686 * cos(latitude * .pi / 180))
        self.init(x: [mx, meter, 0], y: [my, 0, -meter], meter: meter)
    }

    /// Web Mercator, 0 to 1, of a point east and north of the origin in meters.
    func toMercator(_ east: Double, _ north: Double) -> (Double, Double) {
        (x[0] + x[1] * east + x[2] * north, y[0] + y[1] * east + y[2] * north)
    }

    /// The meters east and north of the origin at a Web Mercator point: the affine's inverse.
    func fromMercator(_ mx: Double, _ my: Double) -> (Double, Double) {
        let det = x[1] * y[2] - x[2] * y[1], dx = mx - x[0], dy = my - y[0]
        return ((dx * y[2] - x[2] * dy) / det, (x[1] * dy - dx * y[1]) / det)
    }

    static func lngLat(_ mx: Double, _ my: Double) -> (Double, Double) {
        (mx * 360 - 180, atan(sinh(.pi * (1 - 2 * my))) * 180 / .pi)
    }

    static func mercator(longitude: Double, latitude: Double) -> (Double, Double) {
        let s = sin(latitude * .pi / 180)
        return ((longitude + 180) / 360, 0.5 - log((1 + s) / (1 - s)) / (4 * .pi))
    }

    /// A place in the local frame from longitude and latitude.
    func localOf(longitude: Double, latitude: Double) -> (Double, Double) {
        let (mx, my) = Self.mercator(longitude: longitude, latitude: latitude)
        return fromMercator(mx, my)
    }

    /// Longitude and latitude of a place in the local frame.
    func lngLat(east: Double, north: Double) -> (Double, Double) {
        let (mx, my) = toMercator(east, north)
        return Self.lngLat(mx, my)
    }
}

/// The ground's height grid, read and sampled as the hosted map's `heights.ts` does: meters row by row from the north, a cell
/// with no reading at the grid's lowest, and past the edge the ground easing to the rim's height.
struct HeightGrid {
    struct Info: Decodable, Equatable { var west, south, east, north: Double; var rows, cols: Int }
    /// The mockup's steepness: gentle relief reads flat at true scale.
    static let exaggeration = 1.5
    /// How far past the grid's edge, in meters, the ground takes to settle to its rim height.
    static let apronMeters = 400.0
    private static let none: UInt16 = 65535
    private static let metersPerDegree = 111_320.0

    let info: Info
    let meters: [Float]
    /// The mean of the edge cells, where the ground beyond the grid settles.
    let rim: Double

    init?(package: MapPackage) {
        guard let infoURL = package.url("elevation.json"), let file = package.url("elevation.bin"),
              let data = try? Data(contentsOf: infoURL), let info = try? JSONDecoder().decode(Info.self, from: data),
              let bytes = try? Data(contentsOf: file) else { return nil }
        self.init(info: info, bytes: bytes)
    }

    init?(info: Info, bytes: Data) {
        let count = info.rows * info.cols
        guard info.rows > 1, info.cols > 1, bytes.count == count * 2 else { return nil }
        var meters = [Float](repeating: 0, count: count)
        var lowest = Float.infinity
        var empty = false
        bytes.withUnsafeBytes { raw in
            for i in 0..<count {
                let value = UInt16(littleEndian: raw.loadUnaligned(fromByteOffset: i * 2, as: UInt16.self))
                if value == Self.none { meters[i] = .nan; empty = true } else {
                    meters[i] = Float(value) / 10
                    if meters[i] < lowest { lowest = meters[i] }
                }
            }
        }
        guard lowest != .infinity else { return nil }
        if empty { for i in 0..<count where meters[i].isNaN { meters[i] = lowest } }
        var sum = 0.0, edges = 0
        for row in 0..<info.rows {
            for col in 0..<info.cols where row == 0 || col == 0 || row == info.rows - 1 || col == info.cols - 1 {
                sum += Double(meters[row * info.cols + col])
                edges += 1
            }
        }
        self.info = info
        self.meters = meters
        rim = sum / Double(edges)
    }

    /// Meters at a point, between the four nearest cell centers; past the grid's edge, eased toward the rim.
    func heightAt(longitude: Double, latitude: Double) -> Double {
        meters.withUnsafeBufferPointer { heightAt($0, longitude, latitude) }
    }

    /// The same, for a caller that samples many times and holds the grid's memory itself.
    @inline(__always) func heightAt(_ cells: UnsafeBufferPointer<Float>, _ longitude: Double, _ latitude: Double) -> Double {
        let cols = info.cols, rows = info.rows
        let fx = (longitude - info.west) / (info.east - info.west) * Double(cols) - 0.5
        let fy = (info.north - latitude) / (info.north - info.south) * Double(rows) - 0.5
        let x = min(max(fx, 0), Double(cols - 1)), y = min(max(fy, 0), Double(rows - 1))
        let x0 = Int(x), y0 = Int(y), x1 = min(x0 + 1, cols - 1), y1 = min(y0 + 1, rows - 1)
        let tx = x - Double(x0), ty = y - Double(y0)
        let a = Double(cells[y0 * cols + x0]), b = Double(cells[y0 * cols + x1]), c = Double(cells[y1 * cols + x0]), d = Double(cells[y1 * cols + x1])
        let height = (a * (1 - tx) + b * tx) * (1 - ty) + (c * (1 - tx) + d * tx) * ty
        if x == fx && y == fy { return height }
        let cellX = (info.east - info.west) / Double(cols) * Self.metersPerDegree * cos(latitude * .pi / 180)
        let cellY = (info.north - info.south) / Double(rows) * Self.metersPerDegree
        let beyond = ((fx - x) * cellX).magnitude.hypotenuse((fy - y) * cellY)
        return rim + (height - rim) * exp(-beyond / Self.apronMeters)
    }

    /// Height over sea level of the drawn ground at a place in a local frame, steepened as the hosted map's.
    func drawnHeight(_ frame: Land3DFrame, east: Double, north: Double) -> Double {
        let (lng, lat) = frame.lngLat(east: east, north: north)
        return heightAt(longitude: lng, latitude: lat) * Self.exaggeration
    }
}

private extension Double {
    func hypotenuse(_ other: Double) -> Double { (self * self + other * other).squareRoot() }
}

/// One lump: its middle (east, north and up in meters), radii east, north and up in meters, turn, color, kind and height in its crown.
struct Lump: Equatable {
    var east, north, up: Double
    var rx, ry, rz: Double
    var turn: Double
    var r, g, b: Double
    var kind: Int
    var ao: Double
}

struct MeasuredTree: Equatable {
    var east, north, height, trunkTop, trunkRadius: Double
    var conifer: Bool
    var majors: Int
    var lumps: [Lump]
}

struct GenericTree: Equatable {
    var east, north, height, crown: Double
    var template: Int
    var turn, tint: Double
}

/// A tile's share of the lump and trunk buffers, its big lumps first, and its bounds for culling.
struct TileRange: Equatable {
    var lumpStart = 0, majors = 0, lumps = 0, trunkStart = 0, trunks = 0
    var min = SIMD3<Double>(repeating: .infinity)
    var max = SIMD3<Double>(repeating: -.infinity)
}

/// How a tile is drawn. `mesh` is 0 to 3: the octahedron, then icospheres subdivided 0, 1 and 2 times.
struct Land3DDetail: Equatable {
    var mesh: Int
    var all: Bool
    var trunks: Bool
    var shadows: Bool
}

struct Land3DMesh: Equatable {
    var positions: [Float]
    var indices: [UInt16]
}

/// What a build makes, ready for the GPU, and what it counted.
struct TreesBuilt {
    var lumps: Data
    var trunks: Data
    var tiles: [TileRange]
    var columns: Int
    var roofVertices: Data
    var roofIndices: [UInt32]
    var measuredCount: Int
    var genericCount: Int
    var buildSeconds: Double
    var lumpCount: Int { lumps.count / Land3D.lumpBytes }
}

enum Land3D {
    /// Lump kinds, as the files have them.
    static let hardwood = 0, tier = 1, tip = 2
    /// How much bigger than the data each lump is drawn, so a crown's lumps close up.
    static let swell = 1.12
    /// Tiles' side in meters, and the lump and trunk records the GPU reads, in bytes.
    static let tileMeters = 160.0, lumpBytes = 28, trunkBytes = 20
    /// How far the woods stand back each side of a trail in 3D, in meters: look B, Dan's pick on December 2.
    static let trailClearingMeters = 6.0
    /// The pixels a typical 1.8 m lump covers at each step of detail.
    static let detailPixels: [Double] = [40, 8, 4, 2]

    /// The sun, from the west-northwest and 42° up, close to the map's own shading: east, north and up.
    static let sun: SIMD3<Float> = {
        let azimuth = 290 * Double.pi / 180, altitude = 42 * Double.pi / 180
        return SIMD3(Float(sin(azimuth) * cos(altitude)), Float(cos(azimuth) * cos(altitude)), Float(sin(altitude)))
    }()

    // MARK: Files

    /// The measured trees: a 16-byte header each, then its lumps, 16 bytes each, their middles' heights over the lidar's ground.
    static func decodeMeasured(_ bytes: Data, span: (Double, Double)) -> [MeasuredTree] {
        var trees: [MeasuredTree] = []
        bytes.withUnsafeBytes { v in
            let u16 = { (o: Int) in Double(UInt16(littleEndian: v.loadUnaligned(fromByteOffset: o, as: UInt16.self))) }
            let u8 = { (o: Int) in Double(v[o]) }
            var o = 0
            while o + 16 <= v.count {
                let count = Int(v[o + 9])
                var tree = MeasuredTree(east: u16(o) / 65535 * span.0, north: u16(o + 2) / 65535 * span.1, height: u16(o + 4) / 100,
                                        trunkTop: u16(o + 6) / 100, trunkRadius: u8(o + 8) / 100, conifer: v[o + 11] == 1, majors: Int(v[o + 10]), lumps: [])
                o += 16
                tree.lumps.reserveCapacity(count)
                for _ in 0..<count {
                    guard o + 16 <= v.count else { break }
                    tree.lumps.append(Lump(east: u16(o) / 65535 * span.0, north: u16(o + 2) / 65535 * span.1, up: u16(o + 4) / 100,
                                           rx: u8(o + 6) * 0.05, ry: u8(o + 7) * 0.05, rz: u8(o + 8) * 0.05, turn: u8(o + 9) / 256 * .pi * 2,
                                           r: u8(o + 10), g: u8(o + 11), b: u8(o + 12), kind: Int(v[o + 13]), ao: u8(o + 14) / 255))
                    o += 16
                }
                trees.append(tree)
            }
        }
        return trees
    }

    /// The real crowns the generic trees borrow, each its lumps relative to its treetop over its height (east, up over the ground, north).
    static func decodeTemplates(_ bytes: Data, _ templates: TreesIndex.Templates) -> [[Lump]] {
        var out: [[Lump]] = []
        bytes.withUnsafeBytes { v in
            let i16 = { (o: Int) in Double(Int16(littleEndian: v.loadUnaligned(fromByteOffset: o, as: Int16.self))) }
            let u8 = { (o: Int) in Double(v[o]) }
            let scale = templates.scale, rs = templates.radius_scale
            var o = 0
            for t in templates.list {
                var lumps: [Lump] = []
                for _ in 0..<t.lumps {
                    guard o + 16 <= v.count else { break }
                    lumps.append(Lump(east: i16(o) / scale, north: -i16(o + 4) / scale, up: i16(o + 2) / scale,
                                      rx: u8(o + 6) / rs, ry: u8(o + 7) / rs, rz: u8(o + 8) / rs, turn: u8(o + 9) / 256 * .pi * 2,
                                      r: u8(o + 10), g: u8(o + 11), b: u8(o + 12), kind: Int(v[o + 13]), ao: u8(o + 14) / 255))
                    o += 16
                }
                out.append(lumps)
            }
        }
        return out
    }

    /// The generic trees: east and north in the box, height, crown radius, template, turn and tint.
    static func decodeGeneric(_ bytes: Data, span: (Double, Double)) -> [GenericTree] {
        var trees: [GenericTree] = []
        trees.reserveCapacity(bytes.count / 9)
        bytes.withUnsafeBytes { v in
            var o = 0
            while o + 9 <= v.count {
                let east = Double(UInt16(littleEndian: v.loadUnaligned(fromByteOffset: o, as: UInt16.self))) / 65535 * span.0
                let north = Double(UInt16(littleEndian: v.loadUnaligned(fromByteOffset: o + 2, as: UInt16.self))) / 65535 * span.1
                trees.append(GenericTree(east: east, north: north, height: Double(v[o + 4]) / 4, crown: Double(v[o + 5]) / 10, template: Int(v[o + 6]),
                                         turn: Double(v[o + 7]) / 256 * .pi * 2, tint: 0.94 + Double(v[o + 8]) / 255 * 0.12))
                o += 9
            }
        }
        return trees
    }

    /// How wide a generic tree's borrowed crown is drawn, over the crown's own: its spacing-based radius against the template's, within bounds.
    static func crownScale(crown: Double, height: Double, templateRadius: Double) -> Double {
        min(1.8, max(0.6, crown / (max(templateRadius, 0.15) * height)))
    }

    /// A generic tree's lumps in the local frame: the template turned, widened by its crown and raised by its height, colored by its tint.
    static func placeTemplate(_ tree: GenericTree, _ template: [Lump], templateRadius: Double, ground: Double) -> [Lump] {
        var out: [Lump] = []
        out.reserveCapacity(template.count)
        placeTemplate(tree, template, templateRadius: templateRadius, ground: ground, into: &out)
        return out
    }

    @inline(__always) static func placeTemplate(_ tree: GenericTree, _ template: [Lump], templateRadius: Double, ground: Double, into out: inout [Lump]) {
        let w = crownScale(crown: tree.crown, height: tree.height, templateRadius: templateRadius) * tree.height, h = tree.height
        let c = cos(tree.turn), s = sin(tree.turn)
        for l in template {
            let e = l.east * w, n = l.north * w
            out.append(Lump(east: tree.east + c * e - s * n, north: tree.north + s * e + c * n, up: ground + l.up * h, rx: l.rx * w, ry: l.ry * w, rz: l.rz * h,
                            turn: l.turn + tree.turn, r: min(255, l.r * tree.tint), g: min(255, l.g * tree.tint), b: min(255, l.b * tree.tint), kind: l.kind, ao: l.ao))
        }
    }

    // MARK: Colors

    static func smoothstep(_ a: Double, _ b: Double, _ x: Double) -> Double {
        let t = min(1, max(0, (x - a) / (b - a)))
        return t * t * (3 - 2 * t)
    }

    /// Red, green and blue, 0 to 1, as hue, saturation and value, 0 to 1.
    static func toHsv(_ r: Double, _ g: Double, _ b: Double) -> (Double, Double, Double) {
        let high = max(r, g, b), d = high - min(r, g, b)
        let h = d == 0 ? 0 : high == r ? ((g - b) / d + 6).truncatingRemainder(dividingBy: 6) : high == g ? (b - r) / d + 2 : (r - g) / d + 4
        return (h / 6, high == 0 ? 0 : d / high, high)
    }

    static func fromHsv(_ h: Double, _ s: Double, _ v: Double) -> (Double, Double, Double) {
        func f(_ n: Double) -> Double {
            let k = (n + h * 6).truncatingRemainder(dividingBy: 6)
            return v - v * s * max(0, min(k, 4 - k, 1))
        }
        return (f(5), f(3), f(1))
    }

    /// JavaScript's Math.round: halves go up.
    @inline(__always) static func jsRound(_ x: Double) -> Double { (x + 0.5).rounded(.down) }

    /// A lump's color made lush, pleasing before exact, by Dan's direction on December 2: the photos' greens moved to a summer
    /// green with a little variety, their autumn oranges and reds kept as accents, greys and browns taken back to green,
    /// conifers a deeper blue-green. Red, green and blue 0 to 255 in and out; `seed`, 0 to 1, picks the variety.
    static func grade(_ r: Double, _ g: Double, _ b: Double, kind: Int, seed: Double) -> (UInt8, UInt8, UInt8) {
        let (h, s, v) = toHsv(r / 255, g / 255, b / 255)
        func clamp(_ x: Double, _ a: Double, _ b: Double) -> Double { min(b, max(a, x)) }
        var out: (Double, Double, Double)
        if kind >= 1 {
            out = (0.36 + (seed - 0.5) * 0.03, 0.42, 0.46 * (0.85 + 0.3 * v))
        } else {
            let warm = clamp((1 - smoothstep(0.075, 0.12, h) + smoothstep(0.88, 0.95, h)) * smoothstep(0.25, 0.45, s), 0, 1)
            let green = (h + (0.24 + 0.07 * seed - h) * 0.8, clamp(s * 1.2 + 0.15, 0.42, 0.68), clamp(0.22 + v * 0.62, 0.28, 0.66))
            let accent = (h, clamp(s * 1.2, 0.55, 0.85), clamp(v * 1.1, 0.45, 0.82))
            out = (green.0 + (accent.0 - green.0) * warm, green.1 + (accent.1 - green.1) * warm, green.2 + (accent.2 - green.2) * warm)
        }
        let hue = (out.0.truncatingRemainder(dividingBy: 1) + 1).truncatingRemainder(dividingBy: 1)
        let (rr, gg, bb) = fromHsv(hue, out.1, out.2)
        return (UInt8(clamp(jsRound(rr * 255), 0, 255)), UInt8(clamp(jsRound(gg * 255), 0, 255)), UInt8(clamp(jsRound(bb * 255), 0, 255)))
    }

    // MARK: Instances

    @inline(__always) private static func byte(_ v: Double) -> UInt8 { UInt8(max(0, min(255, jsRound(v)))) }
    @inline(__always) private static func signed(_ v: Double) -> UInt8 { UInt8((Int(max(-127, min(127, jsRound(v)))) + 256) & 255) }

    /// Every tree's lumps and trunk, sorted into tiles for the GPU. `ground` gives the drawn ground's height at a place in the
    /// local frame. A trunk record also carries its crown's reach and the ground's slope there, for the soft shadow drawn on
    /// the ground under it.
    static func buildInstances(span: (Double, Double), measured: [MeasuredTree], generic: [GenericTree], templates: [[Lump]], info: [TreesIndex.Template],
                               ground: (Double, Double) -> Double) -> (lumps: Data, trunks: Data, tiles: [TileRange], columns: Int) {
        let columns = Int((span.0 / tileMeters).rounded(.up)), rows = Int((span.1 / tileMeters).rounded(.up))
        func tileOf(_ east: Double, _ north: Double) -> Int {
            min(rows - 1, max(0, Int((north / tileMeters).rounded(.down)))) * columns + min(columns - 1, max(0, Int((east / tileMeters).rounded(.down))))
        }
        struct Tree { var tile: Int; var start: Int; var count: Int; var majors: Int; var e, n, z: Double; var trunk: Double; var radius: Double }
        var all: [Lump] = []
        all.reserveCapacity(measured.reduce(0) { $0 + $1.lumps.count } + generic.count * 10)
        var trees: [Tree] = []
        trees.reserveCapacity(measured.count + generic.count)
        for t in measured {
            let start = all.count
            for l in t.lumps {
                var placed = l
                placed.up = ground(l.east, l.north) + l.up
                all.append(placed)
            }
            trees.append(Tree(tile: tileOf(t.east, t.north), start: start, count: t.lumps.count, majors: t.majors, e: t.east, n: t.north, z: ground(t.east, t.north),
                              trunk: t.trunkTop, radius: t.trunkRadius))
        }
        for t in generic {
            guard t.template < templates.count, t.template < info.count else { continue }
            let template = templates[t.template], g = ground(t.east, t.north), base = info[t.template].base * t.height, start = all.count
            placeTemplate(t, template, templateRadius: info[t.template].radius, ground: g, into: &all)
            trees.append(Tree(tile: tileOf(t.east, t.north), start: start, count: template.count, majors: min(template.count, info[t.template].majors), e: t.east, n: t.north, z: g,
                              trunk: base + 0.25 * (t.height - base), radius: min(0.4, max(0.1, 0.012 * t.height + 0.06))))
        }
        var tiles = [TileRange](repeating: TileRange(), count: columns * rows)
        for t in trees { tiles[t.tile].majors += t.majors; tiles[t.tile].lumps += t.count; tiles[t.tile].trunks += 1 }
        var lumpAt = 0, trunkAt = 0
        for i in tiles.indices { tiles[i].lumpStart = lumpAt; tiles[i].trunkStart = trunkAt; lumpAt += tiles[i].lumps; trunkAt += tiles[i].trunks }
        var lumps = Data(count: lumpAt * lumpBytes), trunks = Data(count: trunkAt * trunkBytes)
        var majorCursor = tiles.map(\.lumpStart), minorCursor = tiles.map { $0.lumpStart + $0.majors }, trunkCursor = tiles.map(\.trunkStart)
        // Generic trees share their templates' colors, so each color, kind and one of eight varieties is graded once.
        var graded: [Int: (UInt8, UInt8, UInt8)] = [:]
        lumps.withUnsafeMutableBytes { lb in
            trunks.withUnsafeMutableBytes { tb in
                all.withUnsafeBufferPointer { all in
                    for (n, t) in trees.enumerated() {
                        // The crown's middle, its lumps' centers weighed by their size, for shading the crown as one.
                        var volume = 0.0, mx = 0.0, my = 0.0, mz = 0.0
                        for k in t.start..<(t.start + t.count) {
                            let l = all[k], w = l.rx * l.ry * l.rz
                            volume += w; mx += l.east * w; my += l.north * w; mz += l.up * w
                        }
                        let over = volume == 0 ? 1 : volume
                        mx /= over; my /= over; mz /= over
                        var low = tiles[t.tile].min, high = tiles[t.tile].max
                        var crownReach = 0.0
                        for k in 0..<t.count {
                            let l = all[t.start + k]
                            let i: Int
                            if k < t.majors { i = majorCursor[t.tile]; majorCursor[t.tile] += 1 } else { i = minorCursor[t.tile]; minorCursor[t.tile] += 1 }
                            let b = i * lumpBytes
                            lb.storeBytes(of: Float(l.east), toByteOffset: b, as: Float.self)
                            lb.storeBytes(of: Float(l.north), toByteOffset: b + 4, as: Float.self)
                            lb.storeBytes(of: Float(l.up), toByteOffset: b + 8, as: Float.self)
                            lb[b + 12] = max(1, byte(l.rx * swell / 0.05)); lb[b + 13] = max(1, byte(l.ry * swell / 0.05)); lb[b + 14] = max(1, byte(l.rz * swell / 0.05))
                            let turns = ((l.turn / (.pi * 2)).truncatingRemainder(dividingBy: 1) + 1).truncatingRemainder(dividingBy: 1)
                            lb[b + 15] = byte(turns * 256)
                            let seed = (n * 37 + k * 101) & 255
                            let variety0 = ((Double(seed) * 0.0137 + l.east * 0.031).truncatingRemainder(dividingBy: 1) + 1).truncatingRemainder(dividingBy: 1)
                            let variety = min(7, Int(variety0 * 8))
                            let key = ((Int(byte(l.r)) * 256 + Int(byte(l.g))) * 256 + Int(byte(l.b))) * 32 + l.kind * 8 + variety
                            let color: (UInt8, UInt8, UInt8)
                            if let known = graded[key] { color = known } else {
                                color = grade(l.r, l.g, l.b, kind: l.kind, seed: (Double(variety) + 0.5) / 8)
                                graded[key] = color
                            }
                            lb[b + 16] = color.0; lb[b + 17] = color.1; lb[b + 18] = color.2; lb[b + 19] = UInt8(clamping: l.kind)
                            lb[b + 20] = byte(l.ao * 255); lb[b + 21] = UInt8(seed)
                            lb[b + 24] = signed((l.east - mx) / 0.25); lb[b + 25] = signed((l.north - my) / 0.25); lb[b + 26] = signed((l.up - mz) / 0.25)
                            // Room for the far view's swelling and the roughening.
                            let reach = max(l.rx, l.ry, l.rz) * swell * 1.45, at = SIMD3(l.east, l.north, l.up)
                            low = simd_min(low, at - reach); high = simd_max(high, at + reach)
                            let dx = l.east - t.e, dy = l.north - t.n
                            crownReach = max(crownReach, (dx * dx + dy * dy).squareRoot() + max(l.rx, l.ry))
                        }
                        tiles[t.tile].min = low; tiles[t.tile].max = high
                        let i = trunkCursor[t.tile]
                        trunkCursor[t.tile] += 1
                        let b = i * trunkBytes
                        tb.storeBytes(of: Float(t.e), toByteOffset: b, as: Float.self)
                        tb.storeBytes(of: Float(t.n), toByteOffset: b + 4, as: Float.self)
                        tb.storeBytes(of: Float(t.z), toByteOffset: b + 8, as: Float.self)
                        tb[b + 12] = byte(t.radius * 100); tb[b + 13] = byte((t.trunk + 0.5) / 0.25); tb[b + 14] = byte(crownReach / 0.1)
                        // The ground's fall over two meters east and north, in hundredths, signed.
                        tb[b + 16] = signed((ground(t.e + 2, t.n) - t.z) * 50)
                        tb[b + 17] = signed((ground(t.e, t.n + 2) - t.z) * 50)
                    }
                }
            }
        }
        return (lumps, trunks, tiles, columns)
    }

    /// How a tile is drawn, from how many pixels a typical 1.8 m lump would cover at its nearest: every lump, on a fine sphere
    /// with trunks, a coarse one with trunks, or the coarsest; then only its trees' big lumps, swollen a little to fill in, on
    /// the coarsest sphere and then an octahedron. `strict` asks for more pixels before each step up.
    static func detailFor(pixels: Double, strict: Double = 1, steps: [Double] = detailPixels) -> Land3DDetail {
        if pixels > steps[0] * strict { return Land3DDetail(mesh: 3, all: true, trunks: true, shadows: true) }
        if pixels > steps[1] * strict { return Land3DDetail(mesh: 2, all: true, trunks: true, shadows: true) }
        if pixels > steps[2] * strict { return Land3DDetail(mesh: 1, all: true, trunks: false, shadows: true) }
        if pixels > steps[3] * strict { return Land3DDetail(mesh: 1, all: false, trunks: false, shadows: true) }
        return Land3DDetail(mesh: 0, all: false, trunks: false, shadows: false)
    }

    /// The frame's budget on a 120 Hz screen, and how strict the trees' detail may get to keep to it.
    static let frameBudgetMs = 8.0, strictest = 3.0

    /// How strict to be about detail next, from how strict now and how long the GPU has been taking a frame: coarser by a step
    /// when frames run over the budget, finer again once they take under half of it. The gap between the two keeps it from
    /// stepping back and forth.
    static func strictness(_ strict: Double, gpuMs: Double) -> Double {
        if gpuMs > frameBudgetMs { return min(strictest, strict * 1.15) }
        if gpuMs < frameBudgetMs / 2, strict > 1 { return max(1, strict / 1.1) }
        return strict
    }

    // MARK: Meshes

    /// An octahedron's unit directions and triangles: 6 vertices, 8 triangles, for lumps a pixel or two across.
    static func octahedron() -> Land3DMesh {
        Land3DMesh(positions: [1, 0, 0, -1, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 1, 0, 0, -1],
                   indices: [0, 2, 4, 2, 1, 4, 1, 3, 4, 3, 0, 4, 2, 0, 5, 1, 2, 5, 3, 1, 5, 0, 3, 5])
    }

    /// An icosphere's unit directions and triangles, `level` times subdivided: 12, 42 and 162 vertices.
    static func icosphere(_ level: Int) -> Land3DMesh {
        let t = (1 + 5.0.squareRoot()) / 2
        var verts: [SIMD3<Double>] = [[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]]
            .map { simd_normalize(SIMD3<Double>($0[0], $0[1], $0[2])) }
        var faces: [[Int]] = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
                              [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]]
        for _ in 0..<level {
            var cache: [Int: Int] = [:]
            func mid(_ a: Int, _ b: Int) -> Int {
                let key = a < b ? a * 100_000 + b : b * 100_000 + a
                if let known = cache[key] { return known }
                verts.append(simd_normalize(verts[a] + verts[b]))
                cache[key] = verts.count - 1
                return verts.count - 1
            }
            faces = faces.flatMap { f -> [[Int]] in
                let ab = mid(f[0], f[1]), bc = mid(f[1], f[2]), ca = mid(f[2], f[0])
                return [[f[0], ab, ca], [f[1], bc, ab], [f[2], ca, bc], [ab, bc, ca]]
            }
        }
        return Land3DMesh(positions: verts.flatMap { [Float($0.x), Float($0.y), Float($0.z)] }, indices: faces.flatMap { $0.map(UInt16.init) })
    }

    /// An open, tapering trunk: 7 sides, directions around it and 0 at the foot to 1 at the top.
    static func cylinder() -> Land3DMesh {
        let sides = 7
        var positions: [Float] = [], indices: [UInt16] = []
        for i in 0..<sides {
            let a = Double(i) / Double(sides) * .pi * 2
            positions += [Float(cos(a)), Float(sin(a)), 0, Float(cos(a)), Float(sin(a)), 1]
            let j = (i + 1) % sides
            indices += [i * 2, j * 2, j * 2 + 1, i * 2, j * 2 + 1, i * 2 + 1].map(UInt16.init)
        }
        return Land3DMesh(positions: positions, indices: indices)
    }

    // MARK: Trails

    /// Each place's distance in meters to the nearest of some lines in the local frame, or infinity past `reach`.
    static func nearLines(_ lines: [[(Double, Double)]], reach: Double) -> (Double, Double) -> Double {
        let cell = 20.0
        var cells: [Int: [Int]] = [:], segments: [Double] = []
        func key(_ cx: Int, _ cy: Int) -> Int { cx * 100_003 + cy }
        for line in lines where line.count > 1 {
            for i in 1..<line.count {
                let (x0, y0) = line[i - 1], (x1, y1) = line[i], at = segments.count / 4
                segments += [x0, y0, x1, y1]
                let fromX = Int(((min(x0, x1) - reach) / cell).rounded(.down)), toX = Int(((max(x0, x1) + reach) / cell).rounded(.down))
                let fromY = Int(((min(y0, y1) - reach) / cell).rounded(.down)), toY = Int(((max(y0, y1) + reach) / cell).rounded(.down))
                for cx in fromX...toX { for cy in fromY...toY { cells[key(cx, cy), default: []].append(at) } }
            }
        }
        return { east, north in
            var best = Double.infinity
            for at in cells[key(Int((east / cell).rounded(.down)), Int((north / cell).rounded(.down)))] ?? [] {
                let x0 = segments[at * 4], y0 = segments[at * 4 + 1], dx = segments[at * 4 + 2] - x0, dy = segments[at * 4 + 3] - y0
                let span = dx * dx + dy * dy
                let t = min(1, max(0, ((east - x0) * dx + (north - y0) * dy) / (span == 0 ? 1 : span)))
                let ex = east - x0 - t * dx, ey = north - y0 - t * dy
                best = min(best, (ex * ex + ey * ey).squareRoot())
            }
            return best <= reach ? best : .infinity
        }
    }

    /// The trees with the woods stood back from the trails, so a trail shows from above: a measured crown loses each lump whose
    /// middle is within `width` plus a third of its spread, and the whole tree when its trunk is within `width`; a generic tree
    /// goes when its trunk is within `width` plus half its crown.
    static func clearTrails(measured: [MeasuredTree], generic: [GenericTree], near: (Double, Double) -> Double, width: Double) -> (measured: [MeasuredTree], generic: [GenericTree]) {
        var kept: [MeasuredTree] = []
        for tree in measured {
            let keep = tree.lumps.map { near($0.east, $0.north) >= width + max($0.rx, $0.ry) / 3 }
            let lumps = zip(tree.lumps, keep).filter(\.1).map(\.0)
            if lumps.isEmpty || near(tree.east, tree.north) < width { continue }
            var cleared = tree
            cleared.lumps = lumps
            cleared.majors = keep.prefix(tree.majors).filter { $0 }.count
            kept.append(cleared)
        }
        return (kept, generic.filter { near($0.east, $0.north) >= width + $0.crown / 2 })
    }

    /// Meters from a place to the nearest point of a line, for a tap on a trail.
    static func distance(from point: SIMD2<Double>, to line: [SIMD2<Double>]) -> Double {
        var best = Double.infinity
        for (a, b) in zip(line, line.dropFirst()) {
            let span = b - a, length = simd_length_squared(span)
            let along = length > 0 ? min(1, max(0, simd_dot(point - a, span) / length)) : 0
            best = min(best, simd_distance(point, a + span * along))
        }
        return best
    }

    // MARK: Buildings

    /// The buildings' vertices, each raised to the drawn ground at its building's middle.
    static func roofMesh(_ bytes: Data, _ roofs: TreesIndex.Roofs, ground: (Double, Double) -> Double) -> (vertices: Data, indices: [UInt32]) {
        let size = roofs.vertex_bytes, count = roofs.vertices
        guard size >= 12, bytes.count >= count * size + roofs.triangles * 12 else { return (Data(), []) }
        var vertices = bytes.subdata(in: bytes.startIndex..<(bytes.startIndex + count * size))
        vertices.withUnsafeMutableBytes { f in
            var at = 0
            for b in roofs.buildings where b.middle.count >= 2 {
                let lift = Float(ground(b.middle[0], b.middle[1]))
                for _ in 0..<b.vertices {
                    guard at < count else { break }
                    let o = at * size + 8
                    f.storeBytes(of: f.loadUnaligned(fromByteOffset: o, as: Float.self) + lift, toByteOffset: o, as: Float.self)
                    at += 1
                }
            }
        }
        var indices = [UInt32](repeating: 0, count: roofs.triangles * 3)
        bytes.withUnsafeBytes { raw in
            for i in indices.indices { indices[i] = UInt32(littleEndian: raw.loadUnaligned(fromByteOffset: count * size + i * 4, as: UInt32.self)) }
        }
        return (vertices, indices)
    }

    // MARK: The build

    /// The four files a build reads.
    struct Files { var measured: Data; var templates: Data; var generic: Data; var roofs: Data }

    /// The package's name for one of the index's files: they sit flat in `native/`, each behind `trees3d-`.
    static func packaged(_ file: String) -> String { "trees3d-" + file }

    static func index(in package: MapPackage) -> TreesIndex? {
        guard let url = package.url(packaged("index.json")), let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(TreesIndex.self, from: data)
    }

    static func files(in package: MapPackage, index: TreesIndex) -> Files? {
        func read(_ file: String) -> Data? { package.url(packaged(file)).flatMap { try? Data(contentsOf: $0) } }
        guard let measured = read(index.measured.file), let templates = read(index.templates.file), let generic = read(index.generic.file),
              let roofs = read(index.roofs.file) else { return nil }
        return Files(measured: measured, templates: templates, generic: generic, roofs: roofs)
    }

    /// Everything the trees need from their files before the GPU. `trails` are lines of longitude and latitude the woods stand
    /// back from. Run off the main thread.
    static func buildTrees(index: TreesIndex, grid: HeightGrid, files: Files, trails: [[(longitude: Double, latitude: Double)]] = [], clearing: Double = trailClearingMeters) -> TreesBuilt {
        let started = Date(), span = index.span, frame = index.frame
        var measured = decodeMeasured(files.measured, span: span), generic = decodeGeneric(files.generic, span: span)
        let templates = decodeTemplates(files.templates, index.templates)
        if clearing > 0, !trails.isEmpty {
            // Reach past the width by the widest crown's half, so every tree that could touch a lane is measured.
            let lines = trails.map { $0.map { frame.localOf(longitude: $0.longitude, latitude: $0.latitude) } }
            (measured, generic) = clearTrails(measured: measured, generic: generic, near: nearLines(lines, reach: clearing + 14), width: clearing)
        }
        return grid.meters.withUnsafeBufferPointer { cells in
            let ground = { (east: Double, north: Double) -> Double in
                let (mx, my) = frame.toMercator(east, north), (lng, lat) = Land3DFrame.lngLat(mx, my)
                return grid.heightAt(cells, lng, lat) * HeightGrid.exaggeration
            }
            let built = buildInstances(span: span, measured: measured, generic: generic, templates: templates, info: index.templates.list, ground: ground)
            let roofs = roofMesh(files.roofs, index.roofs, ground: ground)
            return TreesBuilt(lumps: built.lumps, trunks: built.trunks, tiles: built.tiles, columns: built.columns, roofVertices: roofs.vertices, roofIndices: roofs.indices,
                              measuredCount: measured.count, genericCount: generic.count, buildSeconds: Date().timeIntervalSince(started))
        }
    }
}
