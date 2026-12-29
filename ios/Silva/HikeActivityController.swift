import ActivityKit
import Foundation

extension HikeActivityAttributes.ContentState {
    init(_ hike: Hike, at now: Date) {
        let elapsed = hike.duration(at: now)
        distance = HikeFormat.distance(hike.distanceMeters)
        clock = hike.isRecording ? .running(from: now.addingTimeInterval(-elapsed)) : .paused(HikeFormat.time(elapsed))
    }
}

/// What the lock screen needs next. Kept apart from ActivityKit so tests can run it.
struct HikeActivityPlan {
    typealias State = HikeActivityAttributes.ContentState
    enum Step: Equatable { case nothing, start(UUID, State), update(State), end }

    /// The shortest wait between distance updates, because this runs for hours on battery. Pausing and resuming don't wait.
    static let distanceInterval: TimeInterval = 60

    private(set) var hikeID: UUID?
    private(set) var shown: State?
    private var shownAt = Date.distantPast

    /// `atOnce` skips the wait, for the moment the app leaves the screen and the readout comes into view.
    mutating func next(for hike: Hike?, at now: Date, atOnce: Bool = false) -> Step {
        guard let hike else {
            guard hikeID != nil else { return .nothing }
            hikeID = nil
            shown = nil
            return .end
        }
        let state = State(hike, at: now)
        guard hikeID == hike.id, let shown else {
            hikeID = hike.id
            self.shown = state
            shownAt = now
            return .start(hike.id, state)
        }
        let flipped = shown.isPaused != state.isPaused
        let waited = atOnce || now.timeIntervalSince(shownAt) >= Self.distanceInterval
        guard flipped || (shown.distance != state.distance && waited) else { return .nothing }
        self.shown = state
        shownAt = now
        return .update(state)
    }
}

/// Keeps the Live Activity in step with the hike. Everything here is best effort: recording never waits on it or hears
/// whether it worked, and it saves nothing.
@MainActor final class HikeActivityController {
    // Written out because the app has its own `Activity`, the kind of outing.
    private typealias LiveActivity = ActivityKit.Activity<HikeActivityAttributes>

    private(set) var plan = HikeActivityPlan()
    private let live: Bool
    private var hasLaunched = false
    private var activity: LiveActivity?
    /// The system calls are asynchronous and have to land in order, or a quick finish could end before a start.
    private var work: Task<Void, Never>?

    /// With `live` off, the plan still runs but the system is never called.
    init(live: Bool = true) { self.live = live }

    /// Once the app is on screen, since the system won't start an activity before then. A crash or force-quit can leave
    /// one behind: it's picked back up if its hike is still going and removed if not.
    func launched(with hike: Hike?) {
        guard !hasLaunched else { return }
        hasLaunched = true
        if hike == nil { perform(.end) } else { show(hike) }
    }

    func show(_ hike: Hike?, atOnce: Bool = false) {
        perform(plan.next(for: hike, at: Date(), atOnce: atOnce))
    }

    private func perform(_ step: HikeActivityPlan.Step) {
        guard live, step != .nothing else { return }
        let previous = work
        work = Task { [weak self] in
            await previous?.value
            await self?.run(step)
        }
    }

    private func run(_ step: HikeActivityPlan.Step) async {
        switch step {
        case .nothing:
            break
        case let .start(id, state):
            let existing = LiveActivity.activities
            for other in existing where other.attributes.hikeID != id { await other.end(nil, dismissalPolicy: .immediate) }
            if let current = existing.first(where: { $0.attributes.hikeID == id }) {
                activity = current
                await current.update(ActivityContent(state: state, staleDate: nil))
            } else if ActivityAuthorizationInfo().areActivitiesEnabled {
                activity = try? LiveActivity.request(attributes: HikeActivityAttributes(hikeID: id),
                                                     content: ActivityContent(state: state, staleDate: nil))
            }
        case let .update(state):
            await activity?.update(ActivityContent(state: state, staleDate: nil))
        case .end:
            for current in LiveActivity.activities { await current.end(nil, dismissalPolicy: .immediate) }
            activity = nil
        }
    }
}
