import MapLibre
import SwiftUI
import UIKit

/// What a tapped brook crossing or forest stand shows: a card on the map, then a page.
struct MapNote: Identifiable, Equatable {
    enum Kind: Equatable { case crossing, stand }
    let id: String
    let kind: Kind
    let title: String
    let subtitle: String
    let paragraphs: [String]
    var bullets: [String] = []
    var coordinates: String?
    var maps: URL?
    var footnote: String?
}

/// The extras that go with three of the package's switches, which the package's style can't carry because they need words:
/// the fall line's labels, the tractor trail study's brook crossing and the forest plan's letters, with the cards they open.
/// The lines and washes themselves are the style's own layers. The words follow the hosted map's `fall-line.ts`,
/// `tractor-trails.ts` and `forest.ts`, and `MapPlansTests` repeats their cases.
enum MapPlans {
    static let fallEnds = "app-fall-ends", fallSummary = "app-fall-summary", crossing = "app-plan-crossing", stands = "app-forest-letters"
    /// The app's own layers that show and hide with a package switch. The crossing also shows with potential trails.
    static let extras: [String: [String]] = ["fallLine": [fallEnds, fallSummary], "forest": [stands], "tractorTrails": [crossing]]
    /// As the package's style draws the line, from `FALL_COLORS` in `build_ios_map.py`.
    static let fallColors = ["light": "#b0306a", "dark": "#f28ab4"]
    /// The tractor study's running grade, as its lines are colored. The fifth band appears only where a route can't help it.
    static let bands: [(text: String, color: String)] = [("Under 8%", "#1a9641"), ("8–10%", "#8cc850"), ("10–12%", "#f39a3c"), ("12–15%", "#d7191c")]
    static let covers = ["hardwood": "#c98a2b", "hemlock": "#1f6b5c", "white_pine": "#4f9a6b", "field": "#d9c34a", "house_lot": "#8c8c8c"]

    struct Colors { let ink: UIColor, paper: UIColor, map: UIColor; let dark: Bool }

    // MARK: Words

    static func feet(_ value: Double) -> String {
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.locale = Locale(identifier: "en_US")
        formatter.maximumFractionDigits = 3
        return "\(formatter.string(from: NSNumber(value: value)) ?? "\(value)") ft"
    }

    /// A number as JavaScript writes it: no ".0" on a whole one.
    static func plain(_ value: Double) -> String {
        value.rounded() == value && abs(value) < 1e15 ? String(Int(value)) : String(value)
    }

    static func acres(_ value: Double) -> String {
        value.truncatingRemainder(dividingBy: 1) == 0 ? "\(Int(value)) ac" : String(format: "%.1f ac", value)
    }

    struct FallLine {
        let high: [Double], low: [Double]
        let highText: String, lowText: String, summary: String
    }

    static func fallLine(_ data: Data) -> FallLine? {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let features = json["features"] as? [[String: Any]],
              let line = features.first, let geometry = line["geometry"] as? [String: Any], let points = geometry["coordinates"] as? [[Double]],
              points.count >= 2, let p = line["properties"] as? [String: Any],
              let high = p["high_ft"] as? Double, let low = p["low_ft"] as? Double, let drop = p["drop_ft"] as? Double,
              let length = p["length_m"] as? Double, let grade = p["grade_pct"] as? Double else { return nil }
        return FallLine(high: points[0], low: points[points.count - 1], highText: "High point · \(feet(high))", lowText: "Low point · \(feet(low))",
                        summary: "\(feet(drop)) drop · \(String(format: "%.2f", length / 1609.344)) mi · \(Int(grade.rounded()))% grade")
    }

    static func crossingNote(_ feature: [String: Any], site: MapSite = MapSite()) -> (note: MapNote, at: CLLocationCoordinate2D)? {
        guard let p = feature["properties"] as? [String: Any], p["kind"] as? String == "crossing",
              let point = (feature["geometry"] as? [String: Any])?["coordinates"] as? [Double], point.count >= 2,
              let id = p["id"] as? String, let brook = p["brook"] as? String, let elevation = p["elevation_ft"] as? Double,
              let banks = p["banks_m"] as? [Double], let bank = banks.max(), let drainage = p["drainage_acres"] as? Double else { return nil }
        let (longitude, latitude) = (point[0], point[1])
        let height = bank < 1 ? "under 1 m" : "about \(plain((bank * 2).rounded() / 2)) m"
        // The owner's own words, from the pack's feature notes: a phrase after the place, and a paragraph.
        let `where` = "\(brook) at \(feet(elevation))\((p["where"] as? String).map { ", \($0)" } ?? "")."
        let note = MapNote(
            id: "crossing:\(id)", kind: .crossing, title: "Potential brook crossing", subtitle: `where`,
            paragraphs: [`where`, "Banks \(height) high in the \(site.elevationModel). The brook drains about \(plain(drainage)) acres here.",
                         p["note"] as? String].compactMap { $0 },
            coordinates: String(format: "%.5f, %.5f", latitude, longitude),
            maps: URL(string: String(format: "https://maps.apple.com/?ll=%.6f,%.6f&q=Potential%%20brook%%20crossing", latitude, longitude)))
        return (note, CLLocationCoordinate2D(latitude: latitude, longitude: longitude))
    }

    /// The marker's line under the letter.
    static func standLine(_ p: [String: Any]) -> String {
        "\(p["cover_name"] as? String ?? "") · \(acres(p["mapped_acres"] as? Double ?? 0))"
    }

    static func standNote(_ p: [String: Any], year: Int) -> MapNote? {
        guard let id = p["id"] as? String, let stand = p["stand_id"] as? String, let cover = p["cover_name"] as? String,
              let mapped = p["mapped_acres"] as? Double else { return nil }
        let piece = p["stand_piece"] as? String
        let size = piece != nil
            ? "\(acres(mapped)) on the map. The plan's Area \(stand) is \(acres(p["area_acres"] as? Double ?? 0)) in two pieces, and its figures cover both."
            : "\(acres(mapped)) on the map, \(acres(p["plan_acres"] as? Double ?? 0)) in the plan. \(p["land_use"] as? String ?? "")."
        var facts: String?
        if let basal = p["basal_area"] as? Double {
            facts = [p["size_class"] as? String, "\(plain(basal)) sq ft basal area",
                     (p["trees_per_acre"] as? Double).map { "\(Int($0.rounded())) trees an acre" },
                     (p["mean_stand_diameter_in"] as? Double).map { String(format: "%.1f in mean diameter", $0) },
                     (p["volume_mbf_per_acre"] as? Double).map { "\(plain($0)) MBF sawlog an acre" }]
                .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", ") + "."
        }
        let species = (p["species"] as? [[String: Any]] ?? []).enumerated().map { index, s in
            let name = s["species"] as? String ?? ""
            return "\(index == 0 ? name : name.lowercased()) \(plain(s["percent"] as? Double ?? 0))%"
        }
        let all = p["treatments"] as? [[String: Any]] ?? []
        let upcoming = all.filter { ($0["year"] as? Int ?? 0) >= year }
        let treatments = (upcoming.isEmpty ? all : upcoming).map { t -> String in
            let amount = (t["acres"] as? Double).flatMap { $0 == 0 ? nil : ", \(plain($0)) ac" } ?? ""
            return "\(t["year"] as? Int ?? 0): \(t["subtype"] as? String ?? "")\(amount). \(t["description"] as? String ?? "")"
        }
        return MapNote(
            id: "stand:\(id)", kind: .stand, title: "Stand \(stand) · \(cover)\(piece.map { " (\($0))" } ?? "")", subtitle: standLine(p),
            paragraphs: [size, facts, species.isEmpty ? nil : species.joined(separator: ", ") + " of basal area.", p["stand_summary"] as? String].compactMap { $0 },
            bullets: treatments.isEmpty ? ["No treatments recommended."] : treatments,
            footnote: p["source"] as? String)
    }

    /// Every card a map's package can open, by the ID its marker carries.
    static func notes(in package: MapPackage?, site: MapSite = MapSite(), year: Int = Calendar.current.component(.year, from: Date())) -> [String: MapNote] {
        var notes: [String: MapNote] = [:]
        for feature in features(package, "tractor_trails.geojson") { if let found = crossingNote(feature, site: site) { notes[found.note.id] = found.note } }
        for feature in features(package, "forest.geojson") {
            if let p = feature["properties"] as? [String: Any], let note = standNote(p, year: year) { notes[note.id] = note }
        }
        return notes
    }

    private static func features(_ package: MapPackage?, _ name: String) -> [[String: Any]] {
        guard let url = package?.url(name), let data = try? Data(contentsOf: url),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [] }
        return json["features"] as? [[String: Any]] ?? []
    }

    // MARK: Drawing

    /// Adds the three sets of markers, hidden; `OfflineMap` shows them with their switches. A package without a file gets nothing for it.
    static func add(to style: MLNStyle, package: MapPackage?, colors: Colors) {
        let above = style.layer(withIdentifier: "track-halo")
        func insert(_ layer: MLNStyleLayer) {
            layer.isVisible = false
            if let above { style.insertLayer(layer, below: above) } else { style.addLayer(layer) }
        }
        // Stands lowest, then the fall line's labels, and the crossing on top: it's the one place to go and look.
        let letters = features(package, "forest.geojson").compactMap { feature -> MLNPointFeature? in
            guard let p = feature["properties"] as? [String: Any], let id = p["id"] as? String, let letter = p["stand_id"] as? String,
                  let at = p["label_coordinates"] as? [Double], at.count >= 2 else { return nil }
            let icon = "app-stand-\(id)"
            style.setImage(standImage(letter: letter, line: standLine(p), ring: UIColor(hex: covers[p["stand_cover"] as? String ?? ""] ?? "#8c8c8c"), colors: colors), forName: icon)
            let point = MLNPointFeature()
            point.coordinate = CLLocationCoordinate2D(latitude: at[1], longitude: at[0])
            point.attributes = ["note": "stand:\(id)", "icon": icon]
            return point
        }
        if !letters.isEmpty { insert(symbols(stands, letters, to: style, icon: NSExpression(forKeyPath: "icon"))) }
        if let url = package?.url("fall_line.geojson"), let data = try? Data(contentsOf: url), let line = fallLine(data) {
            addFallLabels(line, to: style, colors: colors, insert: insert)
        }
        if let found = features(package, "tractor_trails.geojson").lazy.compactMap({ crossingNote($0) }).first {
            style.setImage(crossingImage(colors), forName: crossing)
            let feature = MLNPointFeature()
            feature.coordinate = found.at
            feature.attributes = ["note": found.note.id]
            insert(symbols(crossing, [feature], to: style))
        }
    }

    private static func symbols(_ id: String, _ features: [MLNPointFeature], to style: MLNStyle, icon: NSExpression? = nil) -> MLNSymbolStyleLayer {
        let source = MLNShapeSource(identifier: id, features: features, options: nil)
        style.addSource(source)
        let layer = MLNSymbolStyleLayer(identifier: id, source: source)
        layer.iconImageName = icon ?? NSExpression(forConstantValue: id)
        layer.iconAllowsOverlap = NSExpression(forConstantValue: true)
        layer.iconIgnoresPlacement = NSExpression(forConstantValue: true)
        return layer
    }

    /// Mercator, with y growing down the screen. The map doesn't turn, so directions on screen don't change with zoom.
    private static func screen(_ point: [Double]) -> CGPoint {
        CGPoint(x: point[0] / 360 + 0.5, y: 0.5 - log(tan(.pi / 4 + point[1] * .pi / 360)) / (2 * .pi))
    }

    private static func addFallLabels(_ line: FallLine, to style: MLNStyle, colors: Colors, insert: (MLNStyleLayer) -> Void) {
        let ink = UIColor(hex: fallColors[colors.dark ? "dark" : "light"]!)
        let (a, b) = (screen(line.high), screen(line.low))
        let length = max(hypot(b.x - a.x, b.y - a.y), 1e-12)
        let (ux, uy) = ((b.x - a.x) / length, (b.y - a.y) / length)
        // Each end's label sits off its end, away from the line up or down the screen but toward the map's middle across it.
        // A phone fits the land to its width, so the ends sit near its edges, where the hosted map's beyond-the-end place
        // would run off; this one can't, and still stays clear of the line.
        style.setImage(text(line.highText, color: ink, halo: colors.paper, toward: CGVector(dx: ux, dy: -uy)), forName: "app-fall-high")
        style.setImage(text(line.lowText, color: ink, halo: colors.paper, toward: CGVector(dx: -ux, dy: uy)), forName: "app-fall-low")
        let ends = [(line.high, "app-fall-high"), (line.low, "app-fall-low")].map { at, icon -> MLNPointFeature in
            let feature = MLNPointFeature()
            feature.coordinate = CLLocationCoordinate2D(latitude: at[1], longitude: at[0])
            feature.attributes = ["icon": icon]
            return feature
        }
        insert(symbols(fallEnds, ends, to: style, icon: NSExpression(forKeyPath: "icon")))
        // The summary rides just above the middle of the line, along it, once the line is long enough on screen to carry it.
        var degrees = atan2(uy, ux) * 180 / .pi
        if degrees > 90 { degrees -= 180 } else if degrees < -90 { degrees += 180 }
        let summary = text(line.summary, color: ink, halo: colors.paper, above: 10)
        style.setImage(summary, forName: fallSummary)
        let middle = MLNPointFeature()
        middle.coordinate = CLLocationCoordinate2D(latitude: (line.high[1] + line.low[1]) / 2, longitude: (line.high[0] + line.low[0]) / 2)
        let layer = symbols(fallSummary, [middle], to: style)
        layer.iconRotation = NSExpression(forConstantValue: degrees)
        layer.iconRotationAlignment = NSExpression(forConstantValue: "map")
        layer.minimumZoomLevel = Float(log2((summary.size.width + 48) / (length * 512)))
        insert(layer)
    }

    private static func drawText(_ string: String, at origin: CGPoint, font: UIFont, color: UIColor, halo: UIColor) {
        let text = string as NSString
        text.draw(at: origin, withAttributes: [.font: font, .strokeColor: halo, .strokeWidth: 8])
        text.draw(at: origin, withAttributes: [.font: font, .foregroundColor: color])
    }

    private static let labelFont = UIFont.monospacedDigitSystemFont(ofSize: 11, weight: .semibold)

    /// Text whose image is centered on its point, set off 7 points toward one of eight directions, or straight above it.
    private static func text(_ string: String, color: UIColor, halo: UIColor, toward: CGVector? = nil, above: CGFloat = 0) -> UIImage {
        let measured = (string as NSString).size(withAttributes: [.font: labelFont])
        let box = CGSize(width: ceil(measured.width) + 8, height: ceil(measured.height) + 2)
        var center = CGPoint(x: 0, y: -above)
        if let toward {
            let eighth = (atan2(toward.dy, toward.dx) / (.pi / 4)).rounded() * (.pi / 4)
            let (dx, dy) = (cos(eighth).rounded(), sin(eighth).rounded())
            center = CGPoint(x: dx * (7 + box.width / 2), y: dy * (7 + box.height / 2))
        }
        let size = CGSize(width: 2 * (abs(center.x) + box.width / 2), height: 2 * (abs(center.y) + box.height / 2))
        return UIGraphicsImageRenderer(size: size).image { _ in
            drawText(string, at: CGPoint(x: size.width / 2 + center.x - box.width / 2 + 4, y: size.height / 2 + center.y - box.height / 2 + 1),
                     font: labelFont, color: color, halo: halo)
        }
    }

    /// A dashed diamond on the spot, as the hosted map marks it, with "Potential crossing" beside it.
    private static func crossingImage(_ colors: Colors) -> UIImage {
        let font = UIFont.systemFont(ofSize: 12, weight: .semibold), words = "Potential crossing"
        let measured = (words as NSString).size(withAttributes: [.font: font])
        let reach = 15 + 2 + ceil(measured.width) + 4
        let size = CGSize(width: reach * 2, height: max(22, ceil(measured.height) + 4))
        return UIGraphicsImageRenderer(size: size).image { _ in
            let c = CGPoint(x: size.width / 2, y: size.height / 2), diamond = UIBezierPath()
            diamond.move(to: CGPoint(x: c.x - 12, y: c.y)); diamond.addLine(to: CGPoint(x: c.x, y: c.y - 7))
            diamond.addLine(to: CGPoint(x: c.x + 12, y: c.y)); diamond.addLine(to: CGPoint(x: c.x, y: c.y + 7)); diamond.close()
            colors.paper.setFill(); diamond.fill()
            diamond.lineWidth = 2; diamond.setLineDash([3, 2.5], count: 2, phase: 0)
            colors.ink.setStroke(); diamond.stroke()
            drawText(words, at: CGPoint(x: c.x + 17, y: c.y - measured.height / 2), font: font, color: colors.ink, halo: colors.paper)
        }
    }

    /// The stand's letter in a ring of its cover's color, with its cover and size under it.
    private static func standImage(letter: String, line: String, ring: UIColor, colors: Colors) -> UIImage {
        let small = UIFont.systemFont(ofSize: 11, weight: .semibold), big = UIFont.systemFont(ofSize: 14, weight: .semibold)
        let measured = (line as NSString).size(withAttributes: [.font: small])
        let width = max(28, ceil(measured.width) + 8), height = 28 + 1 + ceil(measured.height) + 2
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: height)).image { _ in
            let circle = UIBezierPath(ovalIn: CGRect(x: width / 2 - 12, y: 2, width: 24, height: 24))
            colors.paper.setFill(); circle.fill()
            circle.lineWidth = 2.5; ring.setStroke(); circle.stroke()
            let glyph = (letter as NSString).size(withAttributes: [.font: big])
            (letter as NSString).draw(at: CGPoint(x: width / 2 - glyph.width / 2, y: 14 - glyph.height / 2), withAttributes: [.font: big, .foregroundColor: colors.ink])
            drawText(line, at: CGPoint(x: width / 2 - measured.width / 2, y: 29), font: small, color: colors.ink, halo: colors.paper)
        }
    }
}

/// A crossing's or stand's page, opened from its card.
struct MapNoteDetail: View {
    let note: MapNote

    var body: some View {
        List {
            Section { ForEach(note.paragraphs, id: \.self) { Text($0) } }
            if note.kind == .stand {
                Section("Treatments") { ForEach(note.bullets, id: \.self) { Text($0) } }
            }
            if let coordinates = note.coordinates {
                Section {
                    LabeledContent("Coordinates", value: coordinates).monospacedDigit().textSelection(.enabled)
                    if let maps = note.maps { Link("Open in Maps", destination: maps).accessibilityIdentifier("note-open-in-maps") }
                }
            }
            if let footnote = note.footnote { Section { Text(footnote).font(.footnote).foregroundStyle(.secondary) } }
        }
        .navigationTitle(note.title)
        .navigationBarTitleDisplayMode(.inline)
    }
}
