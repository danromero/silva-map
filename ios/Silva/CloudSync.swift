import AuthenticationServices
import CryptoKit
import Foundation
import ImageIO
import Network
import Security
import UIKit

// Copies waypoints, photos and finished hikes to and from the cloud. The phone's own files stay what it reads and
// writes, so a failure here can't affect the map, recording or saving a photo. A recording in progress stays here.

/// A device's Access service token, kept in the Keychain. Both parts are sent on every request.
struct CloudToken: Codable, Equatable {
    var client_id: String
    var client_secret: String

    private static let service = "cloud-sync-token"

    /// The token arrives as a file placed in the app's storage at install, then moves here.
    static func adopt(from file: URL) {
        guard let data = try? Data(contentsOf: file) else { return }
        if (try? JSONDecoder().decode(CloudToken.self, from: data)) != nil, store(data) {
            try? FileManager.default.removeItem(at: file)
        }
    }

    /// Reads the token from the address the Connect page sends the sign-in session back to.
    init?(callback url: URL) {
        guard url.scheme == Deployment.urlScheme, url.host == "connected", let fragment = url.fragment else { return nil }
        var parts = URLComponents()
        parts.percentEncodedQuery = fragment
        let values = Dictionary(uniqueKeysWithValues: (parts.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        guard let id = values["id"], let secret = values["secret"], !id.isEmpty, !secret.isEmpty else { return nil }
        client_id = id
        client_secret = secret
    }

    init(client_id: String, client_secret: String) {
        self.client_id = client_id
        self.client_secret = client_secret
    }

    func save() -> Bool {
        (try? JSONEncoder().encode(self)).map(Self.store) ?? false
    }

    private static func store(_ data: Data) -> Bool {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
        SecItemDelete(query as CFDictionary)
        // Available after first unlock so a hike's photos can sync with the screen locked. Not in backups.
        let attributes = query.merging([
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]) { _, new in new }
        return SecItemAdd(attributes as CFDictionary, nil) == errSecSuccess
    }

    static func delete() {
        SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service] as CFDictionary)
    }

    static func load() -> CloudToken? {
        var result: AnyObject?
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                    kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess, let data = result as? Data else { return nil }
        return try? JSONDecoder().decode(CloudToken.self, from: data)
    }

    /// What gets a request through the Access gate.
    func sign(_ request: inout URLRequest) {
        request.setValue(client_id, forHTTPHeaderField: "CF-Access-Client-Id")
        request.setValue(client_secret, forHTTPHeaderField: "CF-Access-Client-Secret")
    }
}

enum CloudService {
    /// In Debug, `SILVA_TEST_TASK_SERVER` points tasks at a stand-in service on the Mac, to watch the real background uploads work
    /// in the simulator. It's remembered, because iOS relaunches the app to deliver an answer without it. `off` forgets it.
    static let standIn: URL? = {
        #if DEBUG
        let key = "SilvaTestTaskServer"
        if let value = ProcessInfo.processInfo.environment["SILVA_TEST_TASK_SERVER"] {
            UserDefaults.standard.set(value == "off" ? nil : value, forKey: key)
        }
        return UserDefaults.standard.string(forKey: key).flatMap { URL(string: $0) }
        #else
        return nil
        #endif
    }()
    static let base = standIn ?? Deployment.server
}

struct RemoteWaypoint: Codable, Equatable {
    var id: String
    var name: String
    var latitude: Double
    var longitude: Double
    var accuracy: Double?
    var photo_hash: String?
    var thumb_hash: String?
    var created_at: Double
    var deleted: Bool
    var seq: Int
}

struct OutgoingWaypoint: Codable, Equatable {
    var id: String
    var name: String
    var latitude: Double
    var longitude: Double
    var accuracy: Double?
    var photo_hash: String?
    var thumb_hash: String?
    var created_at: Double
    var deleted: Bool
    var base_seq: Int
}

struct PushResult: Codable, Equatable {
    var id: String
    var seq: Int
    var status: String
}

struct PullPage: Codable, Equatable {
    var changes: [RemoteWaypoint]
    var cursor: Int
    var more: Bool
}

struct RemoteHike: Codable, Equatable {
    var id: String
    var name: String
    var activity: String
    var map_revision: String
    var started_at: Double
    var ended_at: Double
    var distance_m: Double
    var active_seconds: Double
    var track_hash: String?
    var deleted: Bool
    var seq: Int
}

struct OutgoingHike: Codable, Equatable {
    var id: String
    var name: String
    var activity: String
    var map_revision: String
    var started_at: Double
    var ended_at: Double
    var distance_m: Double
    var active_seconds: Double
    var point_count: Int
    var segment_count: Int
    var track_hash: String?
    var deleted: Bool
    var base_seq: Int
}

struct HikePullPage: Codable, Equatable {
    var changes: [RemoteHike]
    var cursor: Int
    var more: Bool
}

protocol CloudAPI: AnyObject {
    func pull(since: Int) async throws -> PullPage
    func push(_ changes: [OutgoingWaypoint]) async throws -> [PushResult]
    func upload(_ data: Data, hash: String) async throws
    func download(hash: String) async throws -> Data
    func pullHikes(since: Int) async throws -> HikePullPage
    func pushHikes(_ changes: [OutgoingHike]) async throws -> [PushResult]
    func uploadTrack(_ data: Data, hash: String) async throws
    func zones() async throws -> ZoneDocument
    func routes() async throws -> [SavedRoute]
}

/// A finished hike's track as the cloud stores it: one gzip file of JSON, holding every fix exactly as saved, with times in
/// Unix seconds. Pieces stay separate, because a gap between them is time nothing was recorded. The desktop and web read this too.
enum CloudTrack {
    private struct File: Codable {
        var format = 1
        var segments: [[TrackPoint]]
    }

    static func encode(_ segments: [[TrackPoint]]) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        encoder.dateEncodingStrategy = .secondsSince1970
        return try gzip(encoder.encode(File(segments: segments)))
    }

    static func decode(_ data: Data) throws -> [[TrackPoint]] {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .secondsSince1970
        let file = try decoder.decode(File.self, from: gunzip(data))
        guard file.format == 1 else { throw CloudError.unreadable }
        return file.segments
    }

    /// Foundation compresses to raw DEFLATE, so the gzip header and trailer are added here. Times are left zero so the same track
    /// always makes the same file.
    static func gzip(_ data: Data) throws -> Data {
        var file = Data([0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff])
        file.append(try (data as NSData).compressed(using: .zlib) as Data)
        for value in [crc32(data), UInt32(truncatingIfNeeded: data.count)] {
            file.append(contentsOf: (0..<4).map { UInt8(truncatingIfNeeded: value >> (8 * $0)) })
        }
        return file
    }

    /// Reads what `gzip` writes. The file's hash has already been checked.
    static func gunzip(_ file: Data) throws -> Data {
        guard file.count >= 18, file.prefix(4).elementsEqual([0x1f, 0x8b, 8, 0]) else { throw CloudError.unreadable }
        let body = file.subdata(in: (file.startIndex + 10)..<(file.endIndex - 8))
        return try (body as NSData).decompressed(using: .zlib) as Data
    }

    static func crc32(_ data: Data) -> UInt32 {
        var crc: UInt32 = 0xffff_ffff
        for byte in data {
            crc ^= UInt32(byte)
            for _ in 0..<8 { crc = crc & 1 == 1 ? (crc >> 1) ^ 0xedb8_8320 : crc >> 1 }
        }
        return ~crc
    }
}

enum CloudError: Error, Equatable {
    case refused(Int), unreadable, corrupted

    /// The service itself said this phone no longer has access. Over HTTPS these can only come from Access or the Worker:
    /// a bad token gets 401, someone taken off the list 403, and a login redirect 302. A bad network gets none of them.
    var accessEnded: Bool {
        if case let .refused(status) = self { return [401, 403, 302].contains(status) }
        return false
    }
}

/// A redirect means Access refused the token and is offering a login page, which a device can't use. Its own object, since a
/// session holds its delegate until it's invalidated, and a client holding its own session would never be freed.
private final class RefuseRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest) async -> URLRequest? { nil }
}

/// Talks to the service through the Access gate. Nothing in it changes after it's made, so it's safe to call from several tasks at once.
final class LiveCloudAPI: CloudAPI, TaskAPI, MapFileSource {
    private let base = CloudService.base
    private let token: CloudToken
    private let session = URLSession(configuration: .ephemeral, delegate: RefuseRedirects(), delegateQueue: nil)

    init(token: CloudToken) { self.token = token }
    deinit { session.finishTasksAndInvalidate() }

    /// Whose token this is, which decides whose library the phone opens.
    func email() async throws -> String {
        struct Me: Decodable { let email: String }
        return try JSONDecoder().decode(Me.self, from: try await send("GET", "api/me")).email
    }

    private func send(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil, type: String? = nil) async throws -> Data {
        var components = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { components.queryItems = query }
        var request = URLRequest(url: components.url!)
        request.httpMethod = method
        request.timeoutInterval = 60
        token.sign(&request)
        if let type { request.setValue(type, forHTTPHeaderField: "Content-Type") }
        request.httpBody = body
        let (data, response) = try await session.data(for: request)
        guard let status = (response as? HTTPURLResponse)?.statusCode, (200..<300).contains(status) else {
            throw CloudError.refused((response as? HTTPURLResponse)?.statusCode ?? 0)
        }
        return data
    }

    func pull(since: Int) async throws -> PullPage {
        try JSONDecoder().decode(PullPage.self, from: try await send("GET", "api/sync", query: [URLQueryItem(name: "since", value: String(since))]))
    }

    func push(_ changes: [OutgoingWaypoint]) async throws -> [PushResult] {
        struct Body: Codable { var changes: [OutgoingWaypoint] }
        struct Reply: Codable { var results: [PushResult] }
        let data = try await send("POST", "api/sync", body: try JSONEncoder().encode(Body(changes: changes)), type: "application/json")
        return try JSONDecoder().decode(Reply.self, from: data).results
    }

    func upload(_ data: Data, hash: String) async throws {
        _ = try await send("PUT", "api/files/\(hash)", body: data, type: "image/jpeg")
    }

    func uploadTrack(_ data: Data, hash: String) async throws {
        _ = try await send("PUT", "api/files/\(hash)", body: data, type: "application/gzip")
    }

    func pullHikes(since: Int) async throws -> HikePullPage {
        try JSONDecoder().decode(HikePullPage.self, from: try await send("GET", "api/hikes", query: [URLQueryItem(name: "since", value: String(since))]))
    }

    func pushHikes(_ changes: [OutgoingHike]) async throws -> [PushResult] {
        struct Body: Codable { var changes: [OutgoingHike] }
        struct Reply: Codable { var results: [PushResult] }
        let data = try await send("POST", "api/hikes", body: try JSONEncoder().encode(Body(changes: changes)), type: "application/json")
        return try JSONDecoder().decode(Reply.self, from: data).results
    }

    func download(hash: String) async throws -> Data {
        try await send("GET", "api/files/\(hash)")
    }

    func zones() async throws -> ZoneDocument {
        struct Reply: Codable { var document: ZoneDocument }
        return try JSONDecoder().decode(Reply.self, from: try await send("GET", "api/zones")).document
    }

    func routes() async throws -> [SavedRoute] {
        struct Reply: Codable { var routes: [SavedRoute] }
        return try JSONDecoder().decode(Reply.self, from: try await send("GET", "api/routes")).routes
    }

    func mapFile(_ path: String) async throws -> Data {
        try await send("GET", "map/\(path)")
    }

    func tasks(since: Int) async throws -> TaskPage {
        try JSONDecoder().decode(TaskPage.self, from: try await send("GET", "api/tasks", query: [URLQueryItem(name: "since", value: String(since))]))
    }

    func taskPhoto(hash: String) async throws -> Data {
        try await send("GET", "api/tasks/files/\(hash)")
    }
}

#if DEBUG
/// For UI tests: a connected phone with no signal, until a file called `online` appears in the folder holding the map package.
final class TestMapConnection: CloudAPI, MapFileSource {
    private let folder: URL
    init(folder: URL) { self.folder = folder }

    func mapFile(_ path: String) async throws -> Data {
        guard FileManager.default.fileExists(atPath: folder.appendingPathComponent("online").path) else { throw URLError(.notConnectedToInternet) }
        return try Data(contentsOf: folder.appendingPathComponent(path))
    }

    private var offline: URLError { URLError(.notConnectedToInternet) }
    func pull(since: Int) async throws -> PullPage { throw offline }
    func push(_ changes: [OutgoingWaypoint]) async throws -> [PushResult] { throw offline }
    func upload(_ data: Data, hash: String) async throws { throw offline }
    func download(hash: String) async throws -> Data { throw offline }
    func pullHikes(since: Int) async throws -> HikePullPage { throw offline }
    func pushHikes(_ changes: [OutgoingHike]) async throws -> [PushResult] { throw offline }
    func uploadTrack(_ data: Data, hash: String) async throws { throw offline }
    func zones() async throws -> ZoneDocument { throw offline }
    func routes() async throws -> [SavedRoute] { throw offline }
}
#endif

/// What's been sent and what hasn't. Saved beside the library, which keeps its own format.
struct SyncState: Codable, Equatable {
    struct Record: Codable, Equatable {
        var seq = 0
        /// Bumped by each local change, and compared with `pushed` to know what still needs sending.
        var revision = 1
        var pushed = 0
        var photoHash: String?
        var thumbHash: String?
        /// The track file already stored, for a hike.
        var trackHash: String?
        /// A revision the service turned down. It isn't sent again, and the service's own copy can replace it, until it changes here.
        var rejected: Int?
        var dirty: Bool { revision > pushed }
        /// Unsent, and not a change the service has already refused.
        var waiting: Bool { dirty && rejected != revision }
    }
    var cursor = 0
    /// The last sync that finished, so the row reads "Up to date" from launch instead of starting at "Waiting".
    var lastSynced: Date?
    var records: [String: Record] = [:]
    /// Deleted here and not yet confirmed by the service.
    var tombstones: [String: Waypoint] = [:]
    /// The same again for hikes, which pull from their own list.
    var hikeCursor = 0
    var hikeRecords: [String: Record] = [:]
    var hikeTombstones: [String: OutgoingHike] = [:]
}

extension SyncState {
    /// A file from before hikes synced has none of their fields. It must keep its place in the waypoints all the same.
    init(from decoder: Decoder) throws {
        let saved = try decoder.container(keyedBy: CodingKeys.self)
        cursor = try saved.decode(Int.self, forKey: .cursor)
        lastSynced = try saved.decodeIfPresent(Date.self, forKey: .lastSynced)
        records = try saved.decode([String: Record].self, forKey: .records)
        tombstones = try saved.decode([String: Waypoint].self, forKey: .tombstones)
        hikeCursor = try saved.decodeIfPresent(Int.self, forKey: .hikeCursor) ?? 0
        hikeRecords = try saved.decodeIfPresent([String: Record].self, forKey: .hikeRecords) ?? [:]
        hikeTombstones = try saved.decodeIfPresent([String: OutgoingHike].self, forKey: .hikeTombstones) ?? [:]
    }
}

extension Waypoint {
    var cloudID: String { id.uuidString.lowercased() }
}

extension Hike {
    var cloudID: String { id.uuidString.lowercased() }

    /// Only finished hikes get here. The end can't come before the start, even if the clock moved during a hike, or the service would refuse it.
    func outgoing(trackHash: String?, deleted: Bool, baseSeq: Int) -> OutgoingHike {
        let milliseconds = { (date: Date) in (date.timeIntervalSince1970 * 1000).rounded() }
        return OutgoingHike(id: cloudID, name: name, activity: kind.rawValue, map_revision: mapRevision, started_at: milliseconds(startedAt),
                            ended_at: milliseconds(max(endedAt ?? startedAt, startedAt)), distance_m: distanceMeters, active_seconds: activeSeconds,
                            point_count: pointCount, segment_count: segments.count, track_hash: trackHash, deleted: deleted, base_seq: baseSeq)
    }
}

/// Asks whether an address is approved, before anyone has signed in.
struct AddressCheck {
    var isApproved: (String) async throws -> Bool

    static let live = AddressCheck { email in
        var request = URLRequest(url: Deployment.check.appendingPathComponent("v1/check"))
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(["email": email])
        let (data, response) = try await URLSession(configuration: .ephemeral).data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw CloudError.refused((response as? HTTPURLResponse)?.statusCode ?? 0) }
        struct Reply: Decodable { var approved: Bool }
        return try JSONDecoder().decode(Reply.self, from: data).approved
    }
}

/// Opens the sign-in page in a session whose callback address only this session receives.
@MainActor final class WebSignIn: NSObject, ASWebAuthenticationPresentationContextProviding {
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first ?? ASPresentationAnchor()
    }

    /// What the first screen says when sign-in ends without connecting. A sheet that closes by itself also reports a cancel, so that gets words too.
    static func message(for error: Error) -> String {
        (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin
            ? "Sign-in didn't finish. Tap Continue to try again."
            : "Couldn't finish signing in. Try again."
    }

    func run(_ url: URL) async throws -> URL {
        try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: url, callbackURLScheme: Deployment.urlScheme) { callback, error in
                if let callback { continuation.resume(returning: callback) }
                else { continuation.resume(throwing: error ?? CloudError.unreadable) }
            }
            session.presentationContextProvider = self
            // Each sign-in starts clean, so signing in as someone else can't quietly reuse the last person's login.
            session.prefersEphemeralWebBrowserSession = true
            if !session.start() { continuation.resume(throwing: CloudError.unreadable) }
        }
    }
}

/// What a pull can change about a hike already on this phone.
struct CloudHikeEdit: Equatable {
    var name: String
    var activity: Activity
}

@MainActor final class CloudSync: ObservableObject {
    enum Status: Equatable { case off, syncing, synced(Date), waiting }
    @Published private(set) var status = Status.off
    @Published private(set) var state = SyncState()
    weak var model: AppModel?
    private var api: CloudAPI?
    private let stateFile: URL
    private let disk: DiskStore
    private var running = false
    private var requestedAgain = false
    private var lastRun = Date.distantPast
    private var monitor: NWPathMonitor?
    /// Whether the last network update had a usable path. Nil until the first one arrives.
    private var online: Bool?
    private static let batch = 50
    nonisolated private static let interval: TimeInterval = 60
    /// Zones and routes change rarely, and only on the hosted map.
    private static let placesInterval: TimeInterval = 900
    private var lastPlacesCheck = Date.distantPast

    init(disk: DiskStore, api: CloudAPI? = nil) {
        self.disk = disk
        self.api = api
        stateFile = disk.directory.appendingPathComponent("sync-state.json")
        // A damaged file only means sending things again, which the service treats as no change.
        if let data = try? Data(contentsOf: stateFile), let saved = try? JSONDecoder().decode(SyncState.self, from: data) { state = saved }
        if self.api == nil {
            CloudToken.adopt(from: disk.directory.appendingPathComponent("sync-token.json"))
            if let token = CloudToken.load() { self.api = LiveCloudAPI(token: token) }
        }
        if self.api != nil { status = state.lastSynced.map { .synced($0) } ?? .waiting }
    }

    var isConnected: Bool { api != nil }
    var mapSource: MapFileSource? { api as? MapFileSource }
    var taskAPI: TaskAPI? { api as? TaskAPI }
    /// Run on every sync, with whether someone asked for it.
    var alsoSync: ((Bool) -> Void)?

    /// Access has ended. What's saved on the phone stays, and starts syncing again if this person connects again.
    func disconnect() {
        CloudToken.delete()
        api = nil
        monitor?.cancel()
        monitor = nil
        status = .off
        model?.updatePlaces(SharedPlaces())
        objectWillChange.send()
    }

    /// Takes a token returned by sign-in, and starts syncing with it.
    func connect(with token: CloudToken) -> Bool {
        guard token.save() else { return false }
        api = LiveCloudAPI(token: token)
        objectWillChange.send()
        start()
        return true
    }

    var waitingCount: Int {
        state.tombstones.keys.filter { state.records[$0]?.waiting ?? true }.count
            + state.hikeTombstones.keys.filter { state.hikeRecords[$0]?.waiting ?? true }.count
            + (model?.state.waypoints.filter { state.records[$0.cloudID]?.waiting ?? true }.count ?? 0)
            + (model?.state.hikes.filter { state.hikeRecords[$0.cloudID]?.waiting ?? true }.count ?? 0)
    }

    /// Starts syncing if this device has a token. Without one, nothing here does anything.
    func start() {
        guard api != nil else { return }
        if status == .off { status = state.lastSynced.map { .synced($0) } ?? .waiting }
        if monitor == nil {
            let monitor = NWPathMonitor()
            monitor.pathUpdateHandler = { [weak self] path in
                let usable = path.status == .satisfied
                Task { @MainActor in self?.networkChanged(usable: usable) }
            }
            monitor.start(queue: .main)
            self.monitor = monitor
        }
        request()
    }

    func markChanged(_ id: String) {
        var record = state.records[id] ?? SyncState.Record(revision: 0)
        record.revision += 1
        state.records[id] = record
        saveState()
    }

    func markDeleted(_ waypoint: Waypoint) {
        state.tombstones[waypoint.cloudID] = waypoint
        markChanged(waypoint.cloudID)
    }

    func markRestored(_ waypoint: Waypoint) {
        state.tombstones[waypoint.cloudID] = nil
        markChanged(waypoint.cloudID)
    }

    func markHikeChanged(_ id: String) {
        var record = state.hikeRecords[id] ?? SyncState.Record(revision: 0)
        record.revision += 1
        state.hikeRecords[id] = record
        saveState()
    }

    func markHikeDeleted(_ hike: Hike) {
        // A hike deleted before it ever went up has no track to name, and the service answers that there's nothing to do.
        state.hikeTombstones[hike.cloudID] = hike.outgoing(trackHash: state.hikeRecords[hike.cloudID]?.trackHash, deleted: true, baseSeq: 0)
        markHikeChanged(hike.cloudID)
    }

    func markHikeRestored(_ hike: Hike) {
        state.hikeTombstones[hike.cloudID] = nil
        markHikeChanged(hike.cloudID)
    }

    /// A phone changes networks all the time, between Wi-Fi and cellular and between cell addresses, and each change arrives
    /// here. On November 7, 2026 syncing on every one sent a request every 3 s. Only coming back from no network is news.
    func networkChanged(usable: Bool) {
        defer { online = usable }
        if usable && online == false { request() }
    }

    /// For regular occasions: a clock tick, a GPS fix during a hike in the background, or returning to the app.
    func requestIfDue(at now: Date, every interval: TimeInterval = CloudSync.interval) {
        guard api != nil, now.timeIntervalSince(lastRun) >= interval else { return }
        request()
    }

    func request() {
        guard api != nil else { return }
        Task { await sync() }
    }

    /// Shows Syncing only while something is being sent, or when someone pulled to refresh. A routine check with nothing
    /// to send leaves the row alone and then updates its time, so the row doesn't flicker.
    func sync(userAsked: Bool = false) async {
        guard let api else { return }
        if running { requestedAgain = true; return }
        running = true
        repeat {
            requestedAgain = false
            lastRun = Date()
            if userAsked || waitingCount > 0 { status = .syncing }
            // Each step fails alone, so a push the service turns down can't keep the pull or the hikes from running. The
            // hikes come after the waypoints, so trouble with a track can't hold them up.
            var failed = false
            do { try await push(api) } catch { failed = true }
            do { try await pull(api) } catch { failed = true }
            do { try await pushHikes(api) } catch { failed = true }
            do { try await pullHikes(api) } catch { failed = true }
            await refreshPlaces(api, force: userAsked)
            if failed {
                // Everything stays recorded as unsent, for next time. With nothing waiting, the last success still holds.
                if waitingCount > 0 || !isSynced { status = .waiting }
                requestedAgain = false
            } else {
                let finished = Date()
                status = .synced(finished)
                state.lastSynced = finished
                saveState()
            }
            // Tasks keep their own files and their own failures, so they're read whatever happened above, and nothing here waits for them.
            alsoSync?(userAsked)
        } while requestedAgain
        running = false
    }

    /// Each can fail alone, and what's already on the phone stays. If both fail, the next sync tries again.
    private func refreshPlaces(_ api: CloudAPI, force: Bool) async {
        guard let model, force || Date().timeIntervalSince(lastPlacesCheck) >= Self.placesInterval else { return }
        lastPlacesCheck = Date()
        let zones = try? await api.zones(), routes = try? await api.routes()
        if zones == nil && routes == nil { lastPlacesCheck = .distantPast }
        model.updatePlaces(SharedPlaces(zones: zones ?? model.places.zones, routes: routes ?? model.places.routes))
    }

    private var isSynced: Bool {
        if case .synced = status { return true }
        return false
    }

    private func saveState() {
        guard let data = try? JSONEncoder().encode(state) else { return }
        try? data.write(to: stateFile, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// The service turned the whole request down, which sending it again can't change. The task store reads the same three.
    nonisolated static func isRejection(_ error: Error) -> Bool {
        if case let CloudError.refused(status) = error { return [400, 413, 415].contains(status) }
        return false
    }

    /// Sends changes together, and if the service turns the request down, one at a time to find the one it won't take. That one
    /// goes to `rejected` and gets no result, and the rest still go. One bad record used to stop every sync pass after it.
    private func deliver<Change>(_ changes: [Change], id: (Change) -> String, using send: ([Change]) async throws -> [PushResult],
                                 rejected: (String) -> Void) async throws -> [PushResult] {
        do {
            return try await send(changes)
        } catch let error where Self.isRejection(error) && changes.count > 1 {
            var results: [PushResult] = []
            for change in changes { results += try await deliver([change], id: id, using: send, rejected: rejected) }
            return results
        } catch let error where Self.isRejection(error) {
            changes.first.map { rejected(id($0)) }
            return []
        }
    }

    private func push(_ api: CloudAPI) async throws {
        guard let model else { return }
        var pending: [(waypoint: Waypoint, deleted: Bool)] = model.state.waypoints
            .filter { state.records[$0.cloudID]?.waiting ?? true }.map { ($0, false) }
        pending += state.tombstones.values.filter { state.records[$0.cloudID]?.waiting ?? true }.map { ($0, true) }
        while !pending.isEmpty {
            let group = Array(pending.prefix(Self.batch))
            pending.removeFirst(group.count)
            var changes: [OutgoingWaypoint] = []
            var revisions: [String: Int] = [:]
            for (waypoint, deleted) in group {
                let id = waypoint.cloudID
                if state.records[id] == nil { state.records[id] = SyncState.Record() }
                revisions[id] = state.records[id]!.revision
                // A photo is stored before the record that refers to it. One the service won't take holds back only its own pin.
                if !deleted, waypoint.hasPhoto == true {
                    do { try await uploadPhoto(waypoint, using: api) } catch let error where Self.isRejection(error) {
                        state.records[id]?.rejected = revisions[id]
                        continue
                    }
                }
                let record = state.records[id]!
                changes.append(OutgoingWaypoint(
                    id: id, name: waypoint.name, latitude: waypoint.coordinate.latitude, longitude: waypoint.coordinate.longitude,
                    accuracy: waypoint.accuracy, photo_hash: record.photoHash, thumb_hash: record.thumbHash,
                    created_at: (waypoint.createdAt.timeIntervalSince1970 * 1000).rounded(), deleted: deleted, base_seq: record.seq))
            }
            let results = try await deliver(changes, id: { $0.id }, using: { try await api.push($0) }) { id in
                state.records[id]?.rejected = revisions[id]
            }
            for result in results {
                guard var record = state.records[result.id] else { continue }
                if result.status == "missing_file" {
                    // The service lost a file or never got it, so send it again next time.
                    record.photoHash = nil
                    record.thumbHash = nil
                } else {
                    // A change made while this was in flight stays unsent.
                    record.pushed = max(record.pushed, revisions[result.id] ?? record.pushed)
                    record.seq = max(record.seq, result.seq)
                    if !record.dirty { state.tombstones[result.id] = nil }
                }
                state.records[result.id] = record
            }
            saveState()
        }
    }

    private func uploadPhoto(_ waypoint: Waypoint, using api: CloudAPI) async throws {
        let id = waypoint.cloudID
        guard state.records[id]?.photoHash == nil else { return }
        let url = disk.photoURL(waypoint.id)
        // Read, hashed and shrunk off the main thread, as a track is encoded: this can run during a recording.
        let (photo, photoHash, thumb) = try await Task.detached(priority: .utility) { () throws -> (Data, String, (data: Data, hash: String)?) in
            let photo = try Data(contentsOf: url)
            let thumb = Self.thumbnail(of: photo).map { (data: $0, hash: Self.sha256($0)) }
            return (photo, Self.sha256(photo), thumb)
        }.value
        try await api.upload(photo, hash: photoHash)
        if let thumb { try await api.upload(thumb.data, hash: thumb.hash) }
        state.records[id]?.photoHash = photoHash
        state.records[id]?.thumbHash = thumb?.hash
        saveState()
    }

    private func pull(_ api: CloudAPI) async throws {
        var more = true
        while more {
            let page = try await api.pull(since: state.cursor)
            guard let model else { return }
            var removed: Set<UUID> = []
            var upserts: [Waypoint] = []
            for change in page.changes {
                guard let uuid = UUID(uuidString: change.id) else { continue }
                var record = state.records[change.id] ?? SyncState.Record(revision: 0)
                record.seq = max(record.seq, change.seq)
                // Something changed here that hasn't been sent wins, and goes up next. The older version stays in history there.
                if record.waiting { state.records[change.id] = record; continue }
                record.photoHash = change.photo_hash
                record.thumbHash = change.thumb_hash
                state.records[change.id] = record
                if change.deleted {
                    removed.insert(uuid)
                } else {
                    let coordinate = Coordinate(latitude: change.latitude, longitude: change.longitude)
                    guard coordinate.isValid else { continue }
                    upserts.append(Waypoint(id: uuid, name: change.name, coordinate: coordinate,
                                            createdAt: Date(timeIntervalSince1970: change.created_at / 1000),
                                            accuracy: change.accuracy, hasPhoto: change.photo_hash == nil ? nil : true))
                }
            }
            // The position is only saved once the library holding these changes is.
            guard model.applyCloudChanges(upserts: upserts, removed: removed) else { throw CloudError.unreadable }
            state.cursor = page.cursor
            more = page.more
            saveState()
        }
        try await fetchMissingPhotos(using: api)
    }

    /// Every pin with a photo stored on the service but not on this phone, each on its own. The position has already moved
    /// past these records, so a download that fails is tried again on the next sync rather than never. A photo the service
    /// no longer has is skipped, as a hike's missing track is, so it can't fail every sync.
    private func fetchMissingPhotos(using api: CloudAPI) async throws {
        var failure: Error?
        for waypoint in model?.state.waypoints ?? [] where waypoint.hasPhoto == true {
            do { try await fetchPhoto(waypoint, using: api) } catch CloudError.refused(404) { continue } catch { failure = failure ?? error }
        }
        if let failure { throw failure }
    }

    private func pushHikes(_ api: CloudAPI) async throws {
        guard let model else { return }
        let ids = model.state.hikes.map(\.cloudID).filter { state.hikeRecords[$0]?.waiting ?? true }
            + state.hikeTombstones.keys.filter { state.hikeRecords[$0]?.waiting ?? true }
        for start in stride(from: 0, to: ids.count, by: Self.batch) {
            var changes: [OutgoingHike] = []
            var revisions: [String: Int] = [:]
            for id in ids[start..<min(start + Self.batch, ids.count)] {
                if var tombstone = state.hikeTombstones[id] {
                    tombstone.base_seq = state.hikeRecords[id]?.seq ?? 0
                    revisions[id] = state.hikeRecords[id]?.revision ?? 0
                    changes.append(tombstone)
                } else if let hike = model.state.hikes.first(where: { $0.cloudID == id }) {
                    if state.hikeRecords[id] == nil { state.hikeRecords[id] = SyncState.Record() }
                    // Read together, before anything waits, so a rename during the upload stays unsent.
                    revisions[id] = state.hikeRecords[id]!.revision
                    // The track is stored before the record that refers to it. One the service won't take holds back only its own hike.
                    if state.hikeRecords[id]!.trackHash == nil {
                        do { try await uploadTrack(of: hike, using: api) } catch let error where Self.isRejection(error) {
                            state.hikeRecords[id]?.rejected = revisions[id]
                            continue
                        }
                    }
                    let record = state.hikeRecords[id]!
                    changes.append(hike.outgoing(trackHash: record.trackHash, deleted: false, baseSeq: record.seq))
                }
            }
            guard !changes.isEmpty else { continue }
            let results = try await deliver(changes, id: { $0.id }, using: { try await api.pushHikes($0) }) { id in
                state.hikeRecords[id]?.rejected = revisions[id]
            }
            for result in results {
                guard var record = state.hikeRecords[result.id] else { continue }
                if result.status == "missing_file" {
                    // The service lost the track or never got it, so send it again next time.
                    record.trackHash = nil
                } else {
                    // A change made while this was in flight stays unsent.
                    record.pushed = max(record.pushed, revisions[result.id] ?? record.pushed)
                    record.seq = max(record.seq, result.seq)
                    if !record.dirty { state.hikeTombstones[result.id] = nil }
                }
                state.hikeRecords[result.id] = record
            }
            saveState()
        }
    }

    private func uploadTrack(of hike: Hike, using api: CloudAPI) async throws {
        let segments = hike.segments
        // A long hike is a lot of JSON, and this can run during a recording.
        let file = try await Task.detached(priority: .utility) { try CloudTrack.encode(segments) }.value
        let hash = Self.sha256(file)
        try await api.uploadTrack(file, hash: hash)
        state.hikeRecords[hike.cloudID]?.trackHash = hash
        saveState()
    }

    private func pullHikes(_ api: CloudAPI) async throws {
        var more = true
        while more {
            let page = try await api.pullHikes(since: state.hikeCursor)
            guard let model else { return }
            var removed: Set<UUID> = []
            var edits: [UUID: CloudHikeEdit] = [:]
            var added: [Hike] = []
            for change in page.changes {
                guard let uuid = UUID(uuidString: change.id) else { continue }
                var record = state.hikeRecords[change.id] ?? SyncState.Record(revision: 0)
                record.seq = max(record.seq, change.seq)
                // Something changed here that hasn't been sent wins, and goes up next. The older version stays in history there.
                if record.waiting { state.hikeRecords[change.id] = record; continue }
                record.trackHash = change.track_hash
                state.hikeRecords[change.id] = record
                if change.deleted { removed.insert(uuid); continue }
                let start = Date(timeIntervalSince1970: change.started_at / 1000)
                let activity = Activity(rawValue: change.activity) ?? .hike
                // The app won't save a name over 80 characters, and the service counts differently.
                let clipped = String(change.name.trimmingCharacters(in: .whitespacesAndNewlines).prefix(80))
                let edit = CloudHikeEdit(name: clipped.isEmpty ? HikeFormat.defaultName(at: start, activity: activity) : clipped, activity: activity)
                if model.state.hikes.contains(where: { $0.id == uuid }) {
                    edits[uuid] = edit
                } else if let hike = try await download(change, id: uuid, edit: edit, using: api) {
                    added.append(hike)
                }
            }
            // Downloads wait, so something may have been edited here since this page arrived.
            let unsent = { (id: UUID) in self.state.hikeRecords[id.uuidString.lowercased()]?.waiting == true }
            // The position is only saved once the library holding these changes is.
            guard model.applyCloudHikes(added: added.filter { !unsent($0.id) }, edits: edits.filter { !unsent($0.key) }, removed: removed.filter { !unsent($0) }) else {
                throw CloudError.unreadable
            }
            state.hikeCursor = page.cursor
            more = page.more
            saveState()
        }
    }

    /// Nil means this hike can't be taken in, and shouldn't hold up the ones after it: its track is gone, or is in a form this build can't read.
    private func download(_ change: RemoteHike, id: UUID, edit: CloudHikeEdit, using api: CloudAPI) async throws -> Hike? {
        guard let hash = change.track_hash else { return nil }
        let data: Data
        do { data = try await api.download(hash: hash) } catch CloudError.refused(404) { return nil }
        // Checked and decoded off the main thread: a long hike's track is a lot of JSON.
        let read = await Task.detached(priority: .utility) { () -> (intact: Bool, segments: [[TrackPoint]]?) in
            guard Self.sha256(data) == hash else { return (false, nil) }
            return (true, try? CloudTrack.decode(data))
        }.value
        guard read.intact else { throw CloudError.corrupted }
        guard let segments = read.segments else { return nil }
        let hike = Hike(id: id, name: edit.name, activity: edit.activity, mapRevision: change.map_revision,
                        startedAt: Date(timeIntervalSince1970: change.started_at / 1000), endedAt: Date(timeIntervalSince1970: change.ended_at / 1000),
                        segments: segments, distanceMeters: change.distance_m, activeSeconds: change.active_seconds)
        return LibraryState(hikes: [hike]).isValid ? hike : nil
    }

    private func fetchPhoto(_ waypoint: Waypoint, using api: CloudAPI) async throws {
        guard !FileManager.default.fileExists(atPath: disk.photoURL(waypoint.id).path),
              let hash = state.records[waypoint.cloudID]?.photoHash else { return }
        let data = try await api.download(hash: hash)
        guard await Task.detached(priority: .utility, operation: { Self.sha256(data) == hash }).value else { throw CloudError.corrupted }
        try disk.savePhoto(data, for: waypoint.id)
        model?.objectWillChange.send()
    }

    nonisolated static func sha256(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    nonisolated static func thumbnail(of photo: Data) -> Data? {
        guard let source = CGImageSourceCreateWithData(photo as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                  kCGImageSourceCreateThumbnailFromImageAlways: true,
                  kCGImageSourceCreateThumbnailWithTransform: true,
                  kCGImageSourceThumbnailMaxPixelSize: 400,
              ] as CFDictionary) else { return nil }
        return UIImage(cgImage: image).jpegData(compressionQuality: 0.7)
    }
}
