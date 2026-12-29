import ActivityKit
import SwiftUI
import WidgetKit

@main struct SilvaLiveActivityBundle: WidgetBundle {
    var body: some Widget { HikeLiveActivity() }
}

/// Distance and time during a hike, in the app's words. Tapping any of it opens the app, which is what the system does by default.
struct HikeLiveActivity: Widget {
    private typealias State = HikeActivityAttributes.ContentState

    var body: some WidgetConfiguration {
        ActivityConfiguration(for: HikeActivityAttributes.self) { context in
            HStack(alignment: .lastTextBaseline, spacing: 16) {
                Self.distance(context.state, value: .largeTitle)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Self.time(context.state, value: .title2)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .monospacedDigit()
            .padding(16)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Self.distance(context.state, value: .title2).monospacedDigit().padding(.leading, 8)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Self.time(context.state, value: .title2).monospacedDigit().padding(.trailing, 8)
                }
            } compactLeading: {
                HStack(spacing: 4) {
                    if context.state.isPaused { Image(systemName: "pause.fill") }
                    Text(context.state.distance).lineLimit(1).fixedSize()
                }
                .font(.caption.weight(.semibold)).monospacedDigit()
            } compactTrailing: {
                Self.clock(context.state)
                    .font(.caption.weight(.semibold)).monospacedDigit()
                    .multilineTextAlignment(.trailing)
                    // A ticking clock takes all the room it's offered, so it's held to the width of its longest reading.
                    .frame(maxWidth: 56, alignment: .trailing)
                    .foregroundStyle(context.state.isPaused ? .secondary : .primary)
            } minimal: {
                Image(systemName: context.state.isPaused ? "pause.fill" : "figure.hiking")
            }
        }
    }

    private static func distance(_ state: State, value: Font) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(state.distance).font(value.weight(.medium)).lineLimit(1).fixedSize()
                    .foregroundStyle(state.isPaused ? .secondary : .primary)
                Text("mi").font(.subheadline).foregroundStyle(.secondary).lineLimit(1).fixedSize()
            }
            Text("Distance").font(.footnote).foregroundStyle(.secondary)
        }
    }

    private static func time(_ state: State, value: Font) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            clock(state).font(value.weight(.medium)).lineLimit(1)
                .foregroundStyle(state.isPaused ? .secondary : .primary)
            if state.isPaused {
                Label("Paused", systemImage: "pause.fill").font(.footnote).foregroundStyle(.secondary)
            } else {
                Text("Time").font(.footnote).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private static func clock(_ state: State) -> some View {
        switch state.clock {
        // The end is only there because the range needs one: it's longer than the system lets an activity last.
        // `Text(_:style: .timer)` spelled out "3 minutes" on the lock screen, which isn't how the app writes time.
        case let .running(from): Text(timerInterval: from...from.addingTimeInterval(86_400), countsDown: false, showsHours: true)
        case let .paused(time): Text(time)
        }
    }
}
