import Foundation

// Work on the property: what's assigned, what a worker reports, and each time a task was done. Assigners see and change
// everything, a worker sees their own, and a guest never sees any of it. The service's rules are in plans/tasks-plan.md.

enum TaskRole: String, Codable {
    case assigner, worker, guest

    /// A role added later reads as a guest, who sees none of this.
    init(from decoder: Decoder) throws {
        self = TaskRole(rawValue: try decoder.singleValueContainer().decode(String.self)) ?? .guest
    }
}

struct TaskPerson: Codable, Equatable, Identifiable {
    var email: String
    var name: String
    var role: TaskRole
    var id: String { email }
}

/// Calendar days as the service writes them, such as 2026-11-10, with no time or zone. They sort as text.
enum TaskDay {
    private static let utc = TimeZone(secondsFromGMT: 0)!

    private static func calendar(_ zone: TimeZone) -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        return calendar
    }

    /// The day it is on this phone, which is what decides today's list.
    static func string(_ date: Date, in zone: TimeZone = .current) -> String {
        let parts = calendar(zone).dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    /// Noon on that day, so no time zone's clock change can move it to a neighbor.
    static func date(_ day: String, in zone: TimeZone = .current) -> Date? {
        let parts = day.split(separator: "-", omittingEmptySubsequences: false).map { Int($0) }
        guard day.utf8.count == 10, parts.count == 3, let year = parts[0], let month = parts[1], let number = parts[2],
              let date = calendar(zone).date(from: DateComponents(year: year, month: month, day: number, hour: 12)),
              string(date, in: zone) == day else { return nil }
        return date
    }

    static func adding(_ days: Int, to day: String) -> String? {
        guard let start = date(day, in: utc), let moved = calendar(utc).date(byAdding: .day, value: days, to: start) else { return nil }
        return string(moved, in: utc)
    }

    /// "Today", "Tomorrow", "Yesterday", or the date.
    static func label(_ day: String, today: String) -> String {
        if day == today { return "Today" }
        if day == adding(1, to: today) { return "Tomorrow" }
        if day == adding(-1, to: today) { return "Yesterday" }
        guard let date = date(day) else { return day }
        return day.prefix(4) == today.prefix(4) ? date.formatted(.dateTime.month(.abbreviated).day())
            : date.formatted(.dateTime.month(.abbreviated).day().year())
    }
}

/// Where a task is. A name can stand alone for somewhere off the map, such as "House".
struct TaskPlace: Codable, Equatable {
    /// `zone`, `trail`, `point`, or nil.
    var kind: String?
    /// The trail's ID or the zone's name.
    var id: String?
    var name: String?
    var latitude: Double?
    var longitude: Double?

    var coordinate: Coordinate? {
        guard let latitude, let longitude else { return nil }
        let point = Coordinate(latitude: latitude, longitude: longitude)
        return point.isValid ? point : nil
    }
    var isEmpty: Bool { kind == nil && id == nil && name == nil && coordinate == nil }
}

struct WorkTask: Codable, Equatable, Identifiable {
    enum Kind: String, Codable { case once, routine }
    enum Status: String, Codable { case open, done, reported, dismissed }

    var id: String
    var title: String
    var detail = ""
    var kind = Kind.once
    var everyDays: Int?
    var dueOn: String?
    var assignee: String?
    var status = Status.open
    var placeKind: String?
    var placeID: String?
    var placeName: String?
    var latitude: Double?
    var longitude: Double?
    var photoHash: String?
    var createdAt: Double = 0
    var createdBy = ""
    var updatedAt: Double = 0
    var updatedBy = ""
    var deleted = false
    var seq = 0

    enum CodingKeys: String, CodingKey {
        case id, title, detail, kind, assignee, status, latitude, longitude, deleted, seq
        case everyDays = "every_days", dueOn = "due_on", placeKind = "place_kind", placeID = "place_id", placeName = "place_name"
        case photoHash = "photo_hash", createdAt = "created_at", createdBy = "created_by", updatedAt = "updated_at", updatedBy = "updated_by"
    }

    var place: TaskPlace {
        get { TaskPlace(kind: placeKind, id: placeID, name: placeName, latitude: latitude, longitude: longitude) }
        set { placeKind = newValue.kind; placeID = newValue.id; placeName = newValue.name; latitude = newValue.latitude; longitude = newValue.longitude }
    }
    var isRoutine: Bool { kind == .routine && everyDays != nil }
    /// Due today or earlier, or at any time.
    func isDue(on day: String) -> Bool { dueOn.map { $0 <= day } ?? true }
}

/// One time a task was done.
struct TaskCheckOff: Codable, Equatable, Identifiable {
    /// The due date a routine task had before this, which taking the check-off back restores. The service keeps its own,
    /// so the phone only knows it for a check-off made here.
    struct Before: Codable, Equatable { var dueOn: String? }

    var id: String
    var taskID: String
    var doneAt: Double
    var doneOn: String
    var doneBy: String
    var note = ""
    var photoHash: String?
    var undone = false
    var seq = 0
    var before: Before?

    enum CodingKeys: String, CodingKey {
        case id, note, undone, seq, before
        case taskID = "task_id", doneAt = "done_at", doneOn = "done_on", doneBy = "done_by", photoHash = "photo_hash"
    }

    var date: Date { Date(timeIntervalSince1970: doneAt / 1000) }
}

/// One change made on this phone, kept until the service has answered it. Every ID is chosen here, so sending one twice is harmless.
struct TaskOp: Codable, Equatable {
    enum Kind: String, Codable { case save, report, complete, undo, dismiss, reopen }

    /// This phone's own name for the change. An undo carries its check-off's ID, so `id` can't tell two changes apart.
    var key = TaskOp.newID()
    var op: Kind
    /// The task, or for `complete` and `undo` the check-off.
    var id: String
    /// When it was made here, in milliseconds.
    var at: Double = 0
    var deleted = false
    var title = ""
    var detail = ""
    var kind = WorkTask.Kind.once
    var everyDays: Int?
    var dueOn: String?
    var assignee: String?
    var place = TaskPlace()
    var photoHash: String?
    var taskID: String?
    var doneAt: Double?
    var doneOn: String?
    var note = ""

    /// The service only accepts lowercase IDs.
    static func newID() -> String { UUID().uuidString.lowercased() }

    static let titleLimit = 200
    static let textLimit = 2000
    static let placeLimit = 120

    /// What the service would accept. It counts length the way JavaScript does, and refuses a whole batch over one bad change.
    var isValid: Bool {
        let isID = { (value: String) in UUID(uuidString: value) != nil && value == value.lowercased() }
        let isHash = { (value: String?) in value.map { $0.utf8.count == 64 && $0.allSatisfy { $0.isHexDigit && !$0.isUppercase } } ?? true }
        let named = { (value: String?) in value.map { (1...Self.placeLimit).contains($0.utf16.count) } ?? true }
        let placed = [nil, "zone", "trail", "point"].contains(place.kind) && named(place.id) && named(place.name)
            && (place.latitude == nil) == (place.longitude == nil) && (place.latitude == nil || place.coordinate != nil)
        guard isID(id) else { return false }
        switch op {
        case .save where deleted, .report where deleted, .undo, .dismiss, .reopen:
            return true
        case .save:
            return (1...Self.titleLimit).contains(title.utf16.count) && detail.utf16.count <= Self.textLimit && isHash(photoHash) && placed
                && (kind == .once || (1...730).contains(everyDays ?? 0)) && (dueOn.map { TaskDay.date($0) != nil } ?? true)
                && (assignee.map { (3...320).contains($0.utf16.count) } ?? true)
        case .report:
            return (1...Self.titleLimit).contains(title.utf16.count) && detail.utf16.count <= Self.textLimit && isHash(photoHash) && placed
        case .complete:
            return taskID.map(isID) == true && doneAt?.isFinite == true && doneOn.flatMap { TaskDay.date($0) } != nil
                && note.utf16.count <= Self.textLimit && isHash(photoHash)
        }
    }

    /// Exactly what goes to `POST /api/tasks` for this change.
    struct Wire: Encodable {
        let change: TaskOp
        private enum Keys: String, CodingKey {
            case op, id, deleted, title, detail, kind, every_days, due_on, assignee, place_kind, place_id, place_name, latitude, longitude
            case photo_hash, task_id, done_at, done_on, note
        }

        func encode(to encoder: Encoder) throws {
            var fields = encoder.container(keyedBy: Keys.self)
            try fields.encode(change.op, forKey: .op)
            try fields.encode(change.id, forKey: .id)
            let place = { (fields: inout KeyedEncodingContainer<Keys>) in
                try fields.encode(change.place.kind, forKey: .place_kind)
                try fields.encode(change.place.id, forKey: .place_id)
                try fields.encode(change.place.name, forKey: .place_name)
                try fields.encode(change.place.latitude, forKey: .latitude)
                try fields.encode(change.place.longitude, forKey: .longitude)
                try fields.encode(change.photoHash, forKey: .photo_hash)
            }
            switch change.op {
            case .save where change.deleted, .report where change.deleted:
                try fields.encode(true, forKey: .deleted)
            case .save:
                try fields.encode(change.title, forKey: .title)
                try fields.encode(change.detail, forKey: .detail)
                try fields.encode(change.kind, forKey: .kind)
                try fields.encode(change.kind == .routine ? change.everyDays : nil, forKey: .every_days)
                try fields.encode(change.dueOn, forKey: .due_on)
                try fields.encode(change.assignee, forKey: .assignee)
                try place(&fields)
            case .report:
                try fields.encode(change.title, forKey: .title)
                try fields.encode(change.detail, forKey: .detail)
                try place(&fields)
            case .complete:
                try fields.encode(change.taskID, forKey: .task_id)
                try fields.encode(change.doneAt, forKey: .done_at)
                try fields.encode(change.doneOn, forKey: .done_on)
                try fields.encode(change.note, forKey: .note)
                try fields.encode(change.photoHash, forKey: .photo_hash)
            case .undo, .dismiss, .reopen:
                break
            }
        }
    }

    /// The body of one request, holding these changes in order.
    static func body(_ changes: [TaskOp]) throws -> Data {
        struct Body: Encodable { var changes: [Wire] }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(Body(changes: changes.map(Wire.init)))
    }
}

/// A check-off with the task it was for.
struct TaskDone: Equatable, Identifiable {
    var checkOff: TaskCheckOff
    var task: WorkTask
    var id: String { checkOff.id }
}

/// Every task and check-off this person may see.
struct TaskBoard: Codable, Equatable {
    var tasks: [String: WorkTask] = [:]
    var checkOffs: [String: TaskCheckOff] = [:]

    /// Does to the phone's copy what the service will do, so a change shows at once and reads the same after it syncs.
    mutating func apply(_ change: TaskOp, by email: String) {
        switch change.op {
        case .save, .report:
            let existing = tasks[change.id]
            // A report that's been handled is no longer its reporter's to change, or to withdraw.
            if change.op == .report, let existing, existing.status != .reported { return }
            if change.deleted { remove(change.id); return }
            var task = existing ?? WorkTask(id: change.id, title: change.title, createdAt: change.at, createdBy: email)
            task.title = change.title
            task.detail = change.detail
            task.place = change.place
            task.photoHash = change.photoHash
            task.updatedAt = change.at
            task.updatedBy = email
            if change.op == .report {
                task.status = .reported
            } else {
                task.kind = change.kind
                task.everyDays = change.kind == .routine ? change.everyDays : nil
                task.dueOn = change.dueOn
                // The service keeps addresses in lowercase.
                task.assignee = change.assignee?.lowercased()
                // Accepting a report makes it ordinary work. Editing a finished task doesn't reopen it.
                task.status = task.status == .done ? .done : .open
            }
            tasks[task.id] = task
        case .complete:
            guard let taskID = change.taskID, var task = tasks[taskID], checkOffs[change.id] == nil,
                  let doneAt = change.doneAt, let doneOn = change.doneOn else { return }
            checkOffs[change.id] = TaskCheckOff(id: change.id, taskID: taskID, doneAt: doneAt, doneOn: doneOn, doneBy: email, note: change.note,
                                                photoHash: change.photoHash, before: .init(dueOn: task.dueOn))
            if task.kind == .routine, let every = task.everyDays { task.dueOn = TaskDay.adding(every, to: doneOn) }
            else if task.status != .dismissed { task.status = .done }
            task.updatedAt = doneAt
            task.updatedBy = email
            tasks[taskID] = task
        case .undo:
            guard var done = checkOffs[change.id], !done.undone else { return }
            done.undone = true
            checkOffs[done.id] = done
            guard var task = tasks[done.taskID] else { return }
            if task.kind == .routine {
                // Without the earlier date, it's due again from the day it was done, until the service says.
                task.dueOn = done.before.map(\.dueOn) ?? done.doneOn
            } else if task.status == .done, !checkOffs.values.contains(where: { $0.taskID == task.id && !$0.undone }) {
                task.status = .open
            }
            tasks[task.id] = task
        case .dismiss:
            if tasks[change.id]?.status == .reported { tasks[change.id]?.status = .dismissed }
        case .reopen:
            if let status = tasks[change.id]?.status, status == .done || status == .dismissed { tasks[change.id]?.status = .open }
        }
    }

    mutating func remove(_ taskID: String) {
        tasks[taskID] = nil
        checkOffs = checkOffs.filter { $0.value.taskID != taskID }
    }

    /// Each time a task was done and not taken back, newest first.
    func history(of taskID: String) -> [TaskCheckOff] {
        checkOffs.values.filter { $0.taskID == taskID && !$0.undone }.sorted { ($0.doneAt, $0.id) > ($1.doneAt, $1.id) }
    }

    private static func byDue(_ a: WorkTask, _ b: WorkTask) -> Bool {
        // Dated work first, oldest first, then whatever has no date in the order it was assigned.
        (a.dueOn ?? "9", a.createdAt, a.title, a.id) < (b.dueOn ?? "9", b.createdAt, b.title, b.id)
    }

    // MARK: A worker's lists

    /// Open work for this person that's due today or earlier, or has no date.
    func today(for email: String, on day: String) -> [WorkTask] {
        tasks.values.filter { $0.status == .open && $0.assignee == email && $0.isDue(on: day) }.sorted(by: Self.byDue)
    }

    /// What was checked off today, by this person or on their work, newest first.
    func doneToday(for email: String, on day: String) -> [TaskDone] {
        checkOffs.values.filter { $0.doneOn == day && !$0.undone }
            .compactMap { done in tasks[done.taskID].map { TaskDone(checkOff: done, task: $0) } }
            .filter { $0.checkOff.doneBy == email || $0.task.assignee == email }
            .sorted { ($0.checkOff.doneAt, $0.id) > ($1.checkOff.doneAt, $1.id) }
    }

    /// Open work for this person that isn't due yet. A routine task done today shows there, not here.
    func upcoming(for email: String, on day: String) -> [WorkTask] {
        let done = Set(doneToday(for: email, on: day).map(\.task.id))
        return tasks.values.filter { $0.status == .open && $0.assignee == email && !$0.isDue(on: day) && !done.contains($0.id) }.sorted(by: Self.byDue)
    }

    /// This person's reports still waiting for an answer, and for a week the ones turned down.
    func reports(by email: String, at now: Double) -> [WorkTask] {
        tasks.values.filter { $0.createdBy == email && ($0.status == .reported || ($0.status == .dismissed && now - $0.updatedAt < 7 * 86_400_000)) }
            .sorted { ($0.createdAt, $0.id) > ($1.createdAt, $1.id) }
    }

    // MARK: An assigner's list

    struct Groups: Equatable {
        var reports: [WorkTask] = []
        var due: [WorkTask] = []
        var later: [WorkTask] = []
        var routine: [WorkTask] = []
        var done: [TaskDone] = []
        var isEmpty: Bool { reports.isEmpty && due.isEmpty && later.isEmpty && routine.isEmpty && done.isEmpty }
    }

    /// All the work, in the order an assigner reads it. Today's group holds what the hosted map's does: work with no date, or due today or earlier.
    func groups(on day: String, recentDays: Int = 14) -> Groups {
        var groups = Groups()
        for task in tasks.values {
            switch task.status {
            case .reported: groups.reports.append(task)
            case .open:
                if task.isDue(on: day) { groups.due.append(task) }
                else if task.kind == .routine { groups.routine.append(task) }
                else { groups.later.append(task) }
            case .done, .dismissed: break
            }
        }
        groups.reports.sort { ($0.createdAt, $0.id) > ($1.createdAt, $1.id) }
        groups.due.sort(by: Self.byDue)
        groups.later.sort(by: Self.byDue)
        groups.routine.sort(by: Self.byDue)
        let earliest = TaskDay.adding(-recentDays, to: day) ?? day
        groups.done = checkOffs.values.filter { !$0.undone && $0.doneOn >= earliest }
            .compactMap { done in tasks[done.taskID].map { TaskDone(checkOff: done, task: $0) } }
            .sorted { ($0.checkOff.doneAt, $0.id) > ($1.checkOff.doneAt, $1.id) }
        return groups
    }
}

/// One answer from `GET /api/tasks`.
struct TaskPage: Decodable, Equatable {
    /// A task as it arrives: whole, or only the news that this person may no longer see it.
    enum Item: Decodable, Equatable {
        case task(WorkTask), gone(String)
        /// Something a later version sends that this build can't read. It's skipped, so it can't hold up everything after it.
        case unreadable

        private enum Keys: String, CodingKey { case id, gone }

        init(from decoder: Decoder) throws {
            if let task = try? WorkTask(from: decoder) { self = .task(task); return }
            let fields = try? decoder.container(keyedBy: Keys.self)
            if let id = try? fields?.decode(String.self, forKey: .id), (try? fields?.decode(Bool.self, forKey: .gone)) == true { self = .gone(id) }
            else { self = .unreadable }
        }
    }

    struct Done: Decodable, Equatable {
        var value: TaskCheckOff?
        init(from decoder: Decoder) throws { value = try? TaskCheckOff(from: decoder) }
        init(_ value: TaskCheckOff) { self.value = value }
    }

    var role: TaskRole
    var email: String
    var people: [TaskPerson]
    var tasks: [Item]
    var completions: [Done]
    var cursor: Int
    var more: Bool
}

protocol TaskAPI: AnyObject {
    func tasks(since: Int) async throws -> TaskPage
    /// A task's or a check-off's photo. It answers 404 until the phone that took it has sent it.
    func taskPhoto(hash: String) async throws -> Data
}
