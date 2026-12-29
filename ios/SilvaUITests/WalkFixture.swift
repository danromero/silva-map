// Test-only simulated walk: a point every 4 m, north with a gentle bend, starting on whichever map the tests have.
import CoreLocation
import XCTest
enum WalkFixture {
    static let coordinates: [CLLocationCoordinate2D] = {
        var spot = HomeMapFiles.spot
        return (0..<24).map { step in
            defer { let heading = -0.25 * sin(Double(step) / 4); spot = spot.moved(east: 4 * sin(heading), north: 4 * cos(heading)) }
            return spot
        }
    }()
}

extension XCUIApplication {
    /// Opens Mine at one of its pages, Waypoints, Hikes or Routes, from the map or from a sheet already open.
    func openMine(_ page: String) {
        let pages = segmentedControls["mine-page"]
        if !pages.exists { buttons["tab-mine"].tap() }
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons[page].tap()
    }

    /// Drags the open panel to full height, as a person does for a long list. At half height only the rows in view exist.
    func makePanelTaller() {
        let handle = buttons["Make Taller"]
        XCTAssertTrue(handle.waitForExistence(timeout: 5), "The panel's handle")
        handle.swipeUp(velocity: .fast)
        XCTAssertTrue(buttons["Make Smaller"].waitForExistence(timeout: 5), "The panel is at full height")
    }

    /// Scrolls the open list until `element` can be tapped, slowly and toward it, since a fast swipe can carry a short list's row
    /// past the view. A row not drawn yet is further down; one scrolled up under the title bar is back up. The map stays usable
    /// above a half-height panel, so this scrolls the list itself, not the screen.
    func scrollTo(_ element: XCUIElement) {
        let list = collectionViews.firstMatch
        for _ in 0..<8 where !element.isHittable {
            if element.exists && element.frame.maxY <= navigationBars.firstMatch.frame.maxY { list.swipeDown(velocity: .slow) }
            else { list.swipeUp(velocity: .slow) }
        }
    }
}

extension XCUIElement {
    /// Turns a switch on or off, tapping the knob side, where a SwiftUI switch takes it. A simulator can drop a tap sent as the panel settles
    /// (December 21: the recording shows the switch never moved), so one that hasn't changed gets a second. One that ignores both is broken.
    func turn(on: Bool, file: StaticString = #filePath, line: UInt = #line) {
        let wanted = on ? "1" : "0"
        for _ in 0..<2 where value as? String != wanted {
            coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).tap()
            let changed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", wanted), object: self)
            _ = XCTWaiter.wait(for: [changed], timeout: 3)
        }
        XCTAssertEqual(value as? String, wanted, identifier, file: file, line: line)
    }
}
