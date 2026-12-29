import CoreLocation
import XCTest

/// Signing out on a real screen: the app starts again on a spare library, and it's still that way after a relaunch.
final class AccountsFlowTests: XCTestCase {
    override func setUp() { super.setUp(); continueAfterFailure = false }

    private func launch(_ files: URL, fresh: Bool) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchEnvironment["SILVA_TEST_MAP_FILES"] = files.path
        app.launchEnvironment["SILVA_TEST_ACCOUNT"] = "dan@example.com"
        app.launchArguments += ["-SilvaForgetSample"] + (fresh ? ["-SilvaForgetAccounts"] : [])
        addUIInterruptionMonitor(withDescription: "Location") { alert in
            guard alert.buttons["Allow While Using App"].exists else { return false }
            alert.buttons["Allow While Using App"].tap()
            return true
        }
        app.launch()
        return app
    }

    private func openWaypoints(_ app: XCUIApplication) {
        XCTAssertTrue(app.buttons["tab-mine"].waitForExistence(timeout: 90), "The map downloads, then the main screen is up")
        app.openMine("Waypoints")
        XCTAssertTrue(app.navigationBars["Mine"].waitForExistence(timeout: 5))
    }

    func testSigningOutOpensASpareLibraryAndItStaysThatWay() throws {
        let files = try HomeMapFiles.staged()
        addTeardownBlock { try? FileManager.default.removeItem(at: files) }
        let name = "Birch " + String(UUID().uuidString.prefix(6))
        var app = launch(files, fresh: true)
        XCUIDevice.shared.location = XCUILocation(location: CLLocation(coordinate: HomeMapFiles.spot,
            altitude: 300, horizontalAccuracy: 5, verticalAccuracy: 10, timestamp: Date()))
        let permission = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow While Using App"]
        XCTAssertTrue(app.buttons["take-photo"].waitForExistence(timeout: 90))
        if permission.waitForExistence(timeout: 3) { permission.tap() }

        // Something of this person's, saved in their library.
        app.buttons["take-photo"].tap()
        let description = app.descendants(matching: .any)["waypoint-description"]
        XCTAssertTrue(description.waitForExistence(timeout: 5))
        let located = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label BEGINSWITH %@", "Location ±"), object: app.staticTexts["waypoint-location"])
        XCTAssertEqual(XCTWaiter.wait(for: [located], timeout: 15), .completed)
        description.tap(); description.typeText(name)
        app.buttons["save-record"].tap()
        openWaypoints(app)
        XCTAssertTrue(app.staticTexts[name].waitForExistence(timeout: 5))

        // Signing out is with the account, behind the button at the top left of every tab.
        app.buttons["account"].tap()
        XCTAssertTrue(app.navigationBars["Account"].waitForExistence(timeout: 5))
        let signOut = app.buttons["sign-out"]
        for _ in 0..<4 where !signOut.isHittable { app.swipeUp() }
        let account = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@ OR value CONTAINS %@", "dan@example.com", "dan@example.com")).firstMatch
        XCTAssertTrue(account.waitForExistence(timeout: 5), "Account says whose library is open")
        signOut.tap()
        let confirm = app.buttons.matching(NSPredicate(format: "label == %@ AND identifier != %@", "Sign Out", "sign-out")).firstMatch
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()

        // The screens start again. This stand-in is always connected, so it's the map again, on the spare library.
        XCTAssertTrue(app.navigationBars["Account"].waitForNonExistence(timeout: 10))
        openWaypoints(app)
        XCTAssertFalse(app.staticTexts[name].exists, "Nothing of the signed-out person's is showing")

        app.terminate()
        app = launch(files, fresh: false)
        openWaypoints(app)
        XCTAssertFalse(app.staticTexts[name].exists, "And it's still that way after a relaunch")
    }
}
