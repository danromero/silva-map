import SwiftUI

@main struct SilvaApp: App {
    /// For what iOS only tells an app delegate: that uploads it finished in the background have answers waiting.
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene { WindowGroup { RootView().tint(.primary) } }
}
