import Foundation
import FoundationModels
import ImageIO

/// Guesses a short name for a waypoint from its photo.
protocol PhotoNaming: Sendable {
    var isAvailable: Bool { get }
    func guess(_ photo: URL) async -> String?
}

/// Apple Intelligence on this iPhone looks at the photo, so it never leaves the phone for this.
/// Needs iOS 27 with Apple Intelligence on. Otherwise unnamed waypoints keep their numbered names.
struct OnDevicePhotoNamer: PhotoNaming {
    var isAvailable: Bool {
        guard #available(iOS 27.0, *) else { return false }
        let model = SystemLanguageModel.default
        return model.isAvailable && model.capabilities.contains(.vision)
    }

    func guess(_ photo: URL) async -> String? {
        guard #available(iOS 27.0, *), isAvailable, let image = Self.thumbnail(photo) else { return nil }
        let session = LanguageModelSession(instructions: """
            You name waypoints on a hiking map from the photo taken there. Answer with only a short name of two to five \
            words for the main subject, such as Fallen birch, Stone wall, Chaga on birch or Beaver dam. No sentence and no \
            final period.
            """)
        do {
            let response = try await session.respond {
                "Name this waypoint."
                Attachment(image)
            }
            return PhotoName.clean(response.content)
        } catch {
            return nil
        }
    }

    /// Photos are full size; the model needs far less.
    private static func thumbnail(_ url: URL) -> CGImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        return CGImageSourceCreateThumbnailAtIndex(source, 0, [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 1024,
        ] as CFDictionary)
    }
}

enum PhotoName {
    static let maxLength = 60

    /// Keeps a model's answer to a plain name: its first line, without quotes or a final period. Nil when nothing usable is left.
    static func clean(_ answer: String) -> String? {
        var name = answer.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
        name = name.trimmingCharacters(in: .whitespaces.union(CharacterSet(charactersIn: "\"'“”‘’*")))
        while let last = name.last, ".!".contains(last) { name.removeLast() }
        name = name.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty, name.count <= maxLength else { return nil }
        return name.prefix(1).uppercased() + name.dropFirst()
    }
}

#if DEBUG
/// UI tests can't count on Apple Intelligence in the simulator, so they name every photo the same.
struct FixedPhotoNamer: PhotoNaming {
    let name: String
    var isAvailable: Bool { true }
    func guess(_ photo: URL) async -> String? { name }
}
#endif
