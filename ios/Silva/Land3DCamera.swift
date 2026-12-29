import CoreGraphics
import Foundation
import simd

/// The 3D view's camera as a value: a target on the ground, a distance, a heading and a tilt, in the local frame (meters east,
/// north and up). Its matrices, its hand-over to and from the flat map's camera, and rays from the screen onto the ground. No
/// UIKit or Metal, so it's tested alone (`Land3DCameraTests`).
struct Land3DCamera: Equatable {
    /// The point on the ground the view turns and tilts about: east, north and up, the up as drawn (steepened).
    var target: SIMD3<Double>
    /// Meters from the target to the eye.
    var distance: Double
    /// Degrees clockwise from north that the top of the screen faces.
    var heading: Double = 0
    /// Degrees from straight down.
    var tilt: Double = 0

    /// MapLibre's field of view, top to bottom, so a flat map and this view agree on scale: 36.87°.
    static let fieldOfView = 2 * atan(1.0 / 3.0)
    /// The hosted map's `maxPitch` and the tilt its 3D button goes to.
    static let maxTilt = 70.0, restingTilt = 60.0
    static let minDistance = 40.0, maxDistance = 12_000.0
    /// The eye stays this far over the ground under it.
    static let clearance = 20.0

    private var radians: (heading: Double, tilt: Double) { (heading * .pi / 180, tilt * .pi / 180) }

    /// From the target toward the eye.
    var back: SIMD3<Double> {
        let (b, p) = radians
        return SIMD3(-sin(p) * sin(b), -sin(p) * cos(b), cos(p))
    }

    var eye: SIMD3<Double> { target + back * distance }

    /// The screen's right and up in the world.
    var right: SIMD3<Double> { SIMD3(cos(radians.heading), -sin(radians.heading), 0) }
    var up: SIMD3<Double> { simd_cross(right, -back) }

    /// World to eye: x right, y up, looking down -z.
    var view: simd_double4x4 {
        let r = right, u = up, f = back, e = eye
        return simd_double4x4(columns: (SIMD4(r.x, u.x, f.x, 0), SIMD4(r.y, u.y, f.y, 0), SIMD4(r.z, u.z, f.z, 0),
                                        SIMD4(-simd_dot(r, e), -simd_dot(u, e), -simd_dot(f, e), 1)))
    }

    /// How near and far the view draws: close enough for a crown beside the eye, far enough for the horizon.
    var depthRange: (near: Double, far: Double) { (max(0.5, distance * 0.02), max(24_000, distance * 4)) }

    /// Eye to clip, for Metal with the depth reversed (1 near, 0 far), which keeps far ground and its shadows apart.
    /// `leadingInset` is the sidebar's width in points: the view's middle moves to the middle of what it leaves uncovered.
    func projection(size: CGSize, leadingInset: CGFloat = 0) -> simd_double4x4 {
        let f = 1 / tan(Self.fieldOfView / 2), aspect = Double(size.width / max(size.height, 1)), (near, far) = depthRange
        let shift = size.width > 0 ? Double(leadingInset / size.width) : 0
        return simd_double4x4(columns: (SIMD4(f / aspect, 0, 0, 0), SIMD4(0, f, 0, 0),
                                        SIMD4(-shift, 0, near / (far - near), -1), SIMD4(0, 0, near * far / (far - near), 0)))
    }

    func matrix(size: CGSize, leadingInset: CGFloat = 0) -> simd_double4x4 { projection(size: size, leadingInset: leadingInset) * view }

    /// Device pixels a meter covers one meter from the eye, the measure the trees' detail is chosen by.
    static func pixelsAtOneMeter(heightPixels: Double) -> Double { heightPixels / (2 * tan(fieldOfView / 2)) }

    /// Ground meters a screen point covers at the target, as a flat map counts them.
    func metersPerPoint(viewHeight: CGFloat) -> Double { distance * 2 * tan(Self.fieldOfView / 2) / Double(max(viewHeight, 1)) }

    /// The camera a flat, north-up map hands over: the same middle and the same scale, looking straight down.
    static func flat(target: SIMD3<Double>, metersPerPoint: Double, viewHeight: CGFloat) -> Land3DCamera {
        Land3DCamera(target: target, distance: metersPerPoint * Double(viewHeight) / (2 * tan(fieldOfView / 2)), heading: 0, tilt: 0)
    }

    /// The camera that shows a box of the local frame (west, south, east, north in meters) whole, north up, looking straight down.
    static func framing(west: Double, south: Double, east: Double, north: Double, height: Double, size: CGSize, leadingInset: CGFloat = 0) -> Land3DCamera {
        let room = CGSize(width: max(size.width - leadingInset, 1), height: max(size.height, 1))
        let perPoint = max((east - west) / Double(room.width), (north - south) / Double(room.height)) * 1.08
        return flat(target: SIMD3((west + east) / 2, (south + north) / 2, height), metersPerPoint: perPoint, viewHeight: size.height)
    }

    // MARK: The screen and the world

    /// Where a point of the world lands on the screen, in points from the top left; nil behind the eye.
    func screenPoint(_ world: SIMD3<Double>, size: CGSize, leadingInset: CGFloat = 0) -> CGPoint? {
        let clip = matrix(size: size, leadingInset: leadingInset) * SIMD4(world.x, world.y, world.z, 1)
        guard clip.w > 1e-9 else { return nil }
        return CGPoint(x: (clip.x / clip.w + 1) / 2 * Double(size.width), y: (1 - clip.y / clip.w) / 2 * Double(size.height))
    }

    /// The ray from the eye through a screen point: its start and a unit direction.
    func ray(through point: CGPoint, size: CGSize, leadingInset: CGFloat = 0) -> (origin: SIMD3<Double>, direction: SIMD3<Double>) {
        let f = 1 / tan(Self.fieldOfView / 2), aspect = Double(size.width / max(size.height, 1))
        let shift = size.width > 0 ? Double(leadingInset / size.width) : 0
        let x = (Double(point.x / max(size.width, 1)) * 2 - 1 - shift) * aspect / f, y = (1 - Double(point.y / max(size.height, 1)) * 2) / f
        return (eye, simd_normalize(right * x + up * y - back))
    }

    /// Where a screen point's ray meets the level plane at a height; nil when it runs level or away, or lands farther than `reach`.
    func planePoint(through point: CGPoint, height: Double, size: CGSize, leadingInset: CGFloat = 0, reach: Double = 30_000) -> SIMD3<Double>? {
        let (origin, direction) = ray(through: point, size: size, leadingInset: leadingInset)
        guard direction.z < -1e-6 else { return nil }
        let along = (height - origin.z) / direction.z
        return along > 0 && along < reach ? origin + direction * along : nil
    }

    /// Where a screen point's ray first meets the ground: walked in steps that grow with distance, then narrowed by halving.
    func groundPoint(through point: CGPoint, size: CGSize, leadingInset: CGFloat = 0, reach: Double = 30_000, ground: (Double, Double) -> Double) -> SIMD3<Double>? {
        let (origin, direction) = ray(through: point, size: size, leadingInset: leadingInset)
        return Self.groundPoint(from: origin, toward: direction, reach: reach, ground: ground)
    }

    static func groundPoint(from origin: SIMD3<Double>, toward direction: SIMD3<Double>, reach: Double, ground: (Double, Double) -> Double) -> SIMD3<Double>? {
        func over(_ along: Double) -> Double {
            let at = origin + direction * along
            return at.z - ground(at.x, at.y)
        }
        guard over(0) > 0 else { return nil }
        var before = 0.0, along = 0.0
        while along < reach {
            along += max(2, along * 0.02)
            if over(along) <= 0 {
                var low = before, high = along
                for _ in 0..<24 {
                    let middle = (low + high) / 2
                    if over(middle) > 0 { low = middle } else { high = middle }
                }
                return origin + direction * high
            }
            before = along
        }
        return nil
    }

    /// Whether the ground hides a point from the eye: the sight line to just short of it is walked over the ground.
    func isHidden(_ world: SIMD3<Double>, ground: (Double, Double) -> Double) -> Bool {
        let from = eye, span = world - from, length = simd_length(span)
        guard length > 1 else { return false }
        let steps = min(160, max(8, Int(length / 12)))
        for i in 1..<steps {
            let at = from + span * (Double(i) / Double(steps))
            if at.z < ground(at.x, at.y) - 0.5 { return true }
        }
        return false
    }

    // MARK: Moving

    /// Within the view's limits: tilt, distance, the target inside the land's box and standing on its ground, and the eye kept
    /// over the ground under it by tilting back up when a hill is in the way.
    func settled(box: (west: Double, south: Double, east: Double, north: Double), ground: (Double, Double) -> Double) -> Land3DCamera {
        var next = self
        next.tilt = min(Self.maxTilt, max(0, tilt))
        next.distance = min(Self.maxDistance, max(Self.minDistance, distance))
        next.heading = heading - (heading / 360).rounded(.down) * 360
        next.target.x = min(box.east, max(box.west, target.x))
        next.target.y = min(box.north, max(box.south, target.y))
        next.target.z = ground(next.target.x, next.target.y)
        var tries = 0
        while tries < 70, next.tilt > 0 {
            let eye = next.eye
            if eye.z >= ground(eye.x, eye.y) + Self.clearance { break }
            next.tilt = max(0, next.tilt - 1)
            tries += 1
        }
        return next
    }

    /// Slid so a point of the world moves from where it is on the plane at its height to another: a finger's drag.
    func panned(from: SIMD3<Double>, to: SIMD3<Double>) -> Land3DCamera {
        var next = self
        next.target.x += from.x - to.x
        next.target.y += from.y - to.y
        return next
    }

    /// Zoomed, turned or both about a screen point, so the ground under the fingers stays under them.
    func scaled(by scale: Double, turnedBy degrees: Double, about point: CGPoint, size: CGSize, leadingInset: CGFloat = 0) -> Land3DCamera {
        let anchor = planePoint(through: point, height: target.z, size: size, leadingInset: leadingInset, reach: distance * 6)
        var next = self
        next.distance = min(Self.maxDistance, max(Self.minDistance, distance / max(scale, 0.01)))
        next.heading = heading + degrees
        if let anchor, let after = next.planePoint(through: point, height: target.z, size: size, leadingInset: leadingInset, reach: distance * 12) {
            next = next.panned(from: anchor, to: after)
        }
        return next
    }

    /// Part of the way from one camera to another: the heading the short way around, the distance by ratio.
    static func between(_ a: Land3DCamera, _ b: Land3DCamera, _ t: Double) -> Land3DCamera {
        var turn = (b.heading - a.heading).truncatingRemainder(dividingBy: 360)
        if turn > 180 { turn -= 360 } else if turn < -180 { turn += 360 }
        return Land3DCamera(target: a.target + (b.target - a.target) * t, distance: a.distance * pow(b.distance / a.distance, t),
                            heading: a.heading + turn * t, tilt: a.tilt + (b.tilt - a.tilt) * t)
    }

    // MARK: Culling

    /// Whether a box in the local frame is in view: all eight corners outside one side of the clip volume means it isn't.
    static func inView(_ m: simd_double4x4, min low: SIMD3<Double>, max high: SIMD3<Double>) -> Bool {
        var left = 0, right = 0, below = 0, above = 0, behind = 0
        for i in 0..<8 {
            let corner = SIMD4(i & 1 != 0 ? high.x : low.x, i & 2 != 0 ? high.y : low.y, i & 4 != 0 ? high.z : low.z, 1)
            let clip = m * corner
            if clip.x < -clip.w { left += 1 }
            if clip.x > clip.w { right += 1 }
            if clip.y < -clip.w { below += 1 }
            if clip.y > clip.w { above += 1 }
            if clip.w <= 0 { behind += 1 }
        }
        return left < 8 && right < 8 && below < 8 && above < 8 && behind < 8
    }
}
