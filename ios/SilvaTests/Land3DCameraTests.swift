import XCTest
import simd
@testable import Silva

/// The 3D view's camera: its hand-over to and from the flat map, the screen and the world, and its limits.
final class Land3DCameraTests: XCTestCase {
    private let size = CGSize(width: 1376, height: 1032)
    private let flatGround = { (_: Double, _: Double) in 100.0 }
    private let box = (west: 0.0, south: 0.0, east: 1920.0, north: 1960.0)

    private func assertEqual(_ a: SIMD3<Double>, _ b: SIMD3<Double>, accuracy: Double, _ message: String = "", line: UInt = #line) {
        XCTAssertLessThan(simd_distance(a, b), accuracy, message, line: line)
    }

    func testAFlatMapsCameraComesBackTheSame() {
        // What MapLibre shows at zoom 16 on the sample property, handed over and handed back.
        let metersPerPoint = 40_075_016.686 * cos(36.75 * .pi / 180) / (512 * pow(2, 16))
        let camera = Land3DCamera.flat(target: SIMD3(1000, 1500, 250), metersPerPoint: metersPerPoint, viewHeight: size.height)
        XCTAssertEqual(camera.metersPerPoint(viewHeight: size.height), metersPerPoint, accuracy: 1e-9)
        XCTAssertEqual(camera.distance, metersPerPoint * 1032 * 1.5, accuracy: 1e-6, "MapLibre's camera stands 1.5 screen heights back")
        XCTAssertEqual([camera.heading, camera.tilt], [0, 0])
        assertEqual(camera.eye, SIMD3(1000, 1500, 250 + camera.distance), accuracy: 1e-9)
    }

    func testLookingStraightDownAPlaceLandsOnThePointAFlatMapPutsItAt() throws {
        let camera = Land3DCamera.flat(target: SIMD3(1000, 1500, 250), metersPerPoint: 0.8, viewHeight: size.height)
        let middle = try XCTUnwrap(camera.screenPoint(camera.target, size: size))
        XCTAssertEqual(middle.x, 688, accuracy: 0.01); XCTAssertEqual(middle.y, 516, accuracy: 0.01)
        // 80 m east and 40 m north at 0.8 m a point: 100 points right and 50 up, within half a point.
        let place = try XCTUnwrap(camera.screenPoint(SIMD3(1080, 1540, 250), size: size))
        XCTAssertEqual(place.x, 788, accuracy: 0.5); XCTAssertEqual(place.y, 466, accuracy: 0.5)
        // Beside the sidebar, the middle is the middle of what it leaves uncovered.
        let inset = try XCTUnwrap(camera.screenPoint(camera.target, size: size, leadingInset: 376))
        XCTAssertEqual(inset.x, 376 + (1376 - 376) / 2, accuracy: 0.01); XCTAssertEqual(inset.y, 516, accuracy: 0.01)
    }

    func testTheEyeSitsBehindAndAboveItsTarget() {
        let north = Land3DCamera(target: SIMD3(0, 0, 0), distance: 100, heading: 0, tilt: 60)
        assertEqual(north.eye, SIMD3(0, -100 * sin(.pi / 3), 50), accuracy: 1e-9, "Facing north, the eye is to the south")
        let east = Land3DCamera(target: SIMD3(0, 0, 0), distance: 100, heading: 90, tilt: 60)
        assertEqual(east.eye, SIMD3(-100 * sin(.pi / 3), 0, 50), accuracy: 1e-9, "Facing east, to the west")
        assertEqual(east.right, SIMD3(0, -1, 0), accuracy: 1e-9, "And south is to the right")
    }

    func testAScreenPointsRayFindsThePlaceItShows() throws {
        let camera = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 600, heading: 35, tilt: 55)
        for inset in [CGFloat(0), 376] {
            for place in [SIMD3<Double>(1000, 1500, 100), SIMD3(1100, 1620, 100), SIMD3(940, 1380, 100)] {
                let point = try XCTUnwrap(camera.screenPoint(place, size: size, leadingInset: inset))
                assertEqual(try XCTUnwrap(camera.planePoint(through: point, height: 100, size: size, leadingInset: inset)), place, accuracy: 1e-6)
                assertEqual(try XCTUnwrap(camera.groundPoint(through: point, size: size, leadingInset: inset, ground: flatGround)), place, accuracy: 0.01)
            }
        }
        XCTAssertNil(camera.planePoint(through: CGPoint(x: 688, y: -4000), height: 100, size: size), "A ray into the sky meets no ground")
        XCTAssertNil(camera.screenPoint(camera.eye + camera.back * 10, size: size), "Nothing behind the eye is on screen")
    }

    func testARayStopsAtTheFirstHillItMeets() throws {
        // A ridge 60 m high running north to south, 200 m east of the target; the camera looks east at it.
        let ridge = { (east: Double, _: Double) in 100 + 60 * exp(-pow((east - 1200) / 30, 2)) }
        let camera = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 300, heading: 90, tilt: 70)
        let beyond = try XCTUnwrap(camera.screenPoint(SIMD3(1400, 1500, 100), size: size))
        let hit = try XCTUnwrap(camera.groundPoint(through: beyond, size: size, ground: ridge))
        XCTAssertLessThan(hit.x, 1210, "The near side of the ridge, not the ground behind it")
        XCTAssertEqual(hit.z, ridge(hit.x, 0), accuracy: 0.01)
        XCTAssertTrue(camera.isHidden(SIMD3(1400, 1500, 100), ground: ridge))
        XCTAssertFalse(camera.isHidden(SIMD3(1100, 1500, ridge(1100, 0)), ground: ridge))
    }

    func testTheViewKeepsToItsLimits() {
        let wild = Land3DCamera(target: SIMD3(-500, 9000, 0), distance: 5, heading: -90, tilt: 85)
        let settled = wild.settled(box: box, ground: flatGround)
        XCTAssertEqual([settled.target.x, settled.target.y, settled.target.z], [0, 1960, 100], "On the land, standing on its ground")
        XCTAssertEqual(settled.distance, Land3DCamera.minDistance)
        XCTAssertEqual(settled.heading, 270)
        XCTAssertLessThanOrEqual(settled.tilt, Land3DCamera.maxTilt)
        XCTAssertGreaterThanOrEqual(settled.eye.z, 100 + Land3DCamera.clearance - 1e-9, "Tilted back up until the eye clears the ground")
        XCTAssertEqual(Land3DCamera(target: .zero, distance: 1e6).settled(box: box, ground: flatGround).distance, Land3DCamera.maxDistance)
        // With room to spare nothing changes but the ground under the target.
        let fine = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 800, heading: 20, tilt: 60)
        XCTAssertEqual(fine.settled(box: box, ground: flatGround), fine)
        // A hill under the eye lifts the view rather than letting it go underground.
        let hill = { (east: Double, _: Double) in east < 900 ? 400.0 : 100.0 }
        let lifted = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 300, heading: 90, tilt: 70).settled(box: box, ground: hill)
        XCTAssertLessThan(lifted.tilt, 70)
        XCTAssertGreaterThanOrEqual(lifted.eye.z, hill(lifted.eye.x, 0) + Land3DCamera.clearance - 1e-9)
    }

    func testADragKeepsTheGroundUnderTheFinger() throws {
        let camera = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 600, heading: 35, tilt: 55)
        let from = CGPoint(x: 500, y: 600), to = CGPoint(x: 620, y: 540)
        let held = try XCTUnwrap(camera.planePoint(through: from, height: 100, size: size))
        let moved = camera.panned(from: held, to: try XCTUnwrap(camera.planePoint(through: to, height: 100, size: size)))
        assertEqual(try XCTUnwrap(moved.planePoint(through: to, height: 100, size: size)), held, accuracy: 1e-6)
        XCTAssertEqual([moved.distance, moved.heading, moved.tilt], [600, 35, 55])
    }

    func testAPinchAndATwistKeepTheGroundUnderTheFingers() throws {
        let camera = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 600, heading: 35, tilt: 55)
        let fingers = CGPoint(x: 900, y: 420)
        let held = try XCTUnwrap(camera.planePoint(through: fingers, height: 100, size: size, leadingInset: 376))
        let next = camera.scaled(by: 2, turnedBy: -25, about: fingers, size: size, leadingInset: 376)
        XCTAssertEqual(next.distance, 300, accuracy: 1e-9)
        XCTAssertEqual(next.heading, 10, accuracy: 1e-9)
        assertEqual(try XCTUnwrap(next.planePoint(through: fingers, height: 100, size: size, leadingInset: 376)), held, accuracy: 1e-6)
        XCTAssertEqual(camera.scaled(by: 100, turnedBy: 0, about: fingers, size: size).distance, Land3DCamera.minDistance)
    }

    func testAFlightTurnsTheShortWayAndZoomsByRatio() {
        let a = Land3DCamera(target: SIMD3(0, 0, 0), distance: 100, heading: 350, tilt: 0)
        let b = Land3DCamera(target: SIMD3(100, 200, 10), distance: 400, heading: 10, tilt: 60)
        let half = Land3DCamera.between(a, b, 0.5)
        XCTAssertEqual(half.heading, 360, accuracy: 1e-9, "Through north, not the long way around")
        XCTAssertEqual(half.distance, 200, accuracy: 1e-9)
        XCTAssertEqual(half.tilt, 30)
        assertEqual(half.target, SIMD3(50, 100, 5), accuracy: 1e-9)
        XCTAssertEqual(Land3DCamera.between(a, b, 0), a)
        XCTAssertEqual(Land3DCamera.between(a, b, 1).distance, b.distance, accuracy: 1e-9)
    }

    func testTheWholeLandIsFramedBesideTheSidebar() throws {
        let camera = Land3DCamera.framing(west: box.west, south: box.south, east: box.east, north: box.north, height: 100, size: size, leadingInset: 376)
        for corner in [SIMD3(box.west, box.south, 100.0), SIMD3(box.east, box.north, 100.0)] {
            let point = try XCTUnwrap(camera.screenPoint(corner, size: size, leadingInset: 376))
            XCTAssertTrue(CGRect(x: 376, y: 0, width: 1000, height: 1032).contains(point), "\(point)")
        }
    }

    func testTilesOutOfViewAreCulled() {
        let camera = Land3DCamera(target: SIMD3(1000, 1500, 100), distance: 600, heading: 0, tilt: 60)
        let matrix = camera.matrix(size: size)
        XCTAssertTrue(Land3DCamera.inView(matrix, min: SIMD3(960, 1460, 90), max: SIMD3(1120, 1620, 130)), "At the target")
        XCTAssertFalse(Land3DCamera.inView(matrix, min: SIMD3(960, 300, 90), max: SIMD3(1120, 460, 130)), "Behind the eye")
        XCTAssertFalse(Land3DCamera.inView(matrix, min: SIMD3(2400, 1460, 90), max: SIMD3(2560, 1620, 130)), "Off to the east")
        XCTAssertTrue(Land3DCamera.inView(matrix, min: SIMD3(-5000, -5000, 0), max: SIMD3(5000, 5000, 200)), "A box around everything")
        // The depth runs backward: 1 at the near plane, 0 at the far one.
        let (near, far) = camera.depthRange, ahead = -camera.back
        let depth = { (along: Double) -> Double in let clip = matrix * SIMD4(camera.eye + ahead * along, 1); return clip.z / clip.w }
        XCTAssertEqual(depth(near), 1, accuracy: 1e-9)
        XCTAssertEqual(depth(far), 0, accuracy: 1e-9)
        XCTAssertGreaterThan(depth(100), depth(200))
        XCTAssertEqual(Land3DCamera.pixelsAtOneMeter(heightPixels: 2064), 3096, accuracy: 1e-6)
    }
}
