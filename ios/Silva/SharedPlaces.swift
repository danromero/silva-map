import Foundation

/// The maintenance zones as the hosted map keeps them: shared lines, and for each zone a ring of those lines.
struct ZoneDocument: Codable, Equatable {
    struct Line: Codable, Equatable { var coords: [[Double]] }
    struct Zone: Codable, Equatable { var name: String; var ring: [Int] }
    var lines: [Line]
    var zones: [Zone]

    /// A number below zero in a ring is a line walked backward, written as its bitwise complement. A zone that names a missing line is left out.
    var mapZones: [MapZone] {
        zones.compactMap { zone in
            var path: [[Double]] = []
            for reference in zone.ring {
                let index = reference >= 0 ? reference : ~reference
                guard lines.indices.contains(index) else { return nil }
                let coords = reference >= 0 ? lines[index].coords : lines[index].coords.reversed()
                path += path.isEmpty ? coords : Array(coords.dropFirst())
            }
            guard path.count >= 4, path.allSatisfy({ $0.count >= 2 }) else { return nil }
            return MapZone(name: zone.name, outline: path.map { Coordinate(latitude: $0[1], longitude: $0[0]) })
        }
    }
}

struct MapZone: Equatable {
    var name: String
    /// Closed: the last point repeats the first.
    var outline: [Coordinate]
    var title: String { name.allSatisfy(\.isNumber) ? "Zone \(name)" : name }

    func contains(_ point: Coordinate) -> Bool {
        var inside = false
        for (a, b) in zip(outline, outline.dropFirst()) where (a.latitude > point.latitude) != (b.latitude > point.latitude) {
            if point.longitude < a.longitude + (point.latitude - a.latitude) / (b.latitude - a.latitude) * (b.longitude - a.longitude) { inside.toggle() }
        }
        return inside
    }

    /// The middle of the widest stretch across the zone at its middle latitude, which is inside even when the zone is bent.
    var labelPoint: Coordinate {
        let latitudes = outline.map(\.latitude)
        let middle = ((latitudes.min() ?? 0) + (latitudes.max() ?? 0)) / 2
        let crossings = zip(outline, outline.dropFirst()).compactMap { a, b -> Double? in
            guard (a.latitude > middle) != (b.latitude > middle) else { return nil }
            return a.longitude + (middle - a.latitude) / (b.latitude - a.latitude) * (b.longitude - a.longitude)
        }.sorted()
        let spans = stride(from: 0, to: crossings.count - 1, by: 2).map { (crossings[$0], crossings[$0 + 1]) }
        let widest = spans.max { $0.1 - $0.0 < $1.1 - $1.0 } ?? (outline[0].longitude, outline[0].longitude)
        return Coordinate(latitude: middle, longitude: (widest.0 + widest.1) / 2)
    }
}

/// A route built on the hosted map. The phone shows routes and leaves building them to the map.
struct SavedRoute: Codable, Identifiable, Equatable {
    struct Segment: Codable, Equatable {
        struct Line: Codable, Equatable { var coordinates: [[Double]] }
        var name: String
        var traversals: Int
        var length_m: Double
        var geometry: Line
    }
    var id: String
    var name: String
    var segments: [Segment]
    var distanceMeters: Double { segments.reduce(0) { $0 + $1.length_m * Double($1.traversals) } }
}

/// What the hosted map shares with the phone, kept on the phone so it works with no signal.
struct SharedPlaces: Codable, Equatable {
    var zones: ZoneDocument?
    var routes: [SavedRoute] = []
}
