import MapLibre
import UIKit

/// Nearby roads and the names of places around the property, from `native/roads.geojson` and `native/names.json`.
/// The offline style has no glyphs, so each name is drawn in SF and placed as an image; `scripts/map_place_names.py` picks the spots.
/// A map package from before them has neither file, and then nothing here is drawn.
struct MapPlaceNames: Decodable {
    struct Label: Decodable {
        let text: String, kind: String
        /// Longitude and latitude the image's center stays on.
        let at: [Double]
        /// Degrees clockwise.
        let angle: Double
        /// How far the name's center sits from `at`, in points. Positive is above it, once the name is turned to `angle`.
        let offset: CGFloat
        let minZoom: Double
    }
    let labels: [Label]
    let colors: [String: [String: String]]

    private static let road: [Double: Double] = [14: 0.9, 16: 1.5, 19: 3.2]
    private static let fadeZooms = 0.4

    static func add(to style: MLNStyle, package: MapPackage?, dark: Bool) {
        guard let url = package?.url("names.json"), let data = try? Data(contentsOf: url),
              let names = try? JSONDecoder().decode(MapPlaceNames.self, from: data) else { return }
        let colors = names.colors[dark ? "dark" : "light"] ?? [:]
        if let roads = package?.url("roads.geojson") { addRoads(roads, to: style, color: colors["road"]) }
        names.addLabels(to: style, colors: colors)
    }

    private static func addRoads(_ url: URL, to style: MLNStyle, color: String?) {
        let source = MLNShapeSource(identifier: "app-roads", url: url, options: nil)
        style.addSource(source)
        let line = MLNLineStyleLayer(identifier: "app-roads", source: source)
        line.lineColor = NSExpression(forConstantValue: UIColor(placeHex: color ?? "#888888"))
        line.lineCap = NSExpression(forConstantValue: "round")
        line.lineJoin = NSExpression(forConstantValue: "round")
        line.lineWidth = NSExpression(mglJSONObject: ["interpolate", ["linear"], ["zoom"]] + road.sorted { $0.key < $1.key }.flatMap { [$0.key, $0.value] })
        // Over the fields, so a road crossing one stays connected, and under the owner's line and the trails.
        if let boundary = style.layer(withIdentifier: "boundary") { style.insertLayer(line, below: boundary) } else { style.addLayer(line) }
    }

    private func addLabels(to style: MLNStyle, colors: [String: String]) {
        var icons: [String: String] = [:]
        let features = labels.map { label -> MLNPointFeature in
            let key = "\(label.kind)|\(label.text)|\(label.offset)"
            let icon = icons[key] ?? "app-name-\(icons.count)"
            if icons[key] == nil {
                icons[key] = icon
                style.setImage(Self.image(for: label, colors: colors), forName: icon)
            }
            let feature = MLNPointFeature()
            feature.coordinate = CLLocationCoordinate2D(latitude: label.at[1], longitude: label.at[0])
            feature.attributes = ["icon": icon, "angle": label.angle, "tier": label.minZoom]
            return feature
        }
        let source = MLNShapeSource(identifier: "app-names", features: features, options: nil)
        style.addSource(source)
        // One layer per reveal zoom, so each set can fade in over a range rather than pop.
        for zoom in Set(labels.map(\.minZoom)).sorted() {
            let layer = MLNSymbolStyleLayer(identifier: "app-names-\(zoom)", source: source)
            layer.predicate = NSPredicate(format: "tier == %@", NSNumber(value: zoom))
            layer.iconImageName = NSExpression(forKeyPath: "icon")
            layer.iconRotation = NSExpression(forKeyPath: "angle")
            layer.iconRotationAlignment = NSExpression(forConstantValue: "map")
            layer.iconAllowsOverlap = NSExpression(forConstantValue: true)
            layer.iconIgnoresPlacement = NSExpression(forConstantValue: true)
            layer.iconOpacity = NSExpression(mglJSONObject: ["interpolate", ["linear"], ["zoom"], zoom, 0, zoom + Self.fadeZooms, 1])
            layer.minimumZoomLevel = Float(zoom)
            // Under the trails, which stay the subject where a name comes close.
            if let trails = style.layer(withIdentifier: "trail-halo") { style.insertLayer(layer, below: trails) } else { style.addLayer(layer) }
        }
    }

    /// The name, shifted from the image's center so the center can stay on the water or summit.
    private static func image(for label: Label, colors: [String: String]) -> UIImage {
        let medium = UIFont.systemFont(ofSize: 11, weight: .medium)
        let (font, color): (UIFont, String?) = switch label.kind {
        case "water": (UIFont(descriptor: medium.fontDescriptor.withSymbolicTraits(.traitItalic) ?? medium.fontDescriptor, size: 11), colors["water_name"])
        case "hill": (medium, colors["hill_name"])
        default: (.systemFont(ofSize: 10, weight: .regular), colors["road_name"])
        }
        let ink = UIColor(placeHex: color ?? "#000000"), halo = UIColor(placeHex: colors["halo"] ?? "#ffffff")
        let text = label.text as NSString
        let measured = text.size(withAttributes: [.font: font])
        let padding: CGFloat = 3
        let box = CGSize(width: ceil(measured.width) + 2 * padding, height: ceil(measured.height) + 2 * padding)
        let reach = abs(label.offset) + box.height / 2
        let size = CGSize(width: box.width, height: reach * 2)
        return UIGraphicsImageRenderer(size: size).image { _ in
            let origin = CGPoint(x: padding, y: reach - label.offset - box.height / 2 + padding)
            text.draw(at: origin, withAttributes: [.font: font, .strokeColor: halo, .strokeWidth: 8])
            text.draw(at: origin, withAttributes: [.font: font, .foregroundColor: ink])
            guard label.kind == "hill" else { return }
            let center = CGPoint(x: size.width / 2, y: size.height / 2), peak = UIBezierPath()
            peak.move(to: CGPoint(x: center.x, y: center.y - 4))
            peak.addLine(to: CGPoint(x: center.x + 4, y: center.y + 3))
            peak.addLine(to: CGPoint(x: center.x - 4, y: center.y + 3))
            peak.close()
            halo.setStroke(); peak.lineWidth = 1.5; peak.stroke()
            ink.setFill(); peak.fill()
        }
    }
}

private extension UIColor {
    convenience init(placeHex hex: String) {
        let value = UInt32(hex.dropFirst(), radix: 16) ?? 0
        self.init(red: CGFloat(value >> 16 & 255) / 255, green: CGFloat(value >> 8 & 255) / 255, blue: CGFloat(value & 255) / 255, alpha: 1)
    }
}
