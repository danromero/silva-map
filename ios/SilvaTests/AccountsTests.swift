import XCTest
@testable import Silva

@MainActor final class AccountsTests: XCTestCase {
    private var root: URL!
    private let dan = "dan@example.com", worker = "worker@example.com"
    private let place = Coordinate(latitude: 36.75, longitude: -92.14)

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    override func tearDown() async throws { try? FileManager.default.removeItem(at: root) }

    /// The app as it would start now, signed in or not, answering "whose token is this?" with `email`.
    private func app(as email: String?, connected: Bool = true) -> AppModel {
        let model = AppModel(accountsRoot: root, startClock: false, cloudAPI: connected ? FakeCloud() : nil)
        model.gps.onLocations = nil
        model.testToken = CloudToken(client_id: "id", client_secret: "secret")
        model.saveToken = { _ in true }
        model.emailLookup = { _ in
            guard let email else { throw CloudError.refused(503) }
            return email
        }
        return model
    }

    private var names: (AppModel) -> [String] { { $0.state.waypoints.map(\.name) } }

    func testWithNoRecordTheLibraryIsWhereItAlwaysWas() {
        XCTAssertEqual(Accounts(root: root).directory, root)
        XCTAssertEqual(Accounts.key(for: "Dan@Example.com"), Accounts.key(for: dan))
        XCTAssertEqual(Accounts.key(for: dan).count, 32)
    }

    func testTheFirstPersonKeepsTheLibraryAlreadyOnThePhone() {
        var accounts = Accounts(root: root)
        XCTAssertTrue(accounts.signIn(as: dan))
        XCTAssertEqual(accounts.directory, root)
        XCTAssertTrue(accounts.signIn(as: worker))
        XCTAssertEqual(accounts.directory.lastPathComponent, Accounts.key(for: worker))
        XCTAssertTrue(accounts.signOut())
        XCTAssertEqual(accounts.directory.lastPathComponent, "none")
        XCTAssertTrue(accounts.signIn(as: dan))
        XCTAssertEqual(Accounts(root: root).directory, root, "And it's remembered across launches")
    }

    func testSigningOutAndInAsSomeoneElseKeepsTheTwoLibrariesApart() async throws {
        let first = app(as: dan)
        XCTAssertTrue(first.addWaypoint(name: "Dan's birch", coordinate: place, accuracy: 5))
        let before = try Data(contentsOf: root.appendingPathComponent("hikes-and-waypoints.json"))
        let message = await first.signOut()
        XCTAssertNil(message)
        XCTAssertEqual(Accounts(root: root).record.rootOwner, Accounts.key(for: dan), "It learned whose library this was before leaving it")

        let signedOut = app(as: worker, connected: false)
        XCTAssertEqual(names(signedOut), [], "Signed out, nothing of Dan's is showing")
        let switched = await signedOut.signIn(with: CloudToken(client_id: "w", client_secret: "s"))
        XCTAssertTrue(switched)

        let second = app(as: worker)
        XCTAssertEqual(names(second), [])
        XCTAssertTrue(second.addWaypoint(name: "Worker's washout", coordinate: place, accuracy: 5))
        XCTAssertEqual(try Data(contentsOf: root.appendingPathComponent("hikes-and-waypoints.json")), before, "Dan's library wasn't touched")
        let again = await second.signOut()
        XCTAssertNil(again)

        let back = app(as: dan, connected: false)
        let returned = await back.signIn(with: CloudToken(client_id: "d", client_secret: "s"))
        XCTAssertTrue(returned)
        XCTAssertEqual(names(app(as: dan)), ["Dan's birch"])
        var accounts = Accounts(root: root)
        accounts.signIn(as: worker)
        XCTAssertEqual(names(app(as: worker)), ["Worker's washout"])
    }

    func testEachAccountKeepsItsOwnSyncStateAndTheMapIsShared() async throws {
        let first = app(as: dan)
        XCTAssertTrue(first.addWaypoint(name: "Dan's birch", coordinate: place, accuracy: 5))
        await first.cloud?.sync()
        XCTAssertTrue(FileManager.default.fileExists(atPath: root.appendingPathComponent("sync-state.json").path))
        _ = await first.signOut()
        var accounts = Accounts(root: root)
        accounts.signIn(as: worker)
        let second = app(as: worker)
        await second.cloud?.sync()
        let folder = accounts.directory
        XCTAssertNotEqual(folder, root)
        XCTAssertFalse(FileManager.default.fileExists(atPath: folder.appendingPathComponent("home-map").path), "No second copy of the map")
        XCTAssertEqual(second.cloud?.waitingCount, 0, "Nothing of Dan's is waiting to go to the worker's account")
    }

    func testSigningOutIsRefusedDuringAHikeAndChangesNothing() async throws {
        try DiskStore(directory: root).save(LibraryState(active: Hike(name: "Walk", mapRevision: "v1", startedAt: Date())))
        let model = app(as: dan)
        XCTAssertNotNil(model.state.active)
        let message = await model.signOut()
        XCTAssertEqual(message, "Finish recording first.")
        XCTAssertEqual(Accounts(root: root).record, Accounts.Record())
        XCTAssertEqual(model.cloud?.isConnected, true)
    }

    func testAnOldLibraryCannotBeLeftBeforeItsOwnerIsKnown() async {
        let model = app(as: nil)
        let message = await model.signOut()
        XCTAssertNotNil(message)
        XCTAssertEqual(Accounts(root: root).directory, root)
        XCTAssertEqual(model.cloud?.isConnected, true, "Still signed in, with everything where it was")
    }

    func testSigningInFailsCleanlyWhenTheServiceCannotSayWho() async {
        let model = app(as: nil, connected: false)
        let signedIn = await model.signIn(with: CloudToken(client_id: "x", client_secret: "y"))
        XCTAssertFalse(signedIn)
        XCTAssertEqual(Accounts(root: root).record, Accounts.Record())
    }

    func testTheAccountIsLearnedWhileOnlineSoSigningOutLaterWorksOffline() async throws {
        let model = app(as: dan)
        model.activate()
        for _ in 0..<50 where model.accountEmail == nil { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertEqual(model.accountEmail, dan)
        XCTAssertEqual(Accounts(root: root).record.rootOwner, Accounts.key(for: dan))
        model.emailLookup = { _ in throw CloudError.refused(503) }
        let message = await model.signOut()
        XCTAssertNil(message)
    }
}
