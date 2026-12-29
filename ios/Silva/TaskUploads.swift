import BackgroundTasks
import Foundation
import os
import UIKit

// How a check-off made with no signal reaches the service when the app is never opened again. Each change is handed to a
// background `URLSession` the moment it's made. iOS keeps the request, sends it when there's a connection, and relaunches
// the app in the background to hear the answer. A user force-quit cancels those requests until the app is next opened.

/// The system's own uploader. Requests are files, because that's the only kind a background session sends.
@MainActor final class BackgroundUploads: NSObject, TaskUploader, URLSessionDataDelegate {
    static let shared = BackgroundUploads()
    /// Debug and Release are separate apps, and each needs a session of its own.
    nonisolated static let identifier = (Bundle.main.bundleIdentifier ?? "silva") + ".task-uploads"
    /// An answer is a short list of results. Anything longer isn't one, and isn't kept.
    private nonisolated static let bodyLimit = 1_000_000

    var finished: ((TaskUploadResult) -> Void)?
    /// What iOS gave the app to call once every waiting answer has been recorded.
    var systemCompletion: (() -> Void)?
    var token: () -> CloudToken? = CloudToken.load
    private let bodies = OSAllocatedUnfairLock(initialState: [Int: Data]())
    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.background(withIdentifier: Self.identifier)
        // Relaunch the app to hear the answer, and send as soon as there's any connection rather than waiting for Wi-Fi and power.
        configuration.sessionSendsLaunchEvents = true
        configuration.isDiscretionary = false
        configuration.allowsCellularAccess = true
        configuration.timeoutIntervalForResource = 7 * 86_400
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        return URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }()

    /// Makes the session, which is what lets iOS deliver answers that came while the app wasn't running.
    func open() { _ = session }

    func outstanding() async -> Set<String> {
        Set(await session.allTasks.filter { $0.state == .running || $0.state == .suspended }.compactMap(\.taskDescription))
    }

    func start(_ upload: TaskUpload) -> Bool {
        // A background session can't send a file that isn't there, so it's never asked to.
        guard let token = token(), FileManager.default.fileExists(atPath: upload.file.path) else { return false }
        var request = URLRequest(url: CloudService.base.appendingPathComponent(upload.path))
        request.httpMethod = upload.method
        token.sign(&request)
        request.setValue(upload.contentType, forHTTPHeaderField: "Content-Type")
        let task = session.uploadTask(with: request, fromFile: upload.file)
        task.taskDescription = upload.key
        task.earliestBeginDate = upload.notBefore
        let size = (try? upload.file.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        task.countOfBytesClientExpectsToSend = Int64(size + 1024)
        task.countOfBytesClientExpectsToReceive = 16 * 1024
        task.resume()
        return true
    }

    /// For a change of account. Whatever was unsent is still in that account's outbox, and goes when its owner signs in again.
    func cancelAll() {
        session.getAllTasks { tasks in tasks.forEach { $0.cancel() } }
    }

    func cancel(_ key: String) {
        session.getAllTasks { tasks in tasks.filter { $0.taskDescription == key }.forEach { $0.cancel() } }
    }

    nonisolated func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        bodies.withLock { held in
            guard (held[dataTask.taskIdentifier]?.count ?? 0) + data.count <= Self.bodyLimit else { return }
            held[dataTask.taskIdentifier, default: Data()].append(data)
        }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let body = bodies.withLock { $0.removeValue(forKey: task.taskIdentifier) } ?? Data()
        // Cancelled here because a newer request replaced it, or by a force-quit. Either way nothing was answered, and whatever is
        // still unsent is handed over again the next time the app looks.
        guard let key = task.taskDescription, (error as? URLError)?.code != .cancelled else { return }
        let response = task.response as? HTTPURLResponse
        let result = TaskUploadResult(key: key, status: error == nil ? response?.statusCode : nil, body: body,
                                      offService: response?.url?.host.map { $0 != CloudService.base.host } ?? false)
        // The main queue keeps these in order, ahead of the call that tells iOS the app is done.
        DispatchQueue.main.async { MainActor.assumeIsolated { self.finished?(result) } }
    }

    nonisolated func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        DispatchQueue.main.async {
            MainActor.assumeIsolated {
                self.systemCompletion?()
                self.systemCompletion = nil
            }
        }
    }
}

extension TaskStore {
    /// The app's own store, shared by the screens and by a launch in the background that has no screens.
    /// Nil only if the app's storage can't be opened, in which case nothing about tasks runs.
    static var live: TaskStore? {
        if let made { return made.store }
        let store = makeLive()
        made = (store, ())
        return store
    }
    private static var made: (store: TaskStore?, Void)?

    /// For a change of account: the next use opens the other account's tasks.
    static func resetLive() { made = nil }

    private static func makeLive() -> TaskStore? {
        guard let disk = try? DiskStore() else { return nil }
        let store = TaskStore(directory: disk.directory, uploads: BackgroundUploads.shared)
        // Until the screens exist and supply the connection they use, the token in the Keychain is enough to read and send.
        let token = CloudService.standIn == nil ? CloudToken.load() : CloudToken(client_id: "stand-in", client_secret: "stand-in")
        let api = token.map { LiveCloudAPI(token: $0) }
        store.connection = { api }
        if CloudService.standIn != nil {
            store.isStandIn = true
            BackgroundUploads.shared.token = { token }
        }
        return store
    }
}

/// The system's occasional wake in the background, used to fetch new work before anyone opens the app.
enum TaskRefresh {
    static let identifier = (Bundle.main.bundleIdentifier ?? "silva") + ".tasks"
    /// iOS decides when, and no sooner than this.
    static let interval: TimeInterval = 3600

    /// Has to happen before launch finishes.
    @MainActor static func register() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: .main) { task in
            MainActor.assumeIsolated { run(task) }
        }
    }

    /// Asks for the next wake. Only for someone with work to fetch: a guest's phone asks for nothing.
    @MainActor static func schedule() {
        guard !AppDelegate.underTest, TaskStore.live?.isOn == true else { return }
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: interval)
        // The simulator has no scheduler, and Background App Refresh can be off. Either way the app still syncs when opened.
        try? BGTaskScheduler.shared.submit(request)
    }

    /// Tells iOS the wake is over, once, whether the work finished or ran out of time.
    @MainActor private final class Wake {
        private let task: BGTask
        private var ended = false
        init(_ task: BGTask) { self.task = task }

        func end(_ success: Bool) {
            guard !ended else { return }
            ended = true
            task.setTaskCompleted(success: success)
        }
    }

    @MainActor private static func run(_ task: BGTask) {
        schedule()
        let wake = Wake(task)
        let work = Task { @MainActor in
            await TaskStore.live?.sync()
            wake.end(true)
        }
        task.expirationHandler = {
            work.cancel()
            Task { @MainActor in wake.end(false) }
        }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    /// Unit tests run inside the app, and shouldn't have it talking to the system on its own.
    static let underTest = ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] != nil

    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        guard !Self.underTest else { return true }
        TaskRefresh.register()
        // Here rather than in a screen, because iOS can launch the app with no screen at all to deliver an answer.
        let store = TaskStore.live
        BackgroundUploads.shared.open()
        store?.resume()
        return true
    }

    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String, completionHandler: @escaping () -> Void) {
        guard identifier == BackgroundUploads.identifier, !Self.underTest else { completionHandler(); return }
        BackgroundUploads.shared.systemCompletion = completionHandler
        BackgroundUploads.shared.open()
    }
}
