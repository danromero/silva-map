import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

/// The system camera, with its own shutter and Retake and Use Photo controls.
struct CameraPicker: UIViewControllerRepresentable {
    var finished: (UIImage?) -> Void

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.cameraCaptureMode = .photo
        picker.cameraDevice = .rear
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ picker: UIImagePickerController, context: Context) { }

    func makeCoordinator() -> Coordinator { Coordinator(finished: finished) }

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let finished: (UIImage?) -> Void
        init(finished: @escaping (UIImage?) -> Void) { self.finished = finished }

        func imagePickerController(_ picker: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            finished(info[.originalImage] as? UIImage)
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) { finished(nil) }
    }
}

var cameraDenied: Bool {
    let status = AVCaptureDevice.authorizationStatus(for: .video)
    return status == .denied || status == .restricted
}

#if targetEnvironment(simulator)

extension UIImage {
    /// The simulator has no camera, so the same flow runs on a generated picture.
    static var simulatedPhoto: UIImage {
        UIGraphicsImageRenderer(size: CGSize(width: 900, height: 1200)).image { context in
            UIColor.systemGreen.setFill()
            context.fill(CGRect(x: 0, y: 0, width: 900, height: 1200))
            UIColor.systemBrown.setFill()
            context.fill(CGRect(x: 0, y: 800, width: 900, height: 400))
        }
    }
}
#endif

/// Describes a photo that was just taken, then saves it as a waypoint.
struct PhotoSheet: View {
    @ObservedObject var model: AppModel
    let image: UIImage
    @State var fix: CLLocation?
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var confirmDiscard = false
    @State private var saving = false
    @FocusState private var focused: Bool

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Image(uiImage: image).resizable().scaledToFit()
                        .frame(maxWidth: .infinity, maxHeight: 240)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .accessibilityLabel("Photo")
                        .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
                }
                Section {
                    TextField("Description", text: $text, axis: .vertical)
                        .lineLimit(2...6).focused($focused)
                        .onChange(of: text) { _, value in
                            if value.count > Waypoint.maxNameLength { text = String(value.prefix(Waypoint.maxNameLength)) }
                        }
                        .accessibilityIdentifier("waypoint-description")
                } footer: {
                    Text(fix.map { "Location ±\(Int(ceil($0.horizontalAccuracy * 3.28084))) ft" } ?? "Waiting for GPS…")
                        .monospacedDigit().accessibilityIdentifier("waypoint-location")
                }
                if let issue = model.storageIssue {
                    Section {
                        Text(issue)
                        Button("Retry Save") { model.retrySave() }
                    }
                }
            }
            .navigationTitle("Add Waypoint").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { confirmDiscard = true } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save", action: save).disabled(fix == nil || saving).accessibilityIdentifier("save-record")
                }
            }
            .confirmationDialog("Discard this photo?", isPresented: $confirmDiscard, titleVisibility: .visible) {
                Button("Discard Photo", role: .destructive) { dismiss() }
                Button("Keep Photo", role: .cancel) { }
            }
        }
        .interactiveDismissDisabled()
        .onAppear { focused = true }
        // Keep the first location so walking on while typing doesn't move the pin.
        .onChange(of: model.latestFix) { _, _ in if fix == nil { fix = model.photoFix } }
    }

    private func save() {
        guard let fix, !saving else { return }
        let coordinate = Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude)
        saving = true
        Task {
            // Sized and encoded as check-off photos are, off the main thread: the camera's full image is several MB to sync.
            let photo = await TaskStore.encodedPhoto(image)
            saving = false
            if model.addWaypoint(name: text, coordinate: coordinate, accuracy: fix.horizontalAccuracy, photo: photo) {
                UINotificationFeedbackGenerator().notificationOccurred(.success)
                dismiss()
            }
        }
    }
}

/// Loads a saved photo off the main thread, downsampled to what's displayed.
struct WaypointPhoto: View {
    let url: URL
    var maxPixels: CGFloat
    var fill = false
    @State private var image: UIImage?

    var body: some View {
        Group {
            if let image {
                Image(uiImage: image).resizable().aspectRatio(contentMode: fill ? .fill : .fit)
            } else {
                Color.clear.aspectRatio(fill ? 1 : 0.75, contentMode: .fit)
            }
        }
        .task(id: url) {
            let (url, maxPixels) = (url, maxPixels)
            image = await Task.detached(priority: .userInitiated) { Self.load(url, maxPixels: maxPixels) }.value
        }
    }

    private nonisolated static func load(_ url: URL, maxPixels: CGFloat) -> UIImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                  kCGImageSourceCreateThumbnailFromImageAlways: true,
                  kCGImageSourceCreateThumbnailWithTransform: true,
                  kCGImageSourceThumbnailMaxPixelSize: maxPixels,
              ] as CFDictionary) else { return nil }
        return UIImage(cgImage: image)
    }
}

struct WaypointDetail: View {
    @ObservedObject var model: AppModel
    let waypointID: UUID
    var collapse: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var confirmDelete = false
    @State private var editing = false

    var body: some View {
        if let waypoint = model.state.waypoints.first(where: { $0.id == waypointID }) {
            List {
                Section { Text(waypoint.name) }
                if let url = model.photoURL(for: waypoint) {
                    Section {
                        WaypointPhoto(url: url, maxPixels: 1200)
                            .frame(maxWidth: .infinity).clipShape(RoundedRectangle(cornerRadius: 8))
                            .accessibilityLabel("Photo").accessibilityIdentifier("waypoint-photo")
                            .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
                    }
                }
                Section {
                    LabeledContent("Date", value: waypoint.createdAt.formatted(date: .abbreviated, time: .shortened))
                    if let accuracy = waypoint.accuracy {
                        LabeledContent("Accuracy", value: "±\(Int(ceil(accuracy * 3.28084))) ft").monospacedDigit()
                    }
                    if let zone = model.zone(at: waypoint.coordinate) {
                        LabeledContent("Zone", value: zone.name).accessibilityIdentifier("waypoint-zone")
                    }
                }
                if !model.recordingWithoutMap {
                    Section {
                        Button("Show on Map") { model.focus(on: waypoint.coordinate); collapse() }
                    }
                }
                // Tapping a pin opens this page, so deleting has to be here as well as in Waypoints.
                Section {
                    Button("Delete Waypoint", role: .destructive) { confirmDelete = true }
                        .foregroundStyle(.red).accessibilityIdentifier("delete-waypoint")
                }
            }
            .navigationTitle("Waypoint").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Edit") { editing = true }.accessibilityIdentifier("edit-waypoint")
                }
            }
            .sheet(isPresented: $editing) { EditWaypointSheet(model: model, waypoint: waypoint) }
            .confirmationDialog("Delete this waypoint?", isPresented: $confirmDelete, titleVisibility: .visible) {
                // Back to Waypoints, where Undo shows, or off the map when this came from a pin.
                Button("Delete Waypoint", role: .destructive) { if model.deleteWaypoint(waypoint.id) { dismiss() } }
                Button("Keep Waypoint", role: .cancel) { }
            } message: {
                if model.cloud?.isConnected == true { Text("It's also removed from your account.") }
            }
        }
    }
}

struct EditWaypointSheet: View {
    @ObservedObject var model: AppModel
    let waypoint: Waypoint
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var guessing = false
    @State private var noGuess = false
    @FocusState private var focused: Bool

    private var photo: URL? { model.photoNamer.isAvailable ? model.photoURL(for: waypoint) : nil }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Description", text: $text, axis: .vertical)
                        .lineLimit(2...6).focused($focused)
                        .onChange(of: text) { _, value in
                            if value.count > Waypoint.maxNameLength { text = String(value.prefix(Waypoint.maxNameLength)) }
                        }
                        .accessibilityIdentifier("edit-waypoint-description")
                }
                if let photo {
                    Section {
                        Button { suggest(from: photo) } label: {
                            HStack {
                                Label("Suggest Name", systemImage: "sparkles")
                                Spacer()
                                if guessing { ProgressView() }
                            }
                        }
                        .disabled(guessing).accessibilityIdentifier("suggest-name")
                    } footer: {
                        Text(noGuess ? "Couldn't tell what's in the photo." : "Apple Intelligence looks at the photo on this iPhone.")
                    }
                }
            }
            .navigationTitle("Edit Waypoint").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { if model.renameWaypoint(waypoint.id, to: text) { dismiss() } }
                        .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        .accessibilityIdentifier("save-waypoint-edit")
                }
            }
        }
        .presentationDetents([.medium, .large])
        .onAppear { text = waypoint.name; focused = true }
    }

    private func suggest(from photo: URL) {
        guessing = true
        noGuess = false
        Task {
            let guess = await model.photoNamer.guess(photo)
            guessing = false
            if let guess { text = guess } else { noGuess = true }
        }
    }
}

struct Rename: Identifiable {
    enum Target { case hike(UUID), waypoint(UUID) }
    let id = UUID()
    let target: Target
    var name: String
}
