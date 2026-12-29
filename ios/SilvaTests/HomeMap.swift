import XCTest
@testable import Silva

/// This property's own map package, `ios/HomeMap`, which the tests carry and the app never does. A repository without one, such
/// as a fresh copy of the public one, skips the tests that need it. Call these outside
/// XCTUnwrap and the asserts, which report a skip as a failure.
enum HomeMap {
    private final class Marker {}

    static func package() throws -> MapPackage {
        guard let folder = Bundle(for: Marker.self).url(forResource: "HomeMap", withExtension: nil),
              FileManager.default.fileExists(atPath: folder.appendingPathComponent("revision.txt").path) else {
            throw XCTSkip("No map of this property's own. scripts/build_property.py builds one.")
        }
        return MapPackage(folder: folder)
    }

    /// The package, when it has the 3D trees too: they come from a module of their own.
    static func packageWithTrees() throws -> MapPackage {
        let package = try package()
        try XCTSkipIf(package.url("trees3d-index.json") == nil, "This property's map has no 3D trees.")
        return package
    }
}
