import Foundation

/// Ground height across the map, from the map package: rows from the north, each height a little-endian 16-bit count of tenths of a meter.
struct ElevationGrid {
    private struct Bounds: Decodable { var west, south, east, north: Double; var rows, cols: Int }
    private static let none: UInt16 = 65535
    private let bounds: Bounds
    private let heights: Data

    init?(package: MapPackage) {
        guard let info = package.url("elevation.json"), let file = package.url("elevation.bin"),
              let data = try? Data(contentsOf: info), let bounds = try? JSONDecoder().decode(Bounds.self, from: data),
              let heights = try? Data(contentsOf: file) else { return nil }
        self.init(bounds: bounds, heights: heights)
    }

    init?(west: Double, south: Double, east: Double, north: Double, rows: Int, cols: Int, heights: Data) {
        self.init(bounds: Bounds(west: west, south: south, east: east, north: north, rows: rows, cols: cols), heights: heights)
    }

    private init?(bounds: Bounds, heights: Data) {
        guard bounds.rows > 1, bounds.cols > 1, heights.count == bounds.rows * bounds.cols * 2 else { return nil }
        self.bounds = bounds
        self.heights = heights
    }

    private func tenths(_ row: Int, _ col: Int) -> UInt16? {
        let value = heights.withUnsafeBytes { UInt16(littleEndian: $0.loadUnaligned(fromByteOffset: (row * bounds.cols + col) * 2, as: UInt16.self)) }
        return value == Self.none ? nil : value
    }

    /// Blended from the four nearest cell centers. Nil off the grid, or where the terrain has no reading.
    func meters(at point: Coordinate) -> Double? {
        let x = (point.longitude - bounds.west) / (bounds.east - bounds.west) * Double(bounds.cols) - 0.5
        let y = (bounds.north - point.latitude) / (bounds.north - bounds.south) * Double(bounds.rows) - 0.5
        guard x >= 0, y >= 0, x <= Double(bounds.cols - 1), y <= Double(bounds.rows - 1) else { return nil }
        let col = min(Int(x), bounds.cols - 2), row = min(Int(y), bounds.rows - 2)
        guard let a = tenths(row, col), let b = tenths(row, col + 1), let c = tenths(row + 1, col), let d = tenths(row + 1, col + 1) else { return nil }
        let across = x - Double(col), down = y - Double(row)
        let top = Double(a) * (1 - across) + Double(b) * across, bottom = Double(c) * (1 - across) + Double(d) * across
        return (top * (1 - down) + bottom * down) / 10
    }
}

/// A hike's climb and its height along the way.
struct ElevationProfile: Equatable {
    struct Point: Equatable, Identifiable {
        var id: Int
        var miles: Double
        var feet: Double
        /// A gap in the track starts a new line, as on the map.
        var section: Int
    }
    /// Moves smaller than this on the terrain are the track wandering across a slope, not climbing.
    static let terrainStep: Double = 2
    /// Terrain is used when nearly all of a hike is on it. Mixing it with GPS altitude would count the difference between them as a climb.
    static let terrainShare = 0.9
    static let chartPoints = 240

    var gainMeters: Double
    var latestMeters: Double?
    var points: [Point]
    var fromTerrain: Bool

    init(points: [Point], gainMeters: Double, latestMeters: Double?, fromTerrain: Bool) {
        self.points = points
        self.gainMeters = gainMeters
        self.latestMeters = latestMeters
        self.fromTerrain = fromTerrain
    }

    init?(hike: Hike, grid: ElevationGrid?) {
        let fixes = hike.pointCount
        guard fixes > 1 else { return nil }
        let heights: [[Double?]]? = grid.flatMap { grid in
            let sampled = hike.segments.map { $0.map { grid.meters(at: $0.coordinate) } }
            return Double(sampled.joined().compactMap { $0 }.count) >= Self.terrainShare * Double(fixes) ? sampled : nil
        }
        fromTerrain = heights != nil
        let series = heights ?? hike.segments.map { $0.map(Hike.usableAltitude) }
        guard series.joined().compactMap({ $0 }).count >= 2 else { return nil }

        if fromTerrain {
            gainMeters = series.reduce(0) { $0 + Hike.climb(in: $1.compactMap { $0 }, step: Self.terrainStep) }
        } else {
            gainMeters = hike.elevationGainMeters ?? 0
        }
        latestMeters = series.last { !$0.isEmpty }?.last ?? nil

        var all: [Point] = []
        var meters = 0.0
        var previous: Coordinate?
        for (section, segment) in hike.segments.enumerated() {
            previous = nil
            for (index, fix) in segment.enumerated() {
                if let previous { meters += fix.coordinate.location.distance(from: previous.location) }
                previous = fix.coordinate
                if let height = series[section][index] {
                    all.append(Point(id: all.count, miles: meters / 1609.344, feet: height * 3.28084, section: section))
                }
            }
        }
        let every = max(1, Int((Double(all.count) / Double(Self.chartPoints)).rounded(.up)))
        points = stride(from: 0, to: all.count, by: every).map { all[$0] }
        if let last = all.last, points.last?.id != last.id { points.append(last) }
    }
}

enum Licenses {
    static let mapLibre = """
BSD 2-Clause License

Copyright (c) 2021 MapLibre contributors

Copyright (c) 2018-2021 MapTiler.com

Copyright (c) 2014-2020 Mapbox

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

* Redistributions of source code must retain the above copyright
  notice, this list of conditions and the following disclaimer.
* Redistributions in binary form must reproduce the above copyright
  notice, this list of conditions and the following disclaimer in
  the documentation and/or other materials provided with the
  distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS
IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR
CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR
PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""
}
