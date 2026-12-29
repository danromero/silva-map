import Foundation
import UIKit

// Keeps tasks on the phone so the list opens with no signal, and holds every change made here until the service has answered it.
// A change is applied at once, saved, and handed to the system to send, which it finishes without the app being open.
// Nothing here can touch a hike, the map or a waypoint: it has its own files and its own failures.

/// One request handed to the system: a file to send, and where.
struct TaskUpload: Equatable {
    var key: String
    var method: String
    var path: String
    var contentType: String
    var file: URL
    /// Not before this time, after the service failed to answer.
    var notBefore: Date?
}

/// How one request ended.
struct TaskUploadResult: Equatable {
    var key: String
    /// Nil when no answer came at all.
    var status: Int?
    var body = Data()
    /// The answer came from somewhere else, which is Access sending a device to its login page.
    var offService = false

    enum Answer: Equatable { case ok, refused, rejected, failed }

    var answer: Answer {
        guard let status, !offService else { return offService ? .refused : .failed }
        switch status {
        case 200..<300: return .ok
        // The same three that mean access has ended anywhere else in the app. The Worker also answers 403 to a guest.
        case 401, 403, 302: return .refused
        // The request itself is wrong, so sending it again can't work.
        case 400, 413, 415: return .rejected
        default: return .failed
        }
    }
}

/// Sends files whether or not the app is running. The live one is a background `URLSession`; tests stand in for the system.
@MainActor protocol TaskUploader: AnyObject {
    /// Called once for each request that ends, however long after it started and even if the app was relaunched to hear it.
    var finished: ((TaskUploadResult) -> Void)? { get set }
    /// The keys of requests the system still holds.
    func outstanding() async -> Set<String>
    /// False if it was never handed to the system, such as with no token or a missing file.
    @discardableResult func start(_ upload: TaskUpload) -> Bool
    func cancel(_ key: String)
}

/// For a phone that sends nothing: tests of other things, and the stand-in tasks used to look at the screens.
@MainActor final class NoTaskUploads: TaskUploader {
    var finished: ((TaskUploadResult) -> Void)?
    func outstanding() async -> Set<String> { [] }
    func start(_ upload: TaskUpload) -> Bool { true }
    func cancel(_ key: String) { }
}

#if DEBUG
/// Stands in for a service that can't be reached, so stand-in tasks behave as they would in the woods.
final class NoSignalTasks: TaskAPI {
    func tasks(since: Int) async throws -> TaskPage { throw URLError(.notConnectedToInternet) }
    func taskPhoto(hash: String) async throws -> Data { throw URLError(.notConnectedToInternet) }
}
#endif

/// A task's spot while it's marked on the map.
struct TaskSpot: Equatable {
    var taskID: String
    var title: String
    /// "Task" or "Report".
    var kind: String
    var coordinate: Coordinate
}

/// Everything about tasks that's saved on the phone.
struct TaskState: Codable, Equatable {
    /// The changes in one request, by their keys and in order, so each answer can be matched to its change.
    struct Batch: Codable, Equatable {
        var id: String
        var keys: [String]
        var uploadKey: String { "ops:" + id }
    }
    struct Photo: Codable, Equatable {
        var hash: String
        var failures = 0
        var uploadKey: String { "photo:" + hash }
    }

    /// Nil until the service has said. Only a worker or an assigner sees any of this.
    var role: TaskRole?
    var email: String?
    var people: [TaskPerson] = []
    /// What the service last said, plus changes it has confirmed since.
    var board = TaskBoard()
    var cursor = 0
    var pulledAt: Date?
    /// Changes made here that the service hasn't answered, oldest first.
    var outbox: [TaskOp] = []
    /// The request the system is holding. Only ever one, so changes arrive in the order they were made.
    var inFlight: Batch?
    /// Photos taken here that haven't gone up. A record never waits for its photo.
    var photos: [Photo] = []
    /// Access refused a request. Nothing more is sent until a pull succeeds.
    var refused = false
    /// The service turned a change down, so the phone reads everything again rather than trust its own copy.
    var needsResync = false
    /// Requests in a row that got no usable answer, which spaces out the next one.
    var failures = 0
    /// Set to 1 after the service refused a whole request, to find the one change it won't take.
    var batchLimit: Int?

    init() { }

    /// Every field is optional on disk, so a later version can add one without an older build losing the outbox.
    init(from decoder: Decoder) throws {
        let saved = try decoder.container(keyedBy: CodingKeys.self)
        role = try saved.decodeIfPresent(TaskRole.self, forKey: .role)
        email = try saved.decodeIfPresent(String.self, forKey: .email)
        people = try saved.decodeIfPresent([TaskPerson].self, forKey: .people) ?? []
        board = try saved.decodeIfPresent(TaskBoard.self, forKey: .board) ?? TaskBoard()
        cursor = try saved.decodeIfPresent(Int.self, forKey: .cursor) ?? 0
        pulledAt = try saved.decodeIfPresent(Date.self, forKey: .pulledAt)
        outbox = try saved.decodeIfPresent([TaskOp].self, forKey: .outbox) ?? []
        inFlight = try saved.decodeIfPresent(Batch.self, forKey: .inFlight)
        photos = try saved.decodeIfPresent([Photo].self, forKey: .photos) ?? []
        refused = try saved.decodeIfPresent(Bool.self, forKey: .refused) ?? false
        needsResync = try saved.decodeIfPresent(Bool.self, forKey: .needsResync) ?? false
        failures = try saved.decodeIfPresent(Int.self, forKey: .failures) ?? 0
        batchLimit = try saved.decodeIfPresent(Int.self, forKey: .batchLimit)
    }
}

/// What someone fills in to add or change a task.
struct TaskDraft: Equatable {
    var id = TaskOp.newID()
    var title = ""
    var detail = ""
    var everyDays: Int?
    var dueOn: String?
    var assignee: String?
    var place = TaskPlace()
    var photoHash: String?

    init() { }

    init(_ task: WorkTask) {
        id = task.id
        title = task.title
        detail = task.detail
        everyDays = task.isRoutine ? task.everyDays : nil
        dueOn = task.dueOn
        assignee = task.assignee
        place = task.place
        photoHash = task.photoHash
    }
}

@MainActor final class TaskStore: ObservableObject {
    @Published private(set) var state = TaskState()
    /// What the lists show: the service's copy with this phone's unanswered changes on top.
    @Published private(set) var board = TaskBoard()
    /// Shown in the list when a change couldn't be saved.
    @Published private(set) var issue: String?
    /// The service, when this phone is connected. Without it nothing is shown and nothing is sent.
    var connection: () -> TaskAPI? = { nil }
    var clock: () -> Date = Date.init
    var timeZone: () -> TimeZone = { .current }
    /// Running on stand-in tasks or a stand-in service, in Debug, so the app's own sign-in doesn't supply the connection.
    var isStandIn = false

    private let directory: URL
    private let uploads: TaskUploader
    private var file: URL { directory.appendingPathComponent("tasks.json") }
    private var photoFolder: URL { directory.appendingPathComponent("task-photos", isDirectory: true) }
    private var bodyFolder: URL { directory.appendingPathComponent("task-uploads", isDirectory: true) }
    private static let writing: Data.WritingOptions = [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
    private var syncing = false
    private var syncAgain = false
    /// Requests known to be with the system, so none is started twice.
    private var flying: Set<String> = []
    private var asking = false
    private var startedWhileAsking: Set<String> = []
    /// The read that follows an answer, so tests can wait for it.
    private(set) var followUp: Task<Void, Never>?

    /// As many changes as the service takes in one request.
    static let batchLimit = 100
    /// A guest's phone asks again this often, in case they've been given work.
    static let guestInterval: TimeInterval = 86_400
    /// Long edge of a photo sent with a check-off or a report, which keeps it small enough to go up on a weak signal.
    nonisolated static let photoPixels: CGFloat = 2048

    /// `standIn` replaces what's saved, for looking at the screens without a service.
    init(directory: URL, uploads: TaskUploader, standIn: TaskState? = nil) {
        self.directory = directory
        self.uploads = uploads
        if let standIn {
            state = standIn
        } else if let data = try? Data(contentsOf: file) {
            if let saved = try? JSONDecoder().decode(TaskState.self, from: data) { state = saved }
            // Kept rather than overwritten, because the outbox in it is the only copy of someone's work.
            else { try? FileManager.default.moveItem(at: file, to: directory.appendingPathComponent("unreadable-tasks-\(UUID().uuidString).json")) }
        }
        board = shown()
        uploads.finished = { [weak self] in self?.finished($0) }
    }

    // MARK: What the screens read

    var isConnected: Bool { connection() != nil }
    var role: TaskRole? { isConnected ? state.role : nil }
    /// A guest, a phone that isn't connected, and one that hasn't heard yet all show nothing.
    var isOn: Bool { role == .worker || role == .assigner }
    var me: String { state.email ?? "" }
    var today: String { TaskDay.string(clock(), in: timeZone()) }
    /// Changes and photos still to go up.
    var waiting: Int { state.outbox.count + state.photos.count }
    var workers: [TaskPerson] { state.people.filter { $0.role == .worker } }

    func name(of email: String?) -> String? {
        guard let email else { return nil }
        return state.people.first { $0.email == email }?.name ?? email.split(separator: "@").first.map(String.init)
    }

    private func shown() -> TaskBoard {
        state.outbox.reduce(into: state.board) { $0.apply($1, by: me) }
    }

    // MARK: Changes made here

    /// Checks a task off as done now. Returns the check-off's ID, or nil if it couldn't be saved.
    @discardableResult func checkOff(_ taskID: String, note: String = "", photo: Data? = nil) -> String? {
        guard let task = board.tasks[taskID], role == .assigner || task.assignee == me else { return nil }
        let now = clock()
        var change = TaskOp(op: .complete, id: TaskOp.newID(), taskID: taskID, doneAt: milliseconds(now), doneOn: TaskDay.string(now, in: timeZone()),
                            note: clean(note, limit: TaskOp.textLimit))
        change.photoHash = photo.flatMap(keepPhoto)
        return add([change]) ? change.id : nil
    }

    @discardableResult func takeBack(_ checkOffID: String) -> Bool {
        guard let done = board.checkOffs[checkOffID], !done.undone, mayTakeBack(done) else { return false }
        return add([TaskOp(op: .undo, id: checkOffID)])
    }

    /// A worker takes back only what they checked off themselves.
    func mayTakeBack(_ done: TaskCheckOff) -> Bool { role == .assigner || done.doneBy == me }
    private var assigns: Bool { role == .assigner }

    /// Adds a note or a photo to something already checked off. The service has no way to change a check-off, so the first is
    /// taken back and a new one made for the same moment, which is right whether or not the first has been sent.
    @discardableResult func annotate(_ checkOffID: String, note: String, photo: Data?) -> String? {
        guard let done = board.checkOffs[checkOffID], !done.undone, mayTakeBack(done) else { return nil }
        var again = TaskOp(op: .complete, id: TaskOp.newID(), taskID: done.taskID, doneAt: done.doneAt, doneOn: done.doneOn,
                           note: clean(note, limit: TaskOp.textLimit))
        again.photoHash = photo.flatMap(keepPhoto) ?? done.photoHash
        return add([TaskOp(op: .undo, id: checkOffID), again]) ? again.id : nil
    }

    /// Adds a task or changes one. Saving a report accepts it as ordinary work.
    @discardableResult func save(_ draft: TaskDraft) -> Bool {
        guard assigns else { return false }
        var change = TaskOp(op: .save, id: draft.id, title: clean(draft.title, limit: TaskOp.titleLimit), detail: clean(draft.detail, limit: TaskOp.textLimit),
                            kind: draft.everyDays == nil ? .once : .routine, everyDays: draft.everyDays, dueOn: draft.dueOn, assignee: draft.assignee,
                            photoHash: draft.photoHash)
        change.place = tidy(draft.place)
        return add([change])
    }

    @discardableResult func delete(_ taskID: String) -> Bool { assigns && add([TaskOp(op: .save, id: taskID, deleted: true)]) }

    /// Files something found, or changes a report that hasn't been handled yet.
    @discardableResult func report(id: String = TaskOp.newID(), title: String, detail: String, place: TaskPlace, photo: Data? = nil, photoHash: String? = nil) -> Bool {
        var change = TaskOp(op: .report, id: id, title: clean(title, limit: TaskOp.titleLimit), detail: clean(detail, limit: TaskOp.textLimit))
        change.place = tidy(place)
        change.photoHash = photo.flatMap(keepPhoto) ?? photoHash
        return add([change])
    }

    @discardableResult func withdraw(_ reportID: String) -> Bool { add([TaskOp(op: .report, id: reportID, deleted: true)]) }
    @discardableResult func dismiss(_ reportID: String) -> Bool { assigns && add([TaskOp(op: .dismiss, id: reportID)]) }
    @discardableResult func reopen(_ taskID: String) -> Bool { assigns && add([TaskOp(op: .reopen, id: taskID)]) }

    private func milliseconds(_ date: Date) -> Double { (date.timeIntervalSince1970 * 1000).rounded() }

    /// The service counts length the way JavaScript does, so the cut is made the same way.
    private func clean(_ text: String, limit: Int) -> String {
        var value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        while value.utf16.count > limit { value.removeLast() }
        return value
    }

    private func tidy(_ place: TaskPlace) -> TaskPlace {
        var place = place
        place.name = place.name.map { clean($0, limit: TaskOp.placeLimit) }.flatMap { $0.isEmpty ? nil : $0 }
        if place.coordinate == nil { place.latitude = nil; place.longitude = nil }
        return place
    }

    /// Applies changes here, saves them, and hands them to the system at once, so they go up even if the app isn't opened again.
    private func add(_ changes: [TaskOp]) -> Bool {
        guard isOn else { return false }
        let at = milliseconds(clock())
        let stamped = changes.map { change in var change = change; change.at = at; return change }
        guard stamped.allSatisfy(\.isValid) else { return false }
        let before = state
        state.outbox += stamped
        guard write() else {
            state = before
            issue = "Couldn’t save. Free space, then retry."
            return false
        }
        issue = nil
        board = shown()
        send(replacing: true)
        return true
    }

    // MARK: Photos

    func photoFile(_ hash: String) -> URL { photoFolder.appendingPathComponent(hash + ".jpg") }

    /// Saves a photo under the name the service will know it by, and queues it to go up by itself.
    private func keepPhoto(_ data: Data) -> String? {
        let hash = CloudSync.sha256(data)
        do {
            try FileManager.default.createDirectory(at: photoFolder, withIntermediateDirectories: true)
            try data.write(to: photoFile(hash), options: Self.writing)
        } catch { return nil }
        if !state.photos.contains(where: { $0.hash == hash }) { state.photos.append(TaskState.Photo(hash: hash)) }
        return hash
    }

    /// `photoData` off the main thread, where drawing and encoding a camera photo would stall the screen. Nil without a photo.
    nonisolated static func encodedPhoto(_ image: UIImage?) async -> Data? {
        guard let image else { return nil }
        return await Task.detached(priority: .userInitiated) { photoData(image) }.value
    }

    /// A camera photo as it's sent: a JPEG no longer than `photoPixels` on its long edge.
    nonisolated static func photoData(_ image: UIImage) -> Data? {
        let longest = max(image.size.width, image.size.height) * image.scale
        guard longest > photoPixels else { return image.jpegData(compressionQuality: 0.8) }
        let ratio = photoPixels / longest
        let size = CGSize(width: (image.size.width * image.scale * ratio).rounded(), height: (image.size.height * image.scale * ratio).rounded())
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        return UIGraphicsImageRenderer(size: size, format: format).jpegData(withCompressionQuality: 0.8) { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
    }

    /// The photo's file, fetched and kept if it isn't here yet. Nil while the phone that took it hasn't sent it, or with no signal.
    func photo(_ hash: String) async -> URL? {
        let file = photoFile(hash)
        if FileManager.default.fileExists(atPath: file.path) { return file }
        guard let api = connection(), let data = try? await api.taskPhoto(hash: hash), CloudSync.sha256(data) == hash else { return nil }
        try? FileManager.default.createDirectory(at: photoFolder, withIntermediateDirectories: true)
        return (try? data.write(to: file, options: Self.writing)) == nil ? nil : file
    }

    /// Removes photos nothing refers to any more. Run once at launch.
    func prunePhotos() {
        var used = Set(state.photos.map(\.hash) + state.outbox.compactMap(\.photoHash))
        used.formUnion(board.tasks.values.compactMap(\.photoHash))
        used.formUnion(board.checkOffs.values.compactMap(\.photoHash))
        for file in (try? FileManager.default.contentsOfDirectory(at: photoFolder, includingPropertiesForKeys: nil)) ?? []
        where !used.contains(file.deletingPathExtension().lastPathComponent) {
            try? FileManager.default.removeItem(at: file)
        }
    }

    // MARK: Sending

    private var canSend: Bool { isOn && !state.refused }

    /// Spaces requests out after the service failed to answer: 30 s, then doubling to half an hour.
    private func delay(after failures: Int) -> Date? {
        failures > 0 ? clock().addingTimeInterval(min(1800, 30 * pow(2, Double(min(failures, 10) - 1)))) : nil
    }

    /// Counted as with the system only once it is. One that couldn't be handed over waits for the next send.
    @discardableResult private func start(_ upload: TaskUpload) -> Bool {
        guard uploads.start(upload) else { return false }
        flying.insert(upload.key)
        if asking { startedWhileAsking.insert(upload.key) }
        return true
    }

    /// Hands the system one request holding the oldest unanswered changes, in order. A change made while one is waiting replaces
    /// it with a request holding everything, so a phone put away with no signal has a single request ready that says it all.
    /// Sending a change twice is harmless, whichever of the two requests arrives.
    private func send(replacing: Bool = false, now: Bool = false) {
        guard canSend else { return }
        // A photo whose file is gone can never be sent, and its record has already said so by naming it.
        state.photos.removeAll { !FileManager.default.fileExists(atPath: photoFile($0.hash).path) }
        for photo in state.photos where !flying.contains(photo.uploadKey) {
            start(TaskUpload(key: photo.uploadKey, method: "PUT", path: "api/files/\(photo.hash)", contentType: "image/jpeg", file: photoFile(photo.hash),
                             notBefore: now ? nil : delay(after: photo.failures)))
        }
        let changes = Array(state.outbox.prefix(state.batchLimit ?? Self.batchLimit))
        guard !changes.isEmpty else { return }
        if let waiting = state.inFlight {
            guard replacing, waiting.keys != changes.map(\.key) || now else { return }
            uploads.cancel(waiting.uploadKey)
            flying.remove(waiting.uploadKey)
            try? FileManager.default.removeItem(at: bodyFile(waiting))
        }
        let batch = TaskState.Batch(id: TaskOp.newID(), keys: changes.map(\.key))
        do {
            try FileManager.default.createDirectory(at: bodyFolder, withIntermediateDirectories: true)
            try TaskOp.body(changes).write(to: bodyFile(batch), options: Self.writing)
        } catch {
            state.inFlight = nil
            write()
            return
        }
        // Saved before it starts, so a relaunch knows which request its answer belongs to.
        state.inFlight = batch
        write()
        guard start(TaskUpload(key: batch.uploadKey, method: "POST", path: "api/tasks", contentType: "application/json", file: bodyFile(batch),
                               notBefore: replacing || now ? nil : delay(after: state.failures))) else {
            // Not with the system, so not waiting on it: the changes stay in the outbox for the next send.
            try? FileManager.default.removeItem(at: bodyFile(batch))
            state.inFlight = nil
            write()
            return
        }
    }

    private func bodyFile(_ batch: TaskState.Batch) -> URL { bodyFolder.appendingPathComponent(batch.id + ".json") }

    /// Asks the system what it still holds, and starts again anything it has lost: after a force-quit, which cancels its requests,
    /// or a crash between saving and starting.
    private func reconcile() async {
        guard !asking else { return }
        asking = true
        startedWhileAsking = []
        let held = await uploads.outstanding()
        asking = false
        flying = held.union(startedWhileAsking)
        if let batch = state.inFlight, !flying.contains(batch.uploadKey) {
            state.inFlight = nil
            write()
        }
        let wanted = Set((try? FileManager.default.contentsOfDirectory(at: bodyFolder, includingPropertiesForKeys: nil))?.map(\.lastPathComponent) ?? [])
        for name in wanted where state.inFlight.map({ bodyFile($0).lastPathComponent }) != name {
            try? FileManager.default.removeItem(at: bodyFolder.appendingPathComponent(name))
        }
        send()
    }

    private struct Reply: Decodable {
        struct Result: Decodable { var id: String; var status: String }
        var results: [Result]
    }

    /// One request ended. This can arrive in an app the system relaunched in the background just to hear it.
    private func finished(_ result: TaskUploadResult) {
        flying.remove(result.key)
        if let index = state.photos.firstIndex(where: { $0.uploadKey == result.key }) {
            switch result.answer {
            case .ok: state.photos.remove(at: index)
            // Counted as a failure too, so a service that keeps refusing is asked again slowly rather than at once.
            case .refused: state.refused = true; state.photos[index].failures += 1
            // The file isn't one the service will ever take.
            case .rejected: state.photos.remove(at: index)
            case .failed: state.photos[index].failures += 1
            }
            write()
            send()
            if result.answer == .refused { followUp = Task { await sync() } }
            return
        }
        // An answer for a request that's been replaced. The one that replaced it repeats every change, so this one is left alone.
        guard let batch = state.inFlight, batch.uploadKey == result.key else { return }
        try? FileManager.default.removeItem(at: bodyFile(batch))
        state.inFlight = nil
        switch result.answer {
        case .ok:
            guard let reply = try? JSONDecoder().decode(Reply.self, from: result.body), reply.results.count == batch.keys.count else {
                state.failures += 1
                break
            }
            state.failures = 0
            for (key, answer) in zip(batch.keys, reply.results) {
                guard let index = state.outbox.firstIndex(where: { $0.key == key }) else { continue }
                let change = state.outbox.remove(at: index)
                if answer.status == "applied" || answer.status == "unchanged" {
                    state.board.apply(change, by: me)
                } else {
                    // `forbidden` or `missing`: the service won't ever take it, so it's dropped, and the list is read again in full.
                    state.needsResync = true
                }
            }
            if state.outbox.isEmpty { state.batchLimit = nil }
        case .refused:
            state.refused = true
            state.failures += 1
        case .rejected:
            if batch.keys.count == 1 {
                state.outbox.removeAll { $0.key == batch.keys[0] }
                state.needsResync = true
                if state.outbox.isEmpty { state.batchLimit = nil }
            } else {
                state.batchLimit = 1
            }
        case .failed:
            state.failures += 1
        }
        write()
        board = shown()
        send()
        // Reads back what the service made of it. In the background this may not get to finish, and the next pull does it instead.
        if result.answer != .failed { followUp = Task { await sync() } }
    }

    // MARK: Reading from the service

    /// At launch, and when the system relaunches the app in the background.
    func resume() {
        prunePhotos()
        guard isConnected else { return }
        Task { await reconcile() }
    }

    /// Reads what's new, then makes sure everything unsent is with the system. Runs whenever the app's own sync does, and from the
    /// system's background refresh.
    func sync(userAsked: Bool = false) async {
        guard let api = connection() else { return }
        if syncing { syncAgain = true; return }
        syncing = true
        defer { syncing = false }
        repeat {
            syncAgain = false
            if state.role == .guest, !userAsked, let asked = state.pulledAt, clock().timeIntervalSince(asked) < Self.guestInterval { return }
            // With no signal this fails, and what's unsent is already with the system or is handed over below.
            try? await pull(api)
            await reconcile()
            if userAsked { send(replacing: true, now: true) }
        } while syncAgain
    }

    private func pull(_ api: TaskAPI) async throws {
        // A first read, or one after the service turned something down, replaces what's here instead of adding to it.
        var fresh: TaskBoard? = state.cursor == 0 || state.needsResync ? TaskBoard() : nil
        var cursor = fresh == nil ? state.cursor : 0
        var last: TaskPage?
        while last?.more != false {
            let page = try await api.tasks(since: cursor)
            if let known = state.email, known != page.email {
                // Someone else has connected this phone, so nothing saved here is theirs.
                forget()
                state.email = page.email
                fresh = TaskBoard()
                cursor = 0
                continue
            }
            let old = state.board
            if fresh != nil { Self.merge(page, into: &fresh!, keeping: old) } else { Self.merge(page, into: &state.board, keeping: old) }
            cursor = page.cursor
            last = page
        }
        guard let last else { return }
        state.role = last.role
        state.email = last.email
        if last.role == .guest {
            forget()
        } else {
            if let fresh {
                state.board = fresh
                state.needsResync = false
            }
            // The service still lists a check-off to whoever made it, after its task has gone to someone else.
            state.board.checkOffs = state.board.checkOffs.filter { state.board.tasks[$0.value.taskID] != nil }
            state.cursor = cursor
            state.people = last.people
            state.refused = false
        }
        state.pulledAt = clock()
        write()
        board = shown()
    }

    private static func merge(_ page: TaskPage, into board: inout TaskBoard, keeping old: TaskBoard) {
        for item in page.tasks {
            switch item {
            case let .task(task) where !task.deleted: board.tasks[task.id] = task
            case let .task(task): board.remove(task.id)
            case let .gone(id): board.remove(id)
            case .unreadable: break
            }
        }
        for var done in page.completions.compactMap(\.value) {
            done.before = old.checkOffs[done.id]?.before
            board.checkOffs[done.id] = done
        }
    }

    /// Drops everything about tasks: for a guest, or when the phone changes hands.
    private func forget() {
        if let batch = state.inFlight { uploads.cancel(batch.uploadKey); try? FileManager.default.removeItem(at: bodyFile(batch)) }
        state.photos.forEach { uploads.cancel($0.uploadKey) }
        flying = []
        let role = state.role, email = state.email
        state = TaskState()
        state.role = role
        state.email = email
    }

    @discardableResult private func write() -> Bool {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        guard let data = try? encoder.encode(state) else { return false }
        return (try? data.write(to: file, options: Self.writing)) != nil
    }
}
