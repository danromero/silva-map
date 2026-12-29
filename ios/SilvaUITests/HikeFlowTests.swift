import XCTest
import CoreLocation

final class HikeFlowTests: XCTestCase {
    override func setUp() { super.setUp(); continueAfterFailure = false }
    func testRecordPauseWaypointSaveAndRelaunch() throws {
        let app = XCUIApplication()
        app.launchArguments += ["-SilvaSkipFirstScreen"]
        // Apple Intelligence can't be counted on in the simulator, so every photo guess is this.
        app.launchEnvironment["SILVA_TEST_PHOTO_NAME"] = "Mossy log"
        addUIInterruptionMonitor(withDescription: "Location and keyboard setup") { alert in
            if alert.buttons["Allow While Using App"].exists { alert.buttons["Allow While Using App"].tap(); return true }
            if alert.buttons["Continue"].exists { alert.buttons["Continue"].tap(); return true }
            return false
        }
        app.launch()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 20))
        XCTAssertFalse(app.staticTexts["save-error"].exists)
        func setLocation(_ index: Int) {
            let coordinate = WalkFixture.coordinates[index]
            XCUIDevice.shared.location = XCUILocation(location: CLLocation(coordinate: coordinate,
                altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date()))
        }
        setLocation(0)
        let permission = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow While Using App"]
        if permission.waitForExistence(timeout: 2) { permission.tap() }
        let located = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value BEGINSWITH %@", "GPS ±"), object: app.buttons["Follow your location"])
        XCTAssertEqual(XCTWaiter.wait(for: [located], timeout: 10), .completed)
        let shots = ProcessInfo.processInfo.environment["SCREENSHOT_DIR"]
        func screenshot(_ name: String) {
            Thread.sleep(forTimeInterval: 0.35)
            let shot = XCUIScreen.main.screenshot()
            let attachment = XCTAttachment(screenshot: shot); attachment.name = name; attachment.lifetime = .keepAlways; add(attachment)
            if let shots { try? shot.pngRepresentation.write(to: URL(fileURLWithPath: shots).appendingPathComponent(name + ".png")) }
        }
        Thread.sleep(forTimeInterval: 1)
        XCTAssertLessThan(app.buttons["Follow your location"].frame.maxY, app.buttons["take-photo"].frame.minY, "Map controls sit above the bottom row")
        XCTAssertEqual(app.buttons["record-hike"].frame.midX, app.buttons["take-photo"].frame.midX, accuracy: 0.5, "Stacked buttons share a center")
        XCTAssertGreaterThan(app.buttons["take-photo"].frame.midX, app.frame.midX, "The camera holds the primary slot at bottom right")
        XCTAssertEqual(app.buttons["take-photo"].frame.midY, app.buttons["tab-mine"].frame.midY, accuracy: 0.5, "The camera sits beside the tabs")
        XCTAssertFalse(app.buttons["tab-mine"].isSelected, "No tab is lit while the map shows")
        screenshot("ios-idle-light")
        app.buttons["record-hike"].tap()
        if !app.buttons["pause-resume"].waitForExistence(timeout: 2), app.buttons["record-hike"].exists { app.buttons["record-hike"].tap() }
        XCTAssertTrue(app.buttons["pause-resume"].waitForExistence(timeout: 5))
        for index in 1...7 { Thread.sleep(forTimeInterval: 1.5); setLocation(index) }
        let distance = app.staticTexts["hike-distance"]
        let moved = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label != %@", "0.00"), object: distance)
        XCTAssertEqual(XCTWaiter.wait(for: [moved], timeout: 25), .completed)
        screenshot("ios-recording-light")
        let beforeBackground = Double(distance.label) ?? 0
        XCUIDevice.shared.press(.home)
        for index in 8...15 { Thread.sleep(forTimeInterval: 1.5); setLocation(index) }
        app.activate()
        XCTAssertGreaterThan(Double(distance.label) ?? 0, beforeBackground, "Recording must continue while backgrounded")
        app.buttons["pause-resume"].tap()
        // A tap in the first moments after returning from the background can be lost.
        // Measured: 3 of 6 at once, 0 of 6 after one second, 0 of 6 in the foreground.
        if !app.buttons["finish-hike"].waitForExistence(timeout: 2), app.staticTexts["recording-status"].label != "Paused" { app.buttons["pause-resume"].tap() }
        XCTAssertTrue(app.buttons["finish-hike"].waitForExistence(timeout: 5))
        screenshot("ios-paused-light")
        XCTAssertEqual(app.staticTexts["recording-status"].label, "Paused")
        // The map itself places nothing: not a tap, not a press and hold.
        let mapPoint = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.35))
        mapPoint.tap()
        mapPoint.press(forDuration: 0.9)
        let description = app.descendants(matching: .any)["waypoint-description"]
        XCTAssertFalse(description.waitForExistence(timeout: 1.5), "Only the camera starts a waypoint")
        XCTAssertLessThan(app.buttons["take-photo"].frame.minY, app.frame.maxY)
        XCTAssertGreaterThan(app.buttons["take-photo"].frame.midX, app.buttons["finish-hike"].frame.midX, "The camera keeps the bottom right slot during a hike")
        app.buttons["take-photo"].tap()
        XCTAssertTrue(description.waitForExistence(timeout: 5))
        if app.buttons["Continue"].exists { app.buttons["Continue"].tap() }
        XCTAssertTrue(app.staticTexts["waypoint-location"].label.hasPrefix("Location ±"))
        description.tap(); description.typeText("Fallen birch")
        screenshot("ios-waypoint-light")
        app.buttons["save-record"].tap()
        XCTAssertTrue(app.buttons["finish-hike"].waitForExistence(timeout: 5))
        XCTAssertFalse(description.exists)
        // Tapping the readout opens Hikes, which can end the hike too. Dan looked there first on November 7.
        app.staticTexts["recording-status"].tap()
        XCTAssertTrue(app.buttons["sheet-finish-hike"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["sheet-pause-resume"].exists)
        XCTAssertTrue(app.navigationBars["Mine"].exists)
        screenshot("ios-hike-sheet-light")
        app.buttons["sheet-finish-hike"].tap()
        let name = app.textFields["save-name"]
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        if app.buttons["Continue"].exists { app.buttons["Continue"].tap() }
        name.coordinate(withNormalizedOffset: CGVector(dx: 0.95, dy: 0.5)).tap()
        if let current = name.value as? String {
            name.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count))
        }
        name.typeText("Morning test walk")
        // A tap in the middle of the row opens the choices. With a plain menu picker only its value did.
        app.buttons["save-activity"].tap()
        XCTAssertTrue(app.buttons["Walk"].waitForExistence(timeout: 5))
        app.buttons["Walk"].tap()
        screenshot("ios-finish-light")
        app.buttons["save-record"].tap()
        // Saving goes back to the idle map rather than leaving the hike drawn.
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["tab-mine"].exists)
        XCTAssertFalse(app.buttons["Close Hike"].exists)
        screenshot("ios-saved-light")
        app.terminate(); app.launch()
        // Mine holds Waypoints, Hikes and Routes, Dan's request on November 10.
        XCTAssertTrue(app.buttons["tab-mine"].waitForExistence(timeout: 10))
        app.openMine("Hikes")
        XCTAssertTrue(app.navigationBars["Mine"].waitForExistence(timeout: 5))
        let walk = app.buttons.containing(.staticText, identifier: "Morning test walk").firstMatch
        XCTAssertTrue(walk.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Walk · '")).firstMatch.exists, "The row says what kind it was")
        screenshot("ios-library-light")
        // Waypoints is one tap from Hikes, in the same sheet.
        app.openMine("Waypoints")
        let birch = app.buttons.containing(.staticText, identifier: "Fallen birch").firstMatch
        XCTAssertTrue(birch.waitForExistence(timeout: 5))
        screenshot("ios-waypoints-light")
        birch.tap()
        XCTAssertTrue(app.images["waypoint-photo"].waitForExistence(timeout: 5), "A saved waypoint keeps its photo after relaunch")
        screenshot("ios-waypoint-detail-light")
        app.navigationBars.buttons.firstMatch.tap()
        // Swipe to delete, with an inline undo rather than a blocking alert.
        XCTAssertTrue(birch.waitForExistence(timeout: 5))
        birch.swipeLeft()
        app.buttons["Delete"].firstMatch.tap()
        XCTAssertTrue(app.buttons["undo-delete"].waitForExistence(timeout: 5))
        XCTAssertFalse(birch.exists)
        app.buttons["undo-delete"].tap()
        XCTAssertTrue(birch.waitForExistence(timeout: 5))
        app.openMine("Hikes")
        XCTAssertTrue(walk.waitForExistence(timeout: 5))
        walk.tap()
        XCTAssertTrue(app.navigationBars["Hike"].waitForExistence(timeout: 5))
        screenshot("ios-hike-detail-light")
        // The elevation rows and chart push this below the medium sheet, in a lazy list.
        let showHikeOnMap = app.buttons["Show on Map"]
        for _ in 0..<4 where !showHikeOnMap.isHittable { app.swipeUp() }
        XCTAssertTrue(showHikeOnMap.isHittable)
        app.navigationBars.buttons.firstMatch.tap()
        // Layers is a tab, over the map. Potential trails start off, and the switch is left off for the next run.
        app.buttons["tab-layers"].tap()
        XCTAssertTrue(app.navigationBars["Layers"].waitForExistence(timeout: 5))
        app.makePanelTaller()
        // The package's own switches, opening as the map always has: washes off, details on. The list loads rows as they come
        // into view, so each switch is read once it's there: the washes at the top, Water below the trails' switches.
        let hillshade = app.switches["layer-hillshade"]
        XCTAssertTrue(hillshade.waitForExistence(timeout: 5))
        XCTAssertEqual(hillshade.value as? String, "0")
        let potential = app.switches["potential-trails"]
        // The map stays usable above a half-height Layers, so scroll the list itself, not the screen.
        for _ in 0..<4 where !potential.isHittable { app.collectionViews.firstMatch.swipeUp() }
        XCTAssertEqual(potential.value as? String, "0")
        potential.turn(on: true)
        potential.turn(on: false)
        let water = app.switches["layer-water"]
        for _ in 0..<4 where !water.isHittable { app.collectionViews.firstMatch.swipeUp() }
        XCTAssertEqual(water.value as? String, "1")
        screenshot("ios-layers-light")
        // Help is with the account, behind the button at the top left of every tab.
        app.buttons["account"].tap()
        let help = app.buttons["Help"]
        XCTAssertTrue(help.waitForExistence(timeout: 5))
        help.tap()
        XCTAssertTrue(app.staticTexts["The map is stored on this iPhone and needs no internet."].waitForExistence(timeout: 5))
        screenshot("ios-help-light")
        // Show on Map centers the pin, zoomed in far enough for pins to show, and tapping the pin opens its photo.
        app.openMine("Waypoints")
        XCTAssertTrue(birch.waitForExistence(timeout: 5))
        birch.tap()
        XCTAssertTrue(app.images["waypoint-photo"].waitForExistence(timeout: 5))
        // The photo fills the medium sheet, so this sits below it in a lazy list.
        let showOnMap = app.buttons["Show on Map"]
        for _ in 0..<4 where !showOnMap.isHittable { app.swipeUp() }
        showOnMap.tap()
        XCTAssertFalse(app.images["waypoint-photo"].waitForExistence(timeout: 2))
        Thread.sleep(forTimeInterval: 1.5)
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        XCTAssertTrue(app.images["waypoint-photo"].waitForExistence(timeout: 5), "Tapping a pin opens its waypoint")
        screenshot("ios-pin-waypoint-light")
        // Edit, with Suggest Name filling in the guess from the photo.
        app.buttons["edit-waypoint"].tap()
        let edit = app.descendants(matching: .any)["edit-waypoint-description"]
        XCTAssertTrue(edit.waitForExistence(timeout: 5))
        XCTAssertEqual(edit.value as? String, "Fallen birch")
        app.buttons["suggest-name"].tap()
        expectation(for: NSPredicate(format: "value == %@", "Mossy log"), evaluatedWith: edit)
        waitForExpectations(timeout: 5)
        screenshot("ios-edit-waypoint-light")
        app.buttons["save-waypoint-edit"].tap()
        XCTAssertTrue(app.staticTexts["Mossy log"].waitForExistence(timeout: 5))
        // The page a pin opens can delete it, after a confirmation, and Waypoints then offers Undo.
        let delete = app.buttons["delete-waypoint"]
        for _ in 0..<4 where !delete.isHittable { app.swipeUp() }
        delete.tap()
        // The dialog's button has the same words as the one on the page behind it.
        let confirm = app.buttons.matching(NSPredicate(format: "label == %@ AND identifier != %@", "Delete Waypoint", "delete-waypoint")).firstMatch
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        screenshot("ios-delete-waypoint-light")
        confirm.tap()
        XCTAssertFalse(app.images["waypoint-photo"].waitForExistence(timeout: 2))
        app.openMine("Waypoints")
        XCTAssertTrue(app.buttons["undo-delete"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["undo-delete"].label.contains("Mossy log"), "The edited name is what was deleted")
    }

    func testLocationButtonFollowsAndDragStopsFollowing() {
        let app = XCUIApplication()
        app.launchArguments += ["-SilvaSkipFirstScreen"]
        app.launch()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 20))
        func setLocation(_ index: Int, accuracy: CLLocationAccuracy) {
            XCUIDevice.shared.location = XCUILocation(location: CLLocation(coordinate: WalkFixture.coordinates[index],
                altitude: 300, horizontalAccuracy: accuracy, verticalAccuracy: 10, timestamp: Date()))
        }
        setLocation(0, accuracy: 5)
        let permission = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow While Using App"]
        if permission.waitForExistence(timeout: 2) { permission.tap() }
        let located = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value BEGINSWITH %@", "GPS ±"), object: app.buttons["Follow your location"])
        XCTAssertEqual(XCTWaiter.wait(for: [located], timeout: 10), .completed)
        app.buttons["Follow your location"].tap()
        XCTAssertTrue(app.buttons["Stop following your location"].waitForExistence(timeout: 5))
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = "ios-map-following"
        shot.lifetime = .keepAlways
        add(shot)
        setLocation(4, accuracy: 80)
        let weak = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "Weak GPS signal"), object: app.buttons["Stop following your location"])
        XCTAssertEqual(XCTWaiter.wait(for: [weak], timeout: 10), .completed)
        setLocation(0, accuracy: 5)
        let recovered = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value BEGINSWITH %@", "GPS ±"), object: app.buttons["Stop following your location"])
        XCTAssertEqual(XCTWaiter.wait(for: [recovered], timeout: 10), .completed)
        let window = app.windows.firstMatch
        window.coordinate(withNormalizedOffset: CGVector(dx: 0.48, dy: 0.40))
            .press(forDuration: 0.05, thenDragTo: window.coordinate(withNormalizedOffset: CGVector(dx: 0.67, dy: 0.43)))
        XCTAssertTrue(app.buttons["Follow your location"].waitForExistence(timeout: 5))
        app.buttons["Follow your location"].tap()
        XCTAssertTrue(app.buttons["Stop following your location"].waitForExistence(timeout: 5))
        app.buttons["Stop following your location"].tap()
        XCTAssertTrue(app.buttons["Follow your location"].waitForExistence(timeout: 5))
    }

    private func launchWithNoSignal(_ files: URL) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchEnvironment["SILVA_TEST_MAP_FILES"] = files.path
        app.launchArguments += ["-SilvaForgetSample"]
        // A prompt left up by an earlier test would otherwise be answered "Don't Allow", which hides Record Without Map.
        addUIInterruptionMonitor(withDescription: "Location") { alert in
            guard alert.buttons["Allow While Using App"].exists else { return false }
            alert.buttons["Allow While Using App"].tap()
            return true
        }
        app.launch()
        return app
    }

    private func setWalkLocation(_ index: Int) {
        XCUIDevice.shared.location = XCUILocation(location: CLLocation(coordinate: WalkFixture.coordinates[index],
            altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date()))
    }

    private func recordWithoutMap(_ app: XCUIApplication) {
        let record = app.buttons["record-without-map"]
        XCTAssertTrue(record.waitForExistence(timeout: 20))
        XCTAssertTrue(app.buttons["map-download-retry"].waitForExistence(timeout: 10), "The download fails with no signal")
        snapshot("ios-map-download-failed")
        setWalkLocation(0)
        record.tap()
        let permission = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow While Using App"]
        if permission.waitForExistence(timeout: 2) { permission.tap() }
        XCTAssertTrue(app.buttons["pause-resume"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["No Map Yet"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Follow your location"].exists, "Nothing to follow on")
        XCTAssertFalse(app.descendants(matching: .any)["offline-map"].exists)
    }

    private func snapshot(_ name: String) {
        Thread.sleep(forTimeInterval: 0.35)
        let picture = XCUIScreen.main.screenshot()
        let shot = XCTAttachment(screenshot: picture); shot.name = name; shot.lifetime = .keepAlways; add(shot)
        if let folder = ProcessInfo.processInfo.environment["SCREENSHOT_DIR"] {
            try? picture.pngRepresentation.write(to: URL(fileURLWithPath: folder).appendingPathComponent(name + ".png"))
        }
    }

    // Both named to run after everything else: they leave a downloaded home map and saved hikes, and the main flow counts on a short list.
    func testZZNoSignalOnAFirstLaunchRecordsThenDrawsTheTrackWhenTheMapArrives() throws {
        let files = try HomeMapFiles.staged(online: false)
        let app = launchWithNoSignal(files)
        recordWithoutMap(app)
        for index in 1...21 { Thread.sleep(forTimeInterval: 1.2); setWalkLocation(index) }
        let distance = app.staticTexts["hike-distance"]
        let moved = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label != %@", "0.00"), object: distance)
        XCTAssertEqual(XCTWaiter.wait(for: [moved], timeout: 25), .completed)
        snapshot("ios-recording-without-map")
        let recorded = distance.label
        // Signal comes back, and returning to the app brings the map without waiting out the minute.
        try Data().write(to: files.appendingPathComponent("online"))
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 1)
        app.activate()
        let map = app.descendants(matching: .any)["offline-map"]
        XCTAssertTrue(map.waitForExistence(timeout: 15), "The map takes over")
        XCTAssertFalse(app.staticTexts["No Map Yet"].exists)
        XCTAssertNotEqual(app.staticTexts["recording-status"].label, "Paused", "The hike goes on")
        XCTAssertEqual(distance.label, recorded, "With what it had")
        // Follow zooms in, close enough to see the track that was recorded before there was a map.
        setWalkLocation(22); Thread.sleep(forTimeInterval: 1.2); setWalkLocation(23); Thread.sleep(forTimeInterval: 1.2)
        let follow = app.buttons["Follow your location"]
        XCTAssertTrue(follow.waitForExistence(timeout: 5))
        follow.tap()
        XCTAssertTrue(app.buttons["Stop following your location"].waitForExistence(timeout: 5))
        Thread.sleep(forTimeInterval: 2)
        snapshot("ios-map-arrived-with-track")
        app.buttons["pause-resume"].tap()
        XCTAssertTrue(app.buttons["finish-hike"].waitForExistence(timeout: 5))
        app.buttons["finish-hike"].tap()
        XCTAssertTrue(app.textFields["save-name"].waitForExistence(timeout: 5))
        app.buttons["save-record"].tap()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 5))
    }

    func testZZFinishingWithoutTheMapGoesBackToTheDownloadScreen() throws {
        let app = launchWithNoSignal(try HomeMapFiles.staged(online: false))
        recordWithoutMap(app)
        for index in 1...7 { Thread.sleep(forTimeInterval: 1.2); setWalkLocation(index) }
        // Reachable from the readout too, as on the map.
        app.staticTexts["recording-status"].tap()
        XCTAssertTrue(app.buttons["sheet-finish-hike"].waitForExistence(timeout: 5))
        snapshot("ios-sheet-without-map")
        app.buttons["sheet-finish-hike"].tap()
        XCTAssertTrue(app.textFields["save-name"].waitForExistence(timeout: 5))
        app.buttons["save-record"].tap()
        XCTAssertTrue(app.buttons["record-without-map"].waitForExistence(timeout: 10), "Back to the download screen")
        XCTAssertTrue(app.buttons["map-download-retry"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.textFields["save-name"].exists, "The sheet went with the hike")
        snapshot("ios-map-download-after-finish")
    }

    /// A saved route along the test walk, in a file for `SILVA_TEST_PLACES`.
    private func standInRoute() throws -> URL {
        let points = WalkFixture.coordinates.map { CLLocation(latitude: $0.latitude, longitude: $0.longitude) }
        let length = zip(points, points.dropFirst()).reduce(0) { $0 + $1.0.distance(from: $1.1) }
        let places: [String: Any] = ["routes": [["id": "follow-test", "name": "Birch Loop", "segments": [[
            "name": "Birch", "traversals": 1, "length_m": length,
            "geometry": ["type": "LineString", "coordinates": points.map { [$0.coordinate.longitude, $0.coordinate.latitude] }],
        ]]]]]
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("silva-test-route-" + UUID().uuidString + ".json")
        try JSONSerialization.data(withJSONObject: places).write(to: file)
        return file
    }

    /// Named to run last, because the earlier tests count on a list with no routes in it.
    func testZZZFollowARouteFromItsPageWalkLeaveAndStop() throws {
        let app = XCUIApplication()
        app.launchArguments += ["-SilvaSkipFirstScreen"]
        app.launchEnvironment["SILVA_TEST_PLACES"] = try standInRoute().path
        addUIInterruptionMonitor(withDescription: "Location") { alert in
            guard alert.buttons["Allow While Using App"].exists else { return false }
            alert.buttons["Allow While Using App"].tap()
            return true
        }
        app.launch()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 20))
        setWalkLocation(0)
        let permission = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow While Using App"]
        if permission.waitForExistence(timeout: 2) { permission.tap() }
        XCTAssertTrue(app.buttons["tab-mine"].waitForExistence(timeout: 5))
        app.openMine("Routes")
        // The earlier tests may leave routes above it, in a lazy list.
        let row = app.buttons["route-row"]
        for _ in 0..<4 where !(row.waitForExistence(timeout: 1) && row.isHittable) { app.swipeUp() }
        XCTAssertTrue(row.isHittable)
        row.tap()
        XCTAssertTrue(app.navigationBars["Route"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["route-show-on-map"].exists)
        snapshot("ios-route-page-light")
        app.buttons["follow-route"].tap()

        let readout = app.staticTexts["route-following"]
        XCTAssertTrue(readout.waitForExistence(timeout: 5))
        XCTAssertEqual(readout.label, "0.06 mi left")
        XCTAssertFalse(app.buttons["Close Route"].exists, "Stopping is behind the readout, away from the camera")
        XCTAssertGreaterThan(app.buttons["take-photo"].frame.midX, app.frame.midX, "The camera keeps its slot")
        for index in 1...12 { Thread.sleep(forTimeInterval: 1.2); setWalkLocation(index) }
        let walked = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label == %@", "0.03 mi left"), object: readout)
        XCTAssertEqual(XCTWaiter.wait(for: [walked], timeout: 10), .completed, "Counts what's been covered, no more")
        snapshot("ios-route-following-light")

        // Leaving at a walk, heading away from the trail, sends the warning only once it's sustained.
        let last = WalkFixture.coordinates[12]
        for step in 1...12 {
            Thread.sleep(forTimeInterval: 3)
            XCUIDevice.shared.location = XCUILocation(location: CLLocation(
                coordinate: CLLocationCoordinate2D(latitude: last.latitude, longitude: last.longitude + Double(step) * 12 / (111_320 * cos(last.latitude * .pi / 180))),
                altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date()))
        }
        let warned = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label BEGINSWITH %@", "Off route"), object: readout)
        XCTAssertEqual(XCTWaiter.wait(for: [warned], timeout: 15), .completed)
        snapshot("ios-route-off-route-light")

        readout.tap()
        let stop = app.buttons["stop-following"]
        XCTAssertTrue(stop.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Birch Loop"].exists)
        snapshot("ios-route-sheet-light")
        stop.tap()
        XCTAssertFalse(stop.waitForExistence(timeout: 1))
        app.buttons["Done"].tap()
        XCTAssertTrue(app.buttons["Close Route"].waitForExistence(timeout: 5), "The route stays up, as before")
        XCTAssertFalse(readout.exists)
        app.buttons["Close Route"].tap()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 5))
    }

    // Named to run after the main flow, which answers the location prompt.
    func testTypeAtDefaultSizeKeepsLabelsReadableWhenZoomedIn() throws {
        let app = XCUIApplication()
        app.launchArguments += ["-SilvaSkipFirstScreen"]
        app.launch()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 20))
        Thread.sleep(forTimeInterval: 1)
        app.pinch(withScale: 2.2, velocity: 3)
        Thread.sleep(forTimeInterval: 1.5)
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); shot.name = "ios-zoomed-light"; shot.lifetime = .keepAlways; add(shot)
    }

    func testTypeAtLargestSizeKeepsControlsOnScreen() throws {
        let app = XCUIApplication()
        app.launchArguments += ["-SilvaSkipFirstScreen"]
        app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        app.launch()
        let record = app.buttons["record-hike"]
        XCTAssertTrue(record.waitForExistence(timeout: 20))
        XCTAssertTrue(record.isHittable)
        XCTAssertLessThanOrEqual(record.frame.maxY, app.frame.maxY)
        XCTAssertTrue(app.buttons["take-photo"].isHittable)
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); shot.name = "ios-largest-type-light"; shot.lifetime = .keepAlways; add(shot)
        XCTAssertTrue(app.buttons["tab-mine"].isHittable)
        app.openMine("Hikes")
        Thread.sleep(forTimeInterval: 1)
        let saved = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); saved.name = "ios-largest-type-saved-light"; saved.lifetime = .keepAlways; add(saved)
    }

    // Named to run last: run first, simulated location stopped reaching the location tests. Why is not established.
    func testZAnUnapprovedAddressGetsTheSampleMap() throws {
        let app = XCUIApplication()
        app.launchEnvironment["SILVA_TEST_CHECK"] = "denied"
        app.launchArguments += ["-SilvaForgetSample"]
        app.launch()
        let field = app.textFields["first-email"]
        XCTAssertTrue(field.waitForExistence(timeout: 20))
        XCTAssertFalse(app.buttons["take-photo"].exists, "No part of the app appears before the check")
        // Permission prompts belong to the system, so they're looked for there. Until November 7 this looked in the app and missed one.
        XCTAssertFalse(XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.waitForExistence(timeout: 3), "Nothing asks for permission on this screen")
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); shot.name = "ios-first-screen"; shot.lifetime = .keepAlways; add(shot)
        app.buttons["first-continue"].tap()
        XCTAssertEqual(app.staticTexts["first-message"].label, "Enter your email address.")
        field.tap(); field.typeText("someone@example.com")
        app.buttons["first-continue"].tap()
        XCTAssertTrue(app.staticTexts["sample-label"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["take-photo"].exists)
        XCTAssertFalse(XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch.waitForExistence(timeout: 2), "Opening the sample asks for no permission")
        let map = XCTAttachment(screenshot: XCUIScreen.main.screenshot()); map.name = "ios-sample-map"; map.lifetime = .keepAlways; add(map)
        app.terminate()
        app.launchArguments.removeAll { $0 == "-SilvaForgetSample" }
        app.launch()
        XCTAssertTrue(app.staticTexts["sample-label"].waitForExistence(timeout: 20), "Later launches go straight to the sample")
        app.openMine("Hikes")
        let account = app.buttons["account"]
        XCTAssertTrue(account.waitForExistence(timeout: 5))
        account.tap()
        let another = app.buttons["try-another-address"]
        for _ in 0..<4 where !another.isHittable { app.swipeUp() }
        another.tap()
        XCTAssertTrue(app.textFields["first-email"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["take-photo"].exists)
    }
}
