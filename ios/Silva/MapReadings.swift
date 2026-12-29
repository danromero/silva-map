import SwiftUI
import CoreLocation

/// The readings at the top left of the map, design A6 (November 10): elevation, heading and the weather in a row, over a compass
/// tape. Exactly two control heights tall, so it matches Locate over Record beside it. Values are 17 pt semibold and labels
/// 11 pt medium, in ink and one gray: Dan asked for only a couple of sizes, weights and colors.
struct ReadingsCard: View {
    @ObservedObject var model: AppModel
    /// Its own, so the many heading updates redraw only this card, not the map.
    @StateObject private var compass = CompassService()
    @StateObject private var weather = WeatherService()
    @Environment(\.scenePhase) private var scenePhase

    static let height: CGFloat = 104
    private static let valuesHeight: CGFloat = 58

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                cell(elevation, label: "Elevation").accessibilityIdentifier("reading-elevation")
                divider
                cell(heading, label: "Heading").accessibilityIdentifier("reading-heading")
                divider
                cell(weatherValue, label: weatherLabel).accessibilityIdentifier("reading-weather")
            }
            .padding(.horizontal, 4)
            .frame(height: Self.valuesHeight)
            Rectangle().fill(Color.primary.opacity(0.1)).frame(height: 1).padding(.horizontal, 16)
            CompassTape(heading: compass.heading)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .accessibilityHidden(true)
        }
        .frame(maxWidth: .infinity)
        .frame(height: Self.height)
        // Capped so the values fit the card's fixed height.
        .dynamicTypeSize(...DynamicTypeSize.large)
        .glassCard()
        .onAppear { compass.start() }
        .onDisappear { compass.stop() }
        // A locked phone doesn't make the card disappear, and a recording hike keeps the app running, so the compass would
        // keep reading in a pocket (code audit pass 5, December 1, 2026). A brief inactive spell, such as Control Center,
        // keeps it.
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { compass.start() } else if phase == .background { compass.stop() }
        }
        .task(id: scenePhase) {
            guard scenePhase == .active, !model.usingSample, let center = model.mapPackage?.center else { return }
            await weather.refresh(near: center)
        }
    }

    private var divider: some View { Rectangle().fill(Color.primary.opacity(0.1)).frame(width: 1, height: 28) }

    private func cell(_ value: String, label: String) -> some View {
        VStack(spacing: 1) {
            Text(value).font(.headline).monospacedDigit().foregroundStyle(.primary).lineLimit(1).minimumScaleFactor(0.8)
            Text(label).font(.caption2.weight(.medium)).foregroundStyle(.secondary).lineLimit(1)
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
    }

    /// From the terrain model under your last fix, which beats GPS altitude by several meters.
    private var elevation: String {
        guard let fix = model.latestFix, model.now.timeIntervalSince(fix.timestamp) <= 600,
              let meters = model.elevationGrid?.meters(at: Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude))
        else { return "—" }
        return "\((meters * 3.28084).rounded().formatted(.number.precision(.fractionLength(0)))) ft"
    }

    private var heading: String {
        guard let degrees = compass.heading else { return "—" }
        return "\(Self.direction(degrees)) \(Int(degrees.rounded()) % 360)°"
    }

    private var weatherValue: String { weather.reading?.value ?? "—" }

    private var weatherLabel: String { weather.reading?.label(at: model.now) ?? "Weather" }

    static func direction(_ degrees: Double) -> String {
        let names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
        return names[Int(((degrees.truncatingRemainder(dividingBy: 360) + 360 + 22.5) / 45).rounded(.down)) % 8]
    }
}

/// A strip of the compass centered on where you face, as in Gaia: two points to a degree, a tick every 15°, a name every 45°.
struct CompassTape: View {
    var heading: Double?

    var body: some View {
        Canvas { context, size in
            let center = size.width / 2, perDegree: CGFloat = 2
            let facing = heading ?? 0
            let ink = Color.primary, gray = Color.secondary
            // The pointer, at the top in the middle.
            var pointer = Path()
            pointer.move(to: CGPoint(x: center, y: 9)); pointer.addLine(to: CGPoint(x: center - 5, y: 3)); pointer.addLine(to: CGPoint(x: center + 5, y: 3))
            pointer.closeSubpath()
            if heading != nil { context.fill(pointer, with: .color(ink)) }
            let span = Double(size.width / 2 / perDegree)
            var degree = ((facing - span) / 15).rounded(.down) * 15
            while degree <= facing + span {
                let x = center + CGFloat(degree - facing) * perDegree
                let named = Int(degree.rounded()) % 45 == 0
                var tick = Path()
                tick.move(to: CGPoint(x: x, y: size.height - (named ? 15 : 12))); tick.addLine(to: CGPoint(x: x, y: size.height - 7))
                context.stroke(tick, with: .color(gray), lineWidth: 1)
                if named {
                    let name = ReadingsCard.direction(degree)
                    let text = Text(name).font(.caption2.weight(.medium)).foregroundStyle(name == "N" ? ink : gray)
                    context.draw(text, at: CGPoint(x: x, y: size.height - 24))
                }
                degree += 15
            }
        }
        .opacity(heading == nil ? 0.4 : 1)
    }
}

private extension View {
    /// The same system glass as the other floating controls, with corners of half a control height.
    @ViewBuilder func glassCard() -> some View {
        let shape = RoundedRectangle(cornerRadius: 26, style: .continuous)
        if #available(iOS 26.0, *) { glassEffect(.regular, in: shape) } else { background(.regularMaterial, in: shape) }
    }
}

/// Which way the phone faces, true north where it can tell. Its own location manager, so heading updates don't pass through
/// the app's model and redraw everything.
@MainActor final class CompassService: NSObject, ObservableObject, @preconcurrency CLLocationManagerDelegate {
    @Published private(set) var heading: Double?
    private let manager = CLLocationManager()

    override init() {
        super.init()
        manager.delegate = self
        manager.headingFilter = 1
    }

    func start() {
        guard CLLocationManager.headingAvailable() else { return }
        manager.startUpdatingHeading()
    }

    func stop() { manager.stopUpdatingHeading() }

    func locationManager(_ manager: CLLocationManager, didUpdateHeading newHeading: CLHeading) {
        guard newHeading.headingAccuracy >= 0 else { heading = nil; return }
        heading = newHeading.trueHeading >= 0 ? newHeading.trueHeading : newHeading.magneticHeading
    }
}

/// The weather for the land, from Open-Meteo: no account or key, and asked for the map's middle rounded to about a kilometer,
/// never where the phone is. The last forecast is kept, so with no signal the card still shows it and how old it is.
@MainActor final class WeatherService: ObservableObject {
    struct Reading: Codable, Equatable {
        var temperature: Double
        /// The highest chance of rain or snow over the next six hours, in percent.
        var chance: Int
        var snow: Bool
        var fetchedAt: Date
    }

    @Published private(set) var reading: Reading?
    private static let key = "silva.weather"
    private var loading = false

    init() {
        if let data = UserDefaults.standard.data(forKey: Self.key) { reading = try? JSONDecoder().decode(Reading.self, from: data) }
    }

    func refresh(near center: CLLocationCoordinate2D) async {
        // Tests never reach the network.
        guard !loading, ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] == nil else { return }
        if let reading, Date().timeIntervalSince(reading.fetchedAt) < 30 * 60 { return }
        loading = true
        defer { loading = false }
        var parts = URLComponents(string: "https://api.open-meteo.com/v1/forecast")!
        parts.queryItems = [
            URLQueryItem(name: "latitude", value: String(format: "%.2f", center.latitude)),
            URLQueryItem(name: "longitude", value: String(format: "%.2f", center.longitude)),
            URLQueryItem(name: "current", value: "temperature_2m"),
            URLQueryItem(name: "hourly", value: "precipitation_probability,snowfall"),
            URLQueryItem(name: "forecast_hours", value: "6"),
            URLQueryItem(name: "temperature_unit", value: "fahrenheit"),
        ]
        guard let url = parts.url, let (data, response) = try? await URLSession.shared.data(from: url),
              (response as? HTTPURLResponse)?.statusCode == 200, let next = Self.parse(data) else { return }
        reading = next
        if let saved = try? JSONEncoder().encode(next) { UserDefaults.standard.set(saved, forKey: Self.key) }
    }

    static func parse(_ data: Data, at date: Date = Date()) -> Reading? {
        struct Response: Decodable {
            struct Current: Decodable { let temperature_2m: Double }
            struct Hourly: Decodable { let precipitation_probability: [Int?]?; let snowfall: [Double?]? }
            let current: Current
            let hourly: Hourly?
        }
        guard let response = try? JSONDecoder().decode(Response.self, from: data) else { return nil }
        let chances = response.hourly?.precipitation_probability?.compactMap { $0 } ?? []
        let snow = (response.hourly?.snowfall?.compactMap { $0 } ?? []).contains { $0 > 0 }
        return Reading(temperature: response.current.temperature_2m, chance: chances.max() ?? 0, snow: snow, fetchedAt: date)
    }
}

extension WeatherService.Reading {
    var value: String { "\(Int(temperature.rounded()))°" }

    /// The chance of rain or snow over the next six hours. Old news says how old, since the land often has no signal.
    func label(at now: Date) -> String {
        let hours = Int(now.timeIntervalSince(fetchedAt) / 3600)
        if hours >= 3 { return "\(hours) h ago" }
        if chance < 10 { return "Dry" }
        return "\(snow ? "Snow" : "Rain") \(chance)%"
    }
}

/// The weather for the land as one line, in Today's heading on the iPad's card, where the readings card isn't shown.
struct WeatherLine: View {
    @ObservedObject var model: AppModel
    @StateObject private var weather = WeatherService()
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if let reading = weather.reading {
                Text("\(reading.value) · \(reading.label(at: model.now))").monospacedDigit().accessibilityIdentifier("card-weather")
            }
        }
        .task(id: scenePhase) {
            guard scenePhase == .active, !model.usingSample, let center = model.mapPackage?.center else { return }
            await weather.refresh(near: center)
        }
    }
}
