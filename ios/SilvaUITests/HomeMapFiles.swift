import CoreLocation
import CryptoKit
import XCTest

/// This property's own map package, `ios/HomeMap`, as the screen tests use it. A repository without one skips the tests that need it.
enum HomeMapFiles {
    private static let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
    private static let home = ios.appendingPathComponent("HomeMap")
    private static var exists: Bool { FileManager.default.fileExists(atPath: home.appendingPathComponent("revision.txt").path) }

    /// The home map as the service would send it, in a folder, for `SILVA_TEST_MAP_FILES`. An `online` file in it means signal.
    static func staged(online: Bool = true) throws -> URL {
        try XCTSkipUnless(exists, "No map of this property's own. scripts/build_property.py builds one.")
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("silva-test-map-" + UUID().uuidString)
        try FileManager.default.copyItem(at: home, to: folder)
        var files: [String: [String: Any]] = [:]
        for case let file as URL in FileManager.default.enumerator(at: folder, includingPropertiesForKeys: nil)! {
            guard !file.hasDirectoryPath else { continue }
            let data = try Data(contentsOf: file)
            let path = String(file.resolvingSymlinksInPath().path.dropFirst(folder.resolvingSymlinksInPath().path.count + 1))
            files[path] = ["sha256": SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined(), "size": data.count]
        }
        let revision = try String(contentsOf: folder.appendingPathComponent("revision.txt"), encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        try JSONSerialization.data(withJSONObject: ["revision": revision, "files": files]).write(to: folder.appendingPathComponent("manifest.json"))
        if online { try Data().write(to: folder.appendingPathComponent("online")) }
        return folder
    }

    /// Beside the first building on the home map, or on the sample map without one.
    static let spot: CLLocationCoordinate2D = {
        struct Layout: Decodable { struct Place: Decodable { let kind: String; let anchor: [Double] }; let places: [Place] }
        let file = (exists ? home : ios.appendingPathComponent("Silva/Resources/Sample")).appendingPathComponent("native/layout.json")
        guard let data = try? Data(contentsOf: file), let layout = try? JSONDecoder().decode(Layout.self, from: data),
              let place = layout.places.first(where: { $0.kind == "structure" }) ?? layout.places.first else { fatalError("No places in \(file.path)") }
        return CLLocationCoordinate2D(latitude: place.anchor[1], longitude: place.anchor[0]).moved(east: 20, north: 35)
    }()
}

extension CLLocationCoordinate2D {
    func moved(east: Double, north: Double) -> CLLocationCoordinate2D {
        CLLocationCoordinate2D(latitude: latitude + north / 111_120, longitude: longitude + east / (111_320 * cos(latitude * .pi / 180)))
    }
}
