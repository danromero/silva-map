import SwiftUI
import MetalKit
import MapLibre
import simd

/// The flat map's camera, handed to the 3D view as 3D turns on and taken back as it turns off, so the place stays put.
@MainActor protocol FlatMapCamera: AnyObject {
    /// The middle of the map's uncovered part and its scale; nil until the map has fitted.
    var flatCamera: (center: Coordinate, metersPerPoint: Double)? { get }
    func setFlatCamera(center: Coordinate, metersPerPoint: Double)
}

enum Land3DSettings {
    /// Whether the map was left in 3D, kept between launches as the hosted map keeps it.
    static let on = "map3D"
}

/// The land in 3D: a Metal view of the package's ground with the flat map draped on it, the trees and the buildings, the
/// hosted map's 3D view drawn natively and from the phone's own files, so it works with no signal (plans/native-3d-plan.md).
/// Shown over the flat map while 3D is on.
struct Land3DView: UIViewRepresentable {
    @ObservedObject var model: AppModel
    /// The iPad's sidebar, from the screen's leading edge: the view's middle is the middle of what it leaves uncovered.
    var leadingClear: CGFloat = 0
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage(MapSettings.showPotentialTrails) private var showPotential = false
    @AppStorage(MapSettings.showTractorSlopes) private var showSlopes = false
    @AppStorage(MapSettings.overlayChoices) private var overlayChoices = ""
    @AppStorage(MapSettings.showPlaceNames) private var showPlaceNames = true
    @AppStorage(MapSettings.showZones) private var showZones = false

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> Canvas {
        let canvas = Canvas()
        context.coordinator.attach(canvas)
        return canvas
    }

    func updateUIView(_ canvas: Canvas, context: Context) {
        context.coordinator.parent = self
        context.coordinator.sync()
    }

    static func dismantleUIView(_ canvas: Canvas, coordinator: Coordinator) { coordinator.stop() }

    /// Holds the Metal view, and says when it has a size.
    final class Canvas: UIView {
        var laidOut: (() -> Void)?
        override func layoutSubviews() {
            super.layoutSubviews()
            laidOut?()
        }
    }

    /// The land a map package holds, read once when the view is made.
    struct Scene {
        var package: MapPackage
        var grid: HeightGrid
        var frame: Land3DFrame
        var index: TreesIndex?
        /// The ground's box in the local frame.
        var box: (west: Double, south: Double, east: Double, north: Double)

        init?(package: MapPackage) {
            guard let grid = HeightGrid(package: package) else { return nil }
            let index = Land3D.index(in: package), info = grid.info
            let frame = index?.frame ?? Land3DFrame(originLongitude: (info.west + info.east) / 2, latitude: (info.south + info.north) / 2)
            let a = frame.localOf(longitude: info.west, latitude: info.south), b = frame.localOf(longitude: info.east, latitude: info.north)
            (self.package, self.grid, self.frame, self.index) = (package, grid, frame, index)
            box = (min(a.0, b.0), min(a.1, b.1), max(a.0, b.0), max(a.1, b.1))
        }

        func ground(_ east: Double, _ north: Double) -> Double { grid.drawnHeight(frame, east: east, north: north) }

        func local(_ coordinate: Coordinate) -> SIMD3<Double> {
            let (east, north) = frame.localOf(longitude: coordinate.longitude, latitude: coordinate.latitude)
            return SIMD3(east, north, ground(east, north))
        }

        func coordinate(_ point: SIMD3<Double>) -> Coordinate {
            let (longitude, latitude) = frame.lngLat(east: point.x, north: point.y)
            return Coordinate(latitude: latitude, longitude: longitude)
        }
    }

    @MainActor final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        var parent: Land3DView
        private weak var canvas: Canvas?
        private var metal: MTKView?
        private var renderer: Land3DRenderer?
        private var scene: Scene?
        private let snapshots = Land3DSnapshotter()
        private var link: CADisplayLink?
        private var entered = false, leaving = false, stopped = false
        /// The ground's mesh is on the GPU. Until it and its first photograph are, the flat map shows through.
        private var groundReady = false

        private var camera = Land3DCamera(target: .zero, distance: 1000) {
            didSet {
                guard camera != oldValue else { return }
                renderer?.camera = camera
                redraw()
                placeCards(resting: false)
                settleSoon()
            }
        }
        private struct Flight { var from, to: Land3DCamera; var started: CFTimeInterval; var duration: Double; var done: (() -> Void)? }
        private var flight: Flight?
        /// A flick's speed in meters a second, east and north, as it coasts to a stop.
        private var coast: SIMD2<Double>?
        private var lastTick: CFTimeInterval = 0

        private var lookKey = ""
        private var groundStyle: URL?
        private var sceneryImages: [String: UIImage] = [:]
        private var farZoom = 0.0
        /// Where and at what zoom each sharper photograph was last taken, and of which look.
        private var sharper: [Land3DRenderer.Look: (center: SIMD3<Double>, zoom: Double, key: String)] = [:]
        private var settle: DispatchWorkItem?
        private var lastFocus = 0
        private var lastNorth = 0
        private var lastInset: CGFloat = -1
        /// The leading inset as drawn now, which slides to the card's edge over a moment rather than jumping.
        private var inset: CGFloat = 0 {
            didSet {
                guard inset != oldValue else { return }
                renderer?.leadingInset = inset
                redraw()
                placeCards(resting: false)
            }
        }
        private var insetFlight: (from: CGFloat, to: CGFloat, started: CFTimeInterval)?
        private var growthStarted: CFTimeInterval?
        private var lastDark: Bool?
        private var cards: Land3DCards?
        /// The map's colors by theme and name, from its layout.
        private var palette: [String: [String: String]] = [:]
        /// The trails a tap can choose, in the local frame.
        private var trails: [(id: String, potential: Bool, line: [SIMD2<Double>])] = []
        private var statsLabel: UILabel?
        private var statsTimer: Timer?

        init(_ parent: Land3DView) {
            self.parent = parent
            lastFocus = parent.model.focusToken
            lastNorth = parent.model.northToken
        }

        // MARK: Setting up

        func attach(_ canvas: Canvas) {
            self.canvas = canvas
            canvas.backgroundColor = .clear
            guard let device = MTLCreateSystemDefaultDevice(), let renderer = Land3DRenderer(device: device),
                  let package = parent.model.mapPackage, let scene = Scene(package: package) else {
                let model = parent.model
                DispatchQueue.main.async {
                    model.notice = "3D couldn't start on this device."
                    model.threeD = false
                    model.threeDShown = false
                }
                return
            }
            self.renderer = renderer
            self.scene = scene
            let metal = MTKView(frame: canvas.bounds, device: device)
            metal.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            metal.colorPixelFormat = Land3DRenderer.colorFormat
            metal.depthStencilPixelFormat = Land3DRenderer.depthFormat
            metal.sampleCount = Land3DRenderer.samples
            metal.clearDepth = 0
            metal.preferredFramesPerSecond = UIScreen.main.maximumFramesPerSecond
            // Drawn only when something moves, so a still view costs the battery nothing.
            metal.isPaused = true
            metal.enableSetNeedsDisplay = true
            metal.delegate = renderer
            metal.isOpaque = true
            // Hidden until there's ground to show, so turning 3D on never flashes an empty sky over the map.
            metal.alpha = 0
            canvas.addSubview(metal)
            self.metal = metal
            let cards = Land3DCards(host: canvas)
            self.cards = cards
            if let url = package.url("layout.json"), let data = try? Data(contentsOf: url), let layout = try? JSONDecoder().decode(MapLayout.self, from: data) {
                palette = layout.colors
                cards.set(layout.places.filter { $0.anchor.count >= 2 }.map {
                    Land3DCards.Place(id: $0.id, name: $0.name.replacingOccurrences(of: "\n", with: " "), kind: $0.kind,
                                      world: scene.local(Coordinate(latitude: $0.anchor[1], longitude: $0.anchor[0])))
                })
            }
            trails = parent.model.trailCatalog.trails.map { trail in
                (trail.id, trail.isPotential, trail.line.map { point in
                    let (east, north) = scene.frame.localOf(longitude: point.longitude, latitude: point.latitude)
                    return SIMD2(east, north)
                })
            }
            addGestures(to: canvas)
            canvas.laidOut = { [weak self] in self?.enterIfReady() }
            // If the ground's photograph is slow or fails, the ground still comes up, in the map's paper color.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in self?.enterIfReady(waited: true) }
            #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("-SilvaLand3DStats") { showStats(on: canvas) }
            #endif
            load(scene)
        }

        /// The ground first, then the trees: each built off the main thread and drawn as it's ready.
        private func load(_ scene: Scene) {
            Task { [weak self] in
                let mesh = await Task.detached(priority: .userInitiated) { Land3DGround.mesh(grid: scene.grid, frame: scene.frame) }.value
                guard let self, !self.stopped else { return }
                self.renderer?.setGround(mesh)
                self.groundReady = true
                self.enterIfReady()
                self.redraw()
            }
            guard let index = scene.index else { return }
            let trails = parent.model.trailCatalog.trails.filter { !$0.isPotential }.map { $0.line.map { (longitude: $0.longitude, latitude: $0.latitude) } }
            Task { [weak self] in
                let built = await Task.detached(priority: .userInitiated) { () -> TreesBuilt? in
                    guard let files = Land3D.files(in: scene.package, index: index) else { return nil }
                    return Land3D.buildTrees(index: index, grid: scene.grid, files: files, trails: trails)
                }.value
                guard let self, !self.stopped else { return }
                guard let built else { self.parent.model.notice = "3D trees couldn't load. The 3D view works without them."; return }
                self.renderer?.setTrees(built)
                if self.animated {
                    self.renderer?.growth = 0
                    self.growthStarted = CACurrentMediaTime()
                    self.run()
                }
                // The ground was photographed with its flat trees; now it gives them up to the 3D ones.
                self.lookKey = ""
                self.sync()
                self.redraw()
            }
        }

        func stop() {
            stopped = true
            link?.invalidate()
            link = nil
            settle?.cancel()
            snapshots.cancelAll()
            statsTimer?.invalidate()
        }

        // MARK: Following the app

        func sync() {
            guard let renderer, let scene, !stopped else { return }
            let model = parent.model, dark = parent.colorScheme == .dark
            if lastInset != parent.leadingClear {
                // The card growing or shrinking slides the land with it, as it slides the flat map.
                let from = lastInset < 0 ? parent.leadingClear : inset
                lastInset = parent.leadingClear
                if entered, animated, from != parent.leadingClear {
                    insetFlight = (from, parent.leadingClear, CACurrentMediaTime())
                    run()
                } else {
                    insetFlight = nil
                    inset = parent.leadingClear
                }
            }
            // Your location moves and the Place Names switch flips without the camera moving.
            placeCards(resting: false)
            syncLook(renderer, scene, dark: dark)
            if !model.threeD, !leaving {
                // Switched off before it ever came up: nothing to settle.
                if entered { leave() } else { leaving = true; DispatchQueue.main.async { model.threeDShown = false } }
            }
            if model.focusToken != lastFocus {
                lastFocus = model.focusToken
                if entered, !leaving, let focus = model.focusCoordinate { fly(to: scene.local(focus), closeUp: true) }
            }
            if model.northToken != lastNorth {
                lastNorth = model.northToken
                if entered, !leaving {
                    var north = camera
                    north.heading = 0
                    fly(to: north, over: animated ? 0.4 : 0)
                }
            }
        }

        /// The ground's look follows the theme and the Layers switches: a change photographs the flat map again.
        private func syncLook(_ renderer: Land3DRenderer, _ scene: Scene, dark: Bool) {
            let model = parent.model, slopes = parent.showSlopes && model.mapHasTractorSlopes
            let key = "\(scene.package.folder.path)|\(dark)|\(parent.overlayChoices)|\(parent.showPotential)|\(slopes)|\(renderer.hasTrees)|\(drawnKey())"
            guard key != lookKey else { return }
            lookKey = key
            guard let source = scene.package.styleURL(dark: dark), let style = try? Data(contentsOf: source) else { return }
            var visible = OverlayChoices(stored: parent.overlayChoices).visibility(model.mapOverlays, tractorSlopes: slopes)
            visible["potential"] = parent.showPotential
            var washes: [Land3DGround.Wash] = []
            if slopes, let info = model.slopeGrid?.info, let url = scene.package.url("tractor_slope.png") {
                washes.append(Land3DGround.Wash(id: "app-tractor-slope", url: url, west: info.west, south: info.south, east: info.east, north: info.north, below: "boundary"))
            }
            guard let made = Land3DGround.groundStyle(style, visibility: visible, dark: dark, trees: renderer.hasTrees, washes: washes, drawn: drawnByTheApp(dark: dark),
                                                      boundary: scene.package.url("boundary.geojson").flatMap { try? Data(contentsOf: $0) }) else { return }
            let file = FileManager.default.temporaryDirectory.appendingPathComponent("land3d-\(scene.package.folder.lastPathComponent)-\(dark ? "dark" : "light").json")
            guard (try? made.write(to: file, options: .atomic)) != nil else { return }
            groundStyle = file
            if lastDark != dark {
                lastDark = dark
                let ink = UIColor(hex: palette[dark ? "dark" : "light"]?["ink"] ?? (dark ? "#e8e9d9" : "#352e27"))
                let neighbor = UIColor(hex: palette[dark ? "dark" : "light"]?["neighbor_label"] ?? (dark ? "#b9bb9a" : "#777750"))
                cards?.set(Land3DCards.Colors(dark: dark, ink: ink, neighborLabel: neighbor))
                sceneryImages = OfflineMap.Coordinator.sceneryImages(scene.package, dark: dark)
                renderer.colors = Land3DColors(dark: dark, paper: Land3DGround.backgroundColor(style))
                metal?.clearColor = MTLClearColor(red: Double(renderer.colors.horizon.x), green: Double(renderer.colors.horizon.y), blue: Double(renderer.colors.horizon.z), alpha: 1)
            }
            photographLand(scene, style: file, key: key)
            redraw()
        }

        /// Changes when what the app draws on the flat map does, so the ground is photographed again then and only then. A hike
        /// being recorded counts every sixth fix, not each one. Cheap, since it's asked at every redraw of the screen.
        private func drawnKey() -> String {
            let model = parent.model, hike = model.displayedHike
            return [hike?.id.uuidString ?? "", "\((hike?.pointCount ?? 0) / 6)", "\(model.state.waypoints.count)", model.state.waypoints.last?.id.uuidString ?? "",
                    model.displayedRoute?.id ?? "", "\(model.placesGeneration)", model.selectedTrail ?? "", "\(parent.showZones)",
                    model.taskSpot.map { "\($0.coordinate.longitude),\($0.coordinate.latitude)" } ?? ""].joined(separator: "|")
        }

        /// What the app draws on the flat map itself, which the ground's photographs carry too.
        private func drawnByTheApp(dark: Bool) -> Land3DGround.Drawn {
            let model = parent.model
            var drawn = Land3DGround.Drawn()
            let pair = { (c: Coordinate) in [c.longitude, c.latitude] }
            drawn.track = (model.displayedHike?.segments ?? []).filter { $0.count > 1 }.map { $0.map { pair($0.coordinate) } }
            drawn.pins = model.state.waypoints.map { pair($0.coordinate) }
            drawn.route = (model.displayedRoute?.segments ?? []).map { $0.geometry.coordinates.filter { $0.count >= 2 }.map { [$0[0], $0[1]] } }.filter { $0.count > 1 }
            drawn.selected = model.displayedTrail?.line.map(pair) ?? []
            drawn.zones = parent.showZones ? model.zones.map { $0.outline.map(pair) } : []
            drawn.spot = model.taskSpot.map { pair($0.coordinate) }
            if let ink = palette[dark ? "dark" : "light"]?["ink"] { drawn.ink = ink }
            return drawn
        }

        /// Puts the names' cards and your location where the camera now has them.
        private func placeCards(resting: Bool) {
            guard let scene, let cards, entered else { return }
            let you = parent.model.latestFix.map { scene.local(Coordinate(latitude: $0.coordinate.latitude, longitude: $0.coordinate.longitude)) }
            cards.update(camera: camera, size: size, leadingInset: inset, names: parent.showPlaceNames && !leaving, you: leaving ? nil : you, resting: resting,
                         ground: scene.ground)
        }

        /// The whole land's photograph, its longer side 2,048 pixels.
        private func photographLand(_ scene: Scene, style: URL, key: String) {
            let info = scene.grid.info
            let (west, north) = Land3DFrame.mercator(longitude: info.west, latitude: info.north), (east, south) = Land3DFrame.mercator(longitude: info.east, latitude: info.south)
            let scale = 2048 / max(east - west, south - north)
            let size = CGSize(width: ((east - west) * scale).rounded(.up), height: ((south - north) * scale).rounded(.up))
            let zoom = Land3DGround.zoom(showing: east - west, across: Double(size.width))
            let (longitude, latitude) = Land3DFrame.lngLat((west + east) / 2, (north + south) / 2)
            snapshots.take("far", Land3DSnapshotter.Request(style: style, images: sceneryImages, longitude: longitude, latitude: latitude, zoom: zoom, size: size) { [weak self] snapshot, took in
                guard let self, !self.stopped, let snapshot, key == self.lookKey else { return }
                self.times.far = took
                self.farZoom = snapshot.zoom
                self.renderer?.setLook(snapshot, .far, frame: scene.frame) { [weak self] in
                    self?.enterIfReady()
                    self?.redraw()
                    self?.settleSoon()
                }
            })
        }

        /// The two sharper photographs, taken once the camera rests: `near` at about the camera's own scale, from the ground at
        /// the bottom of the screen forward, where the land is closest and a coarse photograph would show most; `mid` four times
        /// as wide, for the rest of what's in view. Each is taken again only when the camera has moved enough to need it.
        private func photographAround() {
            guard let scene, let renderer, let style = groundStyle, let canvas, renderer.hasGroundLook, entered, !leaving else { return }
            let height = canvas.bounds.height
            guard height > 0 else { return }
            let cameraZoom = Land3DGround.zoom(metersPerPoint: camera.metersPerPoint(viewHeight: height), frame: scene.frame)
            let nearZoom = min(19.5, (cameraZoom + 0.5).rounded(.up))
            let turn = camera.heading * .pi / 180, ahead = SIMD3(sin(turn), cos(turn), 0)
            // How far before the target the bottom of the screen meets the ground.
            let bottom = CGPoint(x: inset + (canvas.bounds.width - inset) / 2, y: height)
            let before = camera.planePoint(through: bottom, height: camera.target.z, size: size, leadingInset: inset).map { -simd_dot($0 - camera.target, ahead) }
            for (look, slot, zoom) in [(Land3DRenderer.Look.near, "near", nearZoom), (.mid, "mid", nearZoom - 2)] {
                // No finer than the map draws, and worth taking only where it's finer than the whole land's photograph.
                guard zoom > farZoom + 0.6 else { continue }
                let pixels = 2048.0, covers = pixels / (512 * pow(2, zoom)) / scene.frame.meter
                let back = min(before ?? covers / 2, covers * 0.85)
                let offset = covers / 2 - back - covers * 0.04
                let center = SIMD3(camera.target.x, camera.target.y, 0) + ahead * offset
                if let taken = sharper[look], taken.key == lookKey, taken.zoom == zoom, simd_distance(taken.center, center) < covers * 0.12 { continue }
                let key = lookKey
                let (longitude, latitude) = scene.frame.lngLat(east: center.x, north: center.y)
                snapshots.take(slot, Land3DSnapshotter.Request(style: style, images: sceneryImages, longitude: longitude, latitude: latitude, zoom: zoom,
                                                               size: CGSize(width: pixels, height: pixels)) { [weak self] snapshot, took in
                    guard let self, !self.stopped, let snapshot, key == self.lookKey else { return }
                    self.times.near = took
                    self.sharper[look] = (center, zoom, key)
                    self.renderer?.setLook(snapshot, look, frame: scene.frame) { [weak self] in self?.redraw() }
                })
            }
        }

        private func settleSoon() {
            settle?.cancel()
            let work = DispatchWorkItem { [weak self] in
                guard let self, !self.stopped else { return }
                self.photographAround()
                self.placeCards(resting: true)
                // The compass follows once the view rests, so a twist doesn't redraw the whole screen as it goes.
                let model = self.parent.model
                if self.entered, !self.leaving, abs(model.threeDHeading - self.camera.heading) > 0.5 { model.threeDHeading = self.camera.heading }
            }
            settle = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: work)
        }

        // MARK: Coming and going

        private var size: CGSize { canvas?.bounds.size ?? .zero }
        private var animated: Bool { !parent.reduceMotion }

        /// Starts where the flat map was, looking straight down, then tilts onto the land as the hosted map's 3D button does.
        private func enterIfReady(waited: Bool = false) {
            guard !entered, !leaving, !stopped, groundReady, let scene, let renderer, size.width > 0, size.height > 0, renderer.hasGroundLook || waited else { return }
            entered = true
            metal?.alpha = 1
            defer { placeCards(resting: true) }
            #if DEBUG
            if let debug = Self.debugCamera() {
                camera = debug.settled(box: scene.box, ground: scene.ground)
                renderer.camera = camera
                return
            }
            #endif
            if let flat = parent.model.flatMapCamera?.flatCamera {
                camera = Land3DCamera.flat(target: scene.local(flat.center), metersPerPoint: flat.metersPerPoint, viewHeight: size.height)
            } else {
                camera = Land3DCamera.framing(west: scene.box.west, south: scene.box.south, east: scene.box.east, north: scene.box.north,
                                              height: scene.ground((scene.box.west + scene.box.east) / 2, (scene.box.south + scene.box.north) / 2),
                                              size: size, leadingInset: inset)
            }
            var tilted = camera
            tilted.tilt = Land3DCamera.restingTilt
            fly(to: tilted.settled(box: scene.box, ground: scene.ground), over: animated ? 0.6 : 0)
        }

        /// Back to flat and north up, then the flat map takes over at that place and scale.
        private func leave() {
            guard let scene else { return }
            leaving = true
            coast = nil
            var flat = camera
            flat.tilt = 0
            flat.heading = 0
            fly(to: flat, over: animated ? 0.6 : 0) { [weak self] in
                guard let self, !self.stopped else { return }
                let model = self.parent.model
                if model.threeD {
                    // Switched back on while settling: tilt onto the land again.
                    self.leaving = false
                    var tilted = self.camera
                    tilted.tilt = Land3DCamera.restingTilt
                    self.fly(to: tilted.settled(box: scene.box, ground: scene.ground), over: self.animated ? 0.6 : 0)
                    return
                }
                model.flatMapCamera?.setFlatCamera(center: scene.coordinate(self.camera.target), metersPerPoint: self.camera.metersPerPoint(viewHeight: self.size.height))
                model.threeDHeading = 0
                model.threeDShown = false
            }
        }

        // MARK: Moving

        private func redraw() { metal?.setNeedsDisplay() }

        private func fly(to next: Land3DCamera, over duration: Double, done: (() -> Void)? = nil) {
            coast = nil
            guard duration > 0 else {
                flight = nil
                camera = next
                done?()
                return
            }
            flight = Flight(from: camera, to: next, started: CACurrentMediaTime(), duration: duration, done: done)
            run()
        }

        /// To a place, keeping the heading and tilt; `closeUp` comes in to about the flat map's zoom 17 if it's farther out.
        private func fly(to target: SIMD3<Double>, closeUp: Bool) {
            guard let scene else { return }
            var next = camera
            next.target = target
            if closeUp {
                let close = Land3DCamera.flat(target: target, metersPerPoint: 1 / (512 * pow(2, 17) * scene.frame.meter), viewHeight: size.height).distance
                next.distance = min(next.distance, close)
            }
            fly(to: next.settled(box: scene.box, ground: scene.ground), over: animated ? 0.6 : 0)
        }

        private func run() {
            guard link == nil else { return }
            lastTick = CACurrentMediaTime()
            let link = CADisplayLink(target: self, selector: #selector(tick(_:)))
            link.preferredFrameRateRange = CAFrameRateRange(minimum: 60, maximum: Float(UIScreen.main.maximumFramesPerSecond), preferred: Float(UIScreen.main.maximumFramesPerSecond))
            link.add(to: .main, forMode: .common)
            self.link = link
        }

        @objc private func tick(_ link: CADisplayLink) {
            let now = CACurrentMediaTime(), step = min(0.1, now - lastTick)
            lastTick = now
            if let flying = flight {
                let t = min(1, (now - flying.started) / flying.duration), eased = t * t * (3 - 2 * t)
                camera = Land3DCamera.between(flying.from, flying.to, eased)
                if t >= 1 {
                    flight = nil
                    // A turn through north ends on 360; the view counts it as 0.
                    if let scene { camera = camera.settled(box: scene.box, ground: scene.ground) }
                    flying.done?()
                }
            } else if let speed = coast, let scene {
                var next = camera
                next.target.x += speed.x * step
                next.target.y += speed.y * step
                camera = next.settled(box: scene.box, ground: scene.ground)
                let slowed = speed * exp(-step * 5)
                // Under a point a frame at 60, it has stopped.
                coast = simd_length(slowed) < camera.metersPerPoint(viewHeight: size.height) * 20 ? nil : slowed
            }
            if let sliding = insetFlight {
                let t = min(1, (now - sliding.started) / 0.35), eased = t * t * (3 - 2 * t)
                inset = sliding.from + (sliding.to - sliding.from) * eased
                if t >= 1 {
                    insetFlight = nil
                    settleSoon()
                }
            }
            if let started = growthStarted {
                // The trees grow in over half a second, rather than appearing all at once.
                let t = min(1, (now - started) / 0.5)
                renderer?.growth = Float(t * t * (3 - 2 * t))
                redraw()
                if t >= 1 { growthStarted = nil }
            }
            if flight == nil && coast == nil && insetFlight == nil && growthStarted == nil {
                link.invalidate()
                self.link = nil
            }
        }

        // MARK: Touch

        private var lastPan = CGPoint.zero
        private var lastCentroid: CGPoint?
        private var tilting: Bool?
        private var pinched = 1.0

        private func addGestures(to view: UIView) {
            let pan = UIPanGestureRecognizer(target: self, action: #selector(panned(_:)))
            pan.maximumNumberOfTouches = 1
            let pinch = UIPinchGestureRecognizer(target: self, action: #selector(pinched(_:)))
            let turn = UIRotationGestureRecognizer(target: self, action: #selector(turned(_:)))
            let tilt = UIPanGestureRecognizer(target: self, action: #selector(tilted(_:)))
            tilt.minimumNumberOfTouches = 2
            tilt.maximumNumberOfTouches = 2
            let double = UITapGestureRecognizer(target: self, action: #selector(doubleTapped(_:)))
            double.numberOfTapsRequired = 2
            let twoFinger = UITapGestureRecognizer(target: self, action: #selector(twoFingerTapped(_:)))
            twoFinger.numberOfTouchesRequired = 2
            let tap = UITapGestureRecognizer(target: self, action: #selector(tapped(_:)))
            tap.require(toFail: double)
            for gesture in [pan, pinch, turn, tilt, double, twoFinger, tap] as [UIGestureRecognizer] {
                gesture.delegate = self
                view.addGestureRecognizer(gesture)
            }
        }

        nonisolated func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

        /// A touch takes the view from any flight or coasting under way.
        private func grab() {
            guard !leaving else { return }
            flight = nil
            coast = nil
        }

        private func move(_ next: Land3DCamera) {
            guard let scene, !leaving else { return }
            camera = next.settled(box: scene.box, ground: scene.ground)
        }

        /// One finger: the ground under it stays under it, and a flick coasts.
        @objc private func panned(_ gesture: UIPanGestureRecognizer) {
            guard let view = gesture.view, !leaving else { return }
            let point = gesture.location(in: view)
            switch gesture.state {
            case .began:
                grab()
            case .changed:
                if let from = camera.planePoint(through: lastPan, height: camera.target.z, size: size, leadingInset: inset, reach: camera.distance * 8),
                   let to = camera.planePoint(through: point, height: camera.target.z, size: size, leadingInset: inset, reach: camera.distance * 8) {
                    move(camera.panned(from: from, to: to))
                }
            case .ended:
                let speed = gesture.velocity(in: view)
                let ahead = CGPoint(x: point.x + speed.x * 0.01, y: point.y + speed.y * 0.01)
                if hypot(speed.x, speed.y) > 150,
                   let from = camera.planePoint(through: point, height: camera.target.z, size: size, leadingInset: inset, reach: camera.distance * 8),
                   let to = camera.planePoint(through: ahead, height: camera.target.z, size: size, leadingInset: inset, reach: camera.distance * 8) {
                    coast = SIMD2(from.x - to.x, from.y - to.y) * 100
                    run()
                }
            default: break
            }
            lastPan = point
        }

        /// Two fingers apart or together zoom about them, and the pair sliding pans.
        @objc private func pinched(_ gesture: UIPinchGestureRecognizer) {
            guard let view = gesture.view, !leaving else { return }
            let point = gesture.location(in: view)
            switch gesture.state {
            case .began:
                grab()
                pinched = 1
                lastCentroid = point
            case .changed:
                pinched *= Double(gesture.scale)
                guard tilting != true, gesture.numberOfTouches >= 2 else { break }
                var next = camera.scaled(by: Double(gesture.scale), turnedBy: 0, about: point, size: size, leadingInset: inset)
                if let last = lastCentroid,
                   let from = next.planePoint(through: last, height: next.target.z, size: size, leadingInset: inset, reach: next.distance * 8),
                   let to = next.planePoint(through: point, height: next.target.z, size: size, leadingInset: inset, reach: next.distance * 8) {
                    next = next.panned(from: from, to: to)
                }
                move(next)
                lastCentroid = point
            default:
                lastCentroid = nil
            }
            gesture.scale = 1
        }

        /// A twist turns the land about the fingers.
        @objc private func turned(_ gesture: UIRotationGestureRecognizer) {
            guard let view = gesture.view, !leaving else { return }
            if gesture.state == .began { grab() }
            if gesture.state == .changed, tilting != true, gesture.numberOfTouches >= 2 {
                move(camera.scaled(by: 1, turnedBy: -Double(gesture.rotation) * 180 / .pi, about: gesture.location(in: view), size: size, leadingInset: inset))
            }
            gesture.rotation = 0
        }

        /// Two fingers side by side moving up or down tilt the view, as in Apple Maps. Decided once, as the fingers first move.
        @objc private func tilted(_ gesture: UIPanGestureRecognizer) {
            guard let view = gesture.view, !leaving else { return }
            switch gesture.state {
            case .began:
                tilting = nil
            case .changed:
                let moved = gesture.translation(in: view)
                if tilting == nil, hypot(moved.x, moved.y) > 6, gesture.numberOfTouches == 2 {
                    let a = gesture.location(ofTouch: 0, in: view), b = gesture.location(ofTouch: 1, in: view)
                    tilting = abs(moved.y) > abs(moved.x) * 1.5 && abs(a.y - b.y) < abs(a.x - b.x) && abs(pinched - 1) < 0.08
                }
                if tilting == true {
                    var next = camera
                    next.tilt -= Double(moved.y) * 0.3
                    move(next)
                }
                if tilting != nil { gesture.setTranslation(.zero, in: view) }
            default:
                tilting = nil
            }
        }

        /// A tap on a name's card flies to the place. A tap on a trail selects it, as on the flat map; on open ground it puts
        /// the selected trail down.
        @objc private func tapped(_ gesture: UITapGestureRecognizer) {
            guard let scene, entered, !leaving else { return }
            let point = gesture.location(in: gesture.view), model = parent.model
            if let place = cards?.place(at: point) {
                fly(to: place.world, closeUp: true)
                return
            }
            guard let hit = camera.groundPoint(through: point, size: size, leadingInset: inset, ground: scene.ground) else { return }
            // A finger's reach on the flat map, 22 points, in meters at the spot tapped.
            let reach = 22 * simd_distance(camera.eye, hit) * 2 * tan(Land3DCamera.fieldOfView / 2) / Double(max(size.height, 1))
            let at = SIMD2(hit.x, hit.y)
            var best: (id: String, distance: Double)?
            for trail in trails where !trail.potential || parent.showPotential {
                let distance = Land3D.distance(from: at, to: trail.line)
                if distance <= reach, distance < best?.distance ?? .infinity { best = (trail.id, distance) }
            }
            if model.selectedTrail != best?.id { model.selectedTrail = best?.id }
        }

        @objc private func doubleTapped(_ gesture: UITapGestureRecognizer) { zoom(by: 2, about: gesture.location(in: gesture.view)) }
        @objc private func twoFingerTapped(_ gesture: UITapGestureRecognizer) { zoom(by: 0.5, about: gesture.location(in: gesture.view)) }

        private func zoom(by scale: Double, about point: CGPoint) {
            guard let scene, !leaving else { return }
            let next = camera.scaled(by: scale, turnedBy: 0, about: point, size: size, leadingInset: inset)
            fly(to: next.settled(box: scene.box, ground: scene.ground), over: animated ? 0.3 : 0)
        }

        // MARK: Measuring

        /// How long the photographs took, for the stats.
        private var times: (far: TimeInterval, near: TimeInterval) = (0, 0)

        #if DEBUG
        /// `SILVA_LAND3D_CAMERA`: east, north, distance, heading and tilt, to open on one view for a screenshot.
        private static func debugCamera() -> Land3DCamera? {
            guard let text = ProcessInfo.processInfo.environment["SILVA_LAND3D_CAMERA"] else { return nil }
            let v = text.split(separator: ",").compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
            guard v.count == 5 else { return nil }
            return Land3DCamera(target: SIMD3(v[0], v[1], 0), distance: v[2], heading: v[3], tilt: v[4])
        }

        /// `-SilvaLand3DStats`: what the view is drawing and how long the GPU takes, over the view and, with
        /// `SILVA_LAND3D_STATS` naming a file, written there too.
        private func showStats(on canvas: UIView) {
            let label = UILabel()
            label.font = .monospacedSystemFont(ofSize: 11, weight: .medium)
            label.numberOfLines = 0
            label.textColor = .label
            label.backgroundColor = UIColor.systemBackground.withAlphaComponent(0.7)
            label.isUserInteractionEnabled = false
            canvas.addSubview(label)
            statsLabel = label
            statsTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
                Task { @MainActor in self?.writeStats() }
            }
        }

        private func writeStats() {
            guard let renderer, let canvas, let label = statsLabel else { return }
            let s = renderer.stats
            let lines = [
                String(format: "GPU %.1f ms (worst %.1f)", s.gpuMs, s.worstGpuMs),
                "\(s.tilesDrawn) tiles, \(s.lumpsDrawn) lumps, \(s.trianglesDrawn / 1000)k triangles, strict \(String(format: "%.2f", s.strict))",
                String(format: "trees %d + %d, %d lumps, built in %.2f s", s.measured, s.generic, s.lumps, s.buildSeconds),
                String(format: "photographs: land %.2f s, near %.2f s", times.far, times.near),
                String(format: "camera %.0f, %.0f, %.0f, %.0f, %.0f", camera.target.x, camera.target.y, camera.distance, camera.heading, camera.tilt),
            ]
            label.text = lines.joined(separator: "\n")
            let fit = label.sizeThatFits(CGSize(width: 420, height: 200))
            label.frame = CGRect(x: canvas.bounds.width - fit.width - 16, y: canvas.bounds.height - fit.height - 96, width: fit.width, height: fit.height)
            if let path = ProcessInfo.processInfo.environment["SILVA_LAND3D_STATS"] {
                let report: [String: Any] = ["gpu_ms": s.gpuMs, "worst_gpu_ms": s.worstGpuMs, "tiles": s.tilesDrawn, "lumps_drawn": s.lumpsDrawn, "triangles": s.trianglesDrawn,
                                             "strict": s.strict, "measured": s.measured, "generic": s.generic, "lumps": s.lumps, "build_s": s.buildSeconds, "frames": s.frames,
                                             "land_photograph_s": times.far, "near_photograph_s": times.near, "has_trees": renderer.hasTrees, "has_look": renderer.hasGroundLook,
                                             "camera": [camera.target.x, camera.target.y, camera.distance, camera.heading, camera.tilt]]
                try? JSONSerialization.data(withJSONObject: report, options: [.sortedKeys]).write(to: URL(fileURLWithPath: path))
            }
        }
        #endif
    }
}
