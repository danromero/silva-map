import CryptoKit
import Foundation
import SwiftUI

/// Which person's library this phone is showing. Each account keeps its hikes, waypoints, tasks and sync state in a folder of its
/// own, so signing in as someone else never sends one person's things to another's account.
///
/// The library that was here before accounts existed stays where it is, in the root folder, and belongs to whoever is first known
/// to be signed in. Nothing is ever moved or deleted when switching. The downloaded map is shared, in the root.
struct Accounts {
    struct Record: Codable, Equatable {
        /// The account the root library belongs to. Nil until someone is known to be signed in.
        var rootOwner: String?
        var current: String?
        var signedOut = false
        /// Shown in Saved, so it's clear whose library is open.
        var currentEmail: String?
    }

    let root: URL
    private(set) var record: Record

    static var defaultRoot: URL? {
        try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent(Deployment.dataFolder, isDirectory: true)
    }

    private var file: URL { root.appendingPathComponent("accounts.json") }

    init(root: URL) {
        self.root = root
        record = (try? Data(contentsOf: root.appendingPathComponent("accounts.json"))).flatMap { try? JSONDecoder().decode(Record.self, from: $0) } ?? Record()
    }

    /// The same short name the service files a person's uploads under.
    static func key(for email: String) -> String {
        SHA256.hash(data: Data(email.lowercased().utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    /// Where the open library lives. Signed out, it's a spare one, so the sample map never writes into a person's library.
    var directory: URL {
        let accounts = root.appendingPathComponent("accounts", isDirectory: true)
        if record.signedOut { return accounts.appendingPathComponent("none", isDirectory: true) }
        guard let current = record.current, let owner = record.rootOwner, current != owner else { return root }
        return accounts.appendingPathComponent(current, isDirectory: true)
    }

    /// Saved before anything acts on it. A failed write changes nothing, so the library that's open stays open.
    @discardableResult mutating func signIn(as email: String) -> Bool {
        var next = record
        next.signedOut = false
        next.current = Self.key(for: email)
        next.currentEmail = email
        if next.rootOwner == nil { next.rootOwner = next.current }
        return save(next)
    }

    @discardableResult mutating func signOut() -> Bool {
        var next = record
        next.signedOut = true
        next.current = nil
        next.currentEmail = nil
        return save(next)
    }

    private mutating func save(_ next: Record) -> Bool {
        guard let data = try? JSONEncoder().encode(next),
              (try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)) != nil,
              (try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])) != nil else { return false }
        record = next
        return true
    }
}

/// Starts the screens again on another account's library. The app reads which library to open when its model is made.
@MainActor final class AppSession: ObservableObject {
    static let shared = AppSession()
    @Published private(set) var generation = 0

    func restart() {
        // Tests have no system uploader to clear.
        if !AppDelegate.underTest { BackgroundUploads.shared.cancelAll() }
        TaskStore.resetLive()
        generation += 1
    }
}

/// The whole app, made again whenever the account changes.
struct RootView: View {
    @ObservedObject private var session = AppSession.shared
    var body: some View { ContentView().id(session.generation) }
}
