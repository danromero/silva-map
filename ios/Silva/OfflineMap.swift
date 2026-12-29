import SwiftUI
import UIKit
import MapLibre
import CoreLocation

enum MapLimits {
    /// The lowest zoom at which the terrain still fills a screen of this size. `terrain` is west, south, east, north.
    /// MapLibre's world is 512 points across at zoom 0.
    static func coverZoom(terrain: [Double], size: CGSize) -> Double {
        let mercator = { (latitude: Double) in log(tan(.pi / 4 + latitude * .pi / 360)) / (2 * .pi) }
        let width = (terrain[2] - terrain[0]) / 360, height = mercator(terrain[3]) - mercator(terrain[1])
        return log2(max(size.width / width, size.height / height) / 512)
    }
}

enum MapSettings {
    static let showPotentialTrails = "showPotentialTrails"
    static let showZones = "showZones"
    static let showTractorSlopes = "showTractorSlopes"
    /// The map package's own switches as chosen, in `OverlayChoices`' stored form.
    static let overlayChoices = "mapOverlayChoices"
    static let showPlaceNames = "showPlaceNames"
    static let showDistances = "showDistances"
}

/// The native map: stored geography drawn by MapLibre, with labels in SF as native views.
struct OfflineMap: UIViewRepresentable {
    @ObservedObject var model: AppModel
    /// Top of the bottom row, in screen coordinates, so the map can fit around it.
    var panelTop: CGFloat
    /// Bottom of the controls at the top, in screen coordinates, so the map fits and places names below them.
    var topClear: CGFloat
    /// The iPad's card at its full height, from the screen's leading edge. It's the map's content inset, so fitting, following
    /// your location and zooming all center in the part the card leaves uncovered. Zero on the phone, and with the card smaller.
    var leadingClear: CGFloat = 0
    var openWaypoint: (UUID) -> Void
    @Environment(\.colorScheme) private var colorScheme
    @AppStorage(MapSettings.showPotentialTrails) private var showPotential = false
    @AppStorage(MapSettings.showZones) private var showZones = false
    @AppStorage(MapSettings.showTractorSlopes) private var showSlopes = false
    @AppStorage(MapSettings.overlayChoices) private var overlayChoices = ""
    @AppStorage(MapSettings.showPlaceNames) private var showPlaceNames = true
    @AppStorage(MapSettings.showDistances) private var showDistances = true

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> MLNMapView {
        let coordinator = context.coordinator
        guard let package = model.mapPackage, let url = package.styleURL(dark: colorScheme == .dark) else {
            model.mapIssue = "The offline map is missing from this app."
            return MLNMapView(frame: .zero)
        }
        let map = MLNMapView(frame: .zero, styleURL: url)
        map.delegate = coordinator
        map.preferredFramesPerSecond = .maximum
        map.logoView.isHidden = true
        map.attributionButton.isHidden = true
        map.compassView.isHidden = true
        map.isRotateEnabled = false
        map.isPitchEnabled = false
        map.minimumZoomLevel = 10
        map.maximumZoomLevel = 21
        // The standard location dot stays system blue under the app's black-and-white tint.
        map.tintColor = .systemBlue
        // Showing the location dot asks for permission, and on the sample that waits until a feature needs it.
        map.showsUserLocation = !model.usingSample || model.gps.authorized
        map.showsUserHeadingIndicator = map.showsUserLocation
        if let center = package.center { map.setCenter(center, zoomLevel: 15, animated: false) }
        let tap = UITapGestureRecognizer(target: coordinator, action: #selector(Coordinator.tapped(_:)))
        for gesture in map.gestureRecognizers ?? [] {
            if let other = gesture as? UITapGestureRecognizer, other.numberOfTapsRequired == 2 { tap.require(toFail: other) }
        }
        tap.delegate = coordinator
        map.addGestureRecognizer(tap)
        map.addSubview(coordinator.scale)
        coordinator.map = map
        coordinator.dark = colorScheme == .dark
        model.flatMapCamera = coordinator
        return map
    }

    func updateUIView(_ map: MLNMapView, context: Context) {
        let coordinator = context.coordinator
        coordinator.parent = self
        let dark = colorScheme == .dark
        if dark != coordinator.dark {
            coordinator.dark = dark
            coordinator.reloadStyle()
        }
        coordinator.sync()
    }

    @MainActor final class Coordinator: NSObject, @preconcurrency MLNMapViewDelegate, UIGestureRecognizerDelegate {
        var parent: OfflineMap
        weak var map: MLNMapView?
        var dark = false
        private var styleReady = false
        private var didFit = false
        /// Whether the map has fitted the land, so its camera is worth handing to the 3D view.
        var fitted: Bool { didFit && overviewZoom != nil }
        /// The map's size when last laid out, so a rotation or window resize fits the land again (iPad step 6).
        private var laidOutSize: CGSize = .zero
        private var layout: MapLayout?
        private var planner: LabelPlanner?
        private var labels: [String: LabelAnnotation] = [:]
        private var placements: [String: LabelPlanner.Placement] = [:]
        private var overviewZoom: Double?
        private var cameraLimited: Bool?
        private var hikeOutsideTerrain = false
        private var lastTrackStamp = ""
        private var lastLimitStamp = ""
        private var lastPinsStamp = ""
        private var lastFocus = 0
        private var lastFitTrack = ""
        private var lastFitToken = 0
        private var lastRoute = ""
        private var lastFitRoute = ""
        private var lastZones = -1
        private var lastSelectedTrail: String?? = .none
        private var lastTaskSpot: TaskSpot?? = .none
        private var lastOverlays = ""
        private var lastLabelSwitches = ""
        /// The fitted zoom the pins were last sized for, cleared with each new style.
        private var pinsSizedFor: Double?
        let scale = ScaleBar()

        init(_ parent: OfflineMap) { self.parent = parent }

        func reloadStyle() {
            styleReady = false
            lastTrackStamp = ""; lastPinsStamp = ""; lastRoute = ""; lastZones = -1; lastSelectedTrail = .none; lastTaskSpot = .none; lastOverlays = ""
            pinsSizedFor = nil
            map?.styleURL = parent.model.mapPackage?.styleURL(dark: dark)
        }

        // MARK: Style

        func mapView(_ map: MLNMapView, didFinishLoading style: MLNStyle) {
            loadLayoutIfNeeded(map)
            style.setImage(Self.crossingImage(fill: color("map"), stroke: color("ink")), forName: "crossing")
            style.setImage(Self.rockImage(ink: color("ink"), paper: color("paper"), map: color("map")), forName: "rock")
            for (name, image) in Self.sceneryImages(parent.model.mapPackage, dark: dark) { style.setImage(image, forName: name) }
            addSharedLayers(style)
            addTractorSlopes(style)
            MapPlaceNames.add(to: style, package: parent.model.mapPackage, dark: dark)
            MapPlans.add(to: style, package: parent.model.mapPackage, colors: MapPlans.Colors(ink: color("ink"), paper: color("paper"), map: color("map"), dark: dark))
            styleReady = true
            parent.model.mapIssue = nil
            refreshLabelColors()
            sync()
        }

        func mapViewDidFailLoadingMap(_ map: MLNMapView, withError error: Error) {
            parent.model.mapIssue = "The offline map couldn’t load. Reopen the app to retry."
        }

        private func loadLayoutIfNeeded(_ map: MLNMapView) {
            guard layout == nil, let url = parent.model.mapPackage?.url("layout.json"), let data = try? Data(contentsOf: url),
                  let package = try? JSONDecoder().decode(MapLayout.self, from: data) else { return }
            // The neighbors' names, from the package's parcels, as on the hosted map.
            let decoded = package.withNeighbors(from: parent.model.mapPackage?.url("parcels.geojson"))
            layout = decoded
            planner = LabelPlanner(layout: decoded) { text, size in
                let measured = (text as NSString).size(withAttributes: [.font: UIFont.systemFont(ofSize: size, weight: .medium)])
                return CGSize(width: ceil(measured.width) + 8, height: ceil(measured.height) + 2)
            }
            let places = decoded.places.map { (id: $0.id, text: $0.name, anchor: $0.anchor, kind: $0.kind) }
            let distances = decoded.distances.map { (id: $0.id, text: $0.text, anchor: $0.anchor, kind: "distance") }
            let items = (places + distances).map { item -> LabelAnnotation in
                let annotation = LabelAnnotation(id: item.id, text: item.text, kind: item.kind)
                annotation.coordinate = CLLocationCoordinate2D(latitude: item.anchor[1], longitude: item.anchor[0])
                labels[item.id] = annotation
                return annotation
            }
            map.addAnnotations(items)
        }

        private func color(_ name: String) -> UIColor {
            UIColor(hex: layout?.colors[dark ? "dark" : "light"]?[name] ?? fallback(name))
        }

        private func fallback(_ name: String) -> String {
            guard let url = parent.model.mapPackage?.url("layout.json"), let data = try? Data(contentsOf: url),
                  let decoded = try? JSONDecoder().decode(MapLayout.self, from: data) else { return "#000000" }
            return decoded.colors[dark ? "dark" : "light"]?[name] ?? "#000000"
        }

        private static func crossingImage(fill: UIColor, stroke: UIColor) -> UIImage {
            UIGraphicsImageRenderer(size: CGSize(width: 22, height: 22)).image { _ in
                let path = UIBezierPath()
                path.move(to: CGPoint(x: 3, y: 11)); path.addLine(to: CGPoint(x: 11, y: 6.4))
                path.addLine(to: CGPoint(x: 19, y: 11)); path.addLine(to: CGPoint(x: 11, y: 15.6)); path.close()
                fill.setFill(); path.fill()
                stroke.setStroke(); path.lineWidth = 1.4; path.stroke()
            }
        }

        /// A named rock's mark: a boulder in ink, edged in the map's paper, with two cracks in the map's color, as the hosted map draws it.
        static let rockOutline: [(CGFloat, CGFloat)] = [(2.4, 18.6), (2.8, 14.6), (5, 10.8), (8.2, 7.6), (12.4, 5.8), (15.6, 6.8), (17.4, 9.4), (20.6, 10.6), (22.9, 14.2), (23.4, 18.6)]
        static let rockCracks: [[(CGFloat, CGFloat)]] = [[(12.4, 5.8), (13.2, 10.6), (12, 14.2), (12.8, 18.6)], [(13.2, 10.6), (17.4, 9.4)]]

        /// The scenery's trees, small things and tiles for a theme, cut from the package's sheet, as scripts/scenery.py lays it
        /// out. None for a package from before it, which then draws the painted ground without them.
        static func sceneryImages(_ package: MapPackage?, dark: Bool) -> [String: UIImage] {
            struct Index: Decodable {
                struct Spot: Decodable { let x, y, width, height: Int }
                let pixelRatio: Int
                let images: [String: Spot]
            }
            guard let package, let indexURL = package.url("scenery.json"), let sheetURL = package.url(dark ? "scenery-dark.png" : "scenery-light.png"),
                  let data = try? Data(contentsOf: indexURL), let index = try? JSONDecoder().decode(Index.self, from: data),
                  let sheet = UIImage(contentsOfFile: sheetURL.path)?.cgImage else { return [:] }
            var images: [String: UIImage] = [:]
            for (name, spot) in index.images {
                guard let piece = sheet.cropping(to: CGRect(x: spot.x, y: spot.y, width: spot.width, height: spot.height)) else { continue }
                images[name] = UIImage(cgImage: piece, scale: CGFloat(index.pixelRatio), orientation: .up)
            }
            return images
        }

        static func rockImage(ink: UIColor, paper: UIColor, map: UIColor) -> UIImage {
            UIGraphicsImageRenderer(size: CGSize(width: 26, height: 26)).image { _ in
                let outline = UIBezierPath()
                for (i, (x, y)) in rockOutline.enumerated() { i == 0 ? outline.move(to: CGPoint(x: x, y: y)) : outline.addLine(to: CGPoint(x: x, y: y)) }
                outline.close()
                outline.lineJoinStyle = .round
                paper.setStroke(); outline.lineWidth = 1.5; outline.stroke()
                ink.setFill(); outline.fill()
                let cracks = UIBezierPath()
                for crack in rockCracks {
                    for (i, (x, y)) in crack.enumerated() { i == 0 ? cracks.move(to: CGPoint(x: x, y: y)) : cracks.addLine(to: CGPoint(x: x, y: y)) }
                }
                cracks.lineCapStyle = .round; cracks.lineJoinStyle = .round
                map.setStroke(); cracks.lineWidth = 1; cracks.stroke()
            }
        }

        /// Zones and routes come from the hosted map, so the app adds their layers itself rather than waiting on a new map package.
        private func addSharedLayers(_ style: MLNStyle) {
            let zoneLines = MLNShapeSource(identifier: "app-zones", shape: nil, options: nil)
            let zoneNames = MLNShapeSource(identifier: "app-zone-names", shape: nil, options: nil)
            let route = MLNShapeSource(identifier: "app-route", shape: nil, options: nil)
            let selected = MLNShapeSource(identifier: "app-selected-trail", shape: nil, options: nil)
            let spot = MLNShapeSource(identifier: "app-task-spot", shape: nil, options: nil)
            [zoneLines, zoneNames, route, selected, spot].forEach(style.addSource)

            let lines = MLNLineStyleLayer(identifier: "app-zones", source: zoneLines)
            lines.lineColor = NSExpression(forConstantValue: color("ink"))
            lines.lineOpacity = NSExpression(forConstantValue: 0.7)
            lines.lineWidth = NSExpression(forConstantValue: 1.5)
            lines.isVisible = false
            let names = MLNSymbolStyleLayer(identifier: "app-zone-names", source: zoneNames)
            names.iconImageName = NSExpression(forKeyPath: "icon")
            names.iconAllowsOverlap = NSExpression(forConstantValue: true)
            names.iconIgnoresPlacement = NSExpression(forConstantValue: true)
            names.isVisible = false
            let path = MLNLineStyleLayer(identifier: "app-route", source: route)
            path.lineColor = NSExpression(forConstantValue: UIColor(hex: "#287bb5"))
            path.lineWidth = NSExpression(forConstantValue: 5)
            path.lineCap = NSExpression(forConstantValue: "round")
            path.lineJoin = NSExpression(forConstantValue: "round")

            let lit = MLNLineStyleLayer(identifier: "app-selected-trail", source: selected)
            lit.lineColor = NSExpression(forConstantValue: UIColor(hex: "#287bb5"))
            lit.lineWidth = NSExpression(forConstantValue: 6)
            lit.lineCap = NSExpression(forConstantValue: "round")
            lit.lineJoin = NSExpression(forConstantValue: "round")

            // Zones under the trails, a chosen route over them, and names on top of both. A map with no such layer just gets them last.
            if let trails = style.layer(withIdentifier: "trail-halo") { style.insertLayer(lines, below: trails) } else { style.addLayer(lines) }
            if let top = style.layer(withIdentifier: "potential") {
                style.insertLayer(path, above: top)
                style.insertLayer(lit, above: path)
                style.insertLayer(names, above: lit)
            } else {
                style.addLayer(path)
                style.addLayer(lit)
                style.addLayer(names)
            }
            // A task's spot, in the color of a lit trail, above everything so nothing hides where the work is.
            let mark = MLNCircleStyleLayer(identifier: "app-task-spot", source: spot)
            mark.circleRadius = NSExpression(forConstantValue: 9)
            mark.circleColor = NSExpression(forConstantValue: UIColor(hex: "#287bb5"))
            mark.circleStrokeColor = NSExpression(forConstantValue: UIColor.white)
            mark.circleStrokeWidth = NSExpression(forConstantValue: 3)
            style.addLayer(mark)
        }

        /// Tractor Slopes: the package's tiers image over the meadows, under walls, water, buildings and trails. Off until switched on.
        private func addTractorSlopes(_ style: MLNStyle) {
            let model = parent.model
            guard model.mapHasTractorSlopes, let grid = model.slopeGrid,
                  let url = model.mapPackage?.url("tractor_slope.png") else { return }
            let i = grid.info
            let corners = MLNCoordinateQuad(topLeft: CLLocationCoordinate2D(latitude: i.north, longitude: i.west),
                                            bottomLeft: CLLocationCoordinate2D(latitude: i.south, longitude: i.west),
                                            bottomRight: CLLocationCoordinate2D(latitude: i.south, longitude: i.east),
                                            topRight: CLLocationCoordinate2D(latitude: i.north, longitude: i.east))
            let source = MLNImageSource(identifier: "app-tractor-slope", coordinateQuad: corners, url: url)
            style.addSource(source)
            let layer = MLNRasterStyleLayer(identifier: "app-tractor-slope", source: source)
            layer.rasterFadeDuration = NSExpression(forConstantValue: 0)
            layer.isVisible = parent.showSlopes
            if let above = style.layer(withIdentifier: "boundary") { style.insertLayer(layer, below: above) } else { style.addLayer(layer) }
        }

        /// The package's own switches, and the app's labels, crossing and letters that go with three of them.
        /// The style already opens each of its layers as its switch does, so an untouched map needs nothing.
        private func syncOverlays(_ map: MLNMapView, _ model: AppModel) {
            let overlays = model.mapOverlays
            let tractorSlopes = parent.showSlopes && model.mapHasTractorSlopes
            let stamp = "\(model.mapPackage?.folder.path ?? "")|\(parent.overlayChoices)|\(parent.showPotential)|\(tractorSlopes)"
            guard stamp != lastOverlays, let style = map.style else { return }
            lastOverlays = stamp
            let choices = OverlayChoices(stored: parent.overlayChoices)
            var visible = choices.visibility(overlays, tractorSlopes: tractorSlopes)
            for overlay in overlays { for id in MapPlans.extras[overlay.key] ?? [] { visible[id] = choices.isOn(overlay) } }
            // The study's brook crossing is a place to go and look, so it also comes with potential trails.
            visible[MapPlans.crossing] = (visible[MapPlans.crossing] ?? false) || parent.showPotential
            for (id, shown) in visible { style.layer(withIdentifier: id)?.isVisible = shown }
        }

        /// Place names and distances are the app's own views, so their switches act when labels are placed, as on the hosted map.
        private func showsLabel(_ kind: String) -> Bool { kind == "distance" ? parent.showDistances : parent.showPlaceNames }

        private func syncTaskSpot(_ map: MLNMapView, _ model: AppModel) {
            guard lastTaskSpot != .some(model.taskSpot), let source = map.style?.source(withIdentifier: "app-task-spot") as? MLNShapeSource else { return }
            lastTaskSpot = .some(model.taskSpot)
            guard let spot = model.taskSpot else { source.shape = nil; return }
            let feature = MLNPointFeature()
            feature.coordinate = CLLocationCoordinate2D(latitude: spot.coordinate.latitude, longitude: spot.coordinate.longitude)
            source.shape = feature
        }

        private func zoneLabel(_ text: String) -> UIImage {
            let font = UIFont.systemFont(ofSize: 13, weight: .semibold)
            let measured = (text as NSString).size(withAttributes: [.font: font])
            let size = CGSize(width: ceil(measured.width) + 8, height: ceil(measured.height) + 4)
            return UIGraphicsImageRenderer(size: size).image { _ in
                let origin = CGPoint(x: 4, y: 2)
                (text as NSString).draw(at: origin, withAttributes: [.font: font, .strokeColor: color("paper"), .strokeWidth: 8])
                (text as NSString).draw(at: origin, withAttributes: [.font: font, .foregroundColor: color("ink")])
            }
        }

        private func syncZones(_ map: MLNMapView, _ model: AppModel) {
            guard let style = map.style else { return }
            style.layer(withIdentifier: "app-zones")?.isVisible = parent.showZones
            style.layer(withIdentifier: "app-zone-names")?.isVisible = parent.showZones
            guard lastZones != model.placesGeneration, let lines = style.source(withIdentifier: "app-zones") as? MLNShapeSource,
                  let names = style.source(withIdentifier: "app-zone-names") as? MLNShapeSource else { return }
            lastZones = model.placesGeneration
            lines.shape = MLNShapeCollectionFeature(shapes: model.zones.map { zone in
                var points = zone.outline.map { CLLocationCoordinate2D(latitude: $0.latitude, longitude: $0.longitude) }
                return MLNPolylineFeature(coordinates: &points, count: UInt(points.count))
            })
            names.shape = MLNShapeCollectionFeature(shapes: model.zones.enumerated().map { index, zone in
                let icon = "zone-label-\(index)"
                style.setImage(zoneLabel(zone.name), forName: icon)
                let feature = MLNPointFeature()
                feature.coordinate = CLLocationCoordinate2D(latitude: zone.labelPoint.latitude, longitude: zone.labelPoint.longitude)
                feature.attributes = ["icon": icon]
                return feature
            })
        }

        private func syncSelectedTrail(_ map: MLNMapView, _ model: AppModel) {
            guard lastSelectedTrail != .some(model.selectedTrail), let source = map.style?.source(withIdentifier: "app-selected-trail") as? MLNShapeSource else { return }
            lastSelectedTrail = .some(model.selectedTrail)
            guard let trail = model.displayedTrail else { source.shape = nil; return }
            var points = trail.line.map { CLLocationCoordinate2D(latitude: $0.latitude, longitude: $0.longitude) }
            source.shape = MLNPolylineFeature(coordinates: &points, count: UInt(points.count))
        }

        private func syncRoute(_ map: MLNMapView, _ model: AppModel) {
            let route = model.displayedRoute
            let stamp = route.map { "\($0.id)|\(model.placesGeneration)" } ?? ""
            guard stamp != lastRoute, let source = map.style?.source(withIdentifier: "app-route") as? MLNShapeSource else { return }
            lastRoute = stamp
            let lines = (route?.segments ?? []).map { $0.geometry.coordinates.filter { $0.count >= 2 }.map { CLLocationCoordinate2D(latitude: $0[1], longitude: $0[0]) } }.filter { $0.count > 1 }
            source.shape = MLNShapeCollectionFeature(shapes: lines.map { line in
                var points = line
                return MLNPolylineFeature(coordinates: &points, count: UInt(points.count))
            })
            guard let route, route.id != lastFitRoute, model.state.active == nil else {
                if route == nil { lastFitRoute = "" }
                return
            }
            lastFitRoute = route.id
            var points = lines.flatMap { $0 }
            guard points.count > 1 else { return }
            map.userTrackingMode = .none
            map.setVisibleCoordinates(&points, count: UInt(points.count), edgePadding: UIEdgeInsets(top: topInset + 16, left: 32, bottom: bottomInset(map) + 32, right: 32), animated: !UIAccessibility.isReduceMotionEnabled)
        }

        // MARK: Native state

        func sync() {
            guard styleReady, let map else { return }
            let model = parent.model
            // The style hides them, so each freshly loaded style needs this again. A map from before them has no such layer.
            map.style?.layer(withIdentifier: "potential")?.isVisible = parent.showPotential
            map.style?.layer(withIdentifier: "app-tractor-slope")?.isVisible = parent.showSlopes
            syncOverlays(map, model)
            let labelSwitches = "\(parent.showPlaceNames)|\(parent.showDistances)"
            if labelSwitches != lastLabelSwitches {
                let first = lastLabelSwitches.isEmpty
                lastLabelSwitches = labelSwitches
                if !first { updateLabels(map, animated: true) }
            }
            if !map.showsUserLocation && model.gps.authorized {
                map.showsUserLocation = true
                map.showsUserHeadingIndicator = true
            }
            if model.fitToken != lastFitToken {
                lastFitToken = model.fitToken
                map.userTrackingMode = .none
                didFit = false
            }
            fitIfReady(map)
            syncCameraLimits(map, model)
            syncTrack(map, model)
            syncZones(map, model)
            syncRoute(map, model)
            syncSelectedTrail(map, model)
            syncTaskSpot(map, model)
            syncPins(map, model)
            sizePins(map)
            syncFocus(map, model)
            followSidebar(map)
            // SwiftUI sizes the map after this update, so its new size is read once layout has run.
            DispatchQueue.main.async { [weak self] in self?.followSize() }
        }

        /// The iPad's card growing to its full height or shrinking slides the map with it: what was centered in the open part stays centered.
        private func followSidebar(_ map: MLNMapView) {
            guard map.contentInset.left != parent.leadingClear else { return }
            // Still showing the whole property: fit it again beside the card, rather than slide it half off.
            let overview = didFit && map.userTrackingMode == .none && overviewZoom.map { abs(map.zoomLevel - $0) < 0.05 } == true
            map.setContentInset(leadingInset(map),
                                animated: didFit && !overview && !UIAccessibility.isReduceMotionEnabled, completionHandler: nil)
            if overview { didFit = false; fitIfReady(map) }
        }

        /// The map's insets with only the leading one changed to the card's, so any others MapLibre keeps are untouched.
        private func leadingInset(_ map: MLNMapView) -> UIEdgeInsets {
            var inset = map.contentInset
            inset.left = parent.leadingClear
            return inset
        }

        /// A rotation or window resize fits the land again, unless the map is following you.
        private func followSize() {
            guard let map, map.bounds.width > 0 else { return }
            let size = map.bounds.size
            defer { laidOutSize = size }
            guard didFit, laidOutSize != .zero, size != laidOutSize, map.userTrackingMode == .none else { return }
            didFit = false
            fitIfReady(map)
        }

        private func fitIfReady(_ map: MLNMapView) {
            guard !didFit, parent.panelTop > 0, parent.topClear > 0, let box = layout?.fit, map.bounds.height > 0 else { return }
            didFit = true
            if map.contentInset.left != parent.leadingClear { map.contentInset = leadingInset(map) }
            let bounds = MLNCoordinateBounds(sw: CLLocationCoordinate2D(latitude: box[1], longitude: box[0]),
                                             ne: CLLocationCoordinate2D(latitude: box[3], longitude: box[2]))
            map.setVisibleCoordinateBounds(bounds, edgePadding: UIEdgeInsets(top: topInset, left: 12, bottom: bottomInset(map) + 4, right: 12), animated: false, completionHandler: nil)
            overviewZoom = map.zoomLevel
            updateLabels(map, animated: false)
        }

        /// Terrain ends at the bundled crop, so zooming and panning stop where the screen would run past it.
        /// The whole property always fits. A location or saved hike beyond the terrain lifts the limits while in use.
        private func syncCameraLimits(_ map: MLNMapView, _ model: AppModel) {
            guard let box = layout?.terrain, box.count == 4, let overviewZoom else { return }
            let terrain = MLNCoordinateBounds(sw: CLLocationCoordinate2D(latitude: box[1], longitude: box[0]),
                                              ne: CLLocationCoordinate2D(latitude: box[3], longitude: box[2]))
            let outside = { (latitude: Double, longitude: Double) in
                !MLNCoordinateInCoordinateBounds(CLLocationCoordinate2D(latitude: latitude, longitude: longitude), terrain)
            }
            let hike = model.displayedHike
            let stamp = "\(hike?.id.uuidString ?? "")|\(hike?.pointCount ?? 0)"
            if stamp != lastLimitStamp {
                lastLimitStamp = stamp
                hikeOutsideTerrain = hike?.segments.contains { $0.contains { outside($0.coordinate.latitude, $0.coordinate.longitude) } } ?? false
            }
            let focusOutside = model.focusCoordinate.map { outside($0.latitude, $0.longitude) } ?? false
            let followedOutside = model.followingLocation && map.userLocation.map { outside($0.coordinate.latitude, $0.coordinate.longitude) } ?? false
            let limited = !(hikeOutsideTerrain || focusOutside || followedOutside)
            guard limited != cameraLimited else { return }
            cameraLimited = limited
            if limited {
                map.minimumZoomLevel = min(overviewZoom, MapLimits.coverZoom(terrain: box, size: map.bounds.size))
                map.maximumScreenBounds = terrain
            } else {
                map.minimumZoomLevel = 10
                map.maximumScreenBounds = MLNCoordinateBounds(sw: CLLocationCoordinate2D(latitude: -85, longitude: -180),
                                                              ne: CLLocationCoordinate2D(latitude: 85, longitude: 180))
            }
        }

        /// Below the readings and buttons at the top, and on the sample below its label too.
        private var topInset: CGFloat { max(64, parent.topClear + 8) }

        private func bottomInset(_ map: MLNMapView) -> CGFloat {
            max(0, map.bounds.height - parent.panelTop)
        }

        private func showScale(_ map: MLNMapView) {
            scale.update(metersPerPoint: map.metersPerPoint(atLatitude: map.centerCoordinate.latitude),
                         bottomLeft: CGPoint(x: 20, y: map.bounds.height - bottomInset(map) - 8))
        }

        private func syncTrack(_ map: MLNMapView, _ model: AppModel) {
            let hike = model.displayedHike
            let stamp = "\(hike?.id.uuidString ?? "")|\(hike?.pointCount ?? 0)"
            guard stamp != lastTrackStamp, let source = map.style?.source(withIdentifier: "track") as? MLNShapeSource else { return }
            lastTrackStamp = stamp
            // Gaps stay separate lines: never join an unobserved section.
            let lines: [MLNPolylineFeature] = (hike?.segments ?? []).filter { $0.count > 1 }.map { segment in
                var points = segment.map { CLLocationCoordinate2D(latitude: $0.coordinate.latitude, longitude: $0.coordinate.longitude) }
                return MLNPolylineFeature(coordinates: &points, count: UInt(points.count))
            }
            source.shape = MLNShapeCollectionFeature(shapes: lines)
            let saved = model.state.active == nil && model.selectedHike != nil
            if saved, let hike, hike.id.uuidString != lastFitTrack, hike.pointCount > 1 {
                lastFitTrack = hike.id.uuidString
                var points = hike.segments.flatMap { $0 }.map { CLLocationCoordinate2D(latitude: $0.coordinate.latitude, longitude: $0.coordinate.longitude) }
                map.userTrackingMode = .none
                map.setVisibleCoordinates(&points, count: UInt(points.count), edgePadding: UIEdgeInsets(top: topInset + 16, left: 32, bottom: bottomInset(map) + 32, right: 32), animated: !UIAccessibility.isReduceMotionEnabled)
            } else if !saved { lastFitTrack = "" }
        }

        private func syncPins(_ map: MLNMapView, _ model: AppModel) {
            let stamp = model.state.waypoints.map { $0.id.uuidString + $0.name }.joined()
            guard stamp != lastPinsStamp, let source = map.style?.source(withIdentifier: "pins") as? MLNShapeSource else { return }
            lastPinsStamp = stamp
            source.shape = MLNShapeCollectionFeature(shapes: model.state.waypoints.map { pin in
                let feature = MLNPointFeature()
                feature.coordinate = CLLocationCoordinate2D(latitude: pin.coordinate.latitude, longitude: pin.coordinate.longitude)
                feature.attributes = ["waypoint": pin.id.uuidString]
                return feature
            })
        }

        /// Waypoints wait for a little zoom, as names do, Dan's request on November 10: at the fitted view their dots were too big
        /// for the rest of the map. They fade in small where names start and grow to the package's full size over the next
        /// level and a quarter. Below that the layer isn't drawn, so a pin can't be tapped there either.
        private func sizePins(_ map: MLNMapView) {
            guard let overviewZoom, pinsSizedFor != overviewZoom,
                  let pins = map.style?.layer(withIdentifier: "pins") as? MLNCircleStyleLayer else { return }
            pinsSizedFor = overviewZoom
            let start = overviewZoom + (layout?.labelStyle.overviewMargin ?? 0.35)
            pins.minimumZoomLevel = Float(start)
            pins.circleRadius = Self.zoomRamp([(start, 3), (start + 1.25, 5)])
            pins.circleStrokeWidth = Self.zoomRamp([(start, 1.25), (start + 1.25, 2)])
            let fade = Self.zoomRamp([(start, 0), (start + 0.3, 1)])
            pins.circleOpacity = fade
            pins.circleStrokeOpacity = fade
        }

        /// A style-spec `interpolate` on zoom, linear between the given zoom and value pairs.
        private static func zoomRamp(_ stops: [(zoom: Double, value: Double)]) -> NSExpression {
            var json: [Any] = ["interpolate", ["linear"], ["zoom"]]
            for stop in stops { json.append(stop.zoom); json.append(stop.value) }
            return NSExpression(mglJSONObject: json)
        }

        private func syncFocus(_ map: MLNMapView, _ model: AppModel) {
            guard model.focusToken != lastFocus else { return }
            lastFocus = model.focusToken
            map.userTrackingMode = .none
            guard let focus = model.focusCoordinate else { return }
            let target = CLLocationCoordinate2D(latitude: focus.latitude, longitude: focus.longitude)
            let follow = model.focusFollowsLocation
            // Entering MapLibre's follow mode cancels an in-flight camera change.
            map.setCenter(target, zoomLevel: max(17, map.zoomLevel), animated: !follow && !UIAccessibility.isReduceMotionEnabled)
            if follow { map.setUserTrackingMode(.follow, animated: false, completionHandler: nil) }
        }

        func mapView(_ map: MLNMapView, didChange mode: MLNUserTrackingMode, animated: Bool) {
            // MapLibre cancels tracking when the user pans. Read its current mode after the view update.
            Task { @MainActor [weak self, weak map] in
                guard let self, let map else { return }
                let following = map.userTrackingMode != .none
                if parent.model.followingLocation != following { parent.model.followingLocation = following }
            }
        }

        // MARK: Gestures

        @objc func tapped(_ gesture: UITapGestureRecognizer) {
            guard let map else { return }
            let point = gesture.location(in: map)
            let box = CGRect(x: point.x - 22, y: point.y - 22, width: 44, height: 44)
            if let pin = map.visibleFeatures(in: box, styleLayerIdentifiers: ["pins"]).first,
               let id = (pin.attribute(forKey: "waypoint") as? String).flatMap(UUID.init(uuidString:)) {
                parent.openWaypoint(id)
                return
            }
            let model = parent.model
            // A brook crossing or a stand's letter opens its card, ahead of any trail under it.
            if let marked = map.visibleFeatures(in: box, styleLayerIdentifiers: [MapPlans.crossing, MapPlans.stands]).first,
               let id = marked.attribute(forKey: "note") as? String, let note = model.mapNotes[id] {
                model.selectedTrail = nil
                model.mapNote = note
                return
            }
            if model.mapNote != nil { model.mapNote = nil }
            let touched = Set(map.visibleFeatures(in: box, styleLayerIdentifiers: ["trail", "trail-link", "potential"]).compactMap { $0.attribute(forKey: "id") as? String })
            guard let trail = nearestTrail(to: point, among: touched, on: map, model: model) else {
                // Tapping open map puts the trail down. With Tractor Slopes on it checks the ground there, or with a canopy switch
                // on, says how tall the trees are: Tractor Slopes' card answers first, so the two never open together.
                if model.selectedTrail != nil { model.selectedTrail = nil }
                let at = map.convert(point, toCoordinateFrom: map)
                let spot = Coordinate(latitude: at.latitude, longitude: at.longitude)
                if parent.showSlopes && model.mapHasTractorSlopes {
                    model.slopeTarget = .spot(spot)
                } else if OverlayChoices(stored: parent.overlayChoices).showsCanopy(in: model.mapOverlays) && model.mapHasCanopyHeights {
                    model.canopySpot = spot
                }
                return
            }
            model.selectedTrail = trail.id
            keepClearOfCard(point, on: map, model: model)
        }

        /// The closest line to the finger, since the touch area overlaps several trails at a junction.
        private func nearestTrail(to point: CGPoint, among ids: Set<String>, on map: MLNMapView, model: AppModel) -> MapTrail? {
            guard !ids.isEmpty else { return nil }
            func distance(_ trail: MapTrail) -> CGFloat {
                let screen = trail.line.map { map.convert(CLLocationCoordinate2D(latitude: $0.latitude, longitude: $0.longitude), toPointTo: map) }
                return zip(screen, screen.dropFirst()).map { a, b -> CGFloat in
                    let dx = b.x - a.x, dy = b.y - a.y, span = dx * dx + dy * dy
                    let along = span > 0 ? min(1, max(0, ((point.x - a.x) * dx + (point.y - a.y) * dy) / span)) : 0
                    return hypot(point.x - (a.x + along * dx), point.y - (a.y + along * dy))
                }.min() ?? .infinity
            }
            return model.trailCatalog.trails.filter { ids.contains($0.id) }.min { distance($0) < distance($1) }
        }

        /// The card opens above the bottom row, so a trail tapped low on the screen moves up out from under it.
        private func keepClearOfCard(_ point: CGPoint, on map: MLNMapView, model: AppModel) {
            let limit = parent.panelTop - 96
            guard !model.followingLocation, point.y > limit else { return }
            let center = CGPoint(x: map.bounds.midX, y: map.bounds.midY + point.y - limit)
            map.setCenter(map.convert(center, toCoordinateFrom: map), animated: !UIAccessibility.isReduceMotionEnabled)
        }

        nonisolated func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

        // MARK: Labels

        func mapView(_ map: MLNMapView, viewFor annotation: MLNAnnotation) -> MLNAnnotationView? {
            guard let annotation = annotation as? LabelAnnotation else { return nil }
            if let view = annotation.labelView { return view }
            let view = LabelView(annotation: annotation)
            annotation.labelView = view
            view.style(ink: ink(annotation.kind), halo: color("paper"), leader: color("leader"))
            if let style = layout?.labelStyle, let placement = placements[annotation.id] {
                view.apply(placement, textSize: style.size, duration: 0)
            } else { view.hide(duration: 0) }
            return view
        }

        func mapView(_ map: MLNMapView, annotationCanShowCallout annotation: MLNAnnotation) -> Bool { false }

        private func refreshLabelColors() {
            for annotation in labels.values {
                annotation.labelView?.style(ink: ink(annotation.kind), halo: color("paper"), leader: color("leader"))
            }
        }

        /// A label's color: neighbors' fields and parcels share one, as on the hosted map.
        private func ink(_ kind: String) -> UIColor {
            kind == "neighbor_field" || kind == MapLayout.neighborKind ? color("neighbor_label") : kind == "distance" ? color("distance") : color("ink")
        }

        func mapView(_ map: MLNMapView, regionIsChangingWith reason: MLNCameraChangeReason) {
            if lastZoomForScale != map.zoomLevel { lastZoomForScale = map.zoomLevel; showScale(map) }
        }

        func mapView(_ map: MLNMapView, regionDidChangeAnimated animated: Bool) {
            updateLabels(map, animated: true)
            scale.fadeOutSoon()
            noteWhetherAway(map)
        }

        /// Far from the sample there's nothing drawn, so the app offers a way back.
        private func noteWhetherAway(_ map: MLNMapView) {
            guard parent.model.usingSample, let box = layout?.terrain, box.count == 4 else { return }
            let center = map.centerCoordinate
            let away = center.longitude < box[0] || center.latitude < box[1] || center.longitude > box[2] || center.latitude > box[3]
            if parent.model.mapAway != away { parent.model.mapAway = away }
        }

        private var lastZoomForScale = -1.0

        private func worldSize(_ map: MLNMapView) -> CGFloat? {
            let center = map.centerCoordinate
            let metersPerPoint = map.metersPerPoint(atLatitude: center.latitude)
            guard metersPerPoint > 0 else { return nil }
            return CGFloat(40_075_016.686 * cos(center.latitude * .pi / 180) / metersPerPoint)
        }

        private func updateLabels(_ map: MLNMapView, animated: Bool) {
            guard let planner, let style = layout?.labelStyle, let overviewZoom, let world = worldSize(map) else { return }
            let zoom = map.zoomLevel
            let unit = LabelPlanner.unit([map.centerCoordinate.longitude, map.centerCoordinate.latitude])
            let center = CGPoint(x: unit.x * world, y: unit.y * world), size = map.bounds.size
            // The screen, less the top and the bottom row with the buttons above it.
            let top = topInset - 4
            let visible = CGRect(x: center.x - size.width / 2 + 4, y: center.y - size.height / 2 + top,
                                 width: size.width - 8, height: max(0, size.height - top - bottomInset(map) - 4))
            // Every control sits above the top inset or below the bottom one, so nothing else needs avoiding.
            let plan = planner.plan(zoom: zoom, overviewZoom: overviewZoom, worldSize: world, visible: visible, controls: [])
            let next = Dictionary(uniqueKeysWithValues: plan.map { ($0.id, $0) })
            let duration = animated && !UIAccessibility.isReduceMotionEnabled ? style.fadeDurationMs / 1000 : 0
            for (id, annotation) in labels {
                guard let view = annotation.labelView else { continue }
                if let placement = next[id], showsLabel(annotation.kind) {
                    view.apply(placement, textSize: style.size, duration: duration)
                } else { view.hide(duration: duration) }
            }
            placements = next
        }
    }
}

/// The 3D view starts from this map's camera and hands its own back (Land3DView).
extension OfflineMap.Coordinator: FlatMapCamera {
    var flatCamera: (center: Coordinate, metersPerPoint: Double)? {
        guard let map, fitted, map.bounds.height > 0 else { return nil }
        let center = map.centerCoordinate
        return (Coordinate(latitude: center.latitude, longitude: center.longitude), map.metersPerPoint(atLatitude: center.latitude))
    }

    func setFlatCamera(center: Coordinate, metersPerPoint: Double) {
        guard let map, metersPerPoint > 0 else { return }
        // MapLibre's world is 512 points across at zoom 0.
        let zoom = log2(40_075_016.686 * cos(center.latitude * .pi / 180) / (512 * metersPerPoint))
        map.userTrackingMode = .none
        map.setCenter(CLLocationCoordinate2D(latitude: center.latitude, longitude: center.longitude), zoomLevel: zoom, animated: false)
    }
}

/// A small scale bar shown only while zooming, as in Apple Maps.
final class ScaleBar: UIView {
    private let label = UILabel()
    private let bar = UIView()
    private var fade: DispatchWorkItem?
    private static let feet: [Double] = [50, 100, 200, 300, 500, 1000, 2000, 2640, 5280]
    private static let maxWidth: CGFloat = 56

    init() {
        super.init(frame: .zero)
        isUserInteractionEnabled = false
        alpha = 0
        label.font = .systemFont(ofSize: 11, weight: .medium)
        label.textColor = .label
        label.layer.shadowColor = UIColor.systemBackground.cgColor
        label.layer.shadowOpacity = 1
        label.layer.shadowOffset = .zero
        label.layer.shadowRadius = 1.5
        bar.backgroundColor = .label
        addSubview(label)
        addSubview(bar)
    }
    required init?(coder: NSCoder) { fatalError("Not used") }

    func update(metersPerPoint: Double, bottomLeft: CGPoint) {
        guard metersPerPoint > 0 else { return }
        let pointsPerFoot = 0.3048 / metersPerPoint
        let feet = Self.feet.last { CGFloat($0 * pointsPerFoot) <= Self.maxWidth } ?? Self.feet[0]
        label.text = feet >= 5280 ? "1 mi" : feet == 2640 ? "½ mi" : "\(Int(feet)) ft"
        label.sizeToFit()
        let width = CGFloat(feet * pointsPerFoot)
        bar.frame = CGRect(x: 0, y: label.bounds.height + 1, width: width, height: 1)
        frame = CGRect(x: bottomLeft.x, y: bottomLeft.y - label.bounds.height - 2, width: max(width, label.bounds.width), height: label.bounds.height + 2)
        fade?.cancel()
        if alpha < 1 { UIView.animate(withDuration: 0.15) { self.alpha = 1 } }
    }

    func fadeOutSoon() {
        fade?.cancel()
        let work = DispatchWorkItem { [weak self] in UIView.animate(withDuration: 0.3) { self?.alpha = 0 } }
        fade = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5, execute: work)
    }
}

final class LabelAnnotation: MLNPointAnnotation {
    let id: String, text: String, kind: String
    weak var labelView: LabelView?
    private var retainedView: LabelView?
    init(id: String, text: String, kind: String) {
        self.id = id; self.text = text; self.kind = kind
        super.init()
    }
    required init?(coder: NSCoder) { fatalError("Not used") }
    func retain(_ view: LabelView) { retainedView = view; labelView = view }
}

/// A name in SF at a fixed screen offset from its feature, so it holds still during a pinch.
final class LabelView: MLNAnnotationView {
    private let label = UILabel()
    private let line = CAShapeLayer()
    private let content = UIView()
    private var placement: LabelPlanner.Placement?
    private var shown = false
    private var currentSize: CGFloat = 0

    init(annotation: LabelAnnotation) {
        super.init(reuseIdentifier: nil)
        self.annotation = annotation
        annotation.retain(self)
        isUserInteractionEnabled = false
        frame = CGRect(x: 0, y: 0, width: 1, height: 1)
        clipsToBounds = false
        line.fillColor = nil
        line.lineWidth = 0.6
        line.opacity = 0.65
        content.frame = bounds
        content.clipsToBounds = false
        addSubview(content)
        content.layer.addSublayer(line)
        // Line breaks come only from the name's own text; a label never wraps to fit.
        label.numberOfLines = annotation.text.split(separator: "\n").count
        label.lineBreakMode = .byClipping
        label.textAlignment = .center
        label.text = annotation.text
        label.font = .systemFont(ofSize: 11, weight: .medium)
        label.layer.shadowOpacity = 1
        label.layer.shadowOffset = .zero
        label.layer.shadowRadius = 1.5
        content.addSubview(label)
        sizeLabelToText()
    }
    required init?(coder: NSCoder) { fatalError("Not used") }

    /// sizeToFit wraps within the label's existing width, so larger text would break mid-word.
    private func sizeLabelToText() {
        let measured = ((label.text ?? "") as NSString).size(withAttributes: [.font: label.font as Any])
        label.bounds = CGRect(x: 0, y: 0, width: ceil(measured.width) + 2, height: ceil(measured.height) + 1)
    }

    /// For tests: the text's box, and the box it needs to avoid wrapping.
    var labelSizes: (actual: CGSize, needed: CGSize) {
        (label.bounds.size, ((label.text ?? "") as NSString).size(withAttributes: [.font: label.font as Any]))
    }

    func style(ink: UIColor, halo: UIColor, leader: UIColor) {
        label.textColor = ink
        label.layer.shadowColor = halo.cgColor
        line.strokeColor = leader.cgColor
    }

    func apply(_ placement: LabelPlanner.Placement, textSize: CGFloat, duration: TimeInterval) {
        if textSize != currentSize {
            currentSize = textSize
            label.font = .systemFont(ofSize: textSize, weight: .medium)
            sizeLabelToText()
        }
        guard !shown || self.placement != placement else { return }
        let wasShown = shown
        self.placement = placement
        shown = true
        let center = CGPoint(x: placement.offset.dx, y: placement.offset.dy)
        if !wasShown { label.center = center }
        setLine(placement.leaderEnd)
        UIView.animate(withDuration: duration, delay: 0, options: [.beginFromCurrentState, .curveEaseInOut]) {
            self.content.alpha = 1
            self.label.center = center
        }
    }

    private func setLine(_ end: CGVector?) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        if let end {
            let path = UIBezierPath()
            let length = hypot(end.dx, end.dy)
            let start = min(8 / max(1, length), 1)
            path.move(to: CGPoint(x: start * end.dx, y: start * end.dy))
            path.addLine(to: CGPoint(x: end.dx, y: end.dy))
            line.path = path.cgPath
        } else { line.path = nil }
        CATransaction.commit()
    }

    func hide(duration: TimeInterval) {
        guard shown || content.alpha != 0 else { return }
        shown = false
        UIView.animate(withDuration: duration, delay: 0, options: [.beginFromCurrentState, .curveEaseInOut]) {
            self.content.alpha = 0
        }
    }
}

extension UIColor {
    convenience init(hex: String) {
        let value = UInt32(hex.dropFirst(), radix: 16) ?? 0
        self.init(red: CGFloat(value >> 16 & 255) / 255, green: CGFloat(value >> 8 & 255) / 255, blue: CGFloat(value & 255) / 255, alpha: 1)
    }
}
