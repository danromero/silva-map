import Foundation
import CoreLocation

struct Coordinate: Codable, Equatable {
    var latitude: Double
    var longitude: Double
    var isValid: Bool { latitude.isFinite && longitude.isFinite && abs(latitude) <= 90 && abs(longitude) <= 180 }
    var location: CLLocation { CLLocation(latitude: latitude, longitude: longitude) }
}

struct TrackPoint: Codable, Equatable {
    var coordinate: Coordinate
    var timestamp: Date
    var accuracy: Double
    /// Meters; absent in recordings made before altitude was saved or with no valid reading.
    var altitude: Double?
    var verticalAccuracy: Double?
    /// Meters per second, measured by Core Location from the signal itself. Absent before November 7, 2026 or with no reading.
    var speed: Double?
    init(_ location: CLLocation) {
        coordinate = Coordinate(latitude: location.coordinate.latitude, longitude: location.coordinate.longitude)
        timestamp = location.timestamp
        accuracy = location.horizontalAccuracy
        if location.verticalAccuracy > 0, location.altitude.isFinite {
            altitude = location.altitude
            verticalAccuracy = location.verticalAccuracy
        }
        if location.speed >= 0, location.speedAccuracy >= 0, location.speed.isFinite { speed = location.speed }
    }
}

/// What kind of outing a recording was. The app still calls every recording a hike.
enum Activity: String, Codable, CaseIterable, Identifiable {
    case walk, hike, ruck, drive, run
    var id: Self { self }
    var title: String { rawValue.capitalized }

    /// A kind added by a later version reads as a hike instead of failing the whole library.
    init(from decoder: Decoder) throws {
        self = Activity(rawValue: try decoder.singleValueContainer().decode(String.self)) ?? .hike
    }
}

struct Hike: Codable, Identifiable, Equatable {
    var id = UUID()
    var name: String
    /// Missing on hikes saved before the choice existed, which read as hikes.
    var activity: Activity?
    var mapRevision: String
    var startedAt: Date
    var endedAt: Date?
    var segments: [[TrackPoint]] = []
    var distanceMeters: Double = 0
    var activeSeconds: TimeInterval = 0
    var runningSince: Date?
    var needsNewSegment = true
    /// Which rule split the track. Missing means the first, which split at 6 m/s, so a vehicle's track became dashes.
    var breakRule: Int? = Hike.currentBreakRule
    static let currentBreakRule = 2
    /// Faster than anything that drives the property, about 100 mph. A move needing more is a GPS jump.
    static let maxSpeed: Double = 45
    var isRecording: Bool { runningSince != nil && endedAt == nil }
    var kind: Activity { activity ?? .hike }
    var pointCount: Int { segments.reduce(0) { $0 + $1.count } }

    func duration(at now: Date) -> TimeInterval {
        max(0, activeSeconds + (runningSince.map { max(0, now.timeIntervalSince($0)) } ?? 0))
    }

    mutating func checkpoint(at now: Date) {
        if let start = runningSince {
            activeSeconds += max(0, now.timeIntervalSince(start))
            runningSince = now
        }
    }

    mutating func pause(at now: Date) {
        checkpoint(at: now)
        runningSince = nil
        needsNewSegment = true
    }

    mutating func resume(at now: Date) {
        guard endedAt == nil, runningSince == nil else { return }
        runningSince = now
        needsNewSegment = true
    }

    // GPS interruptions and pauses are separate line segments. Never join a gap
    // the phone moved across, or snap a recorded position onto the maintained trail map.
    @discardableResult mutating func accept(_ fix: CLLocation, now: Date) -> Bool {
        guard isRecording else { return false }
        let point = TrackPoint(fix)
        guard point.coordinate.isValid, point.accuracy.isFinite,
              point.accuracy >= 0, point.accuracy <= 35,
              now.timeIntervalSince(point.timestamp) <= 15,
              point.timestamp.timeIntervalSince(now) <= 5,
              point.timestamp >= startedAt else {
            needsNewSegment = true
            return false
        }
        if let previous = segments.last?.last {
            let elapsed = point.timestamp.timeIntervalSince(previous.timestamp)
            guard elapsed > 0 else { return false }
            let distance = point.coordinate.location.distance(from: previous.coordinate.location)
            // A still phone sends nothing, so a stop looks like a gap. Back at the same spot it's a stop, and the line goes on.
            if elapsed > 30 && distance > Self.sameSpotLimit(previous, point) { needsNewSegment = true }
            if !needsNewSegment && Self.isJump(from: previous, to: point) {
                needsNewSegment = true
                return false
            }
            // Suppress stationary jitter below the recording interval.
            if !needsNewSegment && distance < 3 { return false }
            if !needsNewSegment { distanceMeters += distance }
        }
        if needsNewSegment || segments.isEmpty {
            segments.append([point])
            needsNewSegment = false
        } else {
            segments[segments.count - 1].append(point)
        }
        return true
    }

    /// How far apart two fixes can be, in meters, and still be the same spot: both fixes' own error, the allowance the jump rule uses.
    /// Never under 5 m, because a still phone has to wander 3 m before it reports. Never over 15 m, the least anyone walking covers
    /// in the shortest gap, 30 s, so a weak fix can't pass off a walk as a stop.
    static func sameSpotLimit(_ a: TrackPoint, _ b: TrackPoint) -> Double {
        min(15, max(5, a.accuracy + b.accuracy))
    }

    /// A move faster than anything could go, after allowing for both fixes' error. When Core Location measured
    /// the speed, a move far beyond it is a jump too, so a walk still drops a glitch that a vehicle's limit would allow.
    static func isJump(from previous: TrackPoint, to point: TrackPoint) -> Bool {
        let elapsed = point.timestamp.timeIntervalSince(previous.timestamp)
        guard elapsed > 0 else { return true }
        let distance = max(0, point.coordinate.location.distance(from: previous.coordinate.location) - previous.accuracy - point.accuracy)
        var limit = maxSpeed
        if let measured = [previous.speed, point.speed].compactMap({ $0 }).max() {
            limit = min(limit, max(2 * measured, measured + 10))
        }
        return distance / elapsed > limit
    }

    /// Moves smaller than this are the altitude reading wandering, not the ground rising.
    static let elevationStep: Double = 4
    /// Meters of vertical error beyond which a reading isn't used for elevation.
    static let usableVerticalAccuracy: Double = 20

    static func usableAltitude(_ point: TrackPoint) -> Double? {
        guard let altitude = point.altitude, (point.verticalAccuracy ?? .infinity) <= usableVerticalAccuracy else { return nil }
        return altitude
    }

    /// Meters climbed, counting a rise only once it passes the step, and starting again after each gap in the track.
    /// Nil for a recording made before altitude was saved, or with no usable readings.
    var elevationGainMeters: Double? {
        let readings = segments.map { $0.compactMap(Self.usableAltitude) }
        guard readings.joined().count >= 2 else { return nil }
        return readings.reduce(0) { $0 + Self.climb(in: $1, step: Self.elevationStep) }
    }

    /// Meters climbed through a run of heights, counting a rise only once it passes the step.
    static func climb(in heights: [Double], step: Double) -> Double {
        var total = 0.0
        var anchor: Double?
        for height in heights {
            guard let base = anchor else { anchor = height; continue }
            if height - base >= step { total += height - base; anchor = height }
            else if base - height >= step { anchor = height }
        }
        return total
    }

    var latestAltitudeMeters: Double? {
        segments.lazy.reversed().compactMap { $0.last.flatMap(Self.usableAltitude) }.first
    }

    /// Repairs a track split by the first rule. Breaks shorter than 10 s that the current rule would have kept are joined,
    /// adding the distance across them. The fixes the first rule threw away were never saved, so they stay missing.
    mutating func joinShortBreaks() {
        guard breakRule == nil else { return }
        var joined: [[TrackPoint]] = []
        for segment in segments where !segment.isEmpty {
            if let last = joined.last?.last, let first = segment.first {
                let gap = first.timestamp.timeIntervalSince(last.timestamp)
                if gap > 0, gap < 10, !Self.isJump(from: last, to: first) {
                    distanceMeters += first.coordinate.location.distance(from: last.coordinate.location)
                    joined[joined.count - 1] += segment
                    continue
                }
            }
            joined.append(segment)
        }
        segments = joined
        breakRule = Self.currentBreakRule
    }
}

struct Waypoint: Codable, Identifiable, Equatable {
    var id = UUID()
    var name: String
    var coordinate: Coordinate
    var createdAt: Date
    var accuracy: Double?
    /// Optional so waypoints saved before photos still load. The file is named by `id`.
    var hasPhoto: Bool?
    /// In UTF-16 units, the way the service counts, so a name of emoji isn't refused with every change sent alongside it.
    static let maxNameLength = 280
}

extension String {
    /// The longest start of this string that's at most `limit` UTF-16 units, which is how the service (JavaScript) counts
    /// length, without splitting a character.
    func clipped(utf16 limit: Int) -> String {
        var count = 0
        return String(prefix { count += $0.utf16.count; return count <= limit })
    }
}

struct LibraryState: Codable, Equatable {
    var schemaVersion = 1
    var active: Hike?
    var hikes: [Hike] = []
    var waypoints: [Waypoint] = []

    var isValid: Bool {
        guard schemaVersion == 1 else { return false }
        guard active?.endedAt == nil, hikes.allSatisfy({ $0.endedAt != nil && $0.runningSince == nil }) else { return false }
        let records = hikes + (active.map { [$0] } ?? [])
        guard Set(records.map(\.id)).count == records.count,
              Set(waypoints.map(\.id)).count == waypoints.count else { return false }
        return records.allSatisfy { hike in
            !hike.name.isEmpty && hike.name.count <= 80 && hike.distanceMeters.isFinite &&
            hike.distanceMeters >= 0 && hike.activeSeconds.isFinite && hike.activeSeconds >= 0 &&
            hike.segments.allSatisfy { $0.allSatisfy { $0.coordinate.isValid && $0.accuracy.isFinite && $0.accuracy >= 0 && $0.altitude?.isFinite != false && $0.speed?.isFinite != false } }
        } && waypoints.allSatisfy { !$0.name.isEmpty && $0.name.count <= Waypoint.maxNameLength && $0.coordinate.isValid }
    }
}

enum HikeFormat {
    static func distance(_ meters: Double) -> String { String(format: "%.2f", meters / 1609.344) }
    static func feet(_ meters: Double) -> String { Int((meters * 3.28084).rounded()).formatted() }
    static func time(_ seconds: TimeInterval) -> String {
        let value = Int(max(0, seconds))
        return value >= 3600
            ? String(format: "%d:%02d:%02d", value / 3600, value / 60 % 60, value % 60)
            : String(format: "%d:%02d", value / 60, value % 60)
    }
    static func defaultName(at date: Date, activity: Activity = .hike) -> String {
        activity.title + ", " + date.formatted(.dateTime.month(.abbreviated).day())
    }
}
