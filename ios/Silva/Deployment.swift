import UIKit

/// Whose app this is: its hosts, sign-in link, library folder and color. They're property.toml's [deploy], [ios] and [brand], which
/// scripts/generate_ios_project.py puts in the project's build settings and Info.plist reads.
enum Deployment {
    static let server = url("SilvaServerURL")
    static let check = url("SilvaCheckURL")
    static let urlScheme = text("SilvaURLScheme")
    /// The folder in Application Support that holds every library. Once a phone has hikes it never changes, or they'd be left behind.
    static let dataFolder = text("SilvaDataFolder")
    static let color = UIColor(hex: text("SilvaBrandColor"))
    /// The color of a switch that's on in dark mode.
    static let switchDark = UIColor(hex: text("SilvaSwitchDark"))

    /// Missing only if the project was generated wrong, and a guess at the folder would open an empty library, so it stops instead.
    private static func text(_ key: String) -> String {
        guard let value = Bundle.main.object(forInfoDictionaryKey: key) as? String, !value.isEmpty else {
            fatalError("Info.plist has no \(key). Run scripts/generate_ios_project.py.")
        }
        return value
    }

    private static func url(_ key: String) -> URL {
        guard let value = URL(string: text(key)), value.host?.isEmpty == false else { fatalError("\(key) in Info.plist isn't an address.") }
        return value
    }
}
