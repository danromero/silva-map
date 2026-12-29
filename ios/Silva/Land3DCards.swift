import UIKit
import simd

/// The 3D view's names and where you are: look B's cards on stems, the hosted map's `cloud/src/client/look3d.ts` drawn as
/// views over the Metal view and moved with the camera. A card stands on its place's ground, hides behind a hill, and where two
/// would overlap the more important name wins, the nearer of two alike.
@MainActor final class Land3DCards {
    struct Place: Equatable {
        var id, name, kind: String
        /// Its spot on the drawn ground, in the local frame.
        var world: SIMD3<Double>
    }

    /// Which name wins where two cards would overlap: the lower first (`RANK` on the hosted map).
    static let rank: [String: Int] = ["meadow": 1, "structure": 2, "crossing": 3, "landmark": 3, "neighbor_field": 4, "parcel": 5]
    static let neighbor: Set<String> = ["neighbor_field", "parcel"]
    static let cardHeight: CGFloat = 24, stem: CGFloat = 12, dot: CGFloat = 2.5, padding: CGFloat = 8, apart: CGFloat = 4
    static let font = UIFont.systemFont(ofSize: 12, weight: .semibold)

    /// The cards' grounds by kind, and their edge; text and stems take the map's ink.
    struct Colors: Equatable {
        var card, meadow, neighbor, edge, ink, neighborLabel: UIColor
        var shadow: Float

        init(dark: Bool, ink: UIColor, neighborLabel: UIColor) {
            card = UIColor(hex: dark ? "#3a4234" : "#fffef9")
            meadow = UIColor(hex: dark ? "#46462f" : "#f7f5d8")
            neighbor = UIColor(hex: dark ? "#353c30" : "#eef0e4")
            edge = dark ? UIColor(red: 232 / 255, green: 233 / 255, blue: 217 / 255, alpha: 0.22) : UIColor(red: 53 / 255, green: 46 / 255, blue: 39 / 255, alpha: 0.22)
            shadow = dark ? 0.45 : 0.18
            self.ink = ink
            self.neighborLabel = neighborLabel
        }
    }

    /// Which cards show, given where each would sit: on screen, not behind a hill, and clear of every card that outranks it.
    /// `candidates` are in no order; each has its card's frame, its rank and how far it is from the eye.
    static func shown(_ candidates: [(id: String, frame: CGRect, rank: Int, distance: Double)]) -> Set<String> {
        var taken: [CGRect] = [], shown = Set<String>()
        for candidate in candidates.sorted(by: { ($0.rank, $0.distance, $0.id) < ($1.rank, $1.distance, $1.id) }) {
            let room = candidate.frame.insetBy(dx: -apart / 2, dy: -apart / 2)
            if taken.contains(where: { $0.intersects(room) }) { continue }
            taken.append(room)
            shown.insert(candidate.id)
        }
        return shown
    }

    /// A card's size for its name: the capsule, the stem under it and the dot at its foot.
    static func size(for name: String) -> CGSize {
        let text = (name as NSString).size(withAttributes: [.font: font])
        return CGSize(width: ceil(text.width) + padding * 2, height: cardHeight + stem + dot * 2)
    }

    private final class CardView: UIView {
        let place: Place
        private let capsule = UIView(), label = UILabel(), stem = UIView(), dot = UIView()
        var showing = false

        init(place: Place) {
            self.place = place
            let size = Land3DCards.size(for: place.name)
            super.init(frame: CGRect(origin: .zero, size: size))
            isUserInteractionEnabled = false
            alpha = 0
            capsule.frame = CGRect(x: 0, y: 0, width: size.width, height: Land3DCards.cardHeight)
            capsule.layer.cornerRadius = Land3DCards.cardHeight / 2
            capsule.layer.cornerCurve = .continuous
            capsule.layer.borderWidth = 1
            capsule.layer.shadowOffset = CGSize(width: 0, height: 1)
            capsule.layer.shadowRadius = 1.5
            label.frame = capsule.bounds
            label.font = Land3DCards.font
            label.textAlignment = .center
            label.text = place.name
            stem.frame = CGRect(x: size.width / 2 - 0.75, y: Land3DCards.cardHeight, width: 1.5, height: Land3DCards.stem)
            dot.frame = CGRect(x: size.width / 2 - Land3DCards.dot, y: Land3DCards.cardHeight + Land3DCards.stem, width: Land3DCards.dot * 2, height: Land3DCards.dot * 2)
            dot.layer.cornerRadius = Land3DCards.dot
            [stem, dot, capsule].forEach(addSubview)
            capsule.addSubview(label)
            isAccessibilityElement = true
            accessibilityLabel = place.name
            accessibilityTraits = .button
            accessibilityIdentifier = "card-" + place.id
        }
        required init?(coder: NSCoder) { fatalError("Not used") }

        func color(_ colors: Colors) {
            let neighbor = Land3DCards.neighbor.contains(place.kind)
            capsule.backgroundColor = place.kind == "meadow" ? colors.meadow : neighbor ? colors.neighbor : colors.card
            capsule.layer.borderColor = colors.edge.cgColor
            capsule.layer.shadowColor = UIColor.black.cgColor
            capsule.layer.shadowOpacity = colors.shadow
            label.textColor = neighbor ? colors.neighborLabel : colors.ink
            stem.backgroundColor = colors.ink
            dot.backgroundColor = colors.ink
        }

        /// The capsule, which is what a tap must land on.
        var capsuleFrame: CGRect { CGRect(x: frame.minX, y: frame.minY, width: frame.width, height: Land3DCards.cardHeight).insetBy(dx: -6, dy: -10) }
    }

    private let host: UIView
    private var cards: [CardView] = []
    private var colors: Colors?
    private var behindHill = Set<String>()
    private var lastHillCheck: CFTimeInterval = 0
    private let you = UIView()

    init(host: UIView) {
        self.host = host
        you.frame = CGRect(x: 0, y: 0, width: 18, height: 18)
        you.backgroundColor = .systemBlue
        you.layer.cornerRadius = 9
        you.layer.borderWidth = 3
        you.layer.borderColor = UIColor.white.cgColor
        you.layer.shadowColor = UIColor.black.cgColor
        you.layer.shadowOpacity = 0.25
        you.layer.shadowRadius = 2
        you.layer.shadowOffset = CGSize(width: 0, height: 1)
        you.isUserInteractionEnabled = false
        you.isHidden = true
        you.isAccessibilityElement = true
        you.accessibilityLabel = "Your location"
        you.accessibilityIdentifier = "land-3d-you"
        host.addSubview(you)
    }

    func set(_ places: [Place]) {
        guard places != cards.map(\.place) else { return }
        cards.forEach { $0.removeFromSuperview() }
        cards = places.map(CardView.init)
        cards.forEach { host.insertSubview($0, belowSubview: you) }
        if let colors { cards.forEach { $0.color(colors) } }
        behindHill = []
        lastHillCheck = 0
    }

    func set(_ colors: Colors) {
        guard colors != self.colors else { return }
        self.colors = colors
        cards.forEach { $0.color(colors) }
    }

    /// Moves every card and the location dot to where the camera now puts them. `names` is the Place Names switch; `resting`
    /// says the camera has stopped, when hills are checked at once rather than a few times a second.
    func update(camera: Land3DCamera, size: CGSize, leadingInset: CGFloat, names: Bool, you location: SIMD3<Double>?, resting: Bool, ground: (Double, Double) -> Double) {
        let now = CACurrentMediaTime(), eye = camera.eye
        let checkHills = resting || now - lastHillCheck > 0.1
        if checkHills { lastHillCheck = now }
        var candidates: [(id: String, frame: CGRect, rank: Int, distance: Double)] = []
        var frames: [String: CGRect] = [:]
        if names {
            for card in cards {
                let place = card.place
                guard let foot = camera.screenPoint(place.world, size: size, leadingInset: leadingInset) else { continue }
                let frame = CGRect(x: foot.x - card.bounds.width / 2, y: foot.y - card.bounds.height + Self.dot, width: card.bounds.width, height: card.bounds.height)
                guard frame.maxX > leadingInset, frame.minX < size.width, frame.maxY > 0, frame.minY < size.height else { continue }
                if checkHills {
                    // A little over the ground, so a place on a slope isn't hidden by its own hillside.
                    if camera.isHidden(place.world + SIMD3(0, 0, 3), ground: ground) { behindHill.insert(place.id) } else { behindHill.remove(place.id) }
                }
                guard !behindHill.contains(place.id) else { continue }
                frames[place.id] = frame
                candidates.append((place.id, frame, Self.rank[place.kind] ?? 6, simd_distance(eye, place.world)))
            }
        }
        let shown = Self.shown(candidates)
        for card in cards {
            let show = shown.contains(card.place.id)
            if let frame = frames[card.place.id] {
                // Whole points, so the text stays sharp as the camera moves.
                card.frame.origin = CGPoint(x: frame.minX.rounded(), y: frame.minY.rounded())
            }
            guard show != card.showing else { continue }
            card.showing = show
            UIView.animate(withDuration: 0.15, delay: 0, options: [.beginFromCurrentState, .allowUserInteraction]) { card.alpha = show ? 1 : 0 }
        }
        if let location, let point = camera.screenPoint(location, size: size, leadingInset: leadingInset),
           !camera.isHidden(location + SIMD3(0, 0, 2), ground: ground) {
            you.center = point
            you.isHidden = false
        } else {
            you.isHidden = true
        }
    }

    /// The place whose card is under a tap, if any: the one on top where two are close.
    func place(at point: CGPoint) -> Place? {
        cards.filter { $0.showing && $0.capsuleFrame.contains(point) }
            .min { (Self.rank[$0.place.kind] ?? 6) < (Self.rank[$1.place.kind] ?? 6) }?.place
    }
}
