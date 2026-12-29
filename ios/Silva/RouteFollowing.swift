import CoreGraphics
import Foundation

/// Following a saved route. A route is a set of whole trails with no order and no direction, so distance left is what's
/// in the route minus what GPS has actually covered on it, never a position along an assumed line.
///
/// Each trail is cut into short lengths, and a length is counted once per pass over it. Counting is idempotent within a pass,
/// so GPS noise along a trail can't add distance. This reads the same fixes as the recorder and never touches a hike.
struct RouteFollower {
    enum Readout: Equatable {
        case left(Double)
        /// Meters from the route, as of the last good fix.
        case offRoute(Double)
        case walked

        var isOffRoute: Bool { if case .offRoute = self { return true } else { return false } }

        var text: String {
            switch self {
            case let .left(meters): return "\(HikeFormat.distance(meters)) mi left"
            case let .offRoute(meters):
                // To the nearest 10 ft, so noise in the last digit doesn't flicker.
                let feet = Int((meters * 3.28084 / 10).rounded()) * 10
                return "Off route · " + (feet < 1000 ? "\(feet) ft" : "\(HikeFormat.distance(meters)) mi")
            case .walked: return "Route walked"
            }
        }
    }

    /// The thresholds, in one place. Measured on recorded walks: about 2 m of error per pass in repeat recordings, 5 m at the 95th
    /// percentile across a trail, and 4.7 m typical reported accuracy.
    enum Rules {
        /// Worse than this, a fix says nothing useful about which trail the phone is on. The recorder keeps fixes to 35 m.
        static let usableAccuracy = 20.0
        static let binMeters = 5.0

        /// How near a line a fix must be to count as on it: 12 m with a good signal, up to 25 m with a weak one.
        static func corridor(accuracy: Double) -> Double { min(25, max(12, 2 * accuracy)) }

        /// Stay on the trail being walked unless another is this much nearer, so a junction doesn't flip between lines.
        static let stickMeters = 8.0
        /// A pass needs this much along the trail, so standing still or crossing a trail counts nothing.
        static let minimumSpan = 10.0
        /// Reaching this near a trail's end counts as reaching it. GPS can't resolve a junction better than this.
        static let endMeters = 15.0
        /// Moving back this far along a trail is a turn, and starts a new pass. Noise along a trail stays under it.
        static let turnBackMeters = 15.0
        /// Consecutive fixes further apart than these aren't joined, the same 30 s the recorder treats as a gap.
        static let maxStepMeters = 40.0
        static let maxStepSeconds: TimeInterval = 30
        /// Back within this much of the same spot on a trail, however long later, is the same pass: a stop, like lunch.
        static let sameSpotMeters = 15.0

        /// Further than this from every line, a fix is evidence of leaving: six times the typical accuracy, and clear of the corridor.
        static func offRoute(accuracy: Double) -> Double { max(30, 2 * accuracy) }
        /// Evidence must last this long and be this many fixes, so one bad fix or a short burst of them says nothing.
        static let offRouteSeconds: TimeInterval = 20
        static let offRouteFixes = 4
        /// A still phone reports about 0. Slower than this isn't walking.
        static let movingSpeed = 0.4
        /// With no measured speed, this much ground covered among the fixes shows the phone is moving.
        static let movedMeters = 20.0
        /// Consecutive good fixes back on the route that end a warning, so one lucky fix doesn't.
        static let fixesToClear = 2
        /// With no good fix for this long, the app no longer knows, so the warning goes.
        static let warningLasts: TimeInterval = 120

        /// A route or section with this little left is done, the same tolerance as reaching a trail's end.
        static let walkedMeters = endMeters
        /// How old a saved position can be before it belongs to some other outing.
        static let savedStateLasts: TimeInterval = 12 * 3600
        /// A follow left running with the phone locked stops using GPS after this long away from the route.
        static let backgroundLimit: TimeInterval = 30 * 60
    }

    private struct Trail {
        /// Meters east and north of the route's origin.
        let line: [CGPoint]
        /// Meters along the line at each point.
        let along: [Double]
        /// Trails joined at their ends share a section.
        let section: Int
        let traversals: UInt8
        let binLength: Double
        /// The trail's stored length, shared across its bins, so the total matches what Saved shows.
        let binWeight: Double
        var passes: [UInt8]
        var length: Double { along.last ?? 0 }
    }

    private struct Match {
        var trail: Int
        var position: Double
        var meters: Double
    }

    /// One continuous walk along one trail, in one direction once that's clear.
    private struct Sweep {
        var trail: Int
        var start: Double
        var position: Double
        var low: Double
        var high: Double
        var furthest: Double
        var direction = 0
        var time: Date
        /// The bins this pass has already counted.
        var counted: Range<Int>?

        init(trail: Int, at position: Double, time: Date, direction: Int = 0) {
            self.trail = trail
            start = position
            self.position = position
            low = position
            high = position
            furthest = position
            self.direction = direction
            self.time = time
        }

        mutating func move(to place: Double, at when: Date) {
            position = place
            time = when
            low = min(low, place)
            high = max(high, place)
            if direction == 0 {
                if high - low >= Rules.minimumSpan { direction = place >= start ? 1 : -1; furthest = place }
            } else {
                furthest = direction > 0 ? max(furthest, place) : min(furthest, place)
            }
        }
    }

    /// Whether the phone has really left the route. Needs sustained, moving, good-signal evidence to start, and good fixes to end.
    private struct OffRouteWatch {
        private struct Run {
            var first: TrackPoint
            var last: TrackPoint
            var fixes = 1
            var withSpeed = 0
            var moving = 0

            init(_ point: TrackPoint) { first = point; last = point; note(point) }

            mutating func add(_ point: TrackPoint) {
                last = point
                fixes += 1
                note(point)
            }

            private mutating func note(_ point: TrackPoint) {
                guard let speed = point.speed else { return }
                withSpeed += 1
                if speed >= Rules.movingSpeed { moving += 1 }
            }

            /// Core Location's measured speed when there's enough of it, and otherwise ground covered among the fixes.
            var isMoving: Bool {
                if withSpeed * 2 >= fixes { return moving * 2 >= withSpeed }
                return first.coordinate.location.distance(from: last.coordinate.location) >= Rules.movedMeters
            }

            var isLongEnough: Bool {
                fixes >= Rules.offRouteFixes && last.timestamp.timeIntervalSince(first.timestamp) >= Rules.offRouteSeconds
            }
        }

        private var run: Run?
        private var backOn = 0
        private(set) var warned = false
        private(set) var lastMeters = 0.0
        private(set) var lastGood: Date?

        mutating func observe(_ point: TrackPoint, meters: Double) {
            lastGood = point.timestamp
            lastMeters = meters
            if meters <= Rules.corridor(accuracy: point.accuracy) {
                backOn += 1
                if backOn >= Rules.fixesToClear { run = nil; warned = false }
                return
            }
            backOn = 0
            // Between the corridor and this, a fix is neither on the route nor evidence of leaving it.
            guard meters > Rules.offRoute(accuracy: point.accuracy) else { return }
            if var current = run, point.timestamp.timeIntervalSince(current.last.timestamp) <= Rules.maxStepSeconds {
                current.add(point)
                run = current
            } else {
                run = Run(point)
            }
            if let run, run.isLongEnough, run.isMoving { warned = true }
        }
    }

    /// What's written to `route-following.json`, so a relaunch mid-walk keeps its progress. Missing, unreadable or stale means starting over.
    struct Saved: Codable, Equatable {
        var routeID: String
        var shape: String
        var passes: [[UInt8]]
        var everOnRoute: Bool
        var lastSection: Int?
        var startedAt: Date
        var lastOnRoute: Date?
        var updatedAt: Date
    }

    let routeID: String
    private let shape: String
    private let origin: Coordinate
    private let startedAt: Date
    private var trails: [Trail]
    private var sweep: Sweep?
    private var watch = OffRouteWatch()
    private var lastFix: TrackPoint?
    private var everOnRoute = false
    private var lastSection: Int?
    private var lastOnRoute: Date?

    private static func line(of segment: SavedRoute.Segment) -> [Coordinate] {
        segment.geometry.coordinates.filter { $0.count >= 2 }.map { Coordinate(latitude: $0[1], longitude: $0[0]) }.filter(\.isValid)
    }

    private static func usable(_ route: SavedRoute) -> [SavedRoute.Segment] {
        route.segments.filter { $0.traversals > 0 && TrailGeometry.length(of: line(of: $0)) > 0 }
    }

    static func canFollow(_ route: SavedRoute) -> Bool { !usable(route).isEmpty }

    /// Changes when the route is edited on the web, which is when saved progress stops meaning anything.
    private static func shape(of route: SavedRoute) -> String {
        usable(route).map { "\($0.traversals)x\($0.length_m)" }.joined(separator: ";")
    }

    func matches(_ route: SavedRoute) -> Bool { route.id == routeID && Self.shape(of: route) == shape }

    /// Trails that meet at an end, by the same 4 m the trail page uses, form one section. Anything else is a separate piece of the route.
    private static func sections(of lines: [[Coordinate]]) -> [Int] {
        var parent = Array(lines.indices)
        func root(_ index: Int) -> Int {
            var index = index
            while parent[index] != index { index = parent[index] }
            return index
        }
        for (i, a) in lines.enumerated() {
            for (j, b) in lines.enumerated() where j > i {
                let touches = [a.first, a.last].compactMap({ $0 }).contains { TrailGeometry.distance(from: $0, to: b) <= TrailFacts.junctionMeters }
                    || [b.first, b.last].compactMap({ $0 }).contains { TrailGeometry.distance(from: $0, to: a) <= TrailFacts.junctionMeters }
                if touches { parent[root(i)] = root(j) }
            }
        }
        return lines.indices.map(root)
    }

    init?(route: SavedRoute, at date: Date) {
        let segments = Self.usable(route)
        let lines = segments.map(Self.line(of:))
        guard let origin = lines.first?.first else { return nil }
        let sections = Self.sections(of: lines)
        routeID = route.id
        shape = Self.shape(of: route)
        self.origin = origin
        startedAt = date
        trails = zip(segments, lines).enumerated().map { index, pair in
            let (segment, line) = pair
            let flat = line.map { TrailGeometry.flat($0, from: origin) }
            var along = [0.0]
            for (a, b) in zip(flat, flat.dropFirst()) { along.append(along[along.count - 1] + Double(hypot(b.x - a.x, b.y - a.y))) }
            let length = along[along.count - 1]
            let bins = max(1, Int((length / Rules.binMeters).rounded()))
            return Trail(line: flat, along: along, section: sections[index], traversals: UInt8(clamping: segment.traversals),
                         binLength: length / Double(bins), binWeight: segment.length_m / Double(bins), passes: Array(repeating: 0, count: bins))
        }
    }

    init?(route: SavedRoute, restoring saved: Saved, now: Date) {
        guard saved.routeID == route.id, saved.shape == Self.shape(of: route),
              abs(now.timeIntervalSince(saved.updatedAt)) <= Rules.savedStateLasts,
              var restored = RouteFollower(route: route, at: saved.startedAt),
              saved.passes.count == restored.trails.count else { return nil }
        for index in restored.trails.indices {
            guard saved.passes[index].count == restored.trails[index].passes.count else { return nil }
            restored.trails[index].passes = saved.passes[index].map { min($0, restored.trails[index].traversals) }
        }
        restored.everOnRoute = saved.everOnRoute
        restored.lastOnRoute = saved.lastOnRoute
        if let section = saved.lastSection, restored.trails.contains(where: { $0.section == section }) { restored.lastSection = section }
        self = restored
    }

    func saved(at now: Date) -> Saved {
        Saved(routeID: routeID, shape: shape, passes: trails.map(\.passes), everOnRoute: everOnRoute, lastSection: lastSection,
              startedAt: startedAt, lastOnRoute: lastOnRoute, updatedAt: now)
    }

    var totalMeters: Double { trails.reduce(0) { $0 + Double($1.traversals) * Double($1.passes.count) * $1.binWeight } }

    var leftMeters: Double { trails.reduce(0) { $0 + Self.left(on: $1) } }

    private static func left(on trail: Trail) -> Double {
        Double(trail.passes.reduce(0) { $0 + Int(trail.traversals) - Int($1) }) * trail.binWeight
    }

    private func left(inSection section: Int) -> Double {
        trails.filter { $0.section == section }.reduce(0) { $0 + Self.left(on: $1) }
    }

    func readout(at now: Date) -> Readout {
        let left = leftMeters
        if left <= Rules.walkedMeters { return .walked }
        // A section with nothing left is finished, so walking away from it is the way to the next one, or home.
        if everOnRoute, watch.warned, let good = watch.lastGood, now.timeIntervalSince(good) <= Rules.warningLasts,
           let lastSection, self.left(inSection: lastSection) > Rules.walkedMeters {
            return .offRoute(watch.lastMeters)
        }
        return .left(left)
    }

    /// Keeps GPS on with the screen locked, as a recording does, unless the route is done or has been left alone for a while.
    func wantsBackgroundGPS(at now: Date) -> Bool {
        leftMeters > Rules.walkedMeters && now.timeIntervalSince(lastOnRoute ?? startedAt) <= Rules.backgroundLimit
    }

    mutating func observe(_ point: TrackPoint, now: Date) {
        guard point.coordinate.isValid, point.accuracy.isFinite, point.accuracy >= 0, point.accuracy <= Rules.usableAccuracy,
              now.timeIntervalSince(point.timestamp) <= 15, point.timestamp.timeIntervalSince(now) <= 5 else { return }
        if let lastFix {
            guard point.timestamp > lastFix.timestamp, !Hike.isJump(from: lastFix, to: point) else { return }
        }
        lastFix = point
        if let good = watch.lastGood, point.timestamp.timeIntervalSince(good) > Rules.warningLasts { watch = OffRouteWatch() }
        let place = TrailGeometry.flat(point.coordinate, from: origin)
        let corridor = Rules.corridor(accuracy: point.accuracy)
        guard let (nearest, chosen) = bestMatch(for: place, corridor: corridor) else { return }
        if chosen.meters <= corridor {
            advance(chosen, at: point)
            everOnRoute = true
            lastOnRoute = point.timestamp
            lastSection = trails[chosen.trail].section
        }
        watch.observe(point, meters: nearest.meters)
    }

    /// The nearest place on one trail, optionally only close to where the walker already is.
    private func nearest(on index: Int, to point: CGPoint, around center: Double? = nil) -> Match? {
        let trail = trails[index]
        var best: Match?
        for i in 0..<(trail.line.count - 1) {
            if let center, trail.along[i + 1] < center - Rules.maxStepMeters || trail.along[i] > center + Rules.maxStepMeters { continue }
            let a = trail.line[i], b = trail.line[i + 1]
            let dx = b.x - a.x, dy = b.y - a.y, span = dx * dx + dy * dy
            let share = span > 0 ? min(1, max(0, ((point.x - a.x) * dx + (point.y - a.y) * dy) / span)) : 0
            let meters = Double(hypot(point.x - (a.x + share * dx), point.y - (a.y + share * dy)))
            if meters < (best?.meters ?? .infinity) {
                best = Match(trail: index, position: trail.along[i] + Double(share) * (trail.along[i + 1] - trail.along[i]), meters: meters)
            }
        }
        return best
    }

    /// The nearest line overall, for off-route, and the one to credit, which stays with the trail being walked unless there's a clear reason to change.
    private func bestMatch(for point: CGPoint, corridor: Double) -> (nearest: Match, chosen: Match)? {
        var closest: Match?
        for index in trails.indices {
            if let match = nearest(on: index, to: point), match.meters < (closest?.meters ?? .infinity) { closest = match }
        }
        guard let closest else { return nil }
        guard let sweep, let here = nearest(on: sweep.trail, to: point, around: sweep.position) else { return (closest, closest) }
        let ranOut = here.position <= 0.5 || here.position >= trails[sweep.trail].length - 0.5
        if here.meters > corridor || here.meters > closest.meters + Rules.stickMeters || (ranOut && closest.trail != here.trail) {
            return (closest, closest)
        }
        return (closest, here)
    }

    private mutating func advance(_ match: Match, at point: TrackPoint) {
        guard var current = sweep, current.trail == match.trail, continues(current, match, point) else {
            sweep = Sweep(trail: match.trail, at: match.position, time: point.timestamp)
            return
        }
        // Worse signal needs a longer way back before it's believed.
        let turnBack = max(Rules.turnBackMeters, 2 * point.accuracy)
        if current.direction != 0, Double(current.direction) * (current.furthest - match.position) >= turnBack {
            // A new pass, starting from the furthest point reached, so the turnaround itself counts.
            current = Sweep(trail: match.trail, at: current.furthest, time: point.timestamp, direction: -current.direction)
        }
        current.move(to: match.position, at: point.timestamp)
        count(&current)
        sweep = current
    }

    private func continues(_ sweep: Sweep, _ match: Match, _ point: TrackPoint) -> Bool {
        let along = abs(match.position - sweep.position)
        return along <= Rules.sameSpotMeters
            || (point.timestamp.timeIntervalSince(sweep.time) <= Rules.maxStepSeconds && along <= Rules.maxStepMeters)
    }

    /// Adds one pass to each bin this sweep has reached and hasn't counted yet.
    private mutating func count(_ sweep: inout Sweep) {
        let trail = trails[sweep.trail]
        guard sweep.high - sweep.low >= min(Rules.minimumSpan, trail.length / 2) else { return }
        let low = sweep.low <= Rules.endMeters ? 0 : sweep.low
        let high = sweep.high >= trail.length - Rules.endMeters ? trail.length : sweep.high
        let first = max(0, Int(ceil(low / trail.binLength - 0.5)))
        let last = min(trail.passes.count - 1, Int(floor(high / trail.binLength - 0.5)))
        guard first <= last else { return }
        for bin in first...last where sweep.counted?.contains(bin) != true && trails[sweep.trail].passes[bin] < trail.traversals {
            trails[sweep.trail].passes[bin] += 1
        }
        sweep.counted = min(first, sweep.counted?.lowerBound ?? first)..<(max(last + 1, sweep.counted?.upperBound ?? last + 1))
    }
}
