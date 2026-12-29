import XCTest
@testable import Silva

/// The phone's side of the shared cases in cloud/test/shared/, which the Worker, the hosted map and the publisher run too
/// (cloud/test/shared-rules.test.ts, scripts/test_shared_rules.py), so rules kept in step by hand can't drift apart.
@MainActor final class SharedRulesTests: XCTestCase {
    private typealias Row = [String: Any]

    private func fixture(_ name: String) throws -> Row {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("../../cloud/test/shared/\(name)").standardizedFileURL
        return try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? Row)
    }

    private func rows(_ value: Any?) -> [Row] { value as? [Row] ?? [] }

    // MARK: Tractor slopes

    func testTractorSlopeChecksReadLikeTheHostedMap() throws {
        let cases = try fixture("tractor-slope.json")
        let g = try XCTUnwrap(cases["grid"] as? Row)
        let info = try JSONDecoder().decode(SlopeGrid.Info.self, from: JSONSerialization.data(withJSONObject: g))
        var cells = [UInt8](repeating: 0, count: info.rows * info.cols * 2)
        let fill = try XCTUnwrap(g["fill"] as? [Int])
        for i in 0..<(info.rows * info.cols) { cells[i * 2] = UInt8(fill[0]); cells[i * 2 + 1] = UInt8(fill[1]) }
        for cell in try XCTUnwrap(g["cells"] as? [[Int]]) {
            cells[(cell[0] * info.cols + cell[1]) * 2] = UInt8(cell[2])
            cells[(cell[0] * info.cols + cell[1]) * 2 + 1] = UInt8(cell[3])
        }
        let grid = try XCTUnwrap(SlopeGrid(info: info, cells: Data(cells)))
        for c in rows(cases["checks"]) {
            let name = c["name"] as! String, at = c["at"] as! [Double], radius = c["radius"] as! Double
            let point = Coordinate(latitude: info.north - at[0] / Double(info.rows) * (info.north - info.south),
                                   longitude: info.west + at[1] / Double(info.cols) * (info.east - info.west))
            let check = grid.check(point, radius: radius)
            if let want = c["check"] as? Row {
                let got = try XCTUnwrap(check, name)
                if let slope = want["slope"] as? Double { XCTAssertEqual(got.slope, slope, name) }
                if let downhill = want["downhill"] as? Double { XCTAssertEqual(got.downhill, downhill, accuracy: 1e-9, name) }
                if let tier = want["tier"] as? Int { XCTAssertEqual(got.tier, tier, name) }
                if let steepest = want["steepest"] as? Row {
                    XCTAssertEqual(got.steepest, steepest["slope"] as! Double, name)
                    XCTAssertEqual(got.distance, steepest["distance"] as! Double, accuracy: 0.5, name)
                    if let compass = steepest["compass"] as? String { XCTAssertEqual(SlopeGrid.compass(got.bearing), compass, name) }
                }
            } else {
                XCTAssertNil(check, name)
            }
            if let text = c["text"] as? Row {
                let reading = grid.reading(check)
                let read: Row = ["headline": reading.headline, "here": reading.here, "nearby": reading.nearby ?? NSNull(), "color": reading.color ?? NSNull()]
                for (key, value) in text { XCTAssertEqual(read[key] as? NSObject, value as? NSObject, "\(name): \(key)") }
            }
        }
    }

    // MARK: Task rules

    /// A change as the phone keeps it, from the JSON it sends.
    private func taskOp(_ wire: Row) throws -> TaskOp {
        var op = TaskOp(op: try XCTUnwrap(TaskOp.Kind(rawValue: wire["op"] as? String ?? "")), id: wire["id"] as! String)
        op.deleted = wire["deleted"] as? Bool ?? false
        op.title = wire["title"] as? String ?? ""
        op.detail = wire["detail"] as? String ?? ""
        op.kind = WorkTask.Kind(rawValue: wire["kind"] as? String ?? "once") ?? .once
        op.everyDays = wire["every_days"] as? Int
        op.dueOn = wire["due_on"] as? String
        op.assignee = wire["assignee"] as? String
        op.place = TaskPlace(kind: wire["place_kind"] as? String, id: wire["place_id"] as? String, name: wire["place_name"] as? String,
                             latitude: wire["latitude"] as? Double, longitude: wire["longitude"] as? Double)
        op.photoHash = wire["photo_hash"] as? String
        op.taskID = wire["task_id"] as? String
        op.doneAt = (wire["done_at"] as? NSNumber)?.doubleValue
        op.doneOn = wire["done_on"] as? String
        op.note = wire["note"] as? String ?? ""
        return op
    }

    /// The fields a case names, read from a row, with a missing one as null.
    private func named(_ want: Row, in row: Row) -> NSDictionary {
        NSDictionary(dictionary: Dictionary(uniqueKeysWithValues: want.keys.map { ($0, row[$0] ?? NSNull()) }))
    }

    /// The test service, which the store's own tests sync against, keeps the Worker's rules.
    func testTheTestServiceKeepsTheWorkersTaskRules() throws {
        let cases = try fixture("task-rules.json")
        let people = try XCTUnwrap(cases["people"] as? [String: String])
        let assigner = try XCTUnwrap(people.first { $0.value == "assigner" }?.key)
        for scenario in rows(cases["scenarios"]) {
            let name = scenario["name"] as! String
            let service = FakeTaskService()
            service.roles = people.compactMapValues(TaskRole.init(rawValue:))
            let read = { (who: String) throws -> Row in
                service.who = who
                return try XCTUnwrap(JSONSerialization.jsonObject(with: service.page(since: 0)) as? Row)
            }
            for (n, step) in rows(scenario["steps"]).enumerated() {
                let where_ = "\(name), step \(n + 1)"
                service.who = step["as"] as! String
                let answer = service.push(try JSONSerialization.data(withJSONObject: ["changes": step["changes"]!]))
                if let http = step["http"] as? Int {
                    XCTAssertEqual(answer.status, http, where_)
                    continue
                }
                XCTAssertEqual(answer.status, 200, where_)
                let results = try XCTUnwrap(JSONSerialization.jsonObject(with: answer.body) as? Row)
                XCTAssertEqual(rows(results["results"]).map { $0["status"] as! String }, step["statuses"] as! [String], where_)
                guard step["tasks"] != nil || step["completions"] != nil else { continue }
                let seen = try read(assigner)
                for (key, list) in [("tasks", "tasks"), ("completions", "completions")] {
                    for (id, want) in step[key] as? [String: Row] ?? [:] {
                        let row = try XCTUnwrap(rows(seen[list]).first { $0["id"] as? String == id }, "\(where_): \(id)")
                        XCTAssertEqual(named(want, in: row), NSDictionary(dictionary: want), "\(where_): \(id)")
                    }
                }
            }
            for (who, want) in scenario["views"] as? [String: Row] ?? [:] {
                let seen = try read(who)
                let ids = { (list: [Row]) in list.map { $0["id"] as! String }.sorted() }
                let tasks = rows(seen["tasks"])
                let got: Row = ["tasks": ids(tasks.filter { $0["gone"] as? Bool != true }), "gone": ids(tasks.filter { $0["gone"] as? Bool == true }),
                                "completions": ids(rows(seen["completions"]))]
                XCTAssertEqual(NSDictionary(dictionary: got), NSDictionary(dictionary: want), "\(name): \(who)'s view")
            }
        }
    }

    /// What the phone shows at once, before the service answers, is what the service then does: each change it took, or found
    /// already done, applied to one board.
    func testThePhonesOwnCopyChangesAsTheServiceWill() throws {
        let cases = try fixture("task-rules.json")
        for scenario in rows(cases["scenarios"]) {
            let name = scenario["name"] as! String
            var board = TaskBoard()
            var taskOfCheckOff: [String: String] = [:]
            for (n, step) in rows(scenario["steps"]).enumerated() where step["http"] == nil {
                let where_ = "\(name), step \(n + 1)"
                for (change, status) in zip(rows(step["changes"]), step["statuses"] as! [String]) where ["applied", "unchanged"].contains(status) {
                    if let task = change["task_id"] as? String { taskOfCheckOff[change["id"] as! String] = task }
                    board.apply(try taskOp(change), by: step["as"] as! String)
                }
                for (id, want) in step["tasks"] as? [String: Row] ?? [:] {
                    if want["deleted"] as? Bool == true {
                        XCTAssertNil(board.tasks[id], "\(where_): a deleted task leaves the phone's list")
                        continue
                    }
                    let task = try XCTUnwrap(board.tasks[id], "\(where_): \(id)")
                    let row: Row = ["status": task.status.rawValue, "due_on": task.dueOn ?? NSNull(), "assignee": task.assignee ?? NSNull(), "deleted": false]
                    XCTAssertEqual(named(want, in: row), NSDictionary(dictionary: want), "\(where_): \(id)")
                }
                for (id, want) in step["completions"] as? [String: Row] ?? [:] {
                    guard let done = board.checkOffs[id] else {
                        // Only a deleted task's check-offs leave the phone.
                        XCTAssertNil(board.tasks[taskOfCheckOff[id] ?? ""], "\(where_): \(id)")
                        continue
                    }
                    XCTAssertEqual(done.undone, want["undone"] as? Bool, "\(where_): \(id)")
                }
            }
        }
    }

    // MARK: What the phone sends

    func testTaskChangesAreSentAsTheWorkerExpectsAndCheckedAsItChecks() throws {
        for c in rows(try fixture("request-shapes.json")["tasks"]) where c["phone"] as? Bool == true {
            let name = c["name"] as! String, wire = c["wire"] as! Row
            let op = try taskOp(wire)
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: TaskOp.body([op])) as? Row)
            XCTAssertEqual(rows(body["changes"]).first.map(NSDictionary.init(dictionary:)), NSDictionary(dictionary: wire), name)
            XCTAssertEqual(op.isValid, c["valid"] as? Bool, name)
        }
    }

    func testWaypointsAndHikesAreSentInTheWorkersShape() throws {
        let shapes = try fixture("request-shapes.json")
        func roundTrip<T: Codable>(_ type: T.Type, _ key: String) throws {
            for c in rows(shapes[key]) where c["phone"] as? Bool == true {
                let name = c["name"] as! String, wire = c["wire"] as! Row
                let decoded = try JSONDecoder().decode(type, from: JSONSerialization.data(withJSONObject: wire))
                let sent = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(decoded)) as? Row)
                XCTAssertEqual(NSDictionary(dictionary: sent), NSDictionary(dictionary: wire), "\(key): \(name)")
                // Names are clipped the way the service counts them, so the phone never sends one it refuses.
                let given = wire["name"] as! String, clipped = given.clipped(utf16: Waypoint.maxNameLength)
                XCTAssertLessThanOrEqual(clipped.utf16.count, Waypoint.maxNameLength, name)
                if c["valid"] as? Bool == true { XCTAssertEqual(clipped, given, name) }
            }
        }
        try roundTrip(OutgoingWaypoint.self, "waypoints")
        try roundTrip(OutgoingHike.self, "hikes")
        XCTAssertEqual(String(repeating: "🌲", count: 141).clipped(utf16: Waypoint.maxNameLength), String(repeating: "🌲", count: 140))
    }
}
