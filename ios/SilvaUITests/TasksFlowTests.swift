import CoreLocation
import XCTest

/// The task screens, on stand-in tasks loaded through `SILVA_TEST_TASKS`. Nothing here reaches a service: changes queue as they
/// would with no signal, which is also what a worker in the woods sees.
final class TasksFlowTests: XCTestCase {
    private let worker = "worker@example.com", owner = "owner@example.com"

    override func setUp() { super.setUp(); continueAfterFailure = false }

    private func day(_ offset: Int) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .current
        let parts = calendar.dateComponents([.year, .month, .day], from: calendar.date(byAdding: .day, value: offset, to: Date())!)
        return String(format: "%04d-%02d-%02d", parts.year!, parts.month!, parts.day!)
    }

    /// A file holding what the phone would have saved: a role, the people, and a spread of work around today.
    private func standInTasks(role: String) throws -> URL {
        let now = Date().timeIntervalSince1970 * 1000
        var tasks: [String: [String: Any]] = [:], done: [String: [String: Any]] = [:]
        @discardableResult func task(_ title: String, _ fields: [String: Any] = [:]) -> String {
            var row: [String: Any] = ["id": UUID().uuidString.lowercased(), "title": title, "detail": "", "kind": "once", "assignee": worker, "status": "open",
                                      "created_at": now - 86_400_000, "created_by": owner, "updated_at": now - 86_400_000, "updated_by": owner, "deleted": false, "seq": tasks.count + 1]
            row.merge(fields) { _, new in new }
            tasks[row["id"] as! String] = row
            return row["id"] as! String
        }
        task("Clear the downed birch", ["detail": "Buck it into stove lengths and stack them at the trailhead.", "due_on": day(-2),
                                         "place_kind": "trail", "place_id": "sample-trail-1", "place_name": "Creek Path", "latitude": 44.5213066, "longitude": -114.6339895])
        task("Rake the front beds", ["due_on": day(0), "place_name": "House"])
        task("Check the culverts", ["kind": "routine", "every_days": 14, "due_on": day(0)])
        task("Mow the lower meadow", ["kind": "routine", "every_days": 14, "due_on": day(5)])
        task("Stack the firewood", ["due_on": day(3), "place_name": "Sugarhouse"])
        let swept = task("Sweep the bridge", ["status": "done", "due_on": day(0)])
        done["c1"] = ["id": UUID().uuidString.lowercased(), "task_id": swept, "done_at": now - 7_200_000, "done_on": day(0), "done_by": worker,
                      "note": "Two boards are soft at the north end.", "undone": false, "seq": 90]
        task("Tree down across Ledge Path", ["status": "reported", "assignee": NSNull(), "created_by": worker, "created_at": now - 10_800_000,
                                             "place_kind": "point", "latitude": 44.5201057, "longitude": -114.6241297])
        let state: [String: Any] = ["role": role, "email": role == "worker" ? worker : owner,
                                    "people": [["email": owner, "name": "Alex", "role": "assigner"], ["email": worker, "name": "Sam", "role": "worker"]],
                                    "board": ["tasks": tasks, "checkOffs": Dictionary(uniqueKeysWithValues: done.values.map { ($0["id"] as! String, $0) })],
                                    "cursor": 100, "pulledAt": Date().timeIntervalSinceReferenceDate - 1800]
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("silva-test-tasks-" + UUID().uuidString + ".json")
        try JSONSerialization.data(withJSONObject: state).write(to: file)
        return file
    }

    private func launch(role: String?) throws -> XCUIApplication {
        let app = XCUIApplication()
        // The stand-in tasks are placed on the sample map, which shows only while no home map is installed.
        app.launchArguments += ["-SilvaSkipFirstScreen", "-SilvaForgetHomeMap"]
        if let role { app.launchEnvironment["SILVA_TEST_TASKS"] = try standInTasks(role: role).path }
        // For looking at the screens at another text size, by hand.
        if let size = ProcessInfo.processInfo.environment["TASKS_TEXT_SIZE"] { app.launchArguments += ["-UIPreferredContentSizeCategoryName", size] }
        addUIInterruptionMonitor(withDescription: "Location and keyboard setup") { alert in
            if alert.buttons["Allow While Using App"].exists { alert.buttons["Allow While Using App"].tap(); return true }
            if alert.buttons["Continue"].exists { alert.buttons["Continue"].tap(); return true }
            return false
        }
        app.launch()
        XCTAssertTrue(app.buttons["record-hike"].waitForExistence(timeout: 20))
        let permission = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow While Using App"]
        if permission.waitForExistence(timeout: 2) { permission.tap() }
        return app
    }

    private func snapshot(_ name: String) {
        Thread.sleep(forTimeInterval: 0.6)
        let picture = XCUIScreen.main.screenshot()
        let shot = XCTAttachment(screenshot: picture); shot.name = name; shot.lifetime = .keepAlways; add(shot)
        if let folder = ProcessInfo.processInfo.environment["SCREENSHOT_DIR"] {
            try? picture.pngRepresentation.write(to: URL(fileURLWithPath: folder).appendingPathComponent(name + ".png"))
        }
    }

    func testAGuestSeesNoTraceOfTasks() throws {
        let app = try launch(role: nil)
        XCTAssertFalse(app.buttons["tab-tasks"].exists)
        XCTAssertFalse(app.buttons["map-new-task"].exists)
        XCTAssertFalse(app.buttons["map-report"].exists)
        app.openMine("Hikes")
        XCTAssertTrue(app.navigationBars["Mine"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["tab-tasks"].exists, "Nor in the sheet's tabs")
        XCTAssertFalse(app.staticTexts["Tasks"].exists)
    }

    func testAWorkerChecksOffAddsANoteTakesItBackAndReports() throws {
        let app = try launch(role: "worker")
        let button = app.buttons["tab-tasks"]
        XCTAssertTrue(button.waitForExistence(timeout: 5))
        XCTAssertEqual(button.value as? String, "3 due today")
        snapshot("ios-tasks-map-light")
        button.tap()
        XCTAssertTrue(app.navigationBars["Today"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["new-report"].isHittable, "Report is in view at half height")
        app.makePanelTaller()
        XCTAssertTrue(app.staticTexts["Clear the downed birch"].exists)
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Updated'")).firstMatch.exists, "When the list was last read")
        snapshot("ios-tasks-today-light")

        // One tap checks it off, and it's waiting to upload because nothing here has signal.
        XCTAssertEqual(app.buttons.matching(identifier: "task-uncheck").count, 1)
        app.buttons.matching(identifier: "task-check").element(boundBy: 0).tap()
        XCTAssertTrue(app.staticTexts["1 change waiting to upload"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.buttons.matching(identifier: "task-uncheck").count, 2)

        // A note and a photo are offered afterward, and neither is required.
        app.buttons.matching(identifier: "task-note").element(boundBy: 0).tap()
        let note = app.textFields["check-off-note"].exists ? app.textFields["check-off-note"] : app.textViews["check-off-note"]
        XCTAssertTrue(note.waitForExistence(timeout: 5))
        note.tap(); note.typeText("Stacked at the trailhead")
        app.buttons["task-take-photo"].tap()
        // With no on-screen keyboard (a pool simulator with a hardware keyboard), the sheet stays at half height and the
        // photo pushes Remove Photo below the fold, where the list hasn't made it yet.
        let remove = app.buttons["Remove Photo"]
        for _ in 0..<3 where !remove.waitForExistence(timeout: 2) { app.swipeUp() }
        XCTAssertTrue(remove.waitForExistence(timeout: 5))
        snapshot("ios-tasks-note-light")
        app.buttons["save-check-off-note"].tap()
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Stacked at the trailhead'")).firstMatch.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["4 changes waiting to upload"].exists, "The check-off, taking it back, the one with the note, and the photo")
        snapshot("ios-tasks-checked-light")

        // Its page says where and for whom, and takes it back.
        app.staticTexts["Clear the downed birch"].tap()
        XCTAssertTrue(app.buttons["task-show-on-map"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Creek Path'")).firstMatch.exists)
        snapshot("ios-tasks-detail-light")
        app.buttons["task-mark-not-done"].tap()
        XCTAssertTrue(app.buttons["task-mark-done"].waitForExistence(timeout: 5))
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.navigationBars["Today"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.buttons.matching(identifier: "task-uncheck").count, 1)

        // A report needs only a few words, and takes where you are as its spot.
        XCUIDevice.shared.location = XCUILocation(location: CLLocation(coordinate: CLLocationCoordinate2D(latitude: 44.5236, longitude: -114.6229),
                                                                       altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date()))
        app.buttons["new-report"].tap()
        let title = app.textFields["report-title"].exists ? app.textFields["report-title"] : app.textViews["report-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        title.tap(); title.typeText("Washout below the spring")
        let located = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label BEGINSWITH %@", "Location ±"), object: app.staticTexts["report-location"])
        XCTAssertEqual(XCTWaiter.wait(for: [located], timeout: 10), .completed)
        snapshot("ios-tasks-report-light")
        app.buttons["save-report"].tap()
        XCTAssertTrue(app.staticTexts["Washout below the spring"].waitForExistence(timeout: 5))

        // Show on Map closes the list and lights the trail.
        app.staticTexts["Clear the downed birch"].tap()
        app.buttons["task-show-on-map"].tap()
        XCTAssertTrue(app.buttons["trail-card"].waitForExistence(timeout: 5))
        snapshot("ios-tasks-on-map-light")
    }

    func testAnAssignerAddsATaskAndAcceptsAReport() throws {
        let app = try launch(role: "assigner")
        let button = app.buttons["tab-tasks"]
        XCTAssertTrue(button.waitForExistence(timeout: 5))
        XCTAssertEqual(button.value as? String, "1 report")
        button.tap()
        XCTAssertTrue(app.navigationBars["Tasks"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["new-task"].isHittable, "New Task is in view at half height")
        app.makePanelTaller()
        for heading in ["Reports", "Today", "Later", "Routine"] {
            XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label ==[c] %@", heading)).firstMatch.exists, heading)
        }
        snapshot("ios-tasks-all-light")

        app.buttons["new-task"].tap()
        let title = app.textFields["task-title"].exists ? app.textFields["task-title"] : app.textViews["task-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        title.tap(); title.typeText("Oil the gate hinges")
        XCTAssertTrue(app.staticTexts["Sam"].exists || app.buttons.matching(NSPredicate(format: "label CONTAINS 'Sam'")).firstMatch.exists, "The only worker is assumed")
        snapshot("ios-tasks-new-light")
        app.buttons["save-task"].tap()
        XCTAssertTrue(app.staticTexts["Oil the gate hinges"].waitForExistence(timeout: 5))

        // A report opens with Accept and Dismiss. Accepting it makes it work for someone.
        app.staticTexts["Tree down across Ledge Path"].tap()
        XCTAssertTrue(app.buttons["accept-report"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["dismiss-report"].exists)
        snapshot("ios-tasks-report-page-light")
        // Its spot is marked on the map, with the way back to it.
        app.buttons["task-show-on-map"].tap()
        XCTAssertTrue(app.buttons["task-spot-card"].waitForExistence(timeout: 5))
        snapshot("ios-tasks-spot-light")
        app.buttons["task-spot-card"].tap()
        // The panel opens again at half height, and Accept is further down the report's page.
        app.makePanelTaller()
        XCTAssertTrue(app.buttons["accept-report"].waitForExistence(timeout: 5))
        app.buttons["accept-report"].tap()
        XCTAssertTrue(app.navigationBars["Accept Report"].waitForExistence(timeout: 5))
        app.buttons["save-task"].tap()
        XCTAssertTrue(app.buttons["task-mark-done"].waitForExistence(timeout: 5), "It's open work now")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.navigationBars["Tasks"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts.matching(NSPredicate(format: "label ==[c] 'Reports'")).firstMatch.exists)
        XCTAssertTrue(app.staticTexts["2 changes waiting to upload"].exists)

        // A trail's own page offers a task on it, already placed.
        app.staticTexts["Clear the downed birch"].tap()
        app.buttons["task-show-on-map"].tap()
        XCTAssertTrue(app.buttons["trail-card"].waitForExistence(timeout: 5))
        app.buttons["trail-card"].tap()
        let add = app.buttons["trail-add-task"]
        for _ in 0..<4 where !add.exists { app.swipeUp() }
        XCTAssertTrue(add.waitForExistence(timeout: 5))
        add.tap()
        XCTAssertTrue(app.navigationBars["New Task"].waitForExistence(timeout: 5))
        let again = app.textFields["task-title"].exists ? app.textFields["task-title"] : app.textViews["task-title"]
        again.tap(); again.typeText("Brush out the corners")
        // A hardware keyboard leaves the on-screen one in the tree but off screen, where it can't be tapped.
        let returnKey = app.keyboards.buttons["Return"]
        if returnKey.exists && returnKey.isHittable { returnKey.tap() }
        app.swipeUp()
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Creek Path'")).firstMatch.waitForExistence(timeout: 5), "Its trail is filled in")
        snapshot("ios-tasks-trail-task-light")
        app.buttons["save-task"].tap()
        XCTAssertTrue(app.buttons["trail-add-task"].waitForExistence(timeout: 5), "Back on the trail's page")
    }
}
