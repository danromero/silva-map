import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

struct DoneButton: ToolbarContent {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.isPresented) private var isPresented
    @Environment(\.panelClose) private var panelClose
    @Environment(\.inCard) private var inCard
    var body: some ToolbarContent {
        if !(inCard && !isPresented) {
            ToolbarItem(placement: .confirmationAction) {
                // A sheet opened from the panel inherits its close, so a presented view still dismisses itself.
                Button("Done") { if let panelClose, !isPresented { panelClose() } else { dismiss() } }
            }
        }
    }
}

/// Sync, Help and whose library this is, behind the button at the top left of every tab. They were in Saved until the tabs.
struct AccountView: View {
    @ObservedObject var model: AppModel
    var close: () -> Void
    @State private var confirmSignOut = false
    @State private var signOutMessage: String?

    var body: some View {
        List {
            if let cloud = model.cloud, cloud.status != .off {
                Section { LabeledContent("Sync", value: syncText(cloud)).accessibilityIdentifier("sync-status") }
            }
            Section {
                NavigationLink("Help") { HelpView(model: model) }
            }
            if model.cloud?.isConnected == true && !model.usingSample {
                Section {
                    if let email = model.accountEmail { LabeledContent("Account", value: email).accessibilityIdentifier("account-email") }
                    Button("Sign Out") { confirmSignOut = true }
                        .disabled(model.state.active != nil).accessibilityIdentifier("sign-out")
                } footer: {
                    Text(signOutMessage ?? (model.state.active != nil ? "Finish recording first." : "Your hikes and waypoints stay on this iPhone, and come back when you sign in again."))
                }
            }
            if model.usingSample {
                Section {
                    Button("Try Another Address") {
                        close()
                        model.leaveSample()
                    }
                    .disabled(model.state.active != nil).accessibilityIdentifier("try-another-address")
                } footer: {
                    Text(model.state.active != nil ? "Finish recording first." : "For an invitation sent to a different address.")
                }
            }
        }
        .navigationTitle("Account").navigationBarTitleDisplayMode(.inline)
        .confirmationDialog("Sign out of this iPhone?", isPresented: $confirmSignOut, titleVisibility: .visible) {
            Button("Sign Out", role: .destructive) {
                Task { signOutMessage = await model.signOut() }
            }
            Button("Stay Signed In", role: .cancel) { }
        }
    }

    private func syncText(_ cloud: CloudSync) -> String {
        let waiting = cloud.waitingCount
        switch cloud.status {
        case .off: return ""
        case .syncing: return "Syncing…"
        case let .synced(date):
            guard waiting == 0 else { return "\(waiting) waiting" }
            let when = Calendar.current.isDateInToday(date) ? date.formatted(date: .omitted, time: .shortened)
                : date.formatted(date: .abbreviated, time: .shortened)
            return "Up to date, \(when)"
        case .waiting: return waiting > 0 ? "\(waiting) waiting for network" : "Waiting for network"
        }
    }
}

struct LicensesView: View {
    /// The map's data credits. Nil on the sample, which is made up.
    let credits: String?

    var body: some View {
        List {
            if let credits {
                Section("Map Data") { Text(credits) }
            }
            Section("MapLibre Native") {
                Text(Licenses.mapLibre).font(.footnote).textSelection(.enabled)
            }
        }
        .navigationTitle("Licenses").navigationBarTitleDisplayMode(.inline)
    }
}

struct HelpView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        List {
            if model.gps.denied || model.gps.issue != nil {
                Section("Location") {
                    Text("Turn on location and Precise Location to record.")
                    Button("Open Settings") {
                        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                    }
                }
            }
            if cameraDenied {
                Section("Camera") {
                    Text("Turn on camera access to take waypoint photos.")
                    Button("Open Settings") {
                        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                    }
                }
            }
            if model.usingSample {
                Section("Sample Map") {
                    Text("This is a made-up place for trying the app. If you aren't there, your location and anything you save appear away from its trails.")
                }
            }
            Section("Recording") {
                Text("Keeps going with the screen locked. Time excludes pauses.")
                Text("Force-quitting or restarting stops it. The hike reopens paused, with no line across the gap.")
            }
            Section("Map") {
                Text("The map is stored on this iPhone and needs no internet.")
                Text("The camera saves a photo as a waypoint where you are. Pins appear once you zoom in a little; tap one to see its photo.")
                Text("Layers, Waypoints and Hikes open over the map from the tabs along the bottom. Map closes them.")
                Text("A filled arrow means the map is following you. Drag the map or tap the arrow again to stop. A slash marks a GPS problem.")
                Text("Tap a trail to see its name and length. Tap the card for its elevation and what it connects to.")
                if model.mapHasTractorSlopes {
                    Text("Tractor Slopes, in Layers, colors ground over 10°, 15° and 20°. Check Slope reads the ground where you are, allowing for GPS, and tapping open map checks that spot. It's from \(model.mapSite.elevationData), so it can't see rocks, holes or wet ground.")
                }
                if model.mapHasCanopyHeights {
                    Text("Treetops, Tree Height and Openings, in Layers, show the trees from \(model.mapSite.lidar): Treetops shades every crown and gap, Tree Height colors them in four bands, and Openings marks ground under 6 ft. With one on and Tractor Slopes off, tapping open map says how tall the trees are there and names the forest plan's stand.")
                }
                Text("Weak fixes and impossible jumps are left out, so distance follows recorded points only.")
                if model.cloud?.isConnected == true {
                    Text("Zones and routes come from the web map, and are kept on this iPhone for when there's no signal.")
                    Text("Follow a route from its page in Hikes. Distance left is what GPS has covered on it, in any order.")
                }
                Text("A photo saved without a description is named from the photo by Apple Intelligence on this iPhone, when it's on. Edit a waypoint to change its name or ask for a suggestion.")
            }
            if model.taskRole != nil {
                Section("Tasks") {
                    Text("Tasks are kept on this iPhone, so the list works with no signal.")
                    Text("What you check off uploads when there's a connection, even if you don't open the app. Force-quitting the app holds it until you open it again.")
                }
            }
            Section("Your Data") {
                if model.cloud?.status != .off {
                    Text("Finished hikes, waypoints and photos sync to your private account, which only you can see. A hike stays on this iPhone until you finish it.")
                } else {
                    Text("Hikes stay on this iPhone.")
                }
                Text("Deleting the app deletes what's only on this iPhone, so keep it backed up.")
            }
            Section("About") {
                LabeledContent("Map", value: model.usingSample ? "Sample" : model.revision)
                if !model.usingSample { LabeledContent("Terrain and Water", value: "USGS") }
                LabeledContent("Map Engine", value: "MapLibre")
                if !model.usingSample { Text("The property line and GPS positions are references, not a survey.") }
                NavigationLink("Licenses") { LicensesView(credits: model.usingSample ? nil : model.mapSite.creditText) }.accessibilityIdentifier("licenses")
            }
        }
        .navigationTitle("Help")
    }
}
