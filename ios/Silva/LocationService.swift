import CoreLocation
import Combine

@MainActor final class LocationService: NSObject, ObservableObject, @preconcurrency CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    var onLocations: (([CLLocation]) -> Void)?
    @Published var authorization: CLAuthorizationStatus = .notDetermined
    @Published var issue: String?
    private var foreground = true
    private var inBackground = false

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyBest
        manager.distanceFilter = 3
        manager.activityType = .fitness
        manager.pausesLocationUpdatesAutomatically = false
        manager.showsBackgroundLocationIndicator = true
        authorization = manager.authorizationStatus
    }

    var authorized: Bool { authorization == .authorizedAlways || authorization == .authorizedWhenInUse }
    var denied: Bool { authorization == .denied || authorization == .restricted }

    func request() {
        if authorization == .notDetermined { manager.requestWhenInUseAuthorization() }
        else { update() }
    }

    /// `inBackground` keeps location running with the screen locked, for a recording or a followed route.
    func configure(foreground: Bool, inBackground: Bool) {
        self.foreground = foreground
        self.inBackground = inBackground
        update()
    }

    private func update() {
        manager.allowsBackgroundLocationUpdates = inBackground
        if authorized && (foreground || inBackground) {
            manager.startUpdatingLocation()
        } else {
            manager.stopUpdatingLocation()
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        authorization = manager.authorizationStatus
        issue = denied ? "Location access is off." : nil
        update()
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        issue = manager.accuracyAuthorization == .reducedAccuracy ? "Precise Location is off." : nil
        onLocations?(locations)
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        guard (error as? CLError)?.code != .locationUnknown else { return }
        issue = "GPS is unavailable."
    }
}
