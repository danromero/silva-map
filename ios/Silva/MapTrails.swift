import CoreLocation
import Foundation

/// A trail on the map, from the map package, for tapping and reading about.
struct MapTrail: Identifiable, Equatable {
    let id: String
    let name: String
    let lengthMeters: Double
    let isPotential: Bool
    let line: [Coordinate]
    /// Names it had before, which search still finds it by (`earlier_names` in the package, scripts/build_ios_map.py).
    var earlierNames: [String] = []
}

struct MapPlaceMark: Equatable {
    let name: String
    let coordinate: Coordinate
}

/// Every trail and named place in a map package, read once per map.
struct TrailCatalog: Equatable {
    var trails: [MapTrail] = []
    var places: [MapPlaceMark] = []

    private struct Collection: Decodable {
        struct Feature: Decodable {
            struct Geometry: Decodable {
                let coordinates: [[Double]]?
                enum CodingKeys: String, CodingKey { case type, coordinates }
                init(from decoder: Decoder) throws {
                    let container = try decoder.container(keyedBy: CodingKeys.self)
                    // Only a plain line can be tapped. Any other shape is left out rather than failing the whole file.
                    coordinates = try? container.decode([[Double]].self, forKey: .coordinates)
                }
            }
            struct Properties: Decodable { let id: String?; let name: String?; let length_m: Double?; let earlier_names: [String]? }
            let geometry: Geometry
            let properties: Properties
        }
        let features: [Feature]
    }

    init(trails: [MapTrail] = [], places: [MapPlaceMark] = []) {
        self.trails = trails
        self.places = places
    }

    init(package: MapPackage) {
        func read(_ name: String, potential: Bool) -> [MapTrail] {
            guard let url = package.url(name), let data = try? Data(contentsOf: url),
                  let collection = try? JSONDecoder().decode(Collection.self, from: data) else { return [] }
            return collection.features.compactMap { feature in
                guard let id = feature.properties.id, let name = feature.properties.name, let coordinates = feature.geometry.coordinates,
                      coordinates.count > 1, coordinates.allSatisfy({ $0.count >= 2 }) else { return nil }
                let line = coordinates.map { Coordinate(latitude: $0[1], longitude: $0[0]) }
                return MapTrail(id: id, name: name, lengthMeters: feature.properties.length_m ?? TrailGeometry.length(of: line), isPotential: potential, line: line,
                                earlierNames: feature.properties.earlier_names ?? [])
            }
        }
        trails = read("trails.geojson", potential: false) + read("potential.geojson", potential: true)
        if let url = package.url("layout.json"), let data = try? Data(contentsOf: url), let layout = try? JSONDecoder().decode(MapLayout.self, from: data) {
            places = layout.places.filter { $0.kind != "neighbor_field" }.map {
                MapPlaceMark(name: $0.name, coordinate: Coordinate(latitude: $0.anchor[1], longitude: $0.anchor[0]))
            }
        }
    }
}

enum TrailGeometry {
    /// Meters east and north of a reference point, which is accurate enough across one property.
    static func flat(_ point: Coordinate, from origin: Coordinate) -> CGPoint {
        CGPoint(x: (point.longitude - origin.longitude) * 111_320 * cos(origin.latitude * .pi / 180), y: (point.latitude - origin.latitude) * 110_950)
    }

    static func length(of line: [Coordinate]) -> Double {
        zip(line, line.dropFirst()).reduce(0) { $0 + $1.0.location.distance(from: $1.1.location) }
    }

    /// Meters from a point to the nearest part of a line.
    static func distance(from point: Coordinate, to line: [Coordinate]) -> Double {
        zip(line, line.dropFirst()).map { a, b -> Double in
            let start = flat(a, from: point), end = flat(b, from: point)
            let dx = end.x - start.x, dy = end.y - start.y, span = dx * dx + dy * dy
            let along = span > 0 ? min(1, max(0, -(start.x * dx + start.y * dy) / span)) : 0
            return Double(hypot(start.x + along * dx, start.y + along * dy))
        }.min() ?? .infinity
    }

    /// Points evenly along a line, including both ends.
    static func points(along line: [Coordinate], every step: Double) -> [Coordinate] {
        guard let first = line.first else { return [] }
        var output = [first], until = step
        for (a, b) in zip(line, line.dropFirst()) {
            let span = a.location.distance(from: b.location)
            var travelled = 0.0
            while span > 0, span - travelled >= until {
                travelled += until
                let share = travelled / span
                output.append(Coordinate(latitude: a.latitude + (b.latitude - a.latitude) * share, longitude: a.longitude + (b.longitude - a.longitude) * share))
                until = step
            }
            until -= span - travelled
        }
        if let last = line.last, output.last != last { output.append(last) }
        return output
    }
}

/// What the terrain says about one trail, walked either way.
struct TrailTerrain: Equatable {
    static let spacing = 5.0
    /// Rise over this distance, so the steepest figure is a real stretch of ground rather than one noisy cell.
    static let gradeSpan = 15.0

    var climbMeters: Double
    var climbBackMeters: Double
    var highestMeters: Double
    var lowestMeters: Double
    var steepestPercent: Double
    var profile: ElevationProfile
    /// The climb in whichever direction has more of it, for the short summary.
    var bigClimbMeters: Double { max(climbMeters, climbBackMeters) }

    init?(line: [Coordinate], grid: ElevationGrid?) {
        guard let grid else { return nil }
        let stations = TrailGeometry.points(along: line, every: Self.spacing)
        let readings = stations.map { grid.meters(at: $0) }
        let heights = readings.compactMap { $0 }
        guard heights.count >= 2, Double(heights.count) >= ElevationProfile.terrainShare * Double(stations.count),
              let highest = heights.max(), let lowest = heights.min() else { return nil }
        climbMeters = Hike.climb(in: heights, step: ElevationProfile.terrainStep)
        climbBackMeters = Hike.climb(in: heights.reversed(), step: ElevationProfile.terrainStep)
        highestMeters = highest
        lowestMeters = lowest
        let window = Int(Self.gradeSpan / Self.spacing)
        steepestPercent = heights.count > window
            ? (0..<(heights.count - window)).map { abs(heights[$0 + window] - heights[$0]) / Self.gradeSpan * 100 }.max() ?? 0 : 0
        var points: [ElevationProfile.Point] = []
        for (index, reading) in readings.enumerated() {
            guard let reading else { continue }
            points.append(.init(id: points.count, miles: Double(index) * Self.spacing / 1609.344, feet: reading * 3.28084, section: 0))
        }
        profile = ElevationProfile(points: points, gainMeters: climbMeters, latestMeters: heights.last, fromTerrain: true)
    }
}

/// Everything worked out when a trail is tapped.
struct TrailFacts: Equatable {
    struct Connection: Equatable, Identifiable {
        var id: String { trailID ?? "place:" + name }
        let name: String
        /// Nil for a place, which has no page of its own to go to.
        let trailID: String?
    }
    /// How near a trail's end has to be to count as meeting another trail. Junctions are shared points, so this only absorbs rounding.
    static let junctionMeters = 4.0
    static let placeMeters = 25.0

    var connections: [Connection]
    var zones: [String]
    var terrain: TrailTerrain?

    init(trail: MapTrail, catalog: TrailCatalog, zones mapZones: [MapZone], grid: ElevationGrid?) {
        let ends = [trail.line.first, trail.line.last].compactMap { $0 }
        let places = catalog.places.filter { place in ends.contains { $0.location.distance(from: place.coordinate.location) <= Self.placeMeters } }
            .map { Connection(name: $0.name, trailID: nil) }
        let meeting = catalog.trails.filter { other in
            guard other.id != trail.id, !other.isPotential else { return false }
            let otherEnds = [other.line.first, other.line.last].compactMap { $0 }
            return ends.contains { TrailGeometry.distance(from: $0, to: other.line) <= Self.junctionMeters }
                || otherEnds.contains { TrailGeometry.distance(from: $0, to: trail.line) <= Self.junctionMeters }
        }.map { Connection(name: $0.name, trailID: $0.id) }
        var seen = Set<String>()
        connections = (places + meeting).filter { seen.insert($0.name).inserted }

        var names: [String] = []
        for point in TrailGeometry.points(along: trail.line, every: TrailTerrain.spacing) {
            if let zone = mapZones.first(where: { $0.contains(point) }), !names.contains(zone.name) { names.append(zone.name) }
        }
        zones = names
        terrain = TrailTerrain(line: trail.line, grid: grid)
    }
}
