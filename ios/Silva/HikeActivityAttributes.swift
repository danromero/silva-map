import ActivityKit
import Foundation

/// What the lock screen and Dynamic Island show during a hike. Compiled into both the app and its Live Activity,
/// which only draws what it's sent: the app writes the words with `HikeFormat`.
struct HikeActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        enum Clock: Codable, Hashable {
            /// When a clock at zero would have started, so the time ticks on its own without updates.
            case running(from: Date)
            /// The time it stopped at.
            case paused(String)
        }
        /// Miles.
        var distance: String
        var clock: Clock
        var isPaused: Bool { if case .paused = clock { return true } else { return false } }
    }

    /// Tells an activity left from an earlier launch that belongs to this hike from one that doesn't.
    var hikeID: UUID
}
