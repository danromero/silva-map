import XCTest
@testable import Silva

private let worker = "worker@example.com"
private let helper = "helper@example.com"
private let owner = "owner@example.com"
private let guest = "guest@example.com"

/// Follows the rules of `cloud/src/tasks.ts` for everything the phone relies on, speaking the same JSON, and can be made to fail.
@MainActor final class FakeTaskService: TaskAPI {
    typealias Row = [String: Any]
    var roles: [String: TaskRole] = [worker: .worker, helper: .worker, owner: .assigner, guest: .guest]
    var names = [worker: "Sam", helper: "Robin", owner: "Alex"]
    /// Whose phone is asking.
    var who = worker
    var tasks: [String: Row] = [:]
    var completions: [String: Row] = [:]
    var files: [String: Data] = [:]
    var seq = 0
    var now: Double = 1_800_000_000_000
    var pageSize = 200
    var failPull: Error?
    /// Every `since` asked for, in order.
    var pulls: [Int] = []
    /// Every change received, as it arrived.
    var received: [Row] = []
    /// A change with one of these IDs makes the service refuse the whole request, as a malformed one would.
    var malformed: Set<String> = []

    private func text(_ value: Any?) -> String? { value as? String }
    private func next() -> Int { seq += 1; return seq }
    private func addDays(_ day: String, _ days: Int) -> String { TaskDay.adding(days, to: day)! }

    /// What an assigner would have saved on the hosted map.
    @discardableResult func assign(_ title: String, id: String = TaskOp.newID(), to assignee: String? = worker, due: String? = nil, every: Int? = nil, by: String = owner,
                                   place: String? = nil) -> String {
        var change: Row = ["op": "save", "id": id, "title": title, "detail": "", "kind": every == nil ? "once" : "routine"]
        change["every_days"] = every
        change["due_on"] = due
        change["assignee"] = assignee
        change["place_name"] = place
        XCTAssertEqual(apply(change, by), "applied")
        return id
    }

    private func valid(_ change: Row) -> Bool {
        guard let id = text(change["id"]), UUID(uuidString: id) != nil, id == id.lowercased(), !malformed.contains(id) else { return false }
        let day = { (value: Any?) in value == nil || value is NSNull || self.text(value).flatMap { TaskDay.date($0) } != nil }
        switch text(change["op"]) {
        case "save":
            if change["deleted"] as? Bool == true { return true }
            guard let title = text(change["title"]), (1...200).contains(title.utf16.count), let kind = text(change["kind"]), ["once", "routine"].contains(kind) else { return false }
            if kind == "routine", !((change["every_days"] as? Int).map { (1...730).contains($0) } ?? false) { return false }
            return day(change["due_on"]) && (change["latitude"] is NSNull || change["latitude"] == nil) == (change["longitude"] is NSNull || change["longitude"] == nil)
        case "report":
            return change["deleted"] as? Bool == true || text(change["title"]).map { (1...200).contains($0.utf16.count) } == true
        case "complete":
            return text(change["task_id"]).flatMap { UUID(uuidString: $0) } != nil && change["done_at"] is NSNumber && text(change["done_on"]).flatMap { TaskDay.date($0) } != nil
        case "undo", "dismiss", "reopen": return true
        default: return false
        }
    }

    /// `POST /api/tasks`, from whoever's phone this is.
    func push(_ body: Data) -> (status: Int, body: Data) {
        guard let parsed = try? JSONSerialization.jsonObject(with: body) as? Row, let changes = parsed["changes"] as? [Row], changes.count <= 100,
              changes.allSatisfy(valid) else { return (400, Data("Bad change".utf8)) }
        guard roles[who] == .worker || roles[who] == .assigner else { return (403, Data("Forbidden".utf8)) }
        received += changes
        let results = changes.map { ["id": $0["id"]!, "status": apply($0, who)] }
        return (200, try! JSONSerialization.data(withJSONObject: ["results": results]))
    }

    private func apply(_ v: Row, _ email: String) -> String {
        let role = roles[email] ?? .guest
        let id = v["id"] as! String
        func optional(_ key: String) -> Any { v[key] ?? NSNull() }
        switch v["op"] as! String {
        case "save", "report":
            let report = v["op"] as! String == "report"
            if !report && role != .assigner { return "forbidden" }
            let current = tasks[id]
            if report, let current, text(current["created_by"]) != email { return "forbidden" }
            if report, let current, text(current["status"]) != "reported" { return "unchanged" }
            if v["deleted"] as? Bool == true {
                guard var current else { return "missing" }
                if current["deleted"] as! Bool { return "unchanged" }
                current["deleted"] = true
                current["seq"] = next()
                tasks[id] = current
                return "applied"
            }
            let assignee = report ? nil : text(v["assignee"])?.lowercased()
            if let assignee, roles[assignee] != .worker && roles[assignee] != .assigner { return "forbidden" }
            var row: Row = current ?? ["id": id, "created_at": now, "created_by": email]
            row["title"] = v["title"]
            row["detail"] = text(v["detail"]) ?? ""
            for key in ["place_kind", "place_id", "place_name", "latitude", "longitude", "photo_hash"] { row[key] = optional(key) }
            if report {
                row.merge(["kind": "once", "every_days": NSNull(), "due_on": NSNull(), "assignee": NSNull(), "status": "reported"]) { _, new in new }
            } else {
                row["kind"] = v["kind"]
                row["every_days"] = text(v["kind"]) == "routine" ? optional("every_days") : NSNull()
                row["due_on"] = optional("due_on")
                row["assignee"] = assignee ?? NSNull()
                row["status"] = text(current?["status"]) == "done" ? "done" : "open"
            }
            row.merge(["updated_at": now, "updated_by": email, "deleted": false, "seq": next()]) { _, new in new }
            tasks[id] = row
            return "applied"
        case "complete":
            guard var task = tasks[v["task_id"] as! String] else { return "missing" }
            let theirs = text(task["assignee"]) == email || text(task["created_by"]) == email
            if role != .assigner && !(role == .worker && theirs) { return "forbidden" }
            if let existing = completions[id] { return text(existing["done_by"]) == email ? "unchanged" : "forbidden" }
            completions[id] = ["id": id, "task_id": task["id"]!, "done_at": v["done_at"]!, "done_on": v["done_on"]!, "done_by": email, "note": text(v["note"]) ?? "",
                               "photo_hash": optional("photo_hash"), "was_due_on": task["due_on"] ?? NSNull(), "undone": false, "seq": next()]
            if text(task["kind"]) == "routine", let every = task["every_days"] as? Int { task["due_on"] = addDays(v["done_on"] as! String, every) }
            else if text(task["status"]) != "dismissed" { task["status"] = "done" }
            task.merge(["updated_at": v["done_at"]!, "updated_by": email, "seq": next()]) { _, new in new }
            tasks[task["id"] as! String] = task
            return "applied"
        case "undo":
            guard var done = completions[id] else { return "missing" }
            if role != .assigner && text(done["done_by"]) != email { return "forbidden" }
            if done["undone"] as! Bool { return "unchanged" }
            done["undone"] = true
            done["seq"] = next()
            completions[id] = done
            guard var task = tasks[done["task_id"] as! String] else { return "applied" }
            if text(task["kind"]) == "routine" {
                task["due_on"] = done["was_due_on"]
            } else if text(task["status"]) == "done", !completions.values.contains(where: { text($0["task_id"]) == text(task["id"]) && !($0["undone"] as! Bool) }) {
                task["status"] = "open"
            } else { return "applied" }
            task.merge(["updated_at": now, "updated_by": email, "seq": next()]) { _, new in new }
            tasks[task["id"] as! String] = task
            return "applied"
        default:
            if role != .assigner { return "forbidden" }
            guard var task = tasks[id] else { return "missing" }
            let status = text(task["status"]), dismiss = v["op"] as! String == "dismiss"
            guard dismiss ? status == "reported" : status == "done" || status == "dismissed" else { return "unchanged" }
            task.merge(["status": dismiss ? "dismissed" : "open", "updated_at": now, "updated_by": email, "seq": next()]) { _, new in new }
            tasks[id] = task
            return "applied"
        }
    }

    private func canSee(_ task: Row, _ email: String) -> Bool {
        roles[email] == .assigner || (roles[email] == .worker && (text(task["assignee"]) == email || text(task["created_by"]) == email))
    }

    /// `GET /api/tasks?since=`, as JSON, so the phone's reading of it is tested too.
    func page(since: Int) -> Data {
        let role = roles[who] ?? .guest
        guard role != .guest else {
            return try! JSONSerialization.data(withJSONObject: ["role": "guest", "email": who, "people": [Row](), "tasks": [Row](), "completions": [Row](), "cursor": since, "more": false])
        }
        let merged = (tasks.values.map { (seq: $0["seq"] as! Int, task: Optional($0), done: Row?.none) }
            + completions.values.map { (seq: $0["seq"] as! Int, task: Row?.none, done: Optional($0)) }).filter { $0.seq > since }.sorted { $0.seq < $1.seq }
        let page = merged.prefix(pageSize)
        var listed: [Row] = [], done: [Row] = []
        for item in page {
            if let task = item.task {
                listed.append(canSee(task, who) ? task : ["id": task["id"]!, "gone": true, "seq": task["seq"]!])
            } else if var row = item.done, let task = tasks[row["task_id"] as! String], canSee(task, who) || text(row["done_by"]) == who {
                row["was_due_on"] = nil
                done.append(row)
            }
        }
        let people = roles.filter { $0.value != .guest }.map { ["email": $0.key, "name": names[$0.key] ?? String($0.key.split(separator: "@")[0]), "role": $0.value.rawValue] }
            .sorted { $0["name"]! < $1["name"]! }
        return try! JSONSerialization.data(withJSONObject: ["role": role.rawValue, "email": who, "people": people, "tasks": listed, "completions": done,
                                                             "cursor": page.last?.seq ?? since, "more": merged.count > page.count])
    }

    func tasks(since: Int) async throws -> TaskPage {
        pulls.append(since)
        if let failPull { throw failPull }
        return try JSONDecoder().decode(TaskPage.self, from: page(since: since))
    }

    func taskPhoto(hash: String) async throws -> Data {
        guard let data = files[hash] else { throw CloudError.refused(404) }
        return data
    }
}

/// Stands in for the system's background session. Like it, this holds requests while there's no signal, and delivers their answers
/// to whichever store is listening when they come, which after a relaunch is a new one.
@MainActor final class FakeUploads: TaskUploader {
    struct Held { var upload: TaskUpload; var body: Data }
    var finished: ((TaskUploadResult) -> Void)?
    let service: FakeTaskService
    var held: [Held] = []
    var started: [TaskUpload] = []
    var cancelled: [String] = []
    /// Answer with this status instead of asking the service.
    var answer: Int?
    /// The service gets the request, and the answer never comes back.
    var loseAnswer = false
    /// Nothing is handed to the system, as with no token.
    var refuse = false

    init(service: FakeTaskService) { self.service = service }

    func outstanding() async -> Set<String> { Set(held.map(\.upload.key)) }

    func start(_ upload: TaskUpload) -> Bool {
        guard !refuse else { return false }
        started.append(upload)
        held.append(Held(upload: upload, body: (try? Data(contentsOf: upload.file)) ?? Data()))
        return true
    }

    func cancel(_ key: String) {
        cancelled.append(key)
        held.removeAll { $0.upload.key == key }
    }

    /// Signal comes back: everything held when it does is sent, in the order it was handed over.
    func deliver() {
        let sending = held
        for next in sending where held.contains(where: { $0.upload.key == next.upload.key }) {
            held.removeAll { $0.upload.key == next.upload.key }
            var result = TaskUploadResult(key: next.upload.key, status: answer)
            if answer == nil, next.upload.method == "POST" {
                let reply = service.push(next.body)
                result.status = reply.status
                result.body = reply.body
            } else if answer == nil {
                XCTAssertEqual(CloudSync.sha256(next.body), next.upload.path.split(separator: "/").last.map(String.init))
                service.files[String(next.upload.path.split(separator: "/").last!)] = next.body
                result.status = 204
            }
            if loseAnswer { result.status = nil; result.body = Data() }
            finished?(result)
        }
    }

    /// The JSON of every change in the requests being held.
    var heldChanges: [[String: Any]] {
        held.filter { $0.upload.method == "POST" }.flatMap { ((try? JSONSerialization.jsonObject(with: $0.body)) as? [String: Any])?["changes"] as? [[String: Any]] ?? [] }
    }
}

@MainActor final class TasksTests: XCTestCase {
    var directory: URL!
    var service: FakeTaskService!
    var uploads: FakeUploads!
    /// 2:30 in the afternoon in Chicago on November 10, 2026.
    var now = Date(timeIntervalSince1970: 1_794_342_600)
    let zone = TimeZone(identifier: "America/Chicago")!
    let jpeg = UIGraphicsImageRenderer(size: CGSize(width: 300, height: 400)).jpegData(withCompressionQuality: 0.8) { context in
        UIColor.brown.setFill(); context.fill(CGRect(x: 0, y: 0, width: 300, height: 400))
    }

    override func setUp() async throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        service = FakeTaskService()
        uploads = FakeUploads(service: service)
    }

    override func tearDown() async throws { try? FileManager.default.removeItem(at: directory) }

    /// A phone as it is after a launch: whatever was saved, and the same system holding whatever it was given.
    func phone(connected: Bool = true) -> TaskStore {
        let store = TaskStore(directory: directory, uploads: uploads)
        if connected { store.connection = { [service] in service } }
        store.clock = { [unowned self] in self.now }
        store.timeZone = { [zone] in zone }
        return store
    }

    /// Lets the read that follows an answer finish.
    func settle(_ store: TaskStore) async {
        await store.followUp?.value
        await store.followUp?.value
    }

    func saved() throws -> TaskState {
        try JSONDecoder().decode(TaskState.self, from: Data(contentsOf: directory.appendingPathComponent("tasks.json")))
    }

    func testTheListOpensAfterARelaunchWithNoSignal() async throws {
        let birch = service.assign("Clear the downed birch", due: "2026-11-10")
        service.assign("Rake the front beds", due: "2026-11-12", by: owner, place: "House")
        do {
            let store = phone()
            XCTAssertNil(store.role, "Nothing is known until the service says")
            await store.sync()
            XCTAssertEqual(store.role, .worker)
        }
        service.failPull = URLError(.notConnectedToInternet)
        let store = phone()
        XCTAssertEqual(store.role, .worker, "The role is there at launch, before any answer")
        XCTAssertEqual(store.board.today(for: store.me, on: store.today).map(\.id), [birch])
        XCTAssertEqual(store.board.upcoming(for: store.me, on: store.today).map(\.title), ["Rake the front beds"])
        XCTAssertEqual(store.name(of: owner), "Alex")
        await store.sync()
        XCTAssertEqual(store.board.tasks.count, 2, "A failed read changes nothing")
        // What was checked off with no signal is still there, and still waiting, after another relaunch.
        XCTAssertNotNil(store.checkOff(birch))
        let again = phone()
        XCTAssertEqual(again.waiting, 1)
        XCTAssertEqual(again.board.tasks[birch]?.status, .done)
        XCTAssertTrue(again.board.today(for: again.me, on: again.today).isEmpty)
    }

    func testTodayIsWorkedOutFromThePhonesOwnDate() async throws {
        // Half past eleven at night in Chicago, which is already the 11th in UTC.
        now = Date(timeIntervalSince1970: 1_794_375_000)
        let overdue = service.assign("Overdue", due: "2026-11-08")
        let today = service.assign("Today", due: "2026-11-10")
        service.assign("Tomorrow", due: "2026-11-11")
        let anytime = service.assign("Any time")
        service.assign("Someone else's", to: helper, due: "2026-11-10")
        let mowing = service.assign("Mow the lower meadow", due: "2026-11-09", every: 14)
        let store = phone()
        await store.sync()
        XCTAssertEqual(store.today, "2026-11-10")
        XCTAssertEqual(store.board.today(for: worker, on: store.today).map(\.id), [overdue, mowing, today, anytime], "Oldest first, then whatever has no date")
        XCTAssertEqual(store.board.upcoming(for: worker, on: store.today).map(\.title), ["Tomorrow"])

        // A routine task stays open and moves on from the day it was done.
        let done = try XCTUnwrap(store.checkOff(mowing))
        XCTAssertEqual(store.board.tasks[mowing]?.status, .open)
        XCTAssertEqual(store.board.tasks[mowing]?.dueOn, "2026-11-24")
        XCTAssertEqual(store.board.checkOffs[done]?.doneOn, "2026-11-10", "The day it is here, not in UTC")
        XCTAssertFalse(store.board.today(for: worker, on: store.today).contains { $0.id == mowing })
        XCTAssertEqual(store.board.doneToday(for: worker, on: store.today).map(\.task.id), [mowing])
        XCTAssertFalse(store.board.upcoming(for: worker, on: store.today).contains { $0.id == mowing }, "Done today, so it isn't listed twice")

        // The service agrees once it hears.
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.tasks[mowing]?["due_on"] as? String, "2026-11-24")
        XCTAssertEqual(store.state.board.tasks[mowing]?.dueOn, "2026-11-24")

        // An hour later it's the 11th here too: tomorrow's work is today's, and the mowing waits in Upcoming until it's due.
        now += 3600
        XCTAssertEqual(store.today, "2026-11-11")
        XCTAssertTrue(store.board.today(for: worker, on: store.today).contains { $0.title == "Tomorrow" })
        XCTAssertEqual(store.board.upcoming(for: worker, on: store.today).map(\.id), [mowing])
        XCTAssertTrue(store.board.doneToday(for: worker, on: store.today).isEmpty)
        now += 13 * 86_400
        XCTAssertTrue(store.board.today(for: worker, on: store.today).contains { $0.id == mowing })
    }

    func testACheckOffWithNoSignalIsHandedOverAtOnceAndSyncsLater() async throws {
        let birch = service.assign("Clear the downed birch", due: "2026-11-10")
        let store = phone()
        await store.sync()
        service.failPull = URLError(.notConnectedToInternet)

        let done = try XCTUnwrap(store.checkOff(birch, note: "Bucked and stacked"))
        XCTAssertEqual(store.board.tasks[birch]?.status, .done, "Done here at once")
        XCTAssertEqual(store.waiting, 1)
        XCTAssertEqual(uploads.held.count, 1, "With the system the moment it was made, not at the next launch")
        XCTAssertEqual(uploads.held[0].upload.method, "POST")
        XCTAssertEqual(uploads.held[0].upload.path, "api/tasks")
        XCTAssertEqual(uploads.held[0].upload.contentType, "application/json")
        XCTAssertTrue(service.completions.isEmpty)
        XCTAssertEqual(try saved().outbox.map(\.id), [done], "And saved, in case the app is gone before signal returns")

        // The phone is pocketed and the app killed. Signal returns, and the system relaunches the app only to hear the answer.
        let relaunched = phone()
        service.failPull = nil
        uploads.deliver()
        XCTAssertEqual(service.completions[done]?["note"] as? String, "Bucked and stacked")
        XCTAssertEqual(service.tasks[birch]?["status"] as? String, "done")
        XCTAssertEqual(relaunched.waiting, 0)
        XCTAssertTrue(try saved().outbox.isEmpty, "Recorded even if the app is suspended again straight away")
        XCTAssertNil(try saved().inFlight)
        await settle(relaunched)
        XCTAssertEqual(relaunched.board.tasks[birch]?.status, .done)
        XCTAssertTrue(uploads.held.isEmpty)
        XCTAssertEqual(service.received.count, 1)
    }

    func testChangesMadeWithNoSignalWaitAsOneRequestInTheOrderTheyWereMade() async throws {
        let birch = service.assign("Clear the downed birch"), beds = service.assign("Rake the front beds")
        let store = phone()
        await store.sync()
        let first = try XCTUnwrap(store.checkOff(birch))
        let second = try XCTUnwrap(store.checkOff(beds))
        XCTAssertTrue(store.takeBack(first))
        XCTAssertEqual(uploads.held.count, 1, "One request says it all, so nothing depends on the app waking up to send a second")
        XCTAssertEqual(uploads.cancelled.count, 2)
        XCTAssertEqual(uploads.heldChanges.map { $0["op"] as? String }, ["complete", "complete", "undo"])
        XCTAssertEqual(uploads.heldChanges.map { $0["id"] as? String }, [first, second, first])
        await store.sync()
        await store.sync()
        XCTAssertEqual(uploads.started.count, 3, "Looking again doesn't hand the same request over twice")

        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.tasks[birch]?["status"] as? String, "open")
        XCTAssertEqual(service.tasks[beds]?["status"] as? String, "done")
        XCTAssertEqual(service.completions[first]?["undone"] as? Bool, true)
        XCTAssertEqual(store.waiting, 0)
        XCTAssertEqual(store.board.today(for: worker, on: store.today).map(\.id), [birch])
    }

    func testSendingAgainAfterAFailureDoesNotCheckOffTwice() async throws {
        let birch = service.assign("Clear the downed birch")
        let store = phone()
        await store.sync()
        let done = try XCTUnwrap(store.checkOff(birch))

        // The service takes it, and the answer is lost on the way back.
        uploads.loseAnswer = true
        uploads.deliver()
        XCTAssertEqual(service.completions.count, 1)
        XCTAssertEqual(store.waiting, 1, "Unanswered, so still waiting")
        XCTAssertEqual(uploads.held.count, 1, "Handed straight back to the system")
        XCTAssertEqual(uploads.held[0].upload.notBefore, now.addingTimeInterval(30), "After a short wait")
        uploads.deliver()
        XCTAssertEqual(uploads.held[0].upload.notBefore, now.addingTimeInterval(60), "Which doubles")

        uploads.loseAnswer = false
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.received.count, 3)
        XCTAssertEqual(Array(service.completions.keys), [done], "Sent three times, checked off once")
        XCTAssertEqual(store.waiting, 0)
        XCTAssertEqual(store.state.failures, 0)
        XCTAssertTrue(uploads.held.isEmpty)
    }

    func testARequestThatCouldNotBeHandedOverIsNotCountedAsWaitingWithTheSystem() async throws {
        let birch = service.assign("Clear the downed birch")
        let store = phone()
        await store.sync()
        uploads.refuse = true
        let done = try XCTUnwrap(store.checkOff(birch))
        XCTAssertTrue(uploads.held.isEmpty)
        XCTAssertNil(try saved().inFlight, "Nothing is with the system, so nothing is waiting on it")
        XCTAssertEqual(try saved().outbox.map(\.id), [done], "The change is kept to send")
        let bodies = (try? FileManager.default.contentsOfDirectory(atPath: directory.appendingPathComponent("task-uploads").path)) ?? []
        XCTAssertTrue(bodies.isEmpty, "Its request body isn't left behind")

        uploads.refuse = false
        await store.sync()
        XCTAssertEqual(uploads.held.count, 1, "Handed over at the next chance")
        uploads.deliver()
        await settle(store)
        XCTAssertNotNil(service.completions[done])
        XCTAssertEqual(store.waiting, 0)
    }

    /// The same for a waypoint's photo, a check-off's and a report's.
    func testACameraPhotoIsKeptNoLongerThan2048PixelsOnItsLongEdge() async throws {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let camera = UIGraphicsImageRenderer(size: CGSize(width: 4032, height: 3024), format: format).image { context in
            UIColor.green.setFill(); context.fill(CGRect(x: 0, y: 0, width: 4032, height: 3024))
        }
        let encoded = await TaskStore.encodedPhoto(camera)
        let data = try XCTUnwrap(encoded)
        let kept = try XCTUnwrap(UIImage(data: data))
        XCTAssertEqual(kept.size.width * kept.scale, 2048)
        XCTAssertEqual(kept.size.height * kept.scale, 1536)
        let noPhoto = await TaskStore.encodedPhoto(nil)
        XCTAssertNil(noPhoto)
    }

    func testAForceQuitLosesTheRequestAndTheNextLaunchSendsItAgain() async throws {
        let birch = service.assign("Clear the downed birch")
        do {
            let store = phone()
            await store.sync()
            XCTAssertNotNil(store.checkOff(birch))
        }
        // Force-quitting makes iOS cancel what it was holding, and it doesn't relaunch the app.
        uploads.held = []
        let store = phone()
        XCTAssertEqual(store.waiting, 1)
        await store.sync()
        XCTAssertEqual(uploads.held.count, 1)
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.completions.count, 1)
        XCTAssertEqual(store.waiting, 0)
    }

    func testTasksTakenAwayOrDeletedLeaveTheList() async throws {
        let birch = service.assign("Clear the downed birch"), beds = service.assign("Rake the front beds"), gate = service.assign("Oil the gate")
        let store = phone()
        await store.sync()
        let done = try XCTUnwrap(store.checkOff(gate))
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(store.board.tasks.count, 3)

        service.assign("Clear the downed birch", id: birch, to: helper)
        service.assign("Oil the gate", id: gate, to: helper)
        service.who = owner
        XCTAssertEqual(service.push(Data(#"{"changes":[{"op":"save","id":"\#(beds)","deleted":true}]}"#.utf8)).status, 200)
        service.who = worker
        await store.sync()
        XCTAssertTrue(store.board.tasks.isEmpty, "One handed to someone else arrives as gone, and a deleted one as deleted")
        XCTAssertNil(store.board.checkOffs[done], "A check-off goes with its task")
        XCTAssertTrue(try saved().board.tasks.isEmpty)
        XCTAssertTrue(try saved().board.checkOffs.isEmpty)
    }

    func testChangesTheServiceWillNeverTakeAreDroppedAndTheListIsReadAgain() async throws {
        let birch = service.assign("Clear the downed birch"), beds = service.assign("Rake the front beds"), gate = service.assign("Oil the gate")
        let store = phone()
        await store.sync()
        // While the phone has no signal, one task is handed to someone else and another is gone from the service altogether.
        service.assign("Clear the downed birch", id: birch, to: helper)
        service.tasks[beds] = nil
        service.failPull = URLError(.notConnectedToInternet)
        let refused = try XCTUnwrap(store.checkOff(birch)), lost = try XCTUnwrap(store.checkOff(beds)), fine = try XCTUnwrap(store.checkOff(gate))
        XCTAssertEqual(store.waiting, 3)
        service.failPull = nil
        service.pulls = []

        uploads.deliver()
        XCTAssertEqual(store.waiting, 0, "Forbidden and missing are answers, so neither is sent again")
        XCTAssertTrue(uploads.held.isEmpty)
        await settle(store)
        XCTAssertEqual(service.received.count, 3)
        XCTAssertEqual(Array(service.completions.keys), [fine])
        XCTAssertEqual(service.pulls.first, 0, "Everything is read again, rather than trusting the phone's copy")
        XCTAssertNil(store.board.tasks[birch])
        XCTAssertNil(store.board.tasks[beds])
        XCTAssertNil(store.board.checkOffs[refused])
        XCTAssertNil(store.board.checkOffs[lost])
        XCTAssertEqual(store.board.tasks[gate]?.status, .done)
        XCTAssertFalse(store.state.needsResync)
    }

    func testTakingACheckOffBackBeforeItWasSent() async throws {
        let birch = service.assign("Clear the downed birch"), mowing = service.assign("Mow the lower meadow", due: "2026-11-09", every: 14)
        let store = phone()
        await store.sync()
        let one = try XCTUnwrap(store.checkOff(birch)), two = try XCTUnwrap(store.checkOff(mowing))
        XCTAssertTrue(store.takeBack(one))
        XCTAssertTrue(store.takeBack(two))
        XCTAssertFalse(store.takeBack(one), "There's nothing left to take back")
        XCTAssertEqual(store.board.tasks[birch]?.status, .open)
        XCTAssertEqual(store.board.tasks[mowing]?.dueOn, "2026-11-09", "A routine task goes back to the date it had")
        XCTAssertTrue(store.board.doneToday(for: worker, on: store.today).isEmpty)
        XCTAssertEqual(store.waiting, 4)

        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.received.map { $0["op"] as? String }, ["complete", "complete", "undo", "undo"])
        XCTAssertEqual(service.tasks[birch]?["status"] as? String, "open")
        XCTAssertEqual(service.tasks[mowing]?["due_on"] as? String, "2026-11-09")
        XCTAssertEqual(store.board.today(for: worker, on: store.today).map(\.id), [mowing, birch])
        XCTAssertEqual(store.waiting, 0)
    }

    func testTakingACheckOffBackAfterItWasSent() async throws {
        let birch = service.assign("Clear the downed birch"), mowing = service.assign("Mow the lower meadow", due: "2026-11-09", every: 14)
        let store = phone()
        await store.sync()
        let one = try XCTUnwrap(store.checkOff(birch)), two = try XCTUnwrap(store.checkOff(mowing))
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.tasks[birch]?["status"] as? String, "done")
        XCTAssertEqual(service.tasks[mowing]?["due_on"] as? String, "2026-11-24")

        // After a relaunch too, when the phone has only what it saved.
        let later = phone()
        XCTAssertTrue(later.takeBack(one))
        XCTAssertTrue(later.takeBack(two))
        XCTAssertEqual(later.board.tasks[birch]?.status, .open)
        XCTAssertEqual(later.board.tasks[mowing]?.dueOn, "2026-11-09")
        uploads.deliver()
        await settle(later)
        XCTAssertEqual(service.tasks[birch]?["status"] as? String, "open")
        XCTAssertEqual(service.tasks[mowing]?["due_on"] as? String, "2026-11-09")
        XCTAssertEqual(later.board.today(for: worker, on: later.today).map(\.id), [mowing, birch])
    }

    func testANoteAddedAfterCheckingOffReplacesTheCheckOff() async throws {
        let birch = service.assign("Clear the downed birch")
        let store = phone()
        await store.sync()
        let first = try XCTUnwrap(store.checkOff(birch))
        uploads.deliver()
        await settle(store)
        now += 600
        let second = try XCTUnwrap(store.annotate(first, note: "  Stacked by the gate  ", photo: nil))
        XCTAssertEqual(store.board.history(of: birch).map(\.id), [second])
        XCTAssertEqual(store.board.history(of: birch).first?.note, "Stacked by the gate")
        XCTAssertEqual(store.board.checkOffs[second]?.doneAt, store.board.checkOffs[first]?.doneAt, "Done when it was done, not when the note was written")
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.completions[first]?["undone"] as? Bool, true)
        XCTAssertEqual(service.completions[second]?["note"] as? String, "Stacked by the gate")
        XCTAssertEqual(service.tasks[birch]?["status"] as? String, "done")
    }

    func testAGuestSeesNothingAndIsAskedAboutOnlyOnceADay() async throws {
        service.assign("Clear the downed birch", to: worker)
        service.who = guest
        let store = phone()
        let model = AppModel(directory: directory, startClock: false, cloudAPI: FakeCloud(), tasks: store)
        model.gps.onLocations = nil
        XCTAssertNil(model.taskRole)
        await store.sync()
        XCTAssertEqual(store.state.role, .guest)
        XCTAssertFalse(store.isOn)
        XCTAssertNil(model.taskRole, "No button and no section")
        XCTAssertEqual(model.taskCount, 0)
        XCTAssertTrue(store.board.tasks.isEmpty)
        XCTAssertNil(store.checkOff(TaskOp.newID()))
        XCTAssertFalse(store.report(title: "Tree down", detail: "", place: TaskPlace()))
        XCTAssertTrue(uploads.started.isEmpty, "A guest's phone sends nothing")

        await store.sync()
        now += 23 * 3600
        await store.sync()
        XCTAssertEqual(service.pulls, [0], "One read said guest, and that's all for a day")
        let relaunched = phone()
        await relaunched.sync()
        XCTAssertEqual(service.pulls, [0], "Even across a relaunch")
        now += 2 * 3600
        await relaunched.sync()
        XCTAssertEqual(service.pulls, [0, 0])

        // Given work later, they get it at the next read.
        service.roles[guest] = .worker
        service.assign("Stack the firewood", to: guest)
        now += 25 * 3600
        await relaunched.sync()
        XCTAssertEqual(relaunched.role, .worker)
        XCTAssertEqual(relaunched.board.today(for: guest, on: relaunched.today).map(\.title), ["Stack the firewood"])
    }

    func testAPhoneThatIsNotConnectedOrIsOnTheSampleShowsNothing() async throws {
        service.assign("Clear the downed birch")
        let store = phone(connected: false)
        await store.sync()
        store.resume()
        XCTAssertTrue(service.pulls.isEmpty, "Nothing is asked for")
        XCTAssertNil(store.role)

        // Tasks already on the phone disappear with the connection, and with the sample map.
        let connected = phone()
        await connected.sync()
        let model = AppModel(directory: directory, startClock: false, cloudAPI: FakeCloud(), tasks: connected)
        model.gps.onLocations = nil
        XCTAssertEqual(model.taskRole, .worker)
        XCTAssertEqual(model.taskCount, 1)
        model.useSample()
        XCTAssertNil(model.taskRole)
        model.leaveSample()
        connected.connection = { nil }
        XCTAssertNil(model.taskRole)
        XCTAssertNil(connected.checkOff(connected.board.tasks.keys.first!))
    }

    func testWhenSomeoneElseConnectsThePhoneNothingOfTheFirstPersonsIsKeptOrSent() async throws {
        let birch = service.assign("Clear the downed birch")
        service.assign("Split the kindling", to: helper)
        let store = phone()
        await store.sync()
        service.failPull = URLError(.notConnectedToInternet)
        XCTAssertNotNil(store.checkOff(birch))
        service.failPull = nil
        service.who = helper
        await store.sync()
        XCTAssertEqual(store.me, helper)
        XCTAssertEqual(store.board.tasks.values.map(\.title), ["Split the kindling"])
        XCTAssertEqual(store.waiting, 0)
        XCTAssertTrue(uploads.held.isEmpty)
        XCTAssertTrue(service.completions.isEmpty)
    }

    func testRequestBodiesMatchTheContract() async throws {
        // An assigner's phone: add a routine task on a trail, edit nothing else, then delete, dismiss and reopen.
        service.who = owner
        let store = phone()
        await store.sync()
        XCTAssertEqual(store.role, .assigner)
        var draft = TaskDraft(store: store)
        XCTAssertEqual(draft.assignee, nil, "Two workers, so nobody is assumed")
        draft.title = "  Clear the downed birch "
        draft.detail = "Buck it and stack it by the gate."
        draft.everyDays = 14
        draft.dueOn = "2026-11-12"
        draft.assignee = worker
        draft.place = TaskPlace(kind: "trail", id: "network-0123", name: "Armadillo Path", latitude: 36.756, longitude: -92.142)
        XCTAssertTrue(store.save(draft))
        var plain = TaskDraft(store: store)
        plain.title = "Rake the front beds"
        plain.place = TaskPlace(name: "House")
        XCTAssertTrue(store.save(plain))
        XCTAssertTrue(store.delete(plain.id))
        XCTAssertTrue(store.dismiss(draft.id))
        XCTAssertTrue(store.reopen(draft.id))
        let null = NSNull()
        let expected: [NSDictionary] = [
            ["op": "save", "id": draft.id, "title": "Clear the downed birch", "detail": "Buck it and stack it by the gate.", "kind": "routine", "every_days": 14,
             "due_on": "2026-11-12", "assignee": worker, "place_kind": "trail", "place_id": "network-0123", "place_name": "Armadillo Path",
             "latitude": 36.756, "longitude": -92.142, "photo_hash": null],
            ["op": "save", "id": plain.id, "title": "Rake the front beds", "detail": "", "kind": "once", "every_days": null, "due_on": null, "assignee": null,
             "place_kind": null, "place_id": null, "place_name": "House", "latitude": null, "longitude": null, "photo_hash": null],
            ["op": "save", "id": plain.id, "deleted": true],
            ["op": "dismiss", "id": draft.id],
            ["op": "reopen", "id": draft.id],
        ]
        XCTAssertEqual(uploads.heldChanges as [NSDictionary], expected)
        XCTAssertEqual(uploads.held.count, 1)
        XCTAssertEqual(Set(try XCTUnwrap(JSONSerialization.jsonObject(with: uploads.held[0].body) as? [String: Any]).keys), ["changes"])
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.received.count, 5, "The service takes every one")
        XCTAssertEqual(store.waiting, 0)

        // A worker's phone: check off with a note and a photo, take it back, and report something.
        service.who = worker
        uploads.started = []
        let handset = phone()
        await handset.sync()
        XCTAssertEqual(handset.role, .worker)
        let done = try XCTUnwrap(handset.checkOff(draft.id, note: "Done before lunch", photo: jpeg))
        XCTAssertTrue(handset.takeBack(done))
        let report = TaskOp.newID()
        XCTAssertTrue(handset.report(id: report, title: "Tree down across Bison Way", detail: "", place: TaskPlace(kind: "point", latitude: 36.756, longitude: -92.142), photo: jpeg))
        XCTAssertTrue(handset.withdraw(report))
        let hash = CloudSync.sha256(jpeg)
        let sent: [NSDictionary] = [
            ["op": "complete", "id": done, "task_id": draft.id, "done_at": 1_794_342_600_000 as Double, "done_on": "2026-11-10", "note": "Done before lunch", "photo_hash": hash],
            ["op": "undo", "id": done],
            ["op": "report", "id": report, "title": "Tree down across Bison Way", "detail": "", "place_kind": "point", "place_id": null, "place_name": null,
             "latitude": 36.756, "longitude": -92.142, "photo_hash": hash],
            ["op": "report", "id": report, "deleted": true],
        ]
        XCTAssertEqual(handset.me, worker)
        XCTAssertEqual(uploads.heldChanges as [NSDictionary], sent)
        let photo = try XCTUnwrap(uploads.held.first { $0.upload.method == "PUT" })
        XCTAssertEqual(photo.upload.path, "api/files/\(hash)")
        XCTAssertEqual(photo.upload.contentType, "image/jpeg")
        XCTAssertEqual(photo.body, jpeg)
        XCTAssertEqual(uploads.held.filter { $0.upload.method == "PUT" }.count, 1, "The same photo isn't sent twice")
        for id in [done, report, draft.id] { XCTAssertEqual(id, id.lowercased(), "The service only accepts lowercase IDs") }
        uploads.deliver()
        await settle(handset)
        XCTAssertEqual(service.received.count, 9)
        XCTAssertEqual(handset.waiting, 0)
    }

    func testAPhotoGoesUpByItselfAndTheRecordNeverWaitsForIt() async throws {
        let birch = service.assign("Clear the downed birch")
        let store = phone()
        await store.sync()
        let done = try XCTUnwrap(store.checkOff(birch, photo: jpeg))
        let hash = CloudSync.sha256(jpeg)
        XCTAssertEqual(store.board.checkOffs[done]?.photoHash, hash)
        XCTAssertEqual(try Data(contentsOf: store.photoFile(hash)), jpeg, "Saved on the phone first")
        XCTAssertEqual(store.waiting, 2, "The check-off and its photo")
        XCTAssertEqual(Set(uploads.held.map(\.upload.method)), ["POST", "PUT"])

        // The record gets through and the photo doesn't.
        let photo = try XCTUnwrap(uploads.held.first { $0.upload.method == "PUT" })
        uploads.held.removeAll { $0.upload.method == "PUT" }
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.completions[done]?["photo_hash"] as? String, hash)
        XCTAssertNil(service.files[hash])
        XCTAssertEqual(store.waiting, 1)
        // The service failing on the photo only means trying again, later each time.
        uploads.held = [photo]
        uploads.answer = 503
        uploads.deliver()
        XCTAssertEqual(uploads.held.count, 1)
        XCTAssertEqual(uploads.held[0].upload.notBefore, now.addingTimeInterval(30))
        uploads.answer = nil
        uploads.deliver()
        XCTAssertEqual(service.files[hash], jpeg)
        XCTAssertEqual(store.waiting, 0)
        XCTAssertTrue(FileManager.default.fileExists(atPath: store.photoFile(hash).path), "Kept to show on this phone")

        // Another phone sees nothing until the photo has arrived, and then keeps its own copy.
        let elsewhere = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: elsewhere, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: elsewhere) }
        let other = TaskStore(directory: elsewhere, uploads: NoTaskUploads())
        other.connection = { [service] in service }
        service.files[hash] = nil
        let absent = await other.photo(hash)
        XCTAssertNil(absent, "Absent, not an error, while the service answers 404")
        service.files[hash] = jpeg
        let fetched = await other.photo(hash)
        XCTAssertEqual(try Data(contentsOf: XCTUnwrap(fetched)), jpeg)
        service.files[hash] = nil
        let kept = await other.photo(hash)
        XCTAssertNotNil(kept, "Read from the phone from then on")
    }

    func testARefusedTokenStopsSendingUntilAReadSucceeds() async throws {
        let birch = service.assign("Clear the downed birch")
        let store = phone()
        await store.sync()
        XCTAssertNotNil(store.checkOff(birch))
        // Access turns the request away, and reading is turned away too.
        service.failPull = CloudError.refused(403)
        uploads.answer = 403
        uploads.deliver()
        await settle(store)
        XCTAssertTrue(store.state.refused)
        XCTAssertEqual(store.waiting, 1, "The change is kept")
        XCTAssertTrue(uploads.held.isEmpty, "And not sent over and over")
        await store.sync()
        XCTAssertTrue(uploads.held.isEmpty)
        XCTAssertEqual(store.board.tasks[birch]?.status, .done)

        // A page that isn't from the service, which is where Access sends a device it doesn't know, counts the same.
        XCTAssertEqual(TaskUploadResult(key: "ops:x", status: 200, body: Data("<html>".utf8), offService: true).answer, .refused)
        XCTAssertEqual(TaskUploadResult(key: "ops:x", status: nil).answer, .failed)

        // Once a read works again, what was waiting goes.
        service.failPull = nil
        uploads.answer = nil
        await store.sync()
        XCTAssertFalse(store.state.refused)
        XCTAssertEqual(uploads.held.count, 1)
        XCTAssertNotNil(uploads.held[0].upload.notBefore, "Not at once, in case it's refused again")
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.completions.count, 1)
        XCTAssertEqual(store.waiting, 0)
    }

    func testOneChangeTheServiceCallsMalformedDoesNotHoldUpTheRest() async throws {
        let birch = service.assign("Clear the downed birch"), beds = service.assign("Rake the front beds"), gate = service.assign("Oil the gate")
        let store = phone()
        await store.sync()
        let one = try XCTUnwrap(store.checkOff(birch)), two = try XCTUnwrap(store.checkOff(beds)), three = try XCTUnwrap(store.checkOff(gate))
        service.malformed = [two]
        // The whole request is refused, so the changes go one at a time and only the bad one is dropped.
        for _ in 0..<5 { uploads.deliver() }
        await settle(store)
        XCTAssertEqual(Set(service.completions.keys), [one, three])
        XCTAssertEqual(store.waiting, 0)
        XCTAssertNil(store.state.batchLimit)
        XCTAssertTrue(uploads.held.isEmpty)
        XCTAssertEqual(store.board.tasks[beds]?.status, .open, "The phone goes back to what the service has")
    }

    func testMoreChangesThanOneRequestHoldsGoInOrder() async throws {
        service.who = owner
        let store = phone()
        await store.sync()
        var titles: [String] = []
        for index in 0..<130 {
            var draft = TaskDraft(store: store)
            draft.title = "Task \(index)"
            titles.append(draft.title)
            XCTAssertTrue(store.save(draft))
        }
        XCTAssertEqual(uploads.heldChanges.count, 100)
        uploads.deliver()
        XCTAssertEqual(uploads.heldChanges.count, 30, "The rest follow once the first hundred are answered")
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.received.map { $0["title"] as? String }, titles)
        XCTAssertEqual(store.waiting, 0)
    }

    func testAnAssignersListIsGroupedAndAReportBecomesATask() async throws {
        let due = service.assign("Clear the downed birch", due: "2026-11-09")
        let anytime = service.assign("Oil the gate", to: nil)
        let later = service.assign("Rake the front beds", due: "2026-11-20", place: "House")
        let routine = service.assign("Mow the lower meadow", due: "2026-11-18", every: 14)
        let routineDue = service.assign("Check the culverts", due: "2026-11-10", every: 30)
        let unscheduled = service.assign("Check the fences", every: 30)
        let finished = service.assign("Stack the firewood", due: "2026-11-08")
        service.who = worker
        let found = TaskOp.newID()
        let body = try TaskOp.body([
            TaskOp(op: .report, id: found, title: "Tree down across Bison Way", place: TaskPlace(kind: "point", latitude: 36.756, longitude: -92.142), photoHash: String(repeating: "a", count: 64)),
            TaskOp(op: .complete, id: TaskOp.newID(), taskID: finished, doneAt: 1_794_300_000_000, doneOn: "2026-11-10", note: "All of it"),
        ])
        XCTAssertEqual(service.push(body).status, 200)

        service.who = owner
        let store = phone()
        await store.sync()
        let groups = store.board.groups(on: store.today)
        XCTAssertEqual(groups.reports.map(\.id), [found])
        XCTAssertEqual(groups.due.map(\.id), [due, routineDue, unscheduled, anytime], "As on the hosted map: due today or earlier, oldest first, then anything with no date")
        XCTAssertEqual(groups.later.map(\.id), [later])
        XCTAssertEqual(groups.routine.map(\.id), [routine])
        XCTAssertEqual(groups.done.map(\.task.id), [finished])
        XCTAssertEqual(groups.done.first?.checkOff.note, "All of it")
        XCTAssertEqual(store.name(of: groups.done.first?.checkOff.doneBy), "Sam")
        XCTAssertEqual(store.workers.map(\.name), ["Robin", "Sam"])

        // Accepting keeps the report's words and spot, and makes it ordinary work for whoever it's given to.
        var draft = TaskDraft(accepting: try XCTUnwrap(store.board.tasks[found]), store: store)
        XCTAssertEqual(draft.place.coordinate, Coordinate(latitude: 36.756, longitude: -92.142))
        draft.assignee = worker
        XCTAssertTrue(store.save(draft))
        XCTAssertEqual(store.board.tasks[found]?.status, .open)
        XCTAssertTrue(store.board.groups(on: store.today).reports.isEmpty)
        // An assigner can check work off, reopen it and delete it.
        XCTAssertNotNil(store.checkOff(due))
        XCTAssertTrue(store.reopen(finished))
        XCTAssertTrue(store.delete(later))
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.tasks[found]?["status"] as? String, "open")
        XCTAssertEqual(service.tasks[found]?["created_by"] as? String, worker, "It stays its reporter's")
        XCTAssertEqual(service.tasks[found]?["assignee"] as? String, worker)
        XCTAssertEqual(service.tasks[found]?["photo_hash"] as? String, String(repeating: "a", count: 64), "A save replaces every field, so the photo is sent again")
        XCTAssertEqual(service.tasks[due]?["status"] as? String, "done")
        XCTAssertEqual(service.tasks[finished]?["status"] as? String, "open")
        XCTAssertEqual(service.tasks[later]?["deleted"] as? Bool, true)
        XCTAssertNil(store.board.tasks[later])
        XCTAssertEqual(store.waiting, 0)
    }

    func testAWorkersReportWaitsAndCanBeWithdrawn() async throws {
        let store = phone()
        await store.sync()
        let report = TaskOp.newID()
        XCTAssertTrue(store.report(id: report, title: "Washout below the culvert", detail: "About two feet across.", place: TaskPlace(kind: "point", name: "Zone 4", latitude: 36.756, longitude: -92.142)))
        let stamp = now.timeIntervalSince1970 * 1000
        XCTAssertEqual(store.board.reports(by: worker, at: stamp).map(\.status), [.reported])
        XCTAssertTrue(store.board.today(for: worker, on: store.today).isEmpty, "A report isn't work for anyone yet")
        // Only an assigner's phone offers these, and a worker's doesn't even queue them.
        XCTAssertFalse(store.save(TaskDraft(try XCTUnwrap(store.board.tasks[report]))))
        XCTAssertFalse(store.dismiss(report))
        XCTAssertFalse(store.delete(report))
        XCTAssertEqual(store.waiting, 1)
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.tasks[report]?["status"] as? String, "reported")
        XCTAssertEqual(service.tasks[report]?["place_name"] as? String, "Zone 4")
        XCTAssertEqual(store.board.tasks[report]?.status, .reported)
        XCTAssertTrue(store.withdraw(report))
        XCTAssertTrue(store.board.reports(by: worker, at: stamp).isEmpty)
        uploads.deliver()
        await settle(store)
        XCTAssertEqual(service.tasks[report]?["deleted"] as? Bool, true)
    }

    func testWhatIsSentFitsTheServicesLimits() async throws {
        service.who = owner
        let store = phone()
        await store.sync()
        var draft = TaskDraft(store: store)
        draft.title = String(repeating: "🌲", count: 150)
        draft.detail = String(repeating: "x", count: 2500)
        draft.place = TaskPlace(name: String(repeating: "p", count: 200), latitude: 36.68)
        XCTAssertTrue(store.save(draft))
        let change = try XCTUnwrap(uploads.heldChanges.first)
        XCTAssertEqual((change["title"] as? String)?.utf16.count, 200, "Counted the way the service counts")
        XCTAssertEqual((change["detail"] as? String)?.count, 2000)
        XCTAssertEqual((change["place_name"] as? String)?.count, 120)
        XCTAssertTrue(change["latitude"] is NSNull, "A latitude with no longitude isn't a place")
        draft.title = "   "
        XCTAssertFalse(store.save(draft), "Nothing the service would refuse is queued")
        draft.title = "Fine"
        draft.everyDays = 0
        XCTAssertFalse(store.save(draft))
        XCTAssertEqual(store.waiting, 1)
        XCTAssertFalse(TaskOp(op: .undo, id: "NOT-AN-ID").isValid)
    }

    func testAnUnreadableFileIsKeptAndALaterVersionsFileStillLoads() throws {
        let file = directory.appendingPathComponent("tasks.json")
        try Data(#"{"role":"worker","email":"worker@example.com","somethingNew":{"a":1},"outbox":[]}"#.utf8).write(to: file)
        XCTAssertEqual(phone().role, .worker, "Fields this build doesn't know are ignored")
        try Data("not json".utf8).write(to: file)
        XCTAssertNil(phone().role)
        let kept = try FileManager.default.contentsOfDirectory(atPath: directory.path).filter { $0.hasPrefix("unreadable-tasks-") }
        XCTAssertEqual(kept.count, 1, "Set aside, because an outbox in it would be the only copy")
    }

    func testAPageThisBuildCannotFullyReadStillLoadsTheRest() throws {
        let json = #"""
        {"role":"worker","email":"worker@example.com","people":[{"email":"owner@example.com","name":"Alex","role":"something-new"}],
         "tasks":[{"id":"a","gone":true,"seq":3},{"id":"b","title":"From the future","status":"paused","seq":4},
                  {"id":"c","title":"Oil the gate","detail":"","kind":"once","every_days":null,"due_on":null,"assignee":"worker@example.com","status":"open",
                   "place_kind":null,"place_id":null,"place_name":null,"latitude":null,"longitude":null,"photo_hash":null,
                   "created_at":1,"created_by":"owner@example.com","updated_at":1,"updated_by":"owner@example.com","deleted":false,"seq":5}],
         "completions":[{"id":"d"}],"cursor":5,"more":false}
        """#
        let page = try JSONDecoder().decode(TaskPage.self, from: Data(json.utf8))
        XCTAssertEqual(page.tasks.count, 3)
        XCTAssertEqual(page.tasks[0], .gone("a"))
        XCTAssertEqual(page.tasks[1], .unreadable)
        guard case let .task(task) = page.tasks[2] else { return XCTFail("The ordinary task should read") }
        XCTAssertEqual(task.title, "Oil the gate")
        XCTAssertNil(page.completions[0].value)
        XCTAssertEqual(page.people[0].role, .guest, "A role from a later version gets nothing rather than everything")
    }

    func testShowOnMapLightsTheTrailOrFallsBackToThePointThatCameWithIt() async throws {
        let store = phone()
        let model = AppModel(directory: directory, startClock: false, cloudAPI: FakeCloud(), tasks: store)
        model.gps.onLocations = nil
        let trail = try XCTUnwrap(model.trailCatalog.trails.first { !$0.isPotential }, "Tests draw the sample map")
        // A task made here on a trail carries the trail's middle point, as the hosted map's do.
        let draft = TaskDraft(trail: trail, for: store)
        XCTAssertEqual(draft.place.kind, "trail")
        XCTAssertEqual(draft.place.id, trail.id)
        XCTAssertEqual(draft.place.name, trail.name)
        XCTAssertEqual(draft.place.coordinate, trail.line[trail.line.count / 2])

        var task = WorkTask(id: TaskOp.newID(), title: "Clear the downed birch")
        task.place = draft.place
        XCTAssertTrue(model.canShowOnMap(task))
        model.showOnMap(task)
        XCTAssertEqual(model.selectedTrail, trail.id)
        XCTAssertNil(model.taskSpot)
        XCTAssertEqual(model.focusCoordinate, draft.place.coordinate)

        // A trail this phone's map doesn't have, from a newer or older map, is still found by its point.
        task.placeID = "network-from-another-map"
        XCTAssertTrue(model.canShowOnMap(task))
        model.showOnMap(task)
        XCTAssertNil(model.selectedTrail)
        XCTAssertEqual(model.taskSpot, TaskSpot(taskID: task.id, title: task.title, kind: "Task", coordinate: try XCTUnwrap(draft.place.coordinate)))

        // The same for a zone the phone hasn't got. Somewhere with only a name has nothing to show.
        task.place = TaskPlace(kind: "zone", id: "4", name: "Zone 4", latitude: 36.756, longitude: -92.142)
        XCTAssertTrue(model.canShowOnMap(task))
        model.showOnMap(task)
        XCTAssertEqual(model.taskSpot?.coordinate, Coordinate(latitude: 36.756, longitude: -92.142))
        task.place = TaskPlace(name: "House")
        XCTAssertFalse(model.canShowOnMap(task))
    }
}
