import SwiftUI

/// The map screen's tokens, iPad step 4 (plans/ipad-plan.md): every floating control's size, gap, edge and radius, the same
/// names and values as the iPad mockup's `:root` (prototypes/ipad-main-screen). Views use these, not literals.
enum Style {
    /// One size for every floating control on the map, Dan's rule on November 10: the tab bar, the camera, each round button and
    /// the readings card's rows share it, a stack of two is exactly twice it, and corners are half of it, so every shape is the
    /// same capsule and the top and bottom rows share one right edge.
    static let control: CGFloat = 52
    /// Between floating controls, and a panel's inset to what it holds.
    static let gap: CGFloat = 8
    /// The screen's edge to the floating controls.
    static let gutter: CGFloat = 16
    /// The phone's panel, which holds nothing at its top edge.
    static let panelRadius: CGFloat = 32
    /// The iPad's card and Layers card: half a control plus the gap, so a capsule 8 in from the edge is concentric with it.
    static let findRadius: CGFloat = control / 2 + gap
    /// The readings card, the point card, and a group of rows inside the iPad's card.
    static let cardRadius: CGFloat = 26
    /// The iPad card's width on a wide screen (over 1,000 points) and on a narrower one, such as an 11-inch in portrait. The
    /// Layers card is as wide.
    static let findWide: CGFloat = 360
    static let findNarrow: CGFloat = 320
    static let findWideFrom: CGFloat = 1000
    /// The card at rest: the search field with a gap above and below, an exact capsule.
    static let findRest: CGFloat = control + 2 * gap
    /// The card's grabber, with half a gap above and below it.
    static let grabber = CGSize(width: 36, height: 4)
    /// Cards and the hike strip at the bottom of the iPad's map stay this wide at most.
    static let mapCardWidth: CGFloat = 420
    /// A row in the iPad card's lists: one line, and two.
    static let row: CGFloat = 44
    static let rowTall: CGFloat = 60
    /// A row's edge to what it holds, and an icon to its words.
    static let rowInset: CGFloat = 16
    static let rowGap: CGFloat = 12
    /// A row's icon, and a glyph in the map's capsules.
    static let glyph: CGFloat = 22
    /// The compass's needle, under the View capsule while the 3D view is turned (prototypes/ipad-3d).
    static let needle: CGFloat = 28
    /// Above a group's heading after the first, and the heading's line.
    static let groupGap: CGFloat = 24
    static let headingLine: CGFloat = 16
    /// A heading's and a tile's words start this far in: the group's inset plus a row's.
    static let headingInset: CGFloat = gap + rowInset
}
