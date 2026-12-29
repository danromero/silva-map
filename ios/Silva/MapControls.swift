import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

extension Color {
    /// The app icon's background. The camera is tinted with it; if it changes, the icon's background changes with it.
    static let silvaForest = Color(Deployment.color)
    /// Switches that are on, Dan's request on November 10: the icon's color, lifted in dark mode so it still reads as on
    /// against a dark list.
    static let silvaSwitch = Color(UIColor { traits in
        traits.userInterfaceStyle == .dark ? Deployment.switchDark : Deployment.color
    })
}

/// The primary action: a photo becomes a waypoint where you are. Glass tinted with the icon's green, on the map and under the
/// sheets alike, so it sits with the glass around it and still reads as the main button.
struct CameraButton: View {
    var disabled: Bool
    var action: () -> Void
    @State private var taps = 0

    var body: some View {
        Button { taps += 1; action() } label: {
            // Capped like system toolbars: at the largest sizes it would cover the map.
            Image(systemName: "camera.fill").font(.title3.weight(.medium))
                .foregroundStyle(.white)
                .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
                .frame(width: Style.control, height: Style.control)
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .modifier(ForestGlass())
        .sensoryFeedback(.impact(weight: .light, intensity: 0.6), trigger: taps)
        .opacity(disabled ? 0.4 : 1)
        .disabled(disabled)
        .accessibilityLabel("Take Photo")
        .accessibilityIdentifier("take-photo")
    }
}

/// The compass's needle, as in the 3D mockup (prototypes/ipad-3d): its red half points north, the other half is quiet.
struct CompassNeedle: View {
    var body: some View {
        Canvas { context, size in
            let unit = min(size.width, size.height) / Style.needle
            func half(_ tip: CGFloat) -> Path {
                var path = Path()
                path.move(to: CGPoint(x: 14 * unit, y: tip * unit))
                path.addLine(to: CGPoint(x: 18 * unit, y: 14 * unit))
                path.addLine(to: CGPoint(x: 10 * unit, y: 14 * unit))
                path.closeSubpath()
                return path
            }
            context.fill(half(3), with: .color(.red))
            context.fill(half(25), with: .color(.secondary))
        }
        .frame(width: Style.needle, height: Style.needle)
        .accessibilityHidden(true)
    }
}

/// A glass container on iOS 26, so glass inside can morph; otherwise just the content.
struct MorphContainer<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        if #available(iOS 26.0, *) { GlassEffectContainer(spacing: 8) { content } } else { content }
    }
}

/// The panel's surface: Liquid Glass on iOS 26, clipped to its shape; the grouped background before that.
struct PanelGlass: ViewModifier {
    var radius: CGFloat
    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        if #available(iOS 26.0, *) {
            content.clipShape(shape).glassEffect(.regular, in: shape)
        } else {
            content.background(Color(.systemGroupedBackground)).clipShape(shape).shadow(color: .black.opacity(0.12), radius: 6, y: 1)
        }
    }
}

extension View {
    /// A page inside the panel: its own background is cleared and its list's too, so the panel's glass shows through, as in
    /// Maps' sheets. Rows keep their own backgrounds.
    @ViewBuilder func panelPage() -> some View {
        if #available(iOS 26.0, *) { containerBackground(.clear, for: .navigation).scrollContentBackground(.hidden) } else { self }
    }
}

extension View {
    @ViewBuilder func glassMorphID(_ id: String, in namespace: Namespace.ID) -> some View {
        if #available(iOS 26.0, *) { glassEffectID(id, in: namespace) } else { self }
    }
}

struct ForestGlass: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content.glassEffect(.regular.tint(.silvaForest).interactive(), in: Circle())
        } else {
            content.background(Color.silvaForest, in: Circle()).shadow(color: .black.opacity(0.12), radius: 4, y: 2)
        }
    }
}

extension View {
    /// Floating controls are the navigation layer, so they use system glass. `interactive` adds the system's glow on press;
    /// the tab bar leaves it off, since across the whole bar it lingers after the tap.
    @ViewBuilder func floatingGlass<S: InsettableShape>(in shape: S, interactive: Bool = true) -> some View {
        if #available(iOS 26.0, *) {
            glassEffect(interactive ? .regular.interactive() : .regular, in: shape)
        } else {
            background(.regularMaterial, in: shape)
        }
    }
}

/// The strip above the tabs: live readings and Pause during a hike, or the saved hike or route on the map. Tapping the
/// readings opens Hikes, where the hike can be finished too. `ContentView` leaves it out when there's nothing to show.
struct HikeBar: View {
    @ObservedObject var model: AppModel
    var openHikes: () -> Void
    var finish: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private let controlHeight = Style.control

    var body: some View {
        Group {
            if model.state.active != nil { activeRow }
            else if let hike = model.displayedHike { savedRow(hike) }
            else if let route = model.displayedRoute { routeRow(route) }
        }
        .animation(reduceMotion ? .easeInOut(duration: 0.2) : .spring(duration: 0.35, bounce: 0), value: model.recording)
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
    }

    private var activeRow: some View {
        HStack(spacing: 8) {
            Button(action: openHikes) {
                HStack(spacing: 10) {
                    Image(systemName: model.recording && model.freshFix != nil ? "circle.fill" : "circle")
                        .font(.footnote).foregroundStyle(model.recording ? Color.red : Color.secondary)
                    VStack(alignment: .leading, spacing: 0) {
                        readings(model.displayedHike, muted: !model.recording)
                        HStack(spacing: 4) {
                            Text(model.recordingStatus).font(.caption).foregroundStyle(.secondary)
                                .accessibilityIdentifier("recording-status")
                            if let readout = model.followReadout {
                                Text("· " + readout.text).font(.caption.weight(readout.isOffRoute ? .semibold : .regular)).monospacedDigit()
                                    .foregroundStyle(readout.isOffRoute ? .primary : .secondary)
                                    .accessibilityIdentifier("route-following")
                            }
                        }
                        .lineLimit(1)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 16)
                .frame(minHeight: controlHeight).contentShape(Capsule())
            }
            .buttonStyle(.plain).floatingGlass(in: Capsule())
            if !model.recording {
                Button(action: finish) {
                    Text("Finish").font(.headline).padding(.horizontal, 16)
                        .frame(minHeight: controlHeight).contentShape(Capsule())
                }
                .buttonStyle(.plain).floatingGlass(in: Capsule())
                .disabled(model.storageIssue != nil).accessibilityIdentifier("finish-hike")
                .transition(.opacity)
            }
            circleButton(model.recording ? "Pause" : "Resume", system: model.recording ? "pause.fill" : "play.fill") { model.togglePause() }
                .disabled(model.storageIssue != nil).accessibilityIdentifier("pause-resume")
        }
    }

    private func savedRow(_ hike: Hike) -> some View {
        HStack(spacing: 8) {
            Button(action: openHikes) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(hike.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                    readings(hike, muted: true)
                }
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: controlHeight, alignment: .leading).contentShape(Capsule())
            }
            .buttonStyle(.plain).floatingGlass(in: Capsule())
            circleButton("Close Hike", system: "xmark") { model.selectedHike = nil }
        }
    }

    private func routeRow(_ route: SavedRoute) -> some View {
        HStack(spacing: 8) {
            Button(action: openHikes) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(route.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                    if let readout = model.followReadout {
                        Text(readout.text).font(.subheadline.weight(.semibold)).monospacedDigit().lineLimit(1)
                            .foregroundStyle(readout.isOffRoute ? .primary : .secondary)
                            .accessibilityIdentifier("route-following")
                    } else {
                        Text("\(HikeFormat.distance(route.distanceMeters)) mi").font(.subheadline.weight(.semibold))
                            .monospacedDigit().foregroundStyle(.secondary)
                    }
                }
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: controlHeight, alignment: .leading).contentShape(Capsule())
            }
            .buttonStyle(.plain).floatingGlass(in: Capsule())
            // Stopping is in the sheet the readout opens, away from the camera, because a stray tap would lose the progress.
            if model.following == nil { circleButton("Close Route", system: "xmark") { model.selectedRoute = nil } }
        }
    }

    private func circleButton(_ label: String, system: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: system).font(.body.weight(.medium))
                .frame(width: controlHeight, height: controlHeight).contentShape(Circle())
        }
        .buttonStyle(.plain).floatingGlass(in: Circle()).accessibilityLabel(label)
    }

    private func readings(_ hike: Hike?, muted: Bool) -> some View {
        HStack(spacing: 4) {
            Text(HikeFormat.distance(hike?.distanceMeters ?? 0)).accessibilityIdentifier("hike-distance")
            Text("mi ·")
            Text(HikeFormat.time(hike?.duration(at: model.now) ?? 0)).accessibilityIdentifier("hike-time")
        }
        .font(.subheadline.weight(.semibold)).monospacedDigit().lineLimit(1).fixedSize()
        .foregroundStyle(muted ? .secondary : .primary)
    }
}

/// The iPad's hike strip (direction D): time, distance, climb and elevation while a hike records, left of Stop. It shows only
/// then, so a desk iPad carries no blank readings. A tap opens the hike in the card, where Pause is.
struct HikeStrip: View {
    @ObservedObject var model: AppModel
    var open: () -> Void

    var body: some View {
        let hike = model.displayedHike
        let profile = hike.flatMap { ElevationProfile(hike: $0, grid: model.elevationGrid) }
        Button(action: open) {
            HStack(spacing: Style.gap) {
                cell(HikeFormat.time(hike?.duration(at: model.now) ?? 0), model.recording ? "Time" : "Paused").accessibilityIdentifier("hike-time")
                cell("\(HikeFormat.distance(hike?.distanceMeters ?? 0)) mi", "Distance").accessibilityIdentifier("hike-distance")
                cell(profile.map { "\(HikeFormat.feet($0.gainMeters)) ft" } ?? "—", "Climb")
                cell(profile?.latestMeters.map { "\(HikeFormat.feet($0)) ft" } ?? "—", "Elevation")
            }
            .padding(.horizontal, Style.rowInset)
            .frame(height: Style.control).contentShape(Capsule())
        }
        .buttonStyle(.plain).floatingGlass(in: Capsule())
        // Capped so the values fit the strip's fixed height.
        .dynamicTypeSize(...DynamicTypeSize.large)
        .accessibilityIdentifier("hike-strip")
    }

    private func cell(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(value).font(.headline).monospacedDigit().foregroundStyle(model.recording ? .primary : .secondary).minimumScaleFactor(0.75)
            Text(label).font(.caption2.weight(.medium)).foregroundStyle(.secondary)
        }
        .lineLimit(1)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

/// The tabs, in a glass capsule along the bottom of the map and of the browse sheet, so it stays put while the sheet is up.
/// Exactly `Style.control` tall, the camera's height beside it.
struct MapTabBar: View {
    let tabs: [MapTab]
    let selected: MapTab?
    var taskCount = 0
    var taskRole: TaskRole?
    var select: (MapTab) -> Void
    @State private var taps = 0

    var body: some View {
        HStack(spacing: 2) {
            ForEach(tabs, id: \.self) { tab in
                Button { taps += 1; select(tab) } label: { label(tab) }
                    .buttonStyle(.plain)
                    .accessibilityLabel(tab.title)
                    .accessibilityValue(tab == .tasks ? taskValue : "")
                    .accessibilityAddTraits(tab == selected ? .isSelected : [])
                    .accessibilityIdentifier("tab-" + tab.key)
            }
        }
        .padding(4)
        .floatingGlass(in: Capsule(), interactive: false)
        // A light tap, so you feel the press, Dan's request on November 10. Tab bars stay silent in Apple's apps; this is lighter.
        .sensoryFeedback(.impact(weight: .light, intensity: 0.5), trigger: taps)
        // The highlight switches at once, as in the system's tab bar, rather than fading with the panel.
        .animation(nil, value: selected)
        // Capped so the labels fit the bar's fixed height, as the system's tab bar does.
        .dynamicTypeSize(...DynamicTypeSize.large)
    }

    private func label(_ tab: MapTab) -> some View {
        VStack(spacing: 1) {
            Image(systemName: tab.symbol).font(.body.weight(.medium)).frame(height: 22)
                .overlay(alignment: .topTrailing) {
                    // What the old Tasks button counted: due today for a worker, reports waiting for an assigner.
                    if tab == .tasks && taskCount > 0 {
                        Text("\(taskCount)").font(.caption2.weight(.medium)).monospacedDigit()
                            .foregroundStyle(.white)
                            .padding(.horizontal, 5).frame(minWidth: 16, minHeight: 16)
                            .background(Color.red, in: Capsule())
                            .offset(x: 12, y: -5)
                    }
                }
            Text(tab.title).font(.caption2.weight(.medium)).lineLimit(1).minimumScaleFactor(0.7)
        }
        .foregroundStyle(tab == selected ? Color.primary : Color.secondary)
        .frame(maxWidth: .infinity)
        .frame(height: Style.control - 8)
        // Always there and only its opacity changes, unanimated, so the highlight switches at once instead of fading out
        // with the panel.
        .background {
            Capsule().fill(Color.primary.opacity(tab == selected ? 0.1 : 0)).animation(nil, value: selected)
        }
        .contentShape(Capsule())
    }

    private var taskValue: String {
        guard taskCount > 0 else { return "" }
        if taskRole == .worker { return "\(taskCount) due today" }
        return taskCount == 1 ? "1 report" : "\(taskCount) reports"
    }
}
