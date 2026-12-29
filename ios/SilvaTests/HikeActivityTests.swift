import XCTest
@testable import Silva

final class HikeActivityTests: XCTestCase {
    typealias State = HikeActivityAttributes.ContentState
    let start = Date(timeIntervalSince1970: 1_800_000_000)
    var directory: URL!

    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    }
    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: directory) }

    func running(meters: Double = 0, active: TimeInterval = 0) -> Hike {
        Hike(name: "Brook walk", mapRevision: "v0022", startedAt: start, distanceMeters: meters, activeSeconds: active, runningSince: start)
    }

    // MARK: The state built from a hike

    func testRunningHikeCountsFromWhereAClockAtZeroWouldHaveStarted() {
        let state = State(running(meters: 3218.688, active: 100), at: start.addingTimeInterval(20))
        XCTAssertEqual(state.distance, "2.00")
        XCTAssertFalse(state.isPaused)
        // 100 s banked and 20 s running, so the clock read zero 120 s ago.
        XCTAssertEqual(state.clock, .running(from: start.addingTimeInterval(20 - 120)))
    }

    func testCheckpointingDoesNotMoveTheRunningClock() {
        var hike = running(active: 100)
        let before = State(hike, at: start.addingTimeInterval(10))
        hike.checkpoint(at: start.addingTimeInterval(15))
        guard case let .running(from: first) = before.clock, case let .running(from: second) = State(hike, at: start.addingTimeInterval(40)).clock else {
            return XCTFail("Both should be running")
        }
        XCTAssertEqual(first.timeIntervalSince1970, second.timeIntervalSince1970, accuracy: 0.001)
    }

    func testPausedHikeShowsTheStoppedTimeInTheAppsFormat() {
        var hike = running(meters: 1609.344, active: 3723)
        hike.pause(at: start)
        let state = State(hike, at: start.addingTimeInterval(500))
        XCTAssertTrue(state.isPaused)
        XCTAssertEqual(state.distance, "1.00")
        XCTAssertEqual(state.clock, .paused("1:02:03"))
        XCTAssertEqual(state.clock, .paused(HikeFormat.time(hike.activeSeconds)))
    }

    func testStateSurvivesTheEncodingTheSystemPutsItThrough() throws {
        for state in [State(running(meters: 500), at: start), State(pausedHike(), at: start)] {
            XCTAssertEqual(try JSONDecoder().decode(State.self, from: JSONEncoder().encode(state)), state)
        }
    }

    private func pausedHike() -> Hike {
        var hike = running(active: 61)
        hike.pause(at: start)
        return hike
    }

    // MARK: What the lock screen is told, and when

    func testFirstLookAtAHikeStartsTheActivityAndNoHikeEndsIt() {
        var plan = HikeActivityPlan()
        let hike = running()
        XCTAssertEqual(plan.next(for: nil, at: start), .nothing)
        XCTAssertEqual(plan.next(for: hike, at: start), .start(hike.id, State(hike, at: start)))
        XCTAssertEqual(plan.next(for: nil, at: start), .end)
        XCTAssertEqual(plan.next(for: nil, at: start), .nothing)
    }

    func testDistanceWaitsItsTurnAndAnUnchangedOneIsNeverSent() {
        var plan = HikeActivityPlan()
        var hike = running()
        _ = plan.next(for: hike, at: start)
        // The clock ticks by itself, so time passing alone asks for nothing.
        XCTAssertEqual(plan.next(for: hike, at: start.addingTimeInterval(600)), .nothing)
        hike.distanceMeters = 400
        let soon = start.addingTimeInterval(601)
        // It was last sent at the start, 601 s ago, so this one goes.
        guard case .update = plan.next(for: hike, at: soon) else { return XCTFail("A changed distance after the wait is sent") }
        hike.distanceMeters = 800
        XCTAssertEqual(plan.next(for: hike, at: soon.addingTimeInterval(59)), .nothing)
        guard case let .update(state) = plan.next(for: hike, at: soon.addingTimeInterval(60)) else { return XCTFail("The wait is over") }
        XCTAssertEqual(state.distance, HikeFormat.distance(800))
    }

    func testPausingAndResumingDoNotWait() {
        var plan = HikeActivityPlan()
        var hike = running()
        _ = plan.next(for: hike, at: start)
        hike.pause(at: start.addingTimeInterval(1))
        guard case let .update(paused) = plan.next(for: hike, at: start.addingTimeInterval(1)) else { return XCTFail("Pause is shown at once") }
        XCTAssertTrue(paused.isPaused)
        hike.resume(at: start.addingTimeInterval(2))
        guard case let .update(resumed) = plan.next(for: hike, at: start.addingTimeInterval(2)) else { return XCTFail("Resume is shown at once") }
        XCTAssertFalse(resumed.isPaused)
    }

    func testLeavingTheAppSendsAChangedDistanceWithoutWaiting() {
        var plan = HikeActivityPlan()
        var hike = running()
        _ = plan.next(for: hike, at: start)
        XCTAssertEqual(plan.next(for: hike, at: start.addingTimeInterval(1), atOnce: true), .nothing, "Nothing changed")
        hike.distanceMeters = 400
        guard case .update = plan.next(for: hike, at: start.addingTimeInterval(2), atOnce: true) else { return XCTFail("It's about to be on the lock screen") }
    }

    // MARK: Following the hike through the app

    @MainActor func testActivityFollowsAHikeFromStartThroughPauseToFinish() throws {
        let activity = HikeActivityController(live: false)
        let model = AppModel(directory: directory, startClock: false, hikeActivity: activity)
        model.start()
        let id = try XCTUnwrap(model.state.active?.id)
        XCTAssertEqual(activity.plan.hikeID, id)
        XCTAssertEqual(activity.plan.shown?.isPaused, false)
        model.togglePause()
        XCTAssertEqual(activity.plan.shown?.isPaused, true)
        model.togglePause()
        XCTAssertEqual(activity.plan.shown?.isPaused, false)
        XCTAssertTrue(model.finish(name: "Done"))
        XCTAssertNil(activity.plan.hikeID)
        XCTAssertNil(activity.plan.shown)
    }

    @MainActor func testDiscardEndsTheActivity() {
        let activity = HikeActivityController(live: false)
        let model = AppModel(directory: directory, startClock: false, hikeActivity: activity)
        model.start()
        XCTAssertNotNil(activity.plan.hikeID)
        model.discard()
        XCTAssertNil(activity.plan.hikeID)
    }

    @MainActor func testHikeRecoveredAfterACrashIsShownPaused() throws {
        let first = AppModel(directory: directory, startClock: false)
        first.start()
        let id = try XCTUnwrap(first.state.active?.id)
        let activity = HikeActivityController(live: false)
        let reopened = AppModel(directory: directory, startClock: false, hikeActivity: activity)
        XCTAssertEqual(reopened.state.active?.id, id)
        activity.launched(with: reopened.state.active)
        XCTAssertEqual(activity.plan.hikeID, id)
        XCTAssertEqual(activity.plan.shown?.isPaused, true)
    }

    @MainActor func testTheActivityChangesNothingThatIsSaved() throws {
        func record(with activity: HikeActivityController?) throws -> (distance: Double, points: Int, paused: Bool) {
            let folder = directory.appendingPathComponent(UUID().uuidString)
            let model = AppModel(directory: folder, startClock: false, hikeActivity: activity)
            model.start()
            let began = try XCTUnwrap(model.state.active?.startedAt)
            model.receive([Track.moving(began, 1, metersNorth: 0), Track.moving(began, 2, metersNorth: 8)])
            model.togglePause()
            let saved = try DiskStore(directory: folder).load().0.active
            return (try XCTUnwrap(saved?.distanceMeters), try XCTUnwrap(saved?.pointCount), saved?.runningSince == nil)
        }
        let without = try record(with: nil)
        let with = try record(with: HikeActivityController(live: false))
        XCTAssertEqual(without.distance, with.distance, accuracy: 0.0001)
        XCTAssertEqual(without.points, with.points)
        XCTAssertEqual(without.paused, with.paused)
    }
}
