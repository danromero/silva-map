import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

extension View {
    /// The app's tint is the text color, so a filled button is white in dark mode. Its label takes the background color to stay readable.
    func filledLabel() -> some View { foregroundStyle(Color(.systemBackground)).tint(Color(.systemBackground)) }
}

/// The home map isn't in the app, so a newly connected phone fetches it here, once.
struct MapDownloadScreen: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(spacing: 16) {
            if case let .downloading(fraction) = model.mapDownload {
                ProgressView(value: fraction).accessibilityIdentifier("map-download-progress")
                Text("Downloading the map").font(.headline)
                Text("This needs a connection the first time. After that it works offline.")
                    .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            } else {
                Text("Couldn't Download the Map").font(.headline)
                Text("Make sure you're online, then try again.")
                    .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                Button { Task { await model.downloadHomeMap() } } label: { Text("Try Again").filledLabel() }
                    .buttonStyle(.borderedProminent).accessibilityIdentifier("map-download-retry")
            }
            if !model.gps.denied && model.storageIssue == nil {
                Button("Record Without Map") { model.start() }
                    .buttonStyle(.bordered).accessibilityIdentifier("record-without-map")
            }
        }
        .padding(24).frame(maxWidth: 480)
        // Not `.task`, which would cancel the download when recording replaces this screen.
        .onAppear { Task { await model.downloadHomeMap() } }
    }
}

/// The first thing someone sees: an approved address goes on to sign in, and any other opens the sample map.
struct FirstScreen: View {
    @ObservedObject var model: AppModel
    @State private var email = ""
    @State private var message: String?
    @State private var working = false
    @State private var signIn = WebSignIn()
    @FocusState private var focused: Bool

    var body: some View {
        ScrollView {
            VStack(spacing: 24) {
                Image("Logo").resizable().scaledToFit().frame(width: 96, height: 96)
                    .clipShape(RoundedRectangle(cornerRadius: 22)).accessibilityHidden(true)
                Text("Silva").font(.largeTitle.bold())
                VStack(alignment: .leading, spacing: 12) {
                    TextField("Email", text: $email)
                        .textContentType(.emailAddress).keyboardType(.emailAddress)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .submitLabel(.continue).onSubmit(next).focused($focused)
                        .padding(12).background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
                        .accessibilityIdentifier("first-email")
                    Button(action: next) {
                        Group {
                            if working { ProgressView() } else { Text("Continue").font(.headline) }
                        }
                        .filledLabel()
                        .frame(maxWidth: .infinity, minHeight: 28)
                    }
                    .buttonStyle(.borderedProminent).disabled(working)
                    .accessibilityIdentifier("first-continue")
                    Text(message ?? model.signInMessage ?? "We only use this to check for your invitation.")
                        .font(.footnote).foregroundStyle(message == nil && model.signInMessage == nil ? Color.secondary : Color.primary)
                        .accessibilityIdentifier("first-message")
                }
            }
            .padding(24).padding(.top, 48).frame(maxWidth: 480)
            .frame(maxWidth: .infinity)
        }
        .scrollDismissesKeyboard(.interactively)
        .onAppear { focused = true }
    }

    private func next() {
        let address = email.trimmingCharacters(in: .whitespacesAndNewlines)
        guard address.contains("@"), address.contains("."), !working else {
            message = "Enter your email address."
            return
        }
        working = true
        message = nil
        Task {
            defer { working = false }
            do {
                guard try await model.checkAddress(address) else {
                    model.useSample()
                    return
                }
            } catch {
                message = "Couldn't check that. Make sure you're online, then try again."
                return
            }
            do {
                let callback = try await signIn.run(Deployment.server.appendingPathComponent("connect"))
                guard let token = CloudToken(callback: callback), await model.signIn(with: token) else {
                    message = "Couldn't finish signing in. Try again."
                    return
                }
            } catch {
                message = WebSignIn.message(for: error)
            }
        }
    }
}
