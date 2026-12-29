import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

/// The panel over the map and the tab bar it rises from, in one Liquid Glass container. Opening, the panel's glass grows up
/// out of the bar and then its content fades in; closing, the content fades first and the glass folds back down onto the
/// bar's own shape, where the two pieces of glass merge, as Apple Maps' sheets do on iOS 26. The camera sits beside the bar,
/// outside the container, so it never blends with it. The content is laid out at the panel's resting height, half or full,
/// and only revealed by the glass shape, so the fold never lays the list out again each frame. At half height a page's bottom
/// bar, such as Tasks' New Task and Report, stays in view above the tab bar; while a finger drags the panel taller, the content
/// is laid out at full height, so the list grows into view instead of empty glass.
struct PanelLayer<Content: View, Row: View, Camera: View>: View {
    var open: Bool
    @Binding var tall: Bool
    var close: () -> Void
    var glass: Namespace.ID
    @ViewBuilder var content: Content
    @ViewBuilder var row: Row
    @ViewBuilder var camera: Camera
    @GestureState private var drag: CGFloat = 0
    /// In the hierarchy: from the start of opening until well after closing ends. Taking the panel's list and navigation
    /// out costs about two frames on the phone, so it happens once nothing is moving, not as the fold lands.
    @State private var shown = false
    /// Shrunk onto the bar's shape, at the start of opening and the end of closing.
    @State private var folded = true
    @State private var contentShown = false
    /// The panel's glass. It fades out over the fold's last stretch, so the folded glass melts into the bar instead of
    /// vanishing in one frame.
    @State private var glassShown = false
    /// Counts closes, so a removal scheduled by one close is dropped if the panel reopened since.
    @State private var closes = 0
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static var radius: CGFloat { 32 }

    var body: some View {
        GeometryReader { screen in
            // Inside the safe area: above the bar and its 8 pt gap, with 8 pt left at the top.
            let full = max(200, screen.size.height - Style.control - 16)
            let half = max(200, (screen.size.height + screen.safeAreaInsets.top + screen.safeAreaInsets.bottom) * 0.46)
            let resting = tall ? full : min(half, full)
            let height = min(full, max(160, resting - drag))
            let layout = drag < 0 ? full : resting
            let rowWidth = screen.size.width
            ZStack(alignment: .bottomTrailing) {
                MorphContainer {
                    VStack(spacing: 8) {
                        Spacer(minLength: 0)
                        if shown {
                            card(height: height, layout: layout, width: rowWidth + 16, barWidth: rowWidth - Style.control - 8)
                                // Invisible by the time it's removed, so removal shows nothing.
                                .transition(.identity)
                        }
                        HStack(spacing: 8) {
                            row.glassMorphID("bar", in: glass)
                            Color.clear.frame(width: Style.control, height: Style.control)
                        }
                    }
                }
                camera
            }
        }
        .onAppear { if open { show() } }
        .onChange(of: open) { _, now in now ? show() : hide() }
    }

    private func show() {
        closes += 1
        guard !reduceMotion else {
            shown = true; folded = false
            withAnimation(.easeInOut(duration: 0.15)) { glassShown = true; contentShown = true }
            return
        }
        if !shown || folded {
            shown = true
            folded = true
            contentShown = false
        }
        // Next frame, so the folded shape is drawn before it grows.
        DispatchQueue.main.async {
            withAnimation(.easeOut(duration: 0.08)) { glassShown = true }
            withAnimation(.smooth(duration: 0.34, extraBounce: 0.04)) { folded = false }
            withAnimation(.easeOut(duration: 0.18).delay(0.14)) { contentShown = true }
        }
    }

    private func hide() {
        closes += 1
        let close = closes
        guard !reduceMotion else {
            withAnimation(.easeInOut(duration: 0.15)) { contentShown = false; glassShown = false }
            removeLater(after: close)
            return
        }
        withAnimation(.easeIn(duration: 0.09)) { contentShown = false }
        // A curve that lands on time, without a spring's slow creep at the end.
        withAnimation(.timingCurve(0.4, 0, 0.2, 1, duration: 0.28).delay(0.04)) { folded = true }
        // The glass fades over the fold's last third, so it melts into the bar.
        withAnimation(.easeIn(duration: 0.1).delay(0.22)) { glassShown = false }
        removeLater(after: close)
    }

    /// Takes the panel out once the close has finished and nothing is moving.
    private func removeLater(after close: Int) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
            if closes == close, !open { shown = false; folded = true }
        }
    }

    private func card(height: CGFloat, layout: CGFloat, width: CGFloat, barWidth: CGFloat) -> some View {
        let radius = folded ? Style.control / 2 : Self.radius
        return ZStack(alignment: .top) {
            VStack(spacing: 0) {
                Capsule().fill(Color.secondary.opacity(0.5)).frame(width: 36, height: 5)
                    .frame(maxWidth: .infinity, minHeight: 20)
                    .contentShape(Rectangle())
                    .gesture(dragGesture)
                    .accessibilityElement()
                    .accessibilityLabel(tall ? "Make Smaller" : "Make Taller")
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction { tall.toggle() }
                    .accessibilityIdentifier("panel-handle")
                content
                    .scrollContentBackground(.hidden)
                    .frame(height: layout - 20)
            }
            // Laid out at the resting size whatever the glass's size, so the fold never re-lays it out.
            .frame(width: width, height: layout, alignment: .top)
            .opacity(contentShown ? 1 : 0)
            .allowsHitTesting(contentShown)
        }
        .frame(width: folded ? barWidth : width, height: folded ? Style.control : height, alignment: .top)
        .modifier(PanelGlass(radius: radius))
        .glassMorphID("panel", in: glass)
        .opacity(glassShown ? 1 : 0)
        // Folded or fading, it lies over the bar; the bar's taps go through it.
        .allowsHitTesting(glassShown && !folded)
        // Folded, it lies exactly over the bar, so the two pieces of glass merge.
        .offset(y: folded ? Style.control + 8 : 0)
        .padding(.horizontal, folded ? 0 : -8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityIdentifier("map-panel")
    }

    private var dragGesture: some Gesture {
        DragGesture(minimumDistance: 4)
            .updating($drag) { value, state, _ in state = value.translation.height }
            .onEnded { value in
                let moved = value.predictedEndTranslation.height
                if moved < -80 { tall = true }
                else if moved > 80 { if tall { tall = false } else { close() } }
            }
    }
}
