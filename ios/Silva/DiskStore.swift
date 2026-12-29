import Foundation

struct DiskStore {
    private struct Index: Codable {
        var schemaVersion = 2
        var active: Hike?
        var hikeIDs: [UUID]
        var waypoints: [Waypoint]
    }
    let directory: URL
    /// Every save, for every library, goes through this one queue in order. A checkpoint is encoded and written here off the main
    /// actor; a save someone waits on queues behind any checkpoint still being written, so an older one never lands after it; and a
    /// read waits for both.
    static let writer = DispatchQueue(label: "silva.library-writer", qos: .userInitiated)
    var primary: URL { directory.appendingPathComponent("hikes-and-waypoints.json") }
    var backup: URL { directory.appendingPathComponent("hikes-and-waypoints.previous.json") }
    private var hikesDirectory: URL { directory.appendingPathComponent("hikes", isDirectory: true) }
    private var photosDirectory: URL { directory.appendingPathComponent("photos", isDirectory: true) }

    init(directory: URL? = nil) throws {
        // With no folder named, this is the app itself, and the library is the signed-in account's.
        let root = try FileManager.default.url(for: .applicationSupportDirectory,
            in: .userDomainMask, appropriateFor: nil, create: true).appendingPathComponent(Deployment.dataFolder, isDirectory: true)
        self.directory = directory ?? Accounts(root: root).directory
        try FileManager.default.createDirectory(at: self.directory, withIntermediateDirectories: true)
    }

    /// The library, and the finished hikes set aside because their file is missing or can't be decoded. One such file used to
    /// stop the whole library opening, Record included. Any other trouble reading, such as a locked phone, fails as before.
    func decode(_ data: Data) throws -> (LibraryState, setAside: [UUID]) {
        let decoder = JSONDecoder()
        let value: LibraryState
        var setAside: [UUID] = []
        if let index = try? decoder.decode(Index.self, from: data), index.schemaVersion == 2 {
            let hikes = try index.hikeIDs.compactMap { id -> Hike? in
                let file: Data
                do { file = try Data(contentsOf: hikeURL(id)) } catch let error as CocoaError where error.code == .fileReadNoSuchFile {
                    setAside.append(id)
                    return nil
                }
                guard let hike = try? decoder.decode(Hike.self, from: file), hike.id == id, LibraryState(hikes: [hike]).isValid else {
                    setAside.append(id)
                    return nil
                }
                return hike
            }
            // None of several readable means a format or system problem, not one damaged file, so nothing is set aside.
            if hikes.isEmpty && index.hikeIDs.count > 1 { throw CocoaError(.fileReadCorruptFile) }
            value = LibraryState(active: index.active, hikes: hikes, waypoints: index.waypoints)
        } else {
            // Preserve recordings made by the first development build.
            value = try decoder.decode(LibraryState.self, from: data)
        }
        guard value.isValid else { throw CocoaError(.fileReadCorruptFile) }
        return (value, setAside)
    }

    func load() throws -> (LibraryState, recoveredBackup: Bool, setAside: [UUID]) {
        waitForSaves()
        if !FileManager.default.fileExists(atPath: primary.path) {
            if FileManager.default.fileExists(atPath: backup.path) {
                let (state, setAside) = try decode(Data(contentsOf: backup))
                keepAside(setAside)
                return (state, true, setAside)
            }
            return (LibraryState(), false, [])
        }
        do {
            let (state, setAside) = try decode(Data(contentsOf: primary))
            keepAside(setAside)
            return (state, false, setAside)
        } catch {
            let (recovered, setAside) = try decode(Data(contentsOf: backup))
            // Preserve the damaged file for recovery instead of overwriting it.
            try FileManager.default.moveItem(at: primary,
                to: directory.appendingPathComponent("unreadable-\(UUID().uuidString).json"))
            keepAside(setAside)
            return (recovered, true, setAside)
        }
    }

    /// A set-aside hike's file moves out of the hikes folder, where pruning would delete it once no index lists it.
    private func keepAside(_ ids: [UUID]) {
        for id in ids where FileManager.default.fileExists(atPath: hikeURL(id).path) {
            try? FileManager.default.moveItem(at: hikeURL(id),
                to: directory.appendingPathComponent("unreadable-hike-\(id.uuidString)-\(UUID().uuidString.prefix(8)).json"))
        }
    }

    /// `rewriting` names finished hikes whose file must change, such as after a rename. Waits for any checkpoint still being written.
    func save(_ state: LibraryState, rewriting: Set<UUID> = []) throws {
        try Self.writer.sync { try write(state, rewriting: rewriting) }
    }

    /// A recording's checkpoint, written on the writer so the main actor doesn't wait: on the main actor one took 46 ms at 10,000
    /// points on December 2, every few meters walking. `done` gets the outcome on the writer.
    func saveInBackground(_ state: LibraryState, done: @escaping @Sendable (Error?) -> Void) {
        Self.writer.async {
            do { try write(state, rewriting: []); done(nil) } catch { done(error) }
        }
    }

    /// Returns once every save asked for so far is written or has failed.
    func waitForSaves() { Self.writer.sync {} }

    /// Only ever on the writer.
    private func write(_ state: LibraryState, rewriting: Set<UUID>) throws {
        guard state.isValid else { throw CocoaError(.fileWriteInvalidFileName) }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let options: Data.WritingOptions = [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
        let previous = try? Data(contentsOf: primary)
        // One decode of the old index, which holds the whole active track, serves both checks below. It used to take three.
        let previousIndex = previous.flatMap(references)
        let committed = (previousIndex ?? (try? Data(contentsOf: backup)).flatMap(references))?.hikes ?? []
        try FileManager.default.createDirectory(at: hikesDirectory, withIntermediateDirectories: true)
        // Finished tracks are separate files, rewritten only when renamed. GPS checkpoints
        // rewrite only the active recording and the small collection index.
        for hike in state.hikes where rewriting.contains(hike.id) || !committed.contains(hike.id) || !FileManager.default.fileExists(atPath: hikeURL(hike.id).path) {
            try encoder.encode(hike).write(to: hikeURL(hike.id), options: options)
        }
        let data = try encoder.encode(Index(active: state.active, hikeIDs: state.hikes.map(\.id), waypoints: state.waypoints))
        if let previous, previousIndex != nil {
            try previous.write(to: backup, options: options)
        }
        try data.write(to: primary, options: options)
    }

    /// Deleted hikes keep their file until nothing can refer to it: the previous index
    /// must stay recoverable, and Undo must still work. Run once at launch.
    func pruneDeletedHikes() {
        // Unreadable indexes could refer to anything, so remove nothing in that case.
        guard let referenced = savedReferences()?.hikes,
              let files = try? FileManager.default.contentsOfDirectory(at: hikesDirectory, includingPropertiesForKeys: nil) else { return }
        for file in files where file.pathExtension == "json" {
            if let id = UUID(uuidString: file.deletingPathExtension().lastPathComponent), !referenced.contains(id) {
                try? FileManager.default.removeItem(at: file)
            }
        }
    }

    /// Written before the index that refers to it, so a saved waypoint always has its photo.
    func savePhoto(_ data: Data, for id: UUID) throws {
        try FileManager.default.createDirectory(at: photosDirectory, withIntermediateDirectories: true)
        try data.write(to: photoURL(id), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// The same rule as hikes: a deleted photo stays until no saved index refers to it.
    func pruneDeletedPhotos() {
        guard let referenced = savedReferences()?.photos,
              let files = try? FileManager.default.contentsOfDirectory(at: photosDirectory, includingPropertiesForKeys: nil) else { return }
        for file in files where file.pathExtension == "jpg" {
            if let id = UUID(uuidString: file.deletingPathExtension().lastPathComponent), !referenced.contains(id) {
                try? FileManager.default.removeItem(at: file)
            }
        }
    }

    func photoURL(_ id: UUID) -> URL { photosDirectory.appendingPathComponent(id.uuidString + ".jpg") }

    private func hikeURL(_ id: UUID) -> URL { hikesDirectory.appendingPathComponent(id.uuidString + ".json") }

    /// Everything the index and its backup refer to, or nil unless the index itself is readable. Launch has already run `load()`,
    /// which moves an unreadable index aside, so this reads only the two index files, not every finished hike again.
    private func savedReferences() -> (hikes: Set<UUID>, photos: Set<UUID>)? {
        guard let current = (try? Data(contentsOf: primary)).flatMap(references) else { return nil }
        let previous = (try? Data(contentsOf: backup)).flatMap(references)
        return (current.hikes.union(previous?.hikes ?? []), current.photos.union(previous?.photos ?? []))
    }

    /// The hikes and photos a saved index refers to, from one decode, or nil if it isn't a valid index.
    private func references(_ data: Data) -> (hikes: Set<UUID>, photos: Set<UUID>)? {
        let decoder = JSONDecoder()
        let photos = { (waypoints: [Waypoint]) in Set(waypoints.filter { $0.hasPhoto == true }.map(\.id)) }
        if let index = try? decoder.decode(Index.self, from: data), index.schemaVersion == 2 {
            guard Set(index.hikeIDs).count == index.hikeIDs.count,
                  LibraryState(active: index.active, waypoints: index.waypoints).isValid else { return nil }
            return (Set(index.hikeIDs), photos(index.waypoints))
        }
        guard let state = try? decoder.decode(LibraryState.self, from: data), state.isValid else { return nil }
        return (Set(state.hikes.map(\.id)), photos(state.waypoints))
    }
}
