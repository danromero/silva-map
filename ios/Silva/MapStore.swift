import CoreLocation
import CryptoKit
import Foundation

/// The map's own words and credits: `site` in `layout.json`, which `scripts/build_ios_map.py` writes from the property's settings.
struct MapSite: Decodable, Equatable {
    /// Who the map's data comes from, each without its full stop.
    var credits: [String]?
    /// The lidar as a sentence names it, such as "2018 lidar", and as Treetops' card does, "Lidar, fall 2018".
    var lidarLabel: String?
    var lidarSource: String?
    /// The year of the elevation model the slopes and heights are read from.
    var elevationYear: Int?
    enum CodingKeys: String, CodingKey { case credits, lidarLabel = "lidar_label", lidarSource = "lidar_source", elevationYear = "elevation_year" }

    /// The credits as sentences, for Licenses. Nil if there are none.
    var creditText: String? {
        guard let credits, !credits.isEmpty else { return nil }
        return credits.map { $0 + "." }.joined(separator: " ")
    }
    /// "2018 elevation data", or without a year where the map doesn't say.
    var elevationData: String { (elevationYear.map { "\($0) " } ?? "") + "elevation data" }
    var elevationModel: String { (elevationYear.map { "\($0) " } ?? "") + "elevation model" }
    var lidar: String { lidarLabel.flatMap { $0.isEmpty ? nil : $0 } ?? "lidar" }
}

/// A folder of map files, in the format `scripts/build_ios_map.py` writes.
struct MapPackage: Equatable {
    let folder: URL

    /// What the map's owner and builder say of it, from `layout.json`'s `site`. Empty for a package from before it had one.
    var site: MapSite {
        struct Layout: Decodable { let site: MapSite? }
        guard let url = url("layout.json"), let data = try? Data(contentsOf: url) else { return MapSite() }
        return (try? JSONDecoder().decode(Layout.self, from: data))?.site ?? MapSite()
    }

    /// The made-up map, the only one inside the app.
    static var sample: MapPackage? { Bundle.main.url(forResource: "Sample", withExtension: nil).map(MapPackage.init) }

    func url(_ name: String) -> URL? {
        let url = folder.appendingPathComponent("native").appendingPathComponent(name)
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    /// A style names its files as `asset://Map/…`, because where a package is kept isn't known until now.
    /// The scenery's season on a date, from `layout.json`'s starting dates (MM-DD), which wrap around the year. Nil for a package
    /// from before November 11, 2026, which has one style a theme.
    func season(on date: Date = Date()) -> String? {
        struct Seasons: Decodable {
            struct Start: Decodable { let from: String; let season: String }
            let seasons: [Start]?
        }
        guard let url = url("layout.json"), let data = try? Data(contentsOf: url),
              let table = (try? JSONDecoder().decode(Seasons.self, from: data))?.seasons?.sorted(by: { $0.from < $1.from }), let last = table.last else { return nil }
        let parts = Calendar.current.dateComponents([.month, .day], from: date)
        let today = String(format: "%02d-%02d", parts.month ?? 1, parts.day ?? 1)
        return table.last(where: { today >= $0.from })?.season ?? last.season
    }

    /// Today's season's style for a theme, or the theme's one style when the package has no seasons or lacks that file.
    func styleURL(dark: Bool) -> URL? {
        let theme = dark ? "dark" : "light"
        guard let source = season().flatMap({ url("style-\(theme)-\($0).json") }) ?? url("style-\(theme).json"),
              let text = try? String(contentsOf: source, encoding: .utf8) else { return nil }
        let root = URL(fileURLWithPath: folder.path, isDirectory: true).absoluteString
        let output = FileManager.default.temporaryDirectory.appendingPathComponent("style-\(folder.lastPathComponent)-\(dark ? "dark" : "light").json")
        do {
            try text.replacingOccurrences(of: "asset://Map/", with: root).write(to: output, atomically: true, encoding: .utf8)
            return output
        } catch { return nil }
    }

    /// The middle of the trails, for where the map starts before it fits them.
    var center: CLLocationCoordinate2D? {
        struct Fit: Decodable { let fit: [Double] }
        guard let url = url("layout.json"), let data = try? Data(contentsOf: url),
              let box = (try? JSONDecoder().decode(Fit.self, from: data))?.fit, box.count == 4 else { return nil }
        return CLLocationCoordinate2D(latitude: (box[1] + box[3]) / 2, longitude: (box[0] + box[2]) / 2)
    }
}

/// Where map files come from: the Access gate, so only an approved phone gets them. Several files are asked for at once, so a
/// source keeps nothing it changes without a lock.
protocol MapFileSource: AnyObject, Sendable {
    func mapFile(_ path: String) async throws -> Data
}

struct MapManifest: Codable, Equatable {
    struct File: Codable, Equatable {
        var sha256: String
        var size: Int
    }
    var revision: String
    /// The package's format, which manifests from before November 11, 2026 don't name. They're format 1.
    var format: Int?
    var files: [String: File]

    /// The newest package format this build reads. A later one waits for an app update, so a change to the package can't
    /// replace a working map with one this build can't read. cloud/src/map-manifest.ts says which format the service serves.
    static let readableFormat = 1
    var isReadable: Bool { (format ?? 1) <= Self.readableFormat }

    private static let required = ["woodland.png", "woodland-dark.png", "native/layout.json", "native/style-light.json", "native/style-dark.json"]
    private static let largest = 100_000_000

    /// Nothing from the service gets to choose a path outside the folder.
    var isUsable: Bool {
        guard !revision.isEmpty, Self.required.allSatisfy({ files[$0] != nil }),
              files.values.reduce(0, { $0 + max($1.size, 0) }) <= Self.largest else { return false }
        return files.keys.allSatisfy { path in
            path.range(of: #"^[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*$"#, options: .regularExpression) != nil
        }
    }
}

/// Keeps the home map on the phone. Every file is checked against the manifest before any of it is used.
/// A new revision waits beside the current one until the app next opens or is returned to, so a map in use never changes under it.
@MainActor final class MapStore {
    private let directory: URL
    private var current: URL { directory.appendingPathComponent("current", isDirectory: true) }
    private var staged: URL { directory.appendingPathComponent("staged", isDirectory: true) }
    private var incoming: URL { directory.appendingPathComponent("incoming", isDirectory: true) }
    /// The map in use's manifest, read once: `AppModel.mapPackage` asks for the revision every time a view redraws, which the
    /// clock makes every second.
    private var installed: MapManifest?
    /// Files fetched at once. Each is its own request to the service, so a slow link spends most of a file waiting.
    private static let fetchesAtOnce = 4

    init(directory: URL) {
        self.directory = directory
        try? FileManager.default.removeItem(at: incoming)
        adoptStaged()
        installed = Self.manifest(in: current)
    }

    /// Puts a finished download in use, and says whether there was one.
    @discardableResult func adoptStaged() -> Bool {
        guard Self.manifest(in: staged) != nil else { return false }
        let files = FileManager.default
        try? files.removeItem(at: current)
        try? files.moveItem(at: staged, to: current)
        installed = Self.manifest(in: current)
        return true
    }

    private nonisolated static func manifest(in folder: URL) -> MapManifest? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("manifest.json")) else { return nil }
        return try? JSONDecoder().decode(MapManifest.self, from: data)
    }

    var revision: String? { installed?.revision }
    var package: MapPackage? { revision == nil ? nil : MapPackage(folder: current) }

    /// Fetches the service's revision if it's new. With no map yet it's ready at once, and otherwise at the next launch.
    /// Files are read, checked and written off the main thread, which hears only the progress and puts the finished map in place.
    func update(from source: MapFileSource, progress: (Double) -> Void = { _ in }) async throws {
        let manifestData = try await source.mapFile("manifest.json")
        let manifest = try JSONDecoder().decode(MapManifest.self, from: manifestData)
        guard manifest.isUsable else { throw CloudError.corrupted }
        // A package in a later format waits for an app update, and the map in use stays as it is.
        guard manifest.isReadable else { return }
        // The whole list of files, not the revision, so a corrected package of the same revision still arrives.
        if manifest == installed || manifest == Self.manifest(in: staged) { return }

        // A file this revision shares with the map in use, or the one waiting, is cloned from it, so a new revision downloads
        // only what changed: about half of v0054's 21 MB.
        let (directory, incoming, previous) = (directory, incoming, [current, staged])
        let total = Double(max(manifest.files.values.reduce(0) { $0 + $1.size }, 1))
        let (kept, missing) = try await Task.detached(priority: .utility) {
            try Self.prepare(incoming, in: directory, for: manifest)
            return Self.keep(manifest.files, from: previous.compactMap { url in Self.manifest(in: url).map { (url, $0) } }, into: incoming)
        }.value
        var placed = kept
        progress(Double(placed) / total)
        // A few at a time, each checked and written as it arrives. A failure stops the rest and leaves the maps on the phone as they were.
        try await withThrowingTaskGroup(of: Int.self) { group in
            var waiting = missing.makeIterator()
            for _ in 0..<Self.fetchesAtOnce {
                guard let path = waiting.next(), let expected = manifest.files[path] else { break }
                group.addTask(priority: .utility) { try await Self.fetch(path, expected, from: source, into: incoming) }
            }
            for try await size in group {
                placed += size
                progress(Double(placed) / total)
                if let next = waiting.next(), let expected = manifest.files[next] {
                    group.addTask(priority: .utility) { try await Self.fetch(next, expected, from: source, into: incoming) }
                }
            }
        }
        try manifestData.write(to: incoming.appendingPathComponent("manifest.json"), options: .atomic)

        let files = FileManager.default
        let destination = revision == nil ? current : staged
        try? files.removeItem(at: destination)
        try files.moveItem(at: incoming, to: destination)
        if destination == current { installed = manifest }
    }

    func remove() {
        try? FileManager.default.removeItem(at: directory)
        installed = nil
    }

    /// An empty folder for a download, with every folder its files go in, so files arriving at once never race to make one.
    private nonisolated static func prepare(_ incoming: URL, in directory: URL, for manifest: MapManifest) throws {
        let files = FileManager.default
        try? files.removeItem(at: incoming)
        try files.createDirectory(at: incoming, withIntermediateDirectories: true)
        for folder in Set(manifest.files.keys.map { incoming.appendingPathComponent($0).deletingLastPathComponent() }) {
            try files.createDirectory(at: folder, withIntermediateDirectories: true)
        }
        var folder = directory
        var values = URLResourceValues()
        // It can always be downloaded again, and keeping it out of backups keeps it off other devices.
        values.isExcludedFromBackup = true
        try folder.setResourceValues(values)
    }

    /// One file from the service, checked, then written where it goes. Returns its size.
    private nonisolated static func fetch(_ path: String, _ expected: MapManifest.File, from source: MapFileSource, into incoming: URL) async throws -> Int {
        let data = try await source.mapFile(path)
        guard matches(data, expected) else { throw CloudError.corrupted }
        try data.write(to: incoming.appendingPathComponent(path), options: .atomic)
        return data.count
    }

    /// Clones each file a package already on the phone lists the same way. Says how many bytes that placed and which files are
    /// left to download.
    private nonisolated static func keep(_ listed: [String: MapManifest.File], from packages: [(URL, MapManifest)], into incoming: URL) -> (Int, [String]) {
        var placed = 0
        var missing: [String] = []
        for (path, expected) in listed.sorted(by: { $0.key < $1.key }) {
            if clone(path, expected, from: packages, into: incoming) { placed += expected.size } else { missing.append(path) }
        }
        return (placed, missing)
    }

    /// The file from a package already on the phone that lists it the same way, if its copy there is still whole. The copy is an
    /// APFS clone, so nothing is rewritten, and it's the clone that's checked, so a map put in use meanwhile can't swap in a file
    /// that wasn't.
    private nonisolated static func clone(_ path: String, _ expected: MapManifest.File, from packages: [(URL, MapManifest)], into incoming: URL) -> Bool {
        let files = FileManager.default
        let target = incoming.appendingPathComponent(path)
        for (folder, listed) in packages where listed.files[path] == expected {
            try? files.removeItem(at: target)
            guard (try? files.copyItem(at: folder.appendingPathComponent(path), to: target)) != nil else { continue }
            if let data = try? Data(contentsOf: target, options: .mappedIfSafe), matches(data, expected) { return true }
        }
        try? files.removeItem(at: target)
        return false
    }

    private nonisolated static func matches(_ data: Data, _ expected: MapManifest.File) -> Bool {
        data.count == expected.size && SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() == expected.sha256
    }
}
