import XCTest
import CoreLocation
@testable import Silva

/// Made-up tracks shared by the recording and storage tests.
enum Track {
    static func moving(_ start: Date, _ seconds: Double, metersNorth: Double, speed: Double? = nil) -> CLLocation {
        let coordinate = CLLocationCoordinate2D(latitude: 36.755 + metersNorth / 111_132, longitude: -92.144)
        return CLLocation(coordinate: coordinate, altitude: 300, horizontalAccuracy: 4.7, verticalAccuracy: 10,
                          course: 0, courseAccuracy: speed == nil ? -1 : 5, speed: speed ?? -1, speedAccuracy: speed == nil ? -1 : 0.5,
                          timestamp: start.addingTimeInterval(seconds))
    }

    /// What the old 6 m/s rule left of a ride: points 16 m and 2 s apart split by short breaks, then a real 58 s stop.
    static func oldRide(_ start: Date) -> Hike {
        let points = (0..<12).map { TrackPoint(moving(start, Double($0) * 2, metersNorth: Double($0) * 16)) }
        var h = Hike(name: "UTV", mapRevision: "v0033", startedAt: start, endedAt: start.addingTimeInterval(200),
                     segments: [Array(points[0..<3]), [points[3]], Array(points[4..<8]), Array(points[8..<12])])
        h.segments.append([TrackPoint(moving(start, 80, metersNorth: 180))])
        h.distanceMeters = 2 * 16 + 3 * 16 + 3 * 16
        h.breakRule = nil
        return h
    }
}

final class RecordingTests: XCTestCase {
    let start = Date(timeIntervalSince1970: 1_800_000_000)
    func hike() -> Hike { Hike(name: "Brook walk", mapRevision: "v0022", startedAt: start, runningSince: start) }
    func fix(_ seconds: Double, _ latitude: Double = 36.755, accuracy: Double = 5) -> CLLocation {
        CLLocation(coordinate: CLLocationCoordinate2D(latitude: latitude, longitude: -92.144), altitude: 300,
                   horizontalAccuracy: accuracy, verticalAccuracy: 10, timestamp: start.addingTimeInterval(seconds))
    }

    func testRecordingMeasuresObservedPointsAndRejectsJitter() {
        var h = hike()
        XCTAssertTrue(h.accept(fix(0), now: start))
        XCTAssertFalse(h.accept(fix(1, 36.755001), now: start.addingTimeInterval(1)))
        XCTAssertTrue(h.accept(fix(5, 36.75505), now: start.addingTimeInterval(5)))
        XCTAssertEqual(h.pointCount, 2)
        XCTAssertEqual(h.distanceMeters, fix(0).distance(from: fix(5, 36.75505)), accuracy: 0.001)
    }

    func testPauseDoesNotJoinAcrossUnrecordedTravel() {
        var h = hike()
        h.accept(fix(0), now: start)
        h.accept(fix(5, 36.75505), now: start.addingTimeInterval(5))
        let distance = h.distanceMeters
        h.pause(at: start.addingTimeInterval(10))
        XCTAssertFalse(h.accept(fix(20, 36.756), now: start.addingTimeInterval(20)))
        h.resume(at: start.addingTimeInterval(100))
        h.accept(fix(105, 36.756), now: start.addingTimeInterval(105))
        XCTAssertEqual(h.segments.count, 2)
        XCTAssertEqual(h.distanceMeters, distance)
        XCTAssertEqual(h.duration(at: start.addingTimeInterval(110)), 20)
    }

    func testPointsKeepAltitudeAndOlderRecordingsStillLoad() throws {
        let measured = TrackPoint(fix(0))
        XCTAssertEqual(measured.altitude, 300)
        XCTAssertEqual(measured.verticalAccuracy, 10)
        let invalid = TrackPoint(CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755, longitude: -92.144), altitude: 300,
                                            horizontalAccuracy: 5, verticalAccuracy: -1, timestamp: start))
        XCTAssertNil(invalid.altitude, "A negative vertical accuracy means the altitude is not valid")
        let encoded = try JSONEncoder().encode(measured)
        XCTAssertEqual(try JSONDecoder().decode(TrackPoint.self, from: encoded), measured)
        var older = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        older["altitude"] = nil; older["verticalAccuracy"] = nil
        let restored = try JSONDecoder().decode(TrackPoint.self, from: JSONSerialization.data(withJSONObject: older))
        XCTAssertNil(restored.altitude)
        XCTAssertEqual(restored.coordinate, measured.coordinate)
    }

    func testSignalGapsAndPoorAccuracyStartDisconnectedSections() {
        var h = hike()
        h.accept(fix(0), now: start)
        h.accept(fix(60, 36.756), now: start.addingTimeInterval(60))
        XCTAssertEqual(h.segments.count, 2)
        XCTAssertEqual(h.distanceMeters, 0)
        XCTAssertFalse(h.accept(fix(62, 36.7561, accuracy: 100), now: start.addingTimeInterval(62)))
        h.accept(fix(65, 36.7562), now: start.addingTimeInterval(65))
        XCTAssertEqual(h.segments.count, 3)
        XCTAssertEqual(h.distanceMeters, 0)
    }

    /// A fix `meters` north of the first point of the hike, with the accuracy the phone reports on a good walk.
    func stopFix(_ seconds: Double, meters: Double, accuracy: Double = 4.7) -> CLLocation {
        CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755 + meters / 111_132, longitude: -92.144), altitude: 300,
                   horizontalAccuracy: accuracy, verticalAccuracy: 10, timestamp: start.addingTimeInterval(seconds))
    }

    /// One hike, gap after gap: does each resume stay in the section?
    func recordedStop(gap: Double = 60, meters: Double, firstAccuracy: Double = 4.7, nextAccuracy: Double = 4.7) -> Hike {
        var h = hike()
        h.accept(stopFix(0, meters: 0), now: start)
        h.accept(stopFix(5, meters: 10, accuracy: firstAccuracy), now: start.addingTimeInterval(5))
        h.accept(stopFix(5 + gap, meters: 10 + meters, accuracy: nextAccuracy), now: start.addingTimeInterval(5 + gap))
        return h
    }

    /// The walk of November 8: 12 stops of 30 to 105 s, each resuming 3 to 4 m away, split it into 13 sections.
    /// Gaps run from 31 s, the first that was split, to 105 s, the longest. Accuracy is 4.7 m, the phone's usual reading on these walks.
    func testNovember8StopsStayInOneSectionWithTheirRealGapsAndDistances() {
        let gaps: [Double] = [31, 33, 38, 42, 47, 52, 58, 64, 71, 80, 92, 105]
        let resumes: [Double] = [3.1, 3.4, 3.9, 3.2, 3.6, 4.0, 3.1, 3.7, 3.3, 3.8, 3.5, 3.1]
        var h = hike()
        var clock = 0.0, north = 0.0, expected = 0.0
        XCTAssertTrue(h.accept(stopFix(clock, meters: north), now: start))
        for (gap, resume) in zip(gaps, resumes) {
            // A little walking, then the stop: nothing arrives, because a still phone sends nothing under the 3 m distance filter.
            clock += 4; north += 5; expected += 5
            XCTAssertTrue(h.accept(stopFix(clock, meters: north), now: start.addingTimeInterval(clock)))
            clock += gap; north += resume; expected += resume
            XCTAssertTrue(h.accept(stopFix(clock, meters: north), now: start.addingTimeInterval(clock)), "Resume after \(gap) s")
        }
        XCTAssertEqual(h.segments.count, 1, "Was 13 under the rule that split at 30 s")
        XCTAssertEqual(h.pointCount, 25)
        XCTAssertEqual(h.distanceMeters, expected, accuracy: 0.5, "The line drawn and the distance added stay the same thing")
    }

    func testAStopWithFixesTooCloseToRecordStillIsOneSection() {
        var h = hike()
        h.accept(stopFix(0, meters: 0), now: start)
        h.accept(stopFix(5, meters: 10), now: start.addingTimeInterval(5))
        XCTAssertFalse(h.accept(stopFix(70, meters: 11), now: start.addingTimeInterval(70)), "Under 3 m is jitter, as it always was")
        XCTAssertEqual(h.pointCount, 2)
        XCTAssertTrue(h.accept(stopFix(90, meters: 14), now: start.addingTimeInterval(90)))
        XCTAssertEqual(h.segments.count, 1)
        XCTAssertEqual(h.distanceMeters, 14, accuracy: 0.5)
    }

    func testALongGapWithRealMovementStillBreaksAndAddsNothing() {
        // Lost signal while walking on: 60 s at the 1.24 m/s of those walks is about 74 m.
        let walked = recordedStop(gap: 60, meters: 74)
        XCTAssertEqual(walked.segments.count, 2)
        XCTAssertEqual(walked.distanceMeters, 10, accuracy: 0.5, "No distance across a gap nobody saw")
        XCTAssertEqual(walked.pointCount, 3)
        // Slow going, the shortest gap that counts, on good fixes: farther than two good fixes could disagree.
        XCTAssertEqual(recordedStop(gap: 31, meters: 16).segments.count, 2)
        XCTAssertEqual(recordedStop(gap: 3600, meters: 200).segments.count, 2, "An hour later, somewhere else")
    }

    func testTheSameSpotAllowsForBothFixesAccuracy() {
        XCTAssertEqual(recordedStop(meters: 9).segments.count, 1, "Two 4.7 m fixes can be 9.4 m apart at the same spot")
        XCTAssertEqual(recordedStop(meters: 10).segments.count, 2)
        XCTAssertEqual(recordedStop(meters: 12, firstAccuracy: 8, nextAccuracy: 6).segments.count, 1, "14 m of error between them")
        XCTAssertEqual(recordedStop(meters: 12, firstAccuracy: 5, nextAccuracy: 5).segments.count, 2, "10 m of error between them")
    }

    func testVeryGoodFixesStillAllowForTheDistanceFilter() {
        XCTAssertEqual(recordedStop(meters: 4, firstAccuracy: 1, nextAccuracy: 1).segments.count, 1, "A still phone has to wander 3 m to report at all")
        XCTAssertEqual(recordedStop(meters: 6, firstAccuracy: 1, nextAccuracy: 1).segments.count, 2)
    }

    func testWeakFixesCanOnlyJoinAShortGapAndNeverAFarOne() {
        // Accepted, but so loose that their error alone would reach 70 m, which is a walk.
        XCTAssertEqual(recordedStop(meters: 60, firstAccuracy: 35, nextAccuracy: 35).segments.count, 2)
        XCTAssertEqual(recordedStop(meters: 16, firstAccuracy: 35, nextAccuracy: 35).segments.count, 2, "Held to 15 m however bad the fixes")
        XCTAssertEqual(recordedStop(meters: 14, firstAccuracy: 35, nextAccuracy: 35).segments.count, 1)
        XCTAssertEqual(recordedStop(meters: 20, firstAccuracy: 25, nextAccuracy: 4.7).segments.count, 2)
    }

    func testARejectedPoorFixDuringAStopStillBreaks() {
        var h = hike()
        h.accept(stopFix(0, meters: 0), now: start)
        h.accept(stopFix(5, meters: 10), now: start.addingTimeInterval(5))
        XCTAssertFalse(h.accept(stopFix(40, meters: 11, accuracy: 100), now: start.addingTimeInterval(40)))
        XCTAssertTrue(h.accept(stopFix(70, meters: 13), now: start.addingTimeInterval(70)))
        XCTAssertEqual(h.segments.count, 2, "Poor fixes break the track, as before")
        XCTAssertEqual(h.distanceMeters, 10, accuracy: 0.5)
    }

    func testAShortGapStillFollowsTheOrdinaryRules() {
        XCTAssertEqual(recordedStop(gap: 30, meters: 60).segments.count, 1, "30 s and under was never a gap")
        XCTAssertEqual(recordedStop(gap: 30, meters: 60).pointCount, 3)
    }

    func testPauseAndResumeAtTheSameSpotStillBreak() {
        var h = hike()
        h.accept(stopFix(0, meters: 0), now: start)
        h.accept(stopFix(5, meters: 10), now: start.addingTimeInterval(5))
        h.pause(at: start.addingTimeInterval(10))
        h.resume(at: start.addingTimeInterval(100))
        XCTAssertTrue(h.accept(stopFix(105, meters: 13), now: start.addingTimeInterval(105)))
        XCTAssertEqual(h.segments.count, 2, "A pause always ends the section, even standing in one place")
        XCTAssertEqual(h.distanceMeters, 10, accuracy: 0.5)
        XCTAssertEqual(h.duration(at: start.addingTimeInterval(105)), 15)
    }

    func testRejectsStaleFutureReorderedAndImpossibleFixes() {
        var h = hike()
        XCTAssertFalse(h.accept(fix(-10), now: start))
        XCTAssertFalse(h.accept(fix(0), now: start.addingTimeInterval(20)))
        XCTAssertFalse(h.accept(fix(20), now: start))
        XCTAssertTrue(h.accept(fix(0), now: start))
        XCTAssertFalse(h.accept(fix(0), now: start))
        XCTAssertFalse(h.accept(fix(1, 36.765), now: start.addingTimeInterval(1)))
        XCTAssertTrue(h.accept(fix(5, 36.75505), now: start.addingTimeInterval(5)))
        XCTAssertEqual(h.distanceMeters, 0)
        XCTAssertEqual(h.segments.count, 2)
    }

    func moving(_ seconds: Double, metersNorth: Double, speed: Double? = nil) -> CLLocation {
        Track.moving(start, seconds, metersNorth: metersNorth, speed: speed)
    }

    /// The November 7 UTV ride: a fix every second at up to 20 mph broke into dashes under the old 6 m/s rule.
    func testVehicleSpeedStaysOneLineWithItsFullDistance() {
        var h = hike()
        for second in 0...20 {
            XCTAssertTrue(h.accept(moving(Double(second), metersNorth: Double(second) * 9, speed: 9), now: start.addingTimeInterval(Double(second))))
        }
        XCTAssertEqual(h.segments.count, 1)
        XCTAssertEqual(h.pointCount, 21)
        XCTAssertEqual(h.distanceMeters, 180, accuracy: 1)
    }

    func testAJumpBeyondAnyVehicleStillBreaks() {
        var h = hike()
        h.accept(moving(0, metersNorth: 0), now: start)
        XCTAssertFalse(h.accept(moving(1, metersNorth: 200), now: start.addingTimeInterval(1)))
        XCTAssertTrue(h.accept(moving(2, metersNorth: 4), now: start.addingTimeInterval(2)))
        XCTAssertEqual(h.segments.count, 2)
        XCTAssertEqual(h.distanceMeters, 0)
    }

    func testMeasuredWalkingSpeedStillCatchesAGlitch() {
        var h = hike()
        h.accept(moving(0, metersNorth: 0, speed: 1.3), now: start)
        h.accept(moving(3, metersNorth: 4, speed: 1.3), now: start.addingTimeInterval(3))
        // 40 m in a second is possible in a vehicle, but not at a measured walking pace.
        XCTAssertFalse(h.accept(moving(4, metersNorth: 44, speed: 1.3), now: start.addingTimeInterval(4)))
        XCTAssertEqual(h.pointCount, 2)
        XCTAssertEqual(TrackPoint(moving(0, metersNorth: 0, speed: 1.3)).speed, 1.3)
        XCTAssertNil(TrackPoint(fix(0)).speed, "No reading is saved as none")
    }

    func oldRide() -> Hike { Track.oldRide(start) }

    func testOldTracksJoinShortBreaksOnceAndKeepRealStops() {
        var h = oldRide()
        h.joinShortBreaks()
        XCTAssertEqual(h.segments.count, 2, "Three 2 s breaks join; the 58 s stop stays")
        XCTAssertEqual(h.segments[0].count, 12)
        XCTAssertEqual(h.distanceMeters, 11 * 16, accuracy: 0.5)
        XCTAssertEqual(h.breakRule, Hike.currentBreakRule)
        let once = h
        h.joinShortBreaks()
        XCTAssertEqual(h, once, "A repaired hike isn't repaired again")
        var current = Hike(name: "New", mapRevision: "v0033", startedAt: start, endedAt: start, segments: oldRide().segments)
        current.joinShortBreaks()
        XCTAssertEqual(current.segments.count, 5, "Hikes recorded under the current rule are left alone")
    }

    func testCheckpointDoesNotDoubleCountDuration() {
        var h = hike()
        h.checkpoint(at: start.addingTimeInterval(10))
        h.checkpoint(at: start.addingTimeInterval(15))
        h.pause(at: start.addingTimeInterval(20))
        XCTAssertEqual(h.duration(at: start.addingTimeInterval(1000)), 20)
        XCTAssertEqual(HikeFormat.time(12 * 3600 + 59 * 60 + 59), "12:59:59")
        XCTAssertEqual(HikeFormat.distance(1609.344), "1.00")
    }
}

final class PersistenceTests: XCTestCase {
    var directory: URL!
    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    }
    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: directory) }

    /// The performance plan's review, December 1: every second the clock redrew every screen, even with nothing on them changing.
    @MainActor func testTheClockMovesEverySecondOnlyWhileSomethingShownCountsSeconds() throws {
        let model = AppModel(directory: directory, startClock: false)
        let start = Date(timeIntervalSince1970: 1_800_000_000)
        func fix(_ seconds: Double) -> CLLocation {
            CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755, longitude: -92.144), altitude: 300,
                       horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: start.addingTimeInterval(seconds))
        }
        model.now = start
        model.tick(start.addingTimeInterval(1))
        XCTAssertEqual(model.now, start, "Idle with no fix, nothing shown counts seconds")
        model.tick(start.addingTimeInterval(60))
        XCTAssertEqual(model.now, start.addingTimeInterval(60), "Once a minute, for the weather's age and the day")

        model.latestFix = fix(60)
        for second in [61.0, 62, 75, 76, 659, 660, 661] {
            model.tick(start.addingTimeInterval(second))
            XCTAssertEqual(model.now, start.addingTimeInterval(second), "Every second while a readout shows the fix's freshness, at \(second) s")
        }
        XCTAssertNil(model.taskFix, "The tick that crosses the longest window shows it")
        model.tick(start.addingTimeInterval(662))
        XCTAssertEqual(model.now, start.addingTimeInterval(661), "Then still again")

        model.latestFix = nil
        model.start()
        let started = model.now
        model.tick(started.addingTimeInterval(1))
        XCTAssertEqual(model.now, started.addingTimeInterval(1), "A recording's time counts every second")
        model.togglePause()
        let paused = model.now
        model.tick(paused.addingTimeInterval(1))
        XCTAssertEqual(model.now, paused, "A paused hike's time stands still")
    }

    @MainActor func testTheSampleMapIsRememberedUntilSomeoneLeavesIt() throws {
        // A connected phone never starts on the first screen, so this needs the same disconnected start as a new install.
        let first = AppModel(directory: directory, startClock: false)
        try XCTSkipIf(first.cloud?.isConnected == true, "This simulator has a saved device token")
        XCTAssertTrue(first.needsFirstScreen)
        first.useSample()
        XCTAssertFalse(first.needsFirstScreen)

        let reopened = AppModel(directory: directory, startClock: false)
        XCTAssertTrue(reopened.usingSample)
        XCTAssertFalse(reopened.needsFirstScreen)
        XCTAssertEqual(reopened.mapPackage, .sample)
        XCTAssertEqual(reopened.revision, "sample")
        XCTAssertNotNil(reopened.mapPackage?.url("layout.json"))

        reopened.leaveSample()
        let after = AppModel(directory: directory, startClock: false)
        XCTAssertFalse(after.usingSample)
        XCTAssertTrue(after.needsFirstScreen)
    }

    func testAtomicRoundTripAndPreviousSaveRecovery() throws {
        let disk = try DiskStore(directory: directory)
        var value = LibraryState()
        value.waypoints.append(Waypoint(name: "Fallen birch", coordinate: Coordinate(latitude: 36.755, longitude: -92.144), createdAt: Date()))
        try disk.save(value)
        XCTAssertEqual(try disk.load().0, value)
        let first = value
        value.waypoints[0].name = "Near Spring Crossing"
        try disk.save(value)
        try Data("broken".utf8).write(to: disk.primary)
        let loaded = try disk.load()
        XCTAssertEqual(loaded.0, first)
        XCTAssertTrue(loaded.recoveredBackup)
        XCTAssertTrue(try FileManager.default.contentsOfDirectory(atPath: directory.path).contains { $0.hasPrefix("unreadable-") })
        try disk.save(loaded.0)
        XCTAssertEqual(try disk.load().0, first)
    }

    /// The November 10 audit: one unreadable finished hike locked the whole library, Record included.
    @MainActor func testAnUnreadableHikeIsSetAsideAndTheRestOpen() throws {
        let date = Date()
        let point = TrackPoint(CLLocation(latitude: 36.755, longitude: -92.144))
        let hikes = ["Kept", "Damaged", "Also kept"].map { Hike(name: $0, mapRevision: "v0022", startedAt: date, endedAt: date, segments: [[point]]) }
        let pin = Waypoint(name: "Fallen birch", coordinate: Coordinate(latitude: 36.755, longitude: -92.144), createdAt: date)
        let disk = try DiskStore(directory: directory)
        try disk.save(LibraryState(hikes: hikes, waypoints: [pin]))
        let damaged = directory.appendingPathComponent("hikes/\(hikes[1].id.uuidString).json")
        try Data("{\"half a hike".utf8).write(to: damaged)

        let model = AppModel(directory: directory, startClock: false)
        XCTAssertNil(model.storageIssue, "Record still works")
        XCTAssertEqual(model.state.hikes.map(\.name), ["Kept", "Also kept"])
        XCTAssertEqual(model.state.waypoints.map(\.name), ["Fallen birch"])
        XCTAssertEqual(model.notice, "One saved hike couldn’t be opened, so it was set aside. Everything else is here.")
        let kept = try FileManager.default.contentsOfDirectory(atPath: directory.path).filter { $0.hasPrefix("unreadable-hike-\(hikes[1].id.uuidString)") }
        XCTAssertEqual(kept.count, 1, "Its file is kept where pruning can't reach it")
        XCTAssertEqual(try Data(contentsOf: directory.appendingPathComponent(kept[0])), Data("{\"half a hike".utf8))
        XCTAssertTrue(model.addWaypoint(name: "After", coordinate: Coordinate(latitude: 36.755, longitude: -92.144), accuracy: 5))
        XCTAssertEqual(try DiskStore(directory: directory).load().0.hikes.map(\.name), ["Kept", "Also kept"])
    }

    func testNoHikeReadableIsNotOneDamagedFileAndChangesNothing() throws {
        let date = Date()
        let hikes = ["One", "Two"].map { Hike(name: $0, mapRevision: "v0022", startedAt: date, endedAt: date) }
        let disk = try DiskStore(directory: directory)
        try disk.save(LibraryState(hikes: hikes))
        try disk.save(LibraryState(hikes: hikes))
        for hike in hikes { try Data("later format".utf8).write(to: directory.appendingPathComponent("hikes/\(hike.id.uuidString).json")) }
        let index = try Data(contentsOf: disk.primary)
        XCTAssertThrowsError(try disk.load())
        XCTAssertEqual(try Data(contentsOf: disk.primary), index)
        XCTAssertFalse(try FileManager.default.contentsOfDirectory(atPath: directory.path).contains { $0.hasPrefix("unreadable-hike-") })
    }

    func testCorruptDataWithoutBackupIsNotOverwritten() throws {
        let disk = try DiskStore(directory: directory)
        let damaged = Data("do not replace".utf8)
        try damaged.write(to: disk.primary)
        XCTAssertThrowsError(try disk.load())
        XCTAssertEqual(try Data(contentsOf: disk.primary), damaged)
    }

    func testInvalidCoordinatesAreRejectedBeforeWriting() throws {
        let disk = try DiskStore(directory: directory)
        var value = LibraryState()
        value.waypoints.append(Waypoint(name: "Invalid", coordinate: Coordinate(latitude: 200, longitude: -92), createdAt: Date()))
        XCTAssertThrowsError(try disk.save(value))
        XCTAssertFalse(FileManager.default.fileExists(atPath: disk.primary.path))
    }

    @MainActor func testInterruptedHikeRecoversPausedAndKeepsCheckpointedTime() throws {
        let disk = try DiskStore(directory: directory)
        let time = Date().addingTimeInterval(-3600)
        let h = Hike(name: "Unfinished walk", mapRevision: "v0022", startedAt: time,
                     activeSeconds: 32, runningSince: time)
        try disk.save(LibraryState(active: h))
        let model = AppModel(directory: directory, startClock: false)
        XCTAssertNotNil(model.state.active)
        XCTAssertFalse(model.recording)
        XCTAssertEqual(model.state.active?.activeSeconds, 32)
        XCTAssertTrue(model.state.active?.needsNewSegment == true)
        XCTAssertEqual(model.notice, "Recovered hike is paused.")
    }

    /// A hike that was recording when the app was cut off, last saved during a stop, with nothing marking the section as ended.
    @MainActor private func interruptedDuringAStop() throws -> (model: AppModel, last: TrackPoint) {
        let begin = Date().addingTimeInterval(-600)
        let last = TrackPoint(CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755, longitude: -92.144), altitude: 300,
                                         horizontalAccuracy: 4.7, verticalAccuracy: 10, timestamp: begin.addingTimeInterval(300)))
        var h = Hike(name: "Unfinished walk", mapRevision: "v0037", startedAt: begin, activeSeconds: 300, runningSince: begin.addingTimeInterval(300))
        h.segments = [[last]]
        h.distanceMeters = 0
        h.needsNewSegment = false
        try DiskStore(directory: directory).save(LibraryState(active: h))
        return (AppModel(directory: directory, startClock: false), last)
    }

    private func nearby(_ point: TrackPoint, meters: Double, at date: Date = Date()) -> CLLocation {
        CLLocation(coordinate: CLLocationCoordinate2D(latitude: point.coordinate.latitude + meters / 111_132, longitude: point.coordinate.longitude),
                   altitude: 300, horizontalAccuracy: 4.7, verticalAccuracy: 10, timestamp: date)
    }

    @MainActor func testResumingARecoveredHikeNeverJoinsTheStretchTheAppWasGone() throws {
        let (model, last) = try interruptedDuringAStop()
        XCTAssertFalse(model.recording, "It reopens paused")
        XCTAssertEqual(model.state.active?.needsNewSegment, true)
        model.togglePause()
        XCTAssertTrue(model.recording)
        model.receive([nearby(last, meters: 3.5)])
        let saved = try DiskStore(directory: directory).load().0.active
        XCTAssertEqual(saved?.segments.count, 2, "Unknown time passed, however close the next point lands")
        XCTAssertEqual(saved?.pointCount, 2)
        XCTAssertEqual(saved?.distanceMeters, 0)
    }

    /// The other half of recovery: the launch repair is for hikes from before November 7, and has to leave a new one exactly as recorded.
    @MainActor func testTheLaunchRepairNeverRewritesAHikeRecordedUnderTheStopRule() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        let begin = try XCTUnwrap(model.state.active?.startedAt)
        let at = { (seconds: Double) in begin.addingTimeInterval(seconds) }
        // Hike.accept takes the time as given, so the track can be laid down without waiting for a real stop.
        var h = try XCTUnwrap(model.state.active)
        let point = { (seconds: Double, meters: Double) in
            CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755 + meters / 111_132, longitude: -92.144), altitude: 300,
                       horizontalAccuracy: 4.7, verticalAccuracy: 10, timestamp: at(seconds))
        }
        h.accept(point(1, 0), now: at(1))
        h.accept(point(5, 10), now: at(5))
        h.accept(point(65, 13), now: at(65))
        h.accept(point(130, 113), now: at(130))
        XCTAssertEqual(h.segments.count, 2, "The stop stays in the line, the far gap doesn't")
        XCTAssertEqual(h.breakRule, Hike.currentBreakRule, "Recorded knowing which rule split it, so the repair's nil check passes it by")
        try DiskStore(directory: directory).save(LibraryState(active: h))

        let saved = AppModel(directory: directory, startClock: false)
        saved.togglePause()
        XCTAssertTrue(saved.finish(name: "Recorded under the stop rule"))
        let id = try XCTUnwrap(saved.state.hikes.first?.id)
        let file = directory.appendingPathComponent("hikes/\(id.uuidString).json")
        let before = try Data(contentsOf: file)
        let segments = try XCTUnwrap(saved.state.hikes.first?.segments)

        let relaunched = AppModel(directory: directory, startClock: false)
        XCTAssertEqual(relaunched.state.hikes.first?.segments, segments)
        XCTAssertEqual(try Data(contentsOf: file), before, "Not one byte rewritten")
    }

    @MainActor func testSaveFailureDoesNotClaimWaypointWasSaved() throws {
        let model = AppModel(directory: directory, startClock: false)
        // Replace the test-only storage directory with a file to force I/O failure.
        try FileManager.default.removeItem(at: directory)
        try Data("blocked".utf8).write(to: directory)
        XCTAssertFalse(model.addWaypoint(name: "Birch", coordinate: Coordinate(latitude: 36.75, longitude: -92.14), accuracy: nil))
        XCTAssertTrue(model.state.waypoints.isEmpty)
        XCTAssertNotNil(model.storageIssue)
    }

    func testBundledMapIsLocalAndMatchesReviewedSelection() throws {
        let package = try HomeMap.package()
        let revision = try String(contentsOf: package.folder.appendingPathComponent("revision.txt"), encoding: .utf8)
        let selected = revision.trimmingCharacters(in: .whitespacesAndNewlines)
        XCTAssertNotNil(selected.range(of: #"^v\d{4}$"#, options: .regularExpression))
        // scripts/test_ios_map_style.py checks this revision against the reviewed selection.
        XCTAssertNotNil(package.url("style-light.json"), "The files the phone reads")
    }

    @MainActor func testDeniedLocationDoesNotStartEmptyRecording() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.gps.authorization = .denied
        model.start()
        XCTAssertNil(model.state.active)
        XCTAssertEqual(model.notice, "Enable location access in Help to record.")
    }

    @MainActor func testRecordingPausesOnStorageFailureAndCanRetryWithoutLosingPoints() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        XCTAssertTrue(model.recording)
        try FileManager.default.removeItem(at: directory)
        try Data("blocked".utf8).write(to: directory)
        let fix = CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755, longitude: -92.144),
                             altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date())
        model.receive([fix])
        // The checkpoint is written off the main actor, so its failure arrives a moment later.
        model.waitForSaves()
        XCTAssertFalse(model.recording)
        XCTAssertEqual(model.state.active?.pointCount, 1)
        XCTAssertNotNil(model.storageIssue)
        try FileManager.default.removeItem(at: directory)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        model.retrySave()
        XCTAssertNil(model.storageIssue)
        let recovered = try DiskStore(directory: directory).load().0
        XCTAssertEqual(recovered.active?.pointCount, 1)
        XCTAssertFalse(recovered.active?.isRecording ?? true)
    }

    /// The active hike as last written, read straight from the file without waiting for the writer.
    private func activeOnDisk() throws -> Hike? {
        struct Saved: Decodable { let active: Hike? }
        return try JSONDecoder().decode(Saved.self, from: Data(contentsOf: try DiskStore(directory: directory).primary)).active
    }

    private func freshFix(metersNorth: Double = 0, after seconds: Double = 0) -> CLLocation {
        CLLocation(coordinate: CLLocationCoordinate2D(latitude: 36.755 + metersNorth / 111_132, longitude: -92.144),
                   altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date().addingTimeInterval(seconds))
    }

    /// December 2: a checkpoint on a 10,000-point hike took 46 ms on the main actor, every few meters walking.
    @MainActor func testACheckpointNeverWaitsForTheDiskAndAReadWaitsForIt() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        let held = DispatchSemaphore(value: 0)
        DiskStore.writer.async { held.wait() }
        model.receive([freshFix()])
        XCTAssertEqual(model.state.active?.pointCount, 1)
        XCTAssertEqual(try activeOnDisk()?.pointCount, 0, "The fix was taken while the disk was busy")
        held.signal()
        XCTAssertEqual(try DiskStore(directory: directory).load().0.active?.pointCount, 1, "A read waits for the write")
    }

    @MainActor func testASaveWaitsForACheckpointStillBeingWrittenSoItIsNeverOverwritten() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        let held = DispatchSemaphore(value: 0)
        DiskStore.writer.async { held.wait() }
        model.receive([freshFix()])
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.2) { held.signal() }
        XCTAssertTrue(model.finish(name: "Brook walk"))
        let saved = try DiskStore(directory: directory).load().0
        XCTAssertNil(saved.active, "The older checkpoint didn't land after Finish")
        XCTAssertEqual(saved.hikes.map(\.pointCount), [1])
    }

    @MainActor func testLeavingTheAppWaitsForTheLastCheckpoint() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        let held = DispatchSemaphore(value: 0)
        DiskStore.writer.async { held.wait() }
        model.receive([freshFix()])
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.2) { held.signal() }
        model.sceneChanged(.background)
        XCTAssertEqual(try activeOnDisk()?.pointCount, 1, "Written before the app can be suspended")
    }

    /// A failed checkpoint that a later one has overtaken doesn't pause the hike: the later one saved the same points and more.
    @MainActor func testAFailedCheckpointOvertakenByAGoodOneDoesNotPause() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        let held = DispatchSemaphore(value: 0)
        let directory = self.directory!
        DiskStore.writer.async {
            held.wait()
            try? FileManager.default.removeItem(at: directory)
            try? Data("blocked".utf8).write(to: directory)
        }
        model.receive([freshFix()])
        DiskStore.writer.async {
            try? FileManager.default.removeItem(at: directory)
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        model.receive([freshFix(metersNorth: 10, after: 1)])
        held.signal()
        model.waitForSaves()
        XCTAssertTrue(model.recording)
        XCTAssertNil(model.storageIssue)
        XCTAssertEqual(try DiskStore(directory: directory).load().0.active?.pointCount, 2)
    }

    func testCompletedTracksAreNotRewrittenForEveryCheckpoint() throws {
        let disk = try DiskStore(directory: directory)
        let date = Date()
        let point = TrackPoint(CLLocation(latitude: 36.755, longitude: -92.144))
        let hike = Hike(name: "Saved walk", mapRevision: "v0022", startedAt: date, endedAt: date, segments: [[point]])
        var value = LibraryState(hikes: [hike])
        try disk.save(value)
        let file = directory.appendingPathComponent("hikes/\(hike.id.uuidString).json")
        let before = try Data(contentsOf: file)
        let attributes = try FileManager.default.attributesOfItem(atPath: file.path)
        value.active = Hike(name: "Next walk", mapRevision: "v0022", startedAt: date, runningSince: date)
        try disk.save(value)
        XCTAssertEqual(try Data(contentsOf: file), before)
        XCTAssertEqual(try FileManager.default.attributesOfItem(atPath: file.path)[.modificationDate] as? Date, attributes[.modificationDate] as? Date)
        XCTAssertEqual(try disk.load().0, value)
        XCTAssertFalse(String(data: try Data(contentsOf: disk.primary), encoding: .utf8)!.contains("Saved walk"))
    }

    @MainActor func testRenamingAHikeSurvivesRelaunchWithoutChangingItsTrack() throws {
        let date = Date()
        let point = TrackPoint(CLLocation(latitude: 36.755, longitude: -92.144))
        let hike = Hike(name: "Saved walk", mapRevision: "v0022", startedAt: date, endedAt: date, segments: [[point]])
        try DiskStore(directory: directory).save(LibraryState(hikes: [hike]))
        let model = AppModel(directory: directory, startClock: false)
        XCTAssertTrue(model.renameHike(hike.id, to: "  Brook loop  "))
        let reloaded = try DiskStore(directory: directory).load().0.hikes[0]
        XCTAssertEqual(reloaded.name, "Brook loop")
        XCTAssertEqual(reloaded.segments, hike.segments)
    }

    @MainActor func testDeletedHikeAndWaypointCanBeRestoredInPlace() throws {
        let date = Date()
        let hikes = ["One", "Two"].map { Hike(name: $0, mapRevision: "v0022", startedAt: date, endedAt: date) }
        let pin = Waypoint(name: "Fallen birch", coordinate: Coordinate(latitude: 36.755, longitude: -92.144), createdAt: date)
        try DiskStore(directory: directory).save(LibraryState(hikes: hikes, waypoints: [pin]))
        let model = AppModel(directory: directory, startClock: false)
        model.selectedHike = hikes[0].id
        XCTAssertTrue(model.deleteHike(hikes[0].id))
        XCTAssertNil(model.selectedHike)
        XCTAssertEqual(try DiskStore(directory: directory).load().0.hikes.map(\.name), ["Two"])
        XCTAssertTrue(model.undoDeletion())
        XCTAssertEqual(try DiskStore(directory: directory).load().0.hikes.map(\.name), ["One", "Two"])
        XCTAssertNil(model.undoableDeletion)
        XCTAssertTrue(model.deleteWaypoint(pin.id))
        XCTAssertTrue(model.state.waypoints.isEmpty)
        XCTAssertTrue(model.undoDeletion())
        XCTAssertEqual(model.state.waypoints, [pin])
    }

    @MainActor func testPhotoWaypointSavesItsPhotoAndADescriptionLongerThanAHikeName() throws {
        let model = AppModel(directory: directory, startClock: false)
        let text = String(repeating: "birch ", count: 60)
        XCTAssertTrue(model.addWaypoint(name: text, coordinate: Coordinate(latitude: 36.755, longitude: -92.144), accuracy: 5, photo: Data([1, 2, 3])))
        let saved = try DiskStore(directory: directory).load().0.waypoints[0]
        XCTAssertEqual(saved.name.count, Waypoint.maxNameLength)
        XCTAssertEqual(saved.hasPhoto, true)
        XCTAssertEqual(try Data(contentsOf: XCTUnwrap(model.photoURL(for: saved))), Data([1, 2, 3]))
    }

    @MainActor func testAPhotoSavedWithoutADescriptionIsNamedFromThePhoto() async throws {
        let model = AppModel(directory: directory, startClock: false)
        model.photoNamer = FixedPhotoNamer(name: "Fallen birch")
        let spot = Coordinate(latitude: 36.755, longitude: -92.144)
        XCTAssertTrue(model.addWaypoint(name: "  ", coordinate: spot, accuracy: 5, photo: Data([1, 2, 3])))
        XCTAssertEqual(model.state.waypoints[0].name, "Waypoint 1", "Saving doesn't wait for the guess")
        await model.photoNaming?.value
        XCTAssertEqual(try DiskStore(directory: directory).load().0.waypoints[0].name, "Fallen birch")
    }

    @MainActor func testAGuessNeverReplacesANameSomeoneGave() async throws {
        let model = AppModel(directory: directory, startClock: false)
        model.photoNamer = FixedPhotoNamer(name: "Fallen birch")
        let spot = Coordinate(latitude: 36.755, longitude: -92.144)
        XCTAssertTrue(model.addWaypoint(name: "Old wall", coordinate: spot, accuracy: 5, photo: Data([1, 2, 3])))
        XCTAssertNil(model.photoNaming, "A described photo isn't guessed at")
        XCTAssertTrue(model.addWaypoint(name: "", coordinate: spot, accuracy: 5, photo: Data([4, 5, 6])))
        let id = model.state.waypoints[1].id
        XCTAssertTrue(model.renameWaypoint(id, to: "Big pine"), "Renamed before the guess arrives")
        await model.photoNaming?.value
        XCTAssertEqual(try DiskStore(directory: directory).load().0.waypoints.map(\.name), ["Old wall", "Big pine"])
    }

    @MainActor func testWithoutAppleIntelligenceAnUnnamedPhotoKeepsItsNumber() throws {
        struct Unavailable: PhotoNaming {
            var isAvailable: Bool { false }
            func guess(_ photo: URL) async -> String? { "Should not be asked" }
        }
        let model = AppModel(directory: directory, startClock: false)
        model.photoNamer = Unavailable()
        XCTAssertTrue(model.addWaypoint(name: "", coordinate: Coordinate(latitude: 36.755, longitude: -92.144), accuracy: 5, photo: Data([1])))
        XCTAssertNil(model.photoNaming)
        XCTAssertEqual(model.state.waypoints[0].name, "Waypoint 1")
    }

    func testAModelsAnswerIsCutToAPlainName() {
        XCTAssertEqual(PhotoName.clean("\"chaga on birch.\"\nIt grows on birch trees."), "Chaga on birch")
        XCTAssertEqual(PhotoName.clean("  **Stone wall**  "), "Stone wall")
        XCTAssertNil(PhotoName.clean(" . "))
        XCTAssertNil(PhotoName.clean(String(repeating: "word ", count: 20)), "A paragraph isn't a name")
    }

    @MainActor func testPhotoSaveFailureDoesNotClaimWaypointWasSaved() throws {
        let model = AppModel(directory: directory, startClock: false)
        try "in the way".write(to: directory.appendingPathComponent("photos"), atomically: true, encoding: .utf8)
        XCTAssertFalse(model.addWaypoint(name: "Birch", coordinate: Coordinate(latitude: 36.75, longitude: -92.14), accuracy: 5, photo: Data([1])))
        XCTAssertTrue(model.state.waypoints.isEmpty)
        XCTAssertNotNil(model.storageIssue)
    }

    func testDeletedPhotoIsPrunedOnlyOnceNothingRefersToIt() throws {
        let disk = try DiskStore(directory: directory)
        let pin = Waypoint(name: "Gone soon", coordinate: Coordinate(latitude: 36.75, longitude: -92.14), createdAt: Date(), hasPhoto: true)
        try disk.savePhoto(Data([1]), for: pin.id)
        try disk.save(LibraryState(waypoints: [pin]))
        disk.pruneDeletedPhotos()
        XCTAssertTrue(FileManager.default.fileExists(atPath: disk.photoURL(pin.id).path))
        try disk.save(LibraryState())
        disk.pruneDeletedPhotos()
        XCTAssertTrue(FileManager.default.fileExists(atPath: disk.photoURL(pin.id).path), "The previous index can still restore it")
        try disk.save(LibraryState())
        disk.pruneDeletedPhotos()
        XCTAssertFalse(FileManager.default.fileExists(atPath: disk.photoURL(pin.id).path))
    }

    @MainActor func testOldHikesAreRepairedAtLaunchAndSaved() throws {
        let old = Track.oldRide(Date(timeIntervalSince1970: 1_800_000_000))
        try DiskStore(directory: directory).save(LibraryState(hikes: [old]))
        let file = directory.appendingPathComponent("hikes/\(old.id.uuidString).json")
        XCTAssertFalse(String(data: try Data(contentsOf: file), encoding: .utf8)!.contains("breakRule"), "Files from before have no rule")
        XCTAssertNil(try DiskStore(directory: directory).load().0.hikes[0].breakRule)
        let model = AppModel(directory: directory, startClock: false)
        XCTAssertEqual(model.state.hikes[0].segments.count, 2)
        let saved = try DiskStore(directory: directory).load().0.hikes[0]
        XCTAssertEqual(saved, model.state.hikes[0])
        XCTAssertEqual(saved.breakRule, Hike.currentBreakRule)
    }

    @MainActor func testSavingAHikeReturnsToTheIdleMap() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        XCTAssertTrue(model.finish(name: "Ruck"))
        XCTAssertNil(model.selectedHike)
        XCTAssertNil(model.displayedHike)
        XCTAssertEqual(model.state.hikes.map(\.name), ["Ruck"])
        XCTAssertEqual(model.state.hikes[0].breakRule, Hike.currentBreakRule)
    }

    @MainActor func testFinishingKeepsTheChosenActivityAndNamesItByDefault() throws {
        let model = AppModel(directory: directory, startClock: false)
        model.start()
        let start = try XCTUnwrap(model.state.active?.startedAt)
        XCTAssertTrue(model.finish(name: "  ", activity: .drive))
        let reloaded = try DiskStore(directory: directory).load().0.hikes[0]
        XCTAssertEqual(reloaded.activity, .drive)
        XCTAssertEqual(reloaded.name, HikeFormat.defaultName(at: start, activity: .drive))
        XCTAssertTrue(reloaded.name.hasPrefix("Drive, "))
    }

    @MainActor func testChangingTheActivityRenamesOnlyAnUntouchedName() throws {
        let date = Date()
        let untouched = Hike(name: HikeFormat.defaultName(at: date), mapRevision: "v0022", startedAt: date, endedAt: date)
        let named = Hike(name: "Brook loop", mapRevision: "v0022", startedAt: date, endedAt: date)
        try DiskStore(directory: directory).save(LibraryState(hikes: [untouched, named]))
        let model = AppModel(directory: directory, startClock: false)
        XCTAssertEqual(model.state.hikes.map(\.kind), [.hike, .hike], "Hikes saved before the choice read as hikes")
        XCTAssertTrue(model.setActivity(untouched.id, to: .ruck))
        XCTAssertTrue(model.setActivity(named.id, to: .run))
        let reloaded = try DiskStore(directory: directory).load().0.hikes
        XCTAssertEqual(reloaded.map(\.activity), [.ruck, .run])
        XCTAssertEqual(reloaded.map(\.name), [HikeFormat.defaultName(at: date, activity: .ruck), "Brook loop"])
    }

    func testAKindFromALaterVersionReadsAsAHike() throws {
        let date = Date()
        var hike = Hike(name: "Later", mapRevision: "v0022", startedAt: date, endedAt: date)
        hike.activity = .walk
        var object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(hike)) as? [String: Any])
        XCTAssertEqual(object["activity"] as? String, "walk")
        object["activity"] = "paddle"
        let restored = try JSONDecoder().decode(Hike.self, from: JSONSerialization.data(withJSONObject: object))
        XCTAssertEqual(restored.kind, .hike)
        object["activity"] = nil
        XCTAssertNil(try JSONDecoder().decode(Hike.self, from: JSONSerialization.data(withJSONObject: object)).activity)
    }

    func testWaypointsSavedBeforePhotosStillLoad() throws {
        let json = #"{"schemaVersion":2,"hikeIDs":[],"waypoints":[{"id":"00000000-0000-4000-8000-ABCDEF003301","name":"Old","coordinate":{"latitude":36.75,"longitude":-92.14},"createdAt":0}]}"#
        let disk = try DiskStore(directory: directory)
        try Data(json.utf8).write(to: disk.primary)
        XCTAssertNil(try disk.load().0.waypoints[0].hasPhoto)
    }

    func testDeletedHikeFileIsPrunedOnlyOnceNothingRefersToIt() throws {
        let disk = try DiskStore(directory: directory)
        let date = Date()
        let hike = Hike(name: "Gone soon", mapRevision: "v0022", startedAt: date, endedAt: date)
        let file = directory.appendingPathComponent("hikes/\(hike.id.uuidString).json")
        try disk.save(LibraryState(hikes: [hike]))
        try disk.save(LibraryState())
        disk.pruneDeletedHikes()
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.path), "The previous index can still restore it")
        XCTAssertEqual(try disk.decode(Data(contentsOf: disk.backup)).0.hikes.map(\.id), [hike.id])
        try disk.save(LibraryState())
        disk.pruneDeletedHikes()
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
    }

    func testNothingIsPrunedWhileTheIndexIsUnreadable() throws {
        let disk = try DiskStore(directory: directory)
        let date = Date()
        let hike = Hike(name: "Kept", mapRevision: "v0022", startedAt: date, endedAt: date)
        let pin = Waypoint(name: "Kept", coordinate: Coordinate(latitude: 36.75, longitude: -92.14), createdAt: date, hasPhoto: true)
        try disk.savePhoto(Data([1]), for: pin.id)
        try disk.save(LibraryState(hikes: [hike], waypoints: [pin]))
        try disk.save(LibraryState())
        try disk.save(LibraryState())
        try Data("not an index".utf8).write(to: disk.primary)
        disk.pruneDeletedHikes()
        disk.pruneDeletedPhotos()
        XCTAssertTrue(FileManager.default.fileExists(atPath: directory.appendingPathComponent("hikes/\(hike.id.uuidString).json").path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: disk.photoURL(pin.id).path))
    }
}
