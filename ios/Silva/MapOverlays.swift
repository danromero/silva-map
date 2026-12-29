import SwiftUI

/// A switch in Layers, from the map package's table in `layout.json` (`SWITCHES` in scripts/build_ios_map.py), which the hosted
/// map builds its Layers from too, so one table orders both apps. A new layer written into the package reaches this app with a
/// map download and no new build.
struct MapOverlay: Decodable, Identifiable, Equatable {
    let key: String
    let title: String
    let group: String
    /// The style's layer IDs this switch shows and hides. None for the four this app draws itself (`appKeys`).
    let layers: [String]
    /// How a map first opens.
    let on: Bool
    /// The key Layers shows under the switch while it's on, or none. Tree Height and Openings have one.
    var legend: [LegendItem]? = nil

    /// One swatch of a key: its color in each theme, and its words.
    struct LegendItem: Decodable, Equatable {
        let text: String
        let light: String
        let dark: String
    }

    var id: String { key }

    init(key: String, title: String, group: String, layers: [String], on: Bool, legend: [LegendItem]? = nil) {
        (self.key, self.title, self.group, self.layers, self.on, self.legend) = (key, title, group, layers, on, legend)
    }

    private enum CodingKeys: String, CodingKey { case key, title, group, layers, on, legend }

    /// The table gives no `layers` for the app's own four.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(key: try c.decode(String.self, forKey: .key), title: try c.decode(String.self, forKey: .title),
                  group: try c.decode(String.self, forKey: .group), layers: try c.decodeIfPresent([String].self, forKey: .layers) ?? [],
                  on: try c.decode(Bool.self, forKey: .on), legend: try c.decodeIfPresent([LegendItem].self, forKey: .legend))
    }

    /// The switches this app's own code draws, since each does more than show a layer: Tractor Slopes checks the ground,
    /// Potential Trails brings the study's crossing, and the label planner places names and distances. The table lists them
    /// with no `layers`.
    static let appKeys: Set<String> = ["tractor", "potential", "names", "distances"]

    /// Whether this app's own code draws the switch, rather than the style's layers.
    var drawnByApp: Bool { Self.appKeys.contains(key) }

    /// The package's table with the phone's own switches placed in it, or none for a map from before the package listed its
    /// layers. `switches` leaves out the phone-only ones (`PHONE_SWITCHES`: Tree Height and Openings), which `overlays` has
    /// after the switch each follows. A switch neither the style nor this app draws is left out. A package from before
    /// November 11 has only `overlays`, so the app's four go where the newer table puts them, as on the hosted map.
    static func list(in package: MapPackage) -> [MapOverlay] {
        struct Layout: Decodable { let overlays: [MapOverlay]?; let switches: [MapOverlay]? }
        guard let url = package.url("layout.json"), let data = try? Data(contentsOf: url),
              let layout = try? JSONDecoder().decode(Layout.self, from: data) else { return [] }
        let overlays = layout.overlays ?? []
        guard let switches = layout.switches, !switches.isEmpty else { return overlays.isEmpty ? [] : withAppSwitches(overlays) }
        var table = switches.filter { !$0.layers.isEmpty || $0.drawnByApp }
        for (index, overlay) in overlays.enumerated() where !table.contains(where: { $0.key == overlay.key }) {
            let after = index == 0 ? nil : table.firstIndex { $0.key == overlays[index - 1].key }
            table.insert(overlay, at: after.map { $0 + 1 } ?? (index == 0 ? 0 : table.count))
        }
        return table
    }

    /// The app's four in a list of only the style's switches: Tractor Slopes ending Terrain, Potential Trails ending Plans, and
    /// Place Names and Distances leading Details, as `switchTable` in cloud/src/client/layers.ts does. With no list at all,
    /// that's Layers with no map package.
    static func withAppSwitches(_ overlays: [MapOverlay]) -> [MapOverlay] {
        let own = { (key: String, title: String, group: String, on: Bool) in MapOverlay(key: key, title: title, group: group, layers: [], on: on) }
        let group = { (name: String) in overlays.filter { $0.group == name } }
        return group("Terrain") + [own("tractor", "Tractor slopes", "Terrain", false)] + group("Plans")
            + [own("potential", "Potential trails", "Plans", false), own("names", "Place names", "Details", true),
               own("distances", "Distances", "Details", true)]
            + group("Details") + overlays.filter { !["Terrain", "Plans", "Details"].contains($0.group) }
    }

    /// The groups in the order the list first names them, each with its switches in list order.
    static func groups(_ overlays: [MapOverlay]) -> [(name: String, overlays: [MapOverlay])] {
        var names: [String] = []
        for overlay in overlays where !names.contains(overlay.group) { names.append(overlay.group) }
        return names.map { name in (name, overlays.filter { $0.group == name }) }
    }

    /// The package's titles are in sentence case for the web; the app's switches are in title case.
    var label: String {
        title.split(separator: " ").map { $0.prefix(1).uppercased() + $0.dropFirst() }.joined(separator: " ")
    }
}

/// What's been switched, by key, stored as one string so the map and the Layers page both follow a change.
/// A switch never touched isn't here, and opens as its overlay says.
struct OverlayChoices: Equatable {
    private(set) var chosen: [String: Bool]

    init(stored: String) {
        chosen = (try? JSONDecoder().decode([String: Bool].self, from: Data(stored.utf8))) ?? [:]
    }

    var stored: String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = .sortedKeys
        return (try? encoder.encode(chosen)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
    }

    func isOn(_ overlay: MapOverlay) -> Bool { chosen[overlay.key] ?? overlay.on }

    /// Whether the list's switch with this key is on. Off when the map has no such switch.
    func isOn(_ key: String, in overlays: [MapOverlay]) -> Bool { overlays.first { $0.key == key }.map(isOn) ?? false }

    mutating func set(_ overlay: MapOverlay, on: Bool) { chosen[overlay.key] = on }

    /// The washes the scenery steps back for, as on the hosted map (`QUIETS_SCENERY` in cloud/src/client/layers.ts), with the
    /// phone's own two canopy washes.
    static let quietsScenery: Set<String> = ["slope", "treetops", "treeHeight", "openings", "forest"]
    /// The canopy switches, any of which makes a tap on open map open the tree card.
    static let canopy: Set<String> = ["treetops", "treeHeight", "openings"]

    /// Whether a canopy switch the map has is on.
    func showsCanopy(in overlays: [MapOverlay]) -> Bool { overlays.contains { Self.canopy.contains($0.key) && isOn($0) } }

    /// Every style layer the list names, shown or hidden as chosen. The scenery's drawn trees and marks give way to Tractor
    /// Slopes and to a wash, so the wash can be read, as on the hosted map; the season's painted ground stays.
    func visibility(_ overlays: [MapOverlay], tractorSlopes: Bool = false) -> [String: Bool] {
        var visible: [String: Bool] = [:]
        for overlay in overlays { for layer in overlay.layers { visible[layer] = isOn(overlay) } }
        if tractorSlopes || overlays.contains(where: { Self.quietsScenery.contains($0.key) && isOn($0) }) {
            for overlay in overlays where overlay.key == "scenery" { for layer in overlay.layers { visible[layer] = false } }
        }
        return visible
    }
}

/// What Layers switches and how: the package's table in its groups, the app's own four among them where the table puts them,
/// and Zones ending Plans. The phone's list and the iPad's tiles both read it, so the two can't drift.
struct LayerSettings: DynamicProperty {
    @AppStorage(MapSettings.overlayChoices) var stored = ""
    @AppStorage(MapSettings.showPotentialTrails) var showPotentialTrails = false
    @AppStorage(MapSettings.showTractorSlopes) var showTractorSlopes = false
    @AppStorage(MapSettings.showPlaceNames) var showPlaceNames = true
    @AppStorage(MapSettings.showDistances) var showDistances = true
    @AppStorage(MapSettings.showZones) var showZones = false

    static let terrain = "Terrain", plans = "Plans"

    /// One switch as a view draws it: its words, its setting and its name for tests.
    struct Item: Identifiable {
        let id: String
        let label: String
        let isOn: Binding<Bool>
        /// The package's switch, whose key shows under it while it's on. None for Zones.
        var overlay: MapOverlay?
    }

    /// The table's groups, leaving out Tractor Slopes and Potential Trails when this map has nothing for them, with Plans added
    /// after Terrain when only Zones need it. Zones come from the hosted map rather than the package.
    @MainActor func sections(_ model: AppModel) -> [(name: String, items: [Item])] {
        let table = model.mapOverlays.isEmpty ? MapOverlay.withAppSwitches([]) : model.mapOverlays
        let shown = table.filter { $0.key == "tractor" ? model.mapHasTractorSlopes : $0.key == "potential" ? model.mapHasPotentialTrails : true }
        var groups = MapOverlay.groups(shown)
        if !model.zones.isEmpty && !groups.contains(where: { $0.name == Self.plans }) {
            groups.insert((Self.plans, []), at: groups.first?.name == Self.terrain ? 1 : 0)
        }
        return groups.map { group in
            var items = group.overlays.map { item($0, model: model) }
            if group.name == Self.plans && !model.zones.isEmpty { items.append(Item(id: "show-zones", label: "Zones", isOn: $showZones)) }
            return (group.name, items)
        }
    }

    /// One of the app's four is kept in its own setting, which opens as it always has (as the table's `on` says too).
    @MainActor private func item(_ overlay: MapOverlay, model: AppModel) -> Item {
        guard overlay.drawnByApp else {
            return Item(id: "layer-\(overlay.key)", label: overlay.label, isOn: binding(overlay, model: model), overlay: overlay)
        }
        let (setting, id): (Binding<Bool>, String) = switch overlay.key {
        case "tractor": ($showTractorSlopes, "tractor-slopes")
        case "potential": ($showPotentialTrails, "potential-trails")
        case "names": ($showPlaceNames, "place-names")
        default: ($showDistances, "distances")
        }
        return Item(id: id, label: overlay.label, isOn: setting)
    }

    @MainActor private func binding(_ overlay: MapOverlay, model: AppModel) -> Binding<Bool> {
        Binding {
            OverlayChoices(stored: stored).isOn(overlay)
        } set: { on in
            var choices = OverlayChoices(stored: stored)
            choices.set(overlay, on: on)
            stored = choices.stored
            tidyNote(model)
        }
    }

    /// A card stays only while something on the map shows its marker.
    @MainActor func tidyNote(_ model: AppModel) {
        guard let note = model.mapNote else { return }
        let choices = OverlayChoices(stored: stored)
        let on = { (key: String) in model.mapOverlays.first { $0.key == key }.map(choices.isOn) ?? false }
        if note.kind == .stand && !on("forest") || note.kind == .crossing && !on("tractorTrails") && !showPotentialTrails { model.mapNote = nil }
    }
}

/// The key under a switch while it's on: Tractor Trails' running grade, or the package's own.
private struct LayerKeys: View {
    let overlay: MapOverlay

    var body: some View {
        if overlay.key == "tractorTrails" { TractorKey() }
        if let legend = overlay.legend, !legend.isEmpty {
            LegendKey(title: overlay.label, items: legend).accessibilityIdentifier("layer-\(overlay.key)-key")
        }
    }
}

/// The Layers tab: a switch a row, in the table's groups.
struct LayersView: View {
    @ObservedObject var model: AppModel
    private var settings = LayerSettings()

    init(model: AppModel) { self.model = model }

    var body: some View {
        List {
            ForEach(settings.sections(model), id: \.name) { section in
                Section(section.name) {
                    ForEach(section.items) { item in
                        Toggle(item.label, isOn: item.isOn).tint(.silvaSwitch).accessibilityIdentifier(item.id)
                        if let overlay = item.overlay, item.isOn.wrappedValue { LayerKeys(overlay: overlay) }
                    }
                }
            }
        }
        // The app's tint is white in dark mode, which would hide the switch's white knob.
        .tint(Color(.systemGray))
        .navigationTitle("Layers")
        .navigationBarTitleDisplayMode(.inline)
        .onChange(of: settings.showPotentialTrails) { settings.tidyNote(model) }
    }
}

/// Layers on the iPad (direction D, prototypes/ipad-refresh): the same switches as tiles, two to a row and filled when on, so
/// what's showing reads at a glance and they fit without scrolling.
struct LayerTiles: View {
    @ObservedObject var model: AppModel
    private var settings = LayerSettings()

    init(model: AppModel) { self.model = model }

    var body: some View {
        // Scrolls only when the window is too short for them all.
        ViewThatFits(in: .vertical) {
            tiles
            ScrollView { tiles }
        }
        .onChange(of: settings.showPotentialTrails) { settings.tidyNote(model) }
        // Capped so a tile's words fit its fixed height and half the card's width.
        .dynamicTypeSize(...DynamicTypeSize.xLarge)
        .accessibilityIdentifier("layer-tiles")
    }

    private var tiles: some View {
        let sections = settings.sections(model)
        return VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(sections.enumerated()), id: \.element.name) { index, section in
                GroupHeading(title: section.name, first: index == 0)
                LazyVGrid(columns: [GridItem(.flexible(), spacing: Style.gap), GridItem(.flexible(), spacing: Style.gap)], spacing: Style.gap) {
                    ForEach(section.items) { tile($0) }
                }
                .padding(.horizontal, Style.gap)
                ForEach(section.items) { item in
                    if let overlay = item.overlay, item.isOn.wrappedValue {
                        LayerKeys(overlay: overlay).padding(.horizontal, Style.headingInset).padding(.top, Style.gap)
                    }
                }
            }
        }
        .padding(.bottom, Style.gap)
    }

    private func tile(_ item: LayerSettings.Item) -> some View {
        let on = item.isOn.wrappedValue
        return Button { item.isOn.wrappedValue.toggle() } label: {
            Text(item.label).font(.subheadline.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
                .foregroundStyle(on ? Color.white : Color.primary)
                .padding(.horizontal, Style.rowInset)
                .frame(maxWidth: .infinity, minHeight: Style.control, maxHeight: Style.control, alignment: .leading)
                .background(on ? Color.silvaSwitch : Color.primary.opacity(0.05), in: Capsule())
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityValue(on ? "On" : "Off").accessibilityAddTraits(on ? .isSelected : [])
        .accessibilityIdentifier(item.id)
    }
}

/// A group's name over its rows or tiles in the iPad's cards: closer to its own group than to the one above.
struct GroupHeading<Detail: View>: View {
    let title: String
    var first = false
    @ViewBuilder var detail: Detail

    var body: some View {
        HStack(spacing: Style.gap) {
            Text(title).fontWeight(.semibold)
            Spacer(minLength: 0)
            detail
        }
        .font(.footnote).foregroundStyle(.secondary).lineLimit(1)
        .frame(height: Style.headingLine)
        .padding(.horizontal, Style.headingInset)
        .padding(.top, first ? Style.gap : Style.groupGap).padding(.bottom, Style.gap)
        .accessibilityAddTraits(.isHeader)
    }
}

extension GroupHeading where Detail == EmptyView {
    init(title: String, first: Bool = false) { self.init(title: title, first: first) { EmptyView() } }
}

/// The tractor trails' running grade, in the colors the package's style draws them.
private struct TractorKey: View {
    var body: some View {
        SwatchRow(items: MapPlans.bands.map { ($0.color, $0.text) })
            .accessibilityElement(children: .combine).accessibilityLabel("Running grade: under 8%, 8 to 10%, 10 to 12%, 12 to 15%")
            .accessibilityIdentifier("tractor-trails-key")
    }
}

/// A package switch's key, from `layout.json`, in this theme's colors.
private struct LegendKey: View {
    let title: String
    let items: [MapOverlay.LegendItem]
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        SwatchRow(items: items.map { (scheme == .dark ? $0.dark : $0.light, $0.text) })
            .accessibilityElement(children: .combine)
            .accessibilityLabel("\(title): \(items.map(\.text).joined(separator: ", "))")
    }
}

/// Capsules in a key's colors, each with its words, in one row when they fit and a column when they don't.
private struct SwatchRow: View {
    let items: [(color: String, text: String)]

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) { swatches }
            VStack(alignment: .leading, spacing: 4) { swatches }
        }
        .font(.footnote).monospacedDigit().foregroundStyle(.secondary)
        // The row's separator starts at the row's edge, on the keyline the switches share, not at the first words.
        .alignmentGuide(.listRowSeparatorLeading) { $0[.leading] }
    }

    private var swatches: some View {
        ForEach(items, id: \.text) { item in
            HStack(spacing: 6) {
                Capsule().fill(Color(UIColor(hex: item.color))).frame(width: 16, height: 4)
                Text(item.text).fixedSize()
            }
        }
    }
}
