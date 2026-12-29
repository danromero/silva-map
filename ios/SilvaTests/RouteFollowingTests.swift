import CoreLocation
import XCTest
@testable import Silva

@MainActor final class RouteFollowingTests: XCTestCase {
    private static let latitude = 36.78, longitude = -92.13
    private let start = Date(timeIntervalSince1970: 1_800_000_000)

    private func coordinate(east: Double, north: Double) -> CLLocationCoordinate2D {
        CLLocationCoordinate2D(latitude: Self.latitude + north / 110_950,
                               longitude: Self.longitude + east / (111_320 * cos(Self.latitude * .pi / 180)))
    }

    /// A line through these places, in meters east and north, with a point every few meters.
    private func segment(_ name: String = "A", _ places: [(Double, Double)], traversals: Int = 1, stored: Double? = nil) -> SavedRoute.Segment {
        var coordinates: [[Double]] = []
        for (a, b) in zip(places, places.dropFirst()) {
            let span = hypot(b.0 - a.0, b.1 - a.1)
            for step in 0..<max(1, Int(span / 4)) {
                let share = Double(step) * 4 / span
                let point = coordinate(east: a.0 + (b.0 - a.0) * share, north: a.1 + (b.1 - a.1) * share)
                coordinates.append([point.longitude, point.latitude])
            }
        }
        if let last = places.last { let point = coordinate(east: last.0, north: last.1); coordinates.append([point.longitude, point.latitude]) }
        let length = zip(places, places.dropFirst()).reduce(0) { $0 + hypot($1.1.0 - $1.0.0, $1.1.1 - $1.0.1) }
        return .init(name: name, traversals: traversals, length_m: stored ?? length, geometry: .init(coordinates: coordinates))
    }

    private func route(_ segments: SavedRoute.Segment..., id: String = "r1") -> SavedRoute { SavedRoute(id: id, name: "North Loop", segments: segments) }
    private var straight: [(Double, Double)] { [(0, 0), (200, 0)] }

    private func fix(east: Double, north: Double = 0, at seconds: Double, accuracy: Double = 5, speed: Double? = 1.4) -> TrackPoint {
        var point = TrackPoint(CLLocation(coordinate: coordinate(east: east, north: north), altitude: 300, horizontalAccuracy: accuracy,
                                          verticalAccuracy: 10, timestamp: start.addingTimeInterval(seconds)))
        point.speed = speed
        return point
    }

    private final class Walker {
        var follower: RouteFollower
        var clock = 0.0
        init(_ follower: RouteFollower) { self.follower = follower }
    }

    private func walker(_ route: SavedRoute) throws -> Walker { Walker(try XCTUnwrap(RouteFollower(route: route, at: start))) }

    private func send(_ walker: Walker, east: Double, north: Double = 0, accuracy: Double = 5, speed: Double? = 1.4) {
        let point = fix(east: east, north: north, at: walker.clock, accuracy: accuracy, speed: speed)
        walker.follower.observe(point, now: point.timestamp)
    }

    /// Walks at 1.4 m/s from one place to another, with a fix every 3 m, and optional wander across and along the line.
    private func walk(_ walker: Walker, from a: (Double, Double), to b: (Double, Double), accuracy: Double = 5, speed: Double? = 1.4, wander: Double = 0) {
        let span = hypot(b.0 - a.0, b.1 - a.1)
        guard span > 0 else { return }
        let steps = max(1, Int((span / 3).rounded()))
        let (ux, uy) = ((b.0 - a.0) / span, (b.1 - a.1) / span)
        for index in 0...steps {
            let share = Double(index) / Double(steps)
            let along = wander == 0 ? 0 : wander / 2 * sin(Double(index) * 1.9)
            let across = wander == 0 ? 0 : wander * sin(Double(index) * 2.7)
            send(walker, east: a.0 + (b.0 - a.0) * share + ux * along - uy * across,
                 north: a.1 + (b.1 - a.1) * share + uy * along + ux * across, accuracy: accuracy, speed: speed)
            walker.clock += span / Double(steps) / 1.4
        }
    }

    private func readout(_ walker: Walker) -> RouteFollower.Readout { walker.follower.readout(at: start.addingTimeInterval(walker.clock)) }

    // MARK: Distance left

    func testBeforeAnyWalkingAllOfItIsLeftAndMatchesWhatSavedShows() throws {
        let route = route(segment("A", straight), segment("B", [(0, 500), (150, 500)], traversals: 2))
        let walker = try walker(route)
        XCTAssertEqual(walker.follower.leftMeters, route.distanceMeters, accuracy: 0.01)
        XCTAssertEqual(walker.follower.totalMeters, 500, accuracy: 0.01)
        XCTAssertEqual(readout(walker), .left(500))
    }

    func testWalkingATrailEitherWayLeavesNothing() throws {
        let forward = try walker(route(segment("A", straight)))
        walk(forward, from: (0, 0), to: (200, 0))
        XCTAssertEqual(readout(forward), .walked)
        XCTAssertEqual(forward.follower.leftMeters, 0, accuracy: 10)

        let backward = try walker(route(segment("A", straight)))
        walk(backward, from: (200, 0), to: (0, 0))
        XCTAssertEqual(readout(backward), .walked)
        XCTAssertEqual(backward.follower.leftMeters, forward.follower.leftMeters, accuracy: 5)
    }

    func testPartOfATrailCountsOnlyThatPartInEitherDirection() throws {
        for (from, to) in [(60.0, 140.0), (140.0, 60.0)] {
            let walker = try walker(route(segment("A", straight)))
            walk(walker, from: (from, 0), to: (to, 0))
            XCTAssertEqual(walker.follower.leftMeters, 120, accuracy: 6, "Only the 80 m walked comes off")
        }
    }

    func testTheStoredLengthIsWhatIsCounted() throws {
        let walker = try walker(route(segment("A", straight, stored: 250)))
        XCTAssertEqual(walker.follower.totalMeters, 250, accuracy: 0.01)
        walk(walker, from: (0, 0), to: (100, 0))
        XCTAssertEqual(walker.follower.leftMeters, 125, accuracy: 10)
    }

    func testWalkTwiceNeedsASecondPass() throws {
        let walker = try walker(route(segment("A", straight, traversals: 2)))
        XCTAssertEqual(walker.follower.totalMeters, 400, accuracy: 0.01)
        walk(walker, from: (0, 0), to: (200, 0))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 10, "One way is one traversal")
        walk(walker, from: (200, 0), to: (0, 0))
        XCTAssertEqual(readout(walker), .walked)
    }

    func testAWalkTwiceTurnaroundCountsAllTheWayToWhereTheyTurned() throws {
        // Turning back partway: the stretch before the turn gets two passes, none of the rest.
        let walker = try walker(route(segment("A", straight, traversals: 2)))
        walk(walker, from: (0, 0), to: (120, 0))
        walk(walker, from: (120, 0), to: (0, 0))
        XCTAssertEqual(walker.follower.leftMeters, 400 - 240, accuracy: 12)
    }

    func testWalkTwiceCanBeTwoLapsInTheSameDirection() throws {
        let walker = try walker(route(segment("A", straight, traversals: 2)))
        walk(walker, from: (0, 0), to: (200, 0))
        // Back around by another way, off the route.
        walk(walker, from: (200, 0), to: (200, 60))
        walk(walker, from: (200, 60), to: (0, 60))
        walk(walker, from: (0, 60), to: (0, 0))
        walk(walker, from: (0, 0), to: (200, 0))
        XCTAssertEqual(readout(walker), .walked)
    }

    func testWalkingATrailTwiceWhenOnceWasAskedAddsNothing() throws {
        let walker = try walker(route(segment("A", straight), segment("B", [(0, 500), (200, 500)])))
        walk(walker, from: (0, 0), to: (200, 0))
        walk(walker, from: (200, 0), to: (0, 0))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 10)
    }

    func testDisconnectedSectionsAddUpAndTheGapBetweenThemIsFine() throws {
        let walker = try walker(route(segment("A", straight), segment("B", [(500, 0), (700, 0)])))
        walk(walker, from: (0, 0), to: (200, 0))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 10)
        walk(walker, from: (200, 0), to: (500, 0))
        XCTAssertFalse(readout(walker).isOffRoute, "The first section is done, so this is the way to the next")
        walk(walker, from: (500, 0), to: (700, 0))
        XCTAssertEqual(readout(walker), .walked)
    }

    func testTrailsMeetingAtAJunctionAreOneSection() throws {
        // Leaving this half-walked warns, because the other trail is joined to it and still to do.
        let walker = try walker(route(segment("A", straight), segment("B", [(200, 0), (400, 0)])))
        walk(walker, from: (0, 0), to: (200, 0))
        walk(walker, from: (200, 0), to: (200, 100))
        XCTAssertTrue(readout(walker).isOffRoute)
    }

    func testGPSNoiseAlongATrailDoesNotInflateCoverage() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (0, 0), to: (100, 0), wander: 8)
        XCTAssertEqual(walker.follower.leftMeters, 100, accuracy: 15, "Wander doesn't add distance")
        // Back and forth over ground already covered.
        walk(walker, from: (100, 0), to: (70, 0), wander: 8)
        walk(walker, from: (70, 0), to: (100, 0), wander: 8)
        XCTAssertEqual(walker.follower.leftMeters, 100, accuracy: 15)
    }

    func testGPSNoiseIsNotASecondPassOnAWalkTwice() throws {
        let walker = try walker(route(segment("A", straight, traversals: 2)))
        walk(walker, from: (0, 0), to: (200, 0), wander: 8)
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 15, "One pass, however noisy")
    }

    func testStandingStillCountsNothing() throws {
        let walker = try walker(route(segment("A", straight)))
        for index in 0..<60 {
            send(walker, east: 100 + 3 * sin(Double(index)), north: 3 * cos(Double(index) * 1.7), speed: 0)
            walker.clock += 2
        }
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 0.01)
    }

    func testCrossingATrailCountsNothing() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (100, -40), to: (100, 40))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 0.01)
    }

    func testAWalkBesideARoutedTrailOutsideTheCorridorCountsNothing() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (0, 20), to: (200, 20))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 0.01)
    }

    func testAGapInTheSignalIsNotCountedAsWalked() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (0, 0), to: (60, 0))
        walker.clock += 60
        walk(walker, from: (140, 0), to: (200, 0))
        XCTAssertEqual(walker.follower.leftMeters, 80, accuracy: 12, "Nothing joins the 80 m the GPS never saw")
    }

    func testALunchStopOnATrailKeepsThePass() throws {
        let walker = try walker(route(segment("A", straight, traversals: 2)))
        walk(walker, from: (0, 0), to: (100, 0))
        walker.clock += 1800
        walk(walker, from: (100, 0), to: (200, 0))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 12, "Still one traversal")
    }

    func testCuttingTheCornerAtAJunctionStillCountsBothTrails() throws {
        let walker = try walker(route(segment("A", straight), segment("B", [(200, 0), (200, 200)])))
        walk(walker, from: (0, 0), to: (190, 0))
        walk(walker, from: (190, 0), to: (200, 10))
        walk(walker, from: (200, 10), to: (200, 200))
        XCTAssertEqual(readout(walker), .walked)
    }

    func testPassingAJunctionDoesNotCreditTheBranch() throws {
        let walker = try walker(route(segment("A", straight), segment("B", [(200, 0), (400, 0)]), segment("Branch", [(200, 0), (200, 150)])))
        walk(walker, from: (0, 0), to: (400, 0))
        XCTAssertEqual(walker.follower.leftMeters, 150, accuracy: 20, "Only the branch is left")
    }

    func testAHairpinDoesNotCreditTheOtherLeg() throws {
        let walker = try walker(route(segment("A", [(0, 0), (150, 0), (150, 20), (0, 20)])))
        walk(walker, from: (0, 0), to: (150, 0), wander: 4)
        XCTAssertEqual(walker.follower.leftMeters, 170, accuracy: 15, "The leg back and the bend are still to walk")
    }

    func testWeakFixesCountNothing() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (0, 0), to: (200, 0), accuracy: 30)
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 0.01)
    }

    func testAnOldOrFutureOrOutOfOrderFixIsIgnored() throws {
        let walker = try walker(route(segment("A", straight)))
        let old = fix(east: 100, at: 0)
        walker.follower.observe(old, now: old.timestamp.addingTimeInterval(16))
        XCTAssertEqual(walker.follower.leftMeters, 200, accuracy: 0.01)
        walk(walker, from: (0, 0), to: (50, 0))
        let before = walker.follower.leftMeters
        let reordered = fix(east: 150, at: 1)
        walker.follower.observe(reordered, now: start.addingTimeInterval(walker.clock))
        XCTAssertEqual(walker.follower.leftMeters, before, accuracy: 0.01)
    }

    func testARouteWithoutUsableLinesCannotBeFollowed() {
        let empty = SavedRoute.Segment(name: "A", traversals: 1, length_m: 100, geometry: .init(coordinates: [[-92.13, 36.78]]))
        XCTAssertFalse(RouteFollower.canFollow(route(empty)))
        XCTAssertNil(RouteFollower(route: route(empty), at: start))
    }

    func testReadoutWords() {
        XCTAssertEqual(RouteFollower.Readout.left(1609.344).text, "1.00 mi left")
        XCTAssertEqual(RouteFollower.Readout.offRoute(36).text, "Off route · 120 ft")
        XCTAssertEqual(RouteFollower.Readout.offRoute(1609.344).text, "Off route · 1.00 mi")
        XCTAssertEqual(RouteFollower.Readout.walked.text, "Route walked")
    }

    // MARK: Off route

    /// On the route, past the first section of a longer one.
    private func onTheRoute() throws -> Walker {
        let walker = try walker(route(segment("A", [(0, 0), (400, 0)])))
        walk(walker, from: (0, 0), to: (50, 0))
        return walker
    }

    func testRepeatRecordingScatterIsNeverOffRoute() throws {
        let walker = try walker(route(segment("A", [(0, 0), (400, 0)])))
        walk(walker, from: (0, 0), to: (400, 0), wander: 10)
        for bad in 0..<3 {
            walker.clock += 8
            send(walker, east: 200, north: 25 + Double(bad))
        }
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testOneBadFixDoesNotWarn() throws {
        let walker = try onTheRoute()
        walker.clock += 10
        send(walker, east: 50, north: 100)
        XCTAssertEqual(readout(walker), .left(walker.follower.leftMeters))
        walk(walker, from: (53, 0), to: (70, 0))
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testAShortBurstOfBadFixesDoesNotWarn() throws {
        let walker = try onTheRoute()
        for index in 0..<4 {
            walker.clock += 4
            send(walker, east: 50 + Double(index) * 3, north: 60 + Double(index) * 3)
        }
        XCTAssertFalse(readout(walker).isOffRoute, "Under 20 s of evidence")
    }

    func testBadFixesFarApartInTimeDoNotAddUp() throws {
        let walker = try onTheRoute()
        for index in 0..<6 {
            walker.clock += 40
            send(walker, east: 50 + Double(index), north: 60 + Double(index))
        }
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testPoorAccuracyDoesNotWarn() throws {
        let walker = try onTheRoute()
        walk(walker, from: (50, 0), to: (50, 150), accuracy: 40)
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testAccuracyWiderThanTheThresholdIsAllowedFor() throws {
        // With 20 m accuracy, 35 m out isn't beyond the 40 m the fix could explain.
        let walker = try onTheRoute()
        for index in 0..<20 {
            walker.clock += 3
            send(walker, east: 50 + Double(index) * 3, north: 35, accuracy: 20)
        }
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testStandingStillOffTheLineDoesNotWarn() throws {
        let walker = try onTheRoute()
        for index in 0..<30 {
            walker.clock += 3
            send(walker, east: 50 + 2 * sin(Double(index)), north: 40 + 2 * cos(Double(index)), speed: 0)
        }
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testStandingStillWithNoSpeedReadingDoesNotWarn() throws {
        let walker = try onTheRoute()
        for index in 0..<30 {
            walker.clock += 3
            send(walker, east: 50 + 2 * sin(Double(index)), north: 40 + 2 * cos(Double(index)), speed: nil)
        }
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testReallyLeavingWarnsAndGivesTheDistance() throws {
        let walker = try onTheRoute()
        walk(walker, from: (50, 0), to: (50, 45))
        XCTAssertFalse(readout(walker).isOffRoute, "Not yet: a few steps past the line is well inside what GPS can do")
        walk(walker, from: (50, 45), to: (50, 120))
        guard case let .offRoute(meters) = readout(walker) else { return XCTFail("Should be off route") }
        XCTAssertEqual(meters, 120, accuracy: 5)
    }

    func testReallyLeavingWithNoSpeedReadingStillWarns() throws {
        let walker = try onTheRoute()
        walk(walker, from: (50, 0), to: (50, 120), speed: nil)
        XCTAssertTrue(readout(walker).isOffRoute)
    }

    func testWalkingARouteAlongAParallelTrailWarns() throws {
        let walker = try onTheRoute()
        walk(walker, from: (50, 0), to: (50, 40))
        walk(walker, from: (50, 40), to: (150, 40))
        XCTAssertTrue(readout(walker).isOffRoute)
    }

    func testComingBackEndsTheWarningAfterTwoGoodFixes() throws {
        let walker = try onTheRoute()
        walk(walker, from: (50, 0), to: (50, 120))
        XCTAssertTrue(readout(walker).isOffRoute)
        walk(walker, from: (50, 120), to: (50, 20))
        walker.clock += 2
        send(walker, east: 50, north: 5)
        XCTAssertTrue(readout(walker).isOffRoute, "One lucky fix isn't enough")
        walker.clock += 2
        send(walker, east: 52, north: 3)
        XCTAssertFalse(readout(walker).isOffRoute)
    }

    func testAWarningHoldsWhileStandingStillThenGoesWhenNothingIsKnown() throws {
        let walker = try onTheRoute()
        walk(walker, from: (50, 0), to: (50, 120))
        XCTAssertTrue(readout(walker).isOffRoute)
        walker.clock += 60
        XCTAssertTrue(readout(walker).isOffRoute, "Someone stopping to look at the phone still sees it")
        walker.clock += 90
        XCTAssertFalse(readout(walker).isOffRoute, "After two minutes with no good fix, the app doesn't know")
        send(walker, east: 50, north: 123)
        XCTAssertFalse(readout(walker).isOffRoute, "And it needs fresh evidence, not the old warning")
    }

    func testNoWarningBeforeEverReachingTheRoute() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (100, 300), to: (100, 100))
        XCTAssertEqual(readout(walker), .left(200))
    }

    func testAFinishedRouteDoesNotWarn() throws {
        let walker = try walker(route(segment("A", straight)))
        walk(walker, from: (0, 0), to: (200, 0))
        walk(walker, from: (200, 0), to: (200, 200))
        XCTAssertEqual(readout(walker), .walked)
    }

    func testLeavingAHalfWalkedSectionForAnotherWarns() throws {
        let walker = try walker(route(segment("A", straight), segment("B", [(500, 0), (700, 0)])))
        walk(walker, from: (0, 0), to: (100, 0))
        walk(walker, from: (100, 0), to: (100, 150))
        XCTAssertTrue(readout(walker).isOffRoute)
    }

    func testBackgroundGPSStopsOnceTheRouteIsDoneOrLongAbandoned() throws {
        let walker = try walker(route(segment("A", straight)))
        XCTAssertTrue(walker.follower.wantsBackgroundGPS(at: start))
        XCTAssertFalse(walker.follower.wantsBackgroundGPS(at: start.addingTimeInterval(31 * 60)), "Never reached it, and forgotten")
        walk(walker, from: (0, 0), to: (150, 0))
        XCTAssertTrue(walker.follower.wantsBackgroundGPS(at: start.addingTimeInterval(walker.clock)))
        walk(walker, from: (150, 0), to: (200, 0))
        XCTAssertFalse(walker.follower.wantsBackgroundGPS(at: start.addingTimeInterval(walker.clock)), "Done")
    }

    // MARK: The app

    private func folder() -> URL {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: folder) }
        return folder
    }

    private func model(in folder: URL, routes: [SavedRoute]? = nil) -> AppModel {
        let model = AppModel(directory: folder, startClock: false, cloudAPI: FakeCloud())
        if let routes { model.updatePlaces(SharedPlaces(routes: routes)) }
        return model
    }

    private func location(east: Double, north: Double = 0) -> CLLocation {
        CLLocation(coordinate: coordinate(east: east, north: north), altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date())
    }

    func testFollowingDoesNotChangeWhatIsRecorded() throws {
        let path = (0..<12).map { Double($0) * 8 }
        func recordWalk(following: Bool) throws -> Hike {
            let model = self.model(in: folder(), routes: [route(segment("A", straight))])
            if following { model.startFollowing(try XCTUnwrap(model.places.routes.first)) }
            model.start()
            for east in path { model.receive([location(east: east)]); Thread.sleep(forTimeInterval: 0.01) }
            return try XCTUnwrap(model.state.active)
        }
        let plain = try recordWalk(following: false)
        let followed = try recordWalk(following: true)
        XCTAssertEqual(plain.pointCount, followed.pointCount)
        XCTAssertEqual(plain.segments.count, followed.segments.count)
        XCTAssertEqual(plain.distanceMeters, followed.distanceMeters, accuracy: 0.01)
        XCTAssertEqual(plain.segments.flatMap { $0 }.map(\.coordinate), followed.segments.flatMap { $0 }.map(\.coordinate))
    }

    func testFollowingWritesOnlyItsOwnFile() throws {
        let place = folder()
        let model = model(in: place, routes: [route(segment("A", straight))])
        model.sceneChanged(.background)
        let primary = try DiskStore(directory: place).primary
        let library = try Data(contentsOf: primary)
        model.sceneChanged(.active)
        model.startFollowing(try XCTUnwrap(model.places.routes.first))
        for east in stride(from: 0.0, through: 60, by: 8) { model.receive([location(east: east)]); Thread.sleep(forTimeInterval: 0.01) }
        XCTAssertEqual(try Data(contentsOf: primary), library, "The library isn't written for this")
        XCTAssertEqual(model.state, LibraryState())
        XCTAssertTrue(FileManager.default.fileExists(atPath: place.appendingPathComponent("route-following.json").path))
    }

    func testAFollowCarriesOnAfterARelaunch() throws {
        let place = folder()
        let routes = [route(segment("A", straight))]
        let first = model(in: place, routes: routes)
        first.startFollowing(routes[0])
        for east in stride(from: 0.0, through: 80, by: 8) { first.receive([location(east: east)]); Thread.sleep(forTimeInterval: 0.01) }
        first.sceneChanged(.background)
        let left = try XCTUnwrap(first.following).leftMeters
        XCTAssertEqual(left, 120, accuracy: 15)

        let again = model(in: place)
        XCTAssertEqual(try XCTUnwrap(again.following).leftMeters, left, accuracy: 0.01)
        XCTAssertEqual(again.selectedRoute, "r1", "The route is back on the map")
    }

    private func saveFollowing(in place: URL, routes: [SavedRoute]) throws -> URL {
        let first = model(in: place, routes: routes)
        first.startFollowing(routes[0])
        first.sceneChanged(.background)
        return place.appendingPathComponent("route-following.json")
    }

    func testAnUnreadableSavedFollowIsHarmless() throws {
        let place = folder()
        let file = try saveFollowing(in: place, routes: [route(segment("A", straight))])
        try Data("not json".utf8).write(to: file)
        let model = model(in: place)
        XCTAssertNil(model.following)
        XCTAssertNil(model.selectedRoute)
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
        XCTAssertEqual(model.places.routes.map(\.id), ["r1"], "The route itself stays")
    }

    func testAStaleSavedFollowIsDropped() throws {
        let place = folder()
        let file = try saveFollowing(in: place, routes: [route(segment("A", straight))])
        var saved = try JSONDecoder().decode(RouteFollower.Saved.self, from: Data(contentsOf: file))
        saved.updatedAt = Date(timeIntervalSinceNow: -13 * 3600)
        try JSONEncoder().encode(saved).write(to: file)
        XCTAssertNil(model(in: place).following)
    }

    func testASavedFollowForARouteThatChangedOrWentIsDropped() throws {
        let place = folder()
        let file = try saveFollowing(in: place, routes: [route(segment("A", straight))])
        let keep = try Data(contentsOf: file)
        // Edited on the web since.
        let edited = model(in: place, routes: [route(segment("A", straight), segment("B", [(200, 0), (300, 0)]))])
        edited.stopFollowing()
        try keep.write(to: file)
        XCTAssertNil(model(in: place).following, "A different route")
        // Gone from the account.
        let gone = model(in: place, routes: [])
        gone.stopFollowing()
        try keep.write(to: file)
        XCTAssertNil(model(in: place).following)
    }

    func testAFollowFromAnotherVersionsDamagedShapeIsDropped() throws {
        let place = folder()
        let file = try saveFollowing(in: place, routes: [route(segment("A", straight))])
        var saved = try JSONDecoder().decode(RouteFollower.Saved.self, from: Data(contentsOf: file))
        saved.passes = [[1, 1]]
        try JSONEncoder().encode(saved).write(to: file)
        XCTAssertNil(model(in: place).following)
    }

    func testStoppingLeavesTheRouteOnTheMapAndRemovesTheFile() throws {
        let place = folder()
        let routes = [route(segment("A", straight))]
        let model = model(in: place, routes: routes)
        model.startFollowing(routes[0])
        XCTAssertEqual(model.selectedRoute, "r1")
        XCTAssertNotNil(model.followReadout)
        model.stopFollowing()
        XCTAssertNil(model.following)
        XCTAssertEqual(model.selectedRoute, "r1")
        XCTAssertFalse(FileManager.default.fileExists(atPath: place.appendingPathComponent("route-following.json").path))
    }

    func testChangingWhatIsOnTheMapEndsTheFollow() throws {
        let routes = [route(segment("A", straight)), route(segment("B", straight), id: "r2")]
        let model = model(in: folder(), routes: routes)
        model.startFollowing(routes[0])
        model.selectedHike = UUID()
        XCTAssertNil(model.following, "Showing a saved hike takes the route away")
        model.selectedHike = nil
        model.startFollowing(routes[0])
        model.selectedRoute = "r2"
        XCTAssertNil(model.following, "Another route replaces it")
    }

    func testARouteRemovedOnTheWebEndsTheFollowAndAnEditStartsItOver() throws {
        let routes = [route(segment("A", straight))]
        let model = model(in: folder(), routes: routes)
        model.startFollowing(routes[0])
        for east in stride(from: 0.0, through: 60, by: 8) { model.receive([location(east: east)]); Thread.sleep(forTimeInterval: 0.01) }
        XCTAssertLessThan(try XCTUnwrap(model.following).leftMeters, 200)
        let edited = route(segment("A", straight), segment("B", [(200, 0), (300, 0)]))
        model.updatePlaces(SharedPlaces(routes: [edited]))
        XCTAssertEqual(try XCTUnwrap(model.following).leftMeters, 300, accuracy: 0.01, "Starts over on the changed route")
        XCTAssertNotNil(model.notice)
        model.updatePlaces(SharedPlaces(routes: []))
        XCTAssertNil(model.following)
        XCTAssertNil(model.selectedRoute)
    }

    func testFinishingAHikeLeavesTheFollowRunning() throws {
        let routes = [route(segment("A", straight))]
        let model = model(in: folder(), routes: routes)
        model.startFollowing(routes[0])
        model.start()
        XCTAssertTrue(model.finish(name: "Test"))
        XCTAssertNotNil(model.following)
        XCTAssertEqual(model.selectedRoute, "r1")
    }
}
