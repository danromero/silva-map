import SwiftUI
import Charts
import CoreLocation
import AVFoundation
import ImageIO

/// A slope check: the advice for the steepest ground in reach, the slope here and anything steeper nearby.
struct SlopeCard: View {
    let reading: SlopeReading
    var close: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                // The tier's color on the map, so the card and the shading read together.
                Circle().fill(reading.color.map { Color(UIColor(hex: $0)) } ?? .clear).frame(width: 10, height: 10)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 0) {
                    Text(reading.headline).font(.subheadline.weight(.semibold)).accessibilityIdentifier("slope-headline")
                    Text(reading.here).font(.subheadline).monospacedDigit().foregroundStyle(.secondary).accessibilityIdentifier("slope-here")
                    if let nearby = reading.nearby {
                        Text(nearby).font(.subheadline).monospacedDigit().foregroundStyle(.secondary).accessibilityIdentifier("slope-nearby")
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 20).padding(.vertical, 12)
            .frame(maxWidth: .infinity, minHeight: Style.control, alignment: .leading)
            .floatingGlass(in: RoundedRectangle(cornerRadius: Style.control / 2, style: .continuous))
            .accessibilityElement(children: .combine).accessibilityIdentifier("slope-card")
            Button(action: close) {
                Image(systemName: "xmark").font(.body.weight(.medium))
                    .frame(width: Style.control, height: Style.control).contentShape(Circle())
            }
            .buttonStyle(.plain).floatingGlass(in: Circle()).accessibilityLabel("Close Slope").accessibilityIdentifier("close-slope")
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
    }
}

/// Treetops' card, in the slope card's place: the hosted map's words for the trees at a tapped spot.
struct TreetopsCard: View {
    let reading: CanopyReading
    /// The heights' source, the card's last line. None on a map that doesn't name one.
    let source: String?
    var close: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            VStack(alignment: .leading, spacing: 0) {
                Text(reading.headline).font(.subheadline.weight(.semibold)).monospacedDigit().accessibilityIdentifier("treetops-headline")
                if let stand = reading.stand {
                    Text(stand).font(.subheadline).foregroundStyle(.secondary).accessibilityIdentifier("treetops-stand")
                }
                if let source, !source.isEmpty { Text(source).font(.subheadline).foregroundStyle(.secondary) }
            }
            .padding(.horizontal, 20).padding(.vertical, 12)
            .frame(maxWidth: .infinity, minHeight: Style.control, alignment: .leading)
            .floatingGlass(in: RoundedRectangle(cornerRadius: Style.control / 2, style: .continuous))
            .accessibilityElement(children: .combine).accessibilityIdentifier("treetops-card")
            Button(action: close) {
                Image(systemName: "xmark").font(.body.weight(.medium))
                    .frame(width: Style.control, height: Style.control).contentShape(Circle())
            }
            .buttonStyle(.plain).floatingGlass(in: Circle()).accessibilityLabel("Close Treetops").accessibilityIdentifier("close-treetops")
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
    }
}

struct TrailCard: View {
    let trail: MapTrail
    let facts: TrailFacts?
    var open: () -> Void
    var close: () -> Void

    private var detail: String {
        var parts = ["\(HikeFormat.distance(trail.lengthMeters)) mi"]
        if trail.isPotential { parts.append("Potential") }
        else if let climb = facts?.terrain?.bigClimbMeters { parts.append("Climbs \(HikeFormat.feet(climb)) ft") }
        return parts.joined(separator: " · ")
    }

    var body: some View {
        HStack(spacing: 8) {
            Button(action: open) {
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(trail.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                        Text(detail).font(.subheadline).monospacedDigit().foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.up").font(.footnote.weight(.semibold)).foregroundStyle(.secondary).accessibilityHidden(true)
                }
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: Style.control, alignment: .leading).contentShape(Capsule())
            }
            .buttonStyle(.plain).floatingGlass(in: Capsule()).accessibilityIdentifier("trail-card")
            Button(action: close) {
                Image(systemName: "xmark").font(.body.weight(.medium))
                    .frame(width: Style.control, height: Style.control).contentShape(Circle())
            }
            .buttonStyle(.plain).floatingGlass(in: Circle()).accessibilityLabel("Close Trail").accessibilityIdentifier("close-trail")
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
    }
}

/// A tapped brook crossing or forest stand, with the way to its page.
struct MapNoteCard: View {
    let note: MapNote
    var open: () -> Void
    var close: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Button(action: open) {
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(note.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                        Text(note.subtitle).font(.subheadline).monospacedDigit().foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.up").font(.footnote.weight(.semibold)).foregroundStyle(.secondary).accessibilityHidden(true)
                }
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: Style.control, alignment: .leading).contentShape(Capsule())
            }
            .buttonStyle(.plain).floatingGlass(in: Capsule()).accessibilityIdentifier("note-card")
            Button(action: close) {
                Image(systemName: "xmark").font(.body.weight(.medium))
                    .frame(width: Style.control, height: Style.control).contentShape(Circle())
            }
            .buttonStyle(.plain).floatingGlass(in: Circle()).accessibilityLabel("Close \(note.title)").accessibilityIdentifier("close-note")
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
    }
}

/// A task's spot on the map, named, with the way back to the task.
struct TaskSpotCard: View {
    let title: String
    let kind: String
    var open: () -> Void
    var close: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Button(action: open) {
                HStack(spacing: 8) {
                    VStack(alignment: .leading, spacing: 0) {
                        Text(title).font(.subheadline.weight(.semibold)).lineLimit(1)
                        Text(kind).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.up").font(.footnote.weight(.semibold)).foregroundStyle(.secondary).accessibilityHidden(true)
                }
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, minHeight: Style.control, alignment: .leading).contentShape(Capsule())
            }
            .buttonStyle(.plain).floatingGlass(in: Capsule()).accessibilityIdentifier("task-spot-card")
            Button(action: close) {
                Image(systemName: "xmark").font(.body.weight(.medium))
                    .frame(width: Style.control, height: Style.control).contentShape(Circle())
            }
            .buttonStyle(.plain).floatingGlass(in: Circle()).accessibilityLabel("Close \(kind)").accessibilityIdentifier("close-task-spot")
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
    }
}
