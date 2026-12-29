import SwiftUI

/// How much of the iPad's card shows: only the search field, its home list at the list's own height, or the full height.
enum FindSize: Equatable {
    case rest, home, tall
}

/// What the iPad's card shows in place of its home list. A list opens from the home list and goes back to it; a trail,
/// waypoint or route opens from the map or from search and closes to wherever the card was.
enum FindPage: Hashable {
    case tasks(String?), waypoints, hikes, routes, trails, account
    case trail, waypoint(UUID), route(String)

    var closes: Bool {
        switch self {
        case .trail, .waypoint, .route: return true
        default: return false
        }
    }
}

extension EnvironmentValues {
    /// On the iPad's card, the way from a list back to the home list. A panel's first page shows it where the phone shows
    /// the account, which the card has beside its search field.
    @Entry var panelBack: (() -> Void)? = nil
}

/// The leading mark of a panel's first page: the account on the phone, the way back to the home list on the iPad's card.
struct PanelLead: ToolbarContent {
    @ObservedObject var model: AppModel
    var close: () -> Void
    @Environment(\.panelBack) private var back

    var body: some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            if let back {
                Button(action: back) { Image(systemName: "chevron.left").font(.body.weight(.medium)) }
                    .accessibilityLabel("Back").accessibilityIdentifier("card-back")
            } else {
                NavigationLink { AccountView(model: model) { close() }.panelPage() } label: {
                    Image(systemName: "person.crop.circle").font(.body.weight(.medium))
                }
                .accessibilityLabel("Account and Help").accessibilityIdentifier("account")
            }
        }
    }
}

/// Find, the iPad's one card (direction D, prototypes/ipad-refresh): search and the account on top, then what's due today
/// and the library. It shrinks to the search field, so the land has the screen, and grows to the full height for a list, a
/// trail or a search.
struct FindCard: View {
    @ObservedObject var model: AppModel
    @Binding var size: FindSize
    @Binding var page: FindPage?
    @Binding var query: String
    var width: CGFloat
    /// The full height: the safe area's, less the gap under the card.
    var tall: CGFloat
    /// Puts away a trail, waypoint or route and returns the card to where it was.
    var closeDetail: () -> Void
    var finishHike: () -> Void
    @FocusState private var typing: Bool
    @AppStorage(MapSettings.showPotentialTrails) private var showPotentialTrails = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// Whether the card is at its full height: for a page, a search, or pulled up.
    static func isTall(size: FindSize, page: FindPage?, query: String) -> Bool {
        size != .rest && (page != nil || size == .tall || !query.trimmingCharacters(in: .whitespaces).isEmpty)
    }

    private var isTall: Bool { Self.isTall(size: size, page: page, query: query) }
    private var searching: Bool { !query.trimmingCharacters(in: .whitespaces).isEmpty }
    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: Style.findRadius, style: .continuous) }

    var body: some View {
        content
            .frame(width: width)
            // At rest and at full height the card's height is set; on its home list it's the list's own.
            .frame(height: size == .rest ? Style.findRest : isTall ? tall : nil, alignment: .top)
            .fixedSize(horizontal: false, vertical: size == .home && !isTall)
            .clipShape(shape)
            .floatingGlass(in: shape, interactive: false)
            .environment(\.panelClose, { rest() })
            .environment(\.inCard, true)
            .tint(.primary)
            .onChange(of: size) { _, now in if now == .rest { typing = false } }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("find-card")
    }

    @ViewBuilder private var content: some View {
        if size == .rest {
            HStack(spacing: Style.gap) {
                Button { size = .home } label: { fieldLook { Text("Search").foregroundStyle(.secondary) } }
                    .buttonStyle(.plain).accessibilityLabel("Search").accessibilityHint("Opens the card")
                    .accessibilityIdentifier("card-open")
                account
            }
            .padding(Style.gap)
            // Capped so the search field and avatar fit the fixed rest height.
            .dynamicTypeSize(...DynamicTypeSize.xLarge)
        } else if let page {
            VStack(spacing: 0) {
                grabber
                pageView(page).id(page)
            }
        } else {
            VStack(spacing: 0) {
                grabber
                HStack(spacing: Style.gap) {
                    field
                    account
                }
                .padding(.horizontal, Style.gap).padding(.bottom, Style.gap)
                if searching {
                    ScrollView { results }.scrollDismissesKeyboard(.interactively)
                } else {
                    home
                }
            }
            // Capped so the rows' words fit their fixed heights.
            .dynamicTypeSize(...DynamicTypeSize.xLarge)
        }
    }

    // MARK: The top of the card

    /// A tap steps the card down a size, and a drag pulls the home list to the full height or pushes the card down.
    private var grabber: some View {
        Capsule().fill(Color.secondary.opacity(0.5))
            .frame(width: Style.grabber.width, height: Style.grabber.height)
            .frame(maxWidth: .infinity).frame(height: Style.gap + Style.grabber.height)
            .contentShape(Rectangle())
            .onTapGesture { stepDown() }
            .gesture(DragGesture(minimumDistance: 4).onEnded { value in
                let moved = value.predictedEndTranslation.height
                if moved < -60, page == nil { size = .tall } else if moved > 60 { stepDown() }
            })
            .accessibilityElement()
            .accessibilityLabel(size == .tall && page == nil ? "Make Smaller" : "Shrink to Search")
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { stepDown() }
            .accessibilityIdentifier("card-handle")
    }

    private func stepDown() {
        if size == .tall, page == nil, !searching { size = .home } else { rest() }
    }

    private func rest() {
        typing = false
        size = .rest
    }

    /// The search field's shape and glyph, around the words or the field.
    private func fieldLook<Inside: View>(@ViewBuilder _ inside: () -> Inside) -> some View {
        HStack(spacing: Style.rowGap) {
            Image(systemName: "magnifyingglass").font(.body.weight(.medium)).foregroundStyle(.secondary)
                .frame(width: Style.glyph).accessibilityHidden(true)
            inside()
            Spacer(minLength: 0)
        }
        .font(.body)
        .padding(.horizontal, Style.rowInset)
        .frame(maxWidth: .infinity).frame(height: Style.control)
        .background(Color.primary.opacity(0.05), in: Capsule())
        .contentShape(Capsule())
    }

    private var field: some View {
        fieldLook {
            TextField("Search", text: $query)
                .focused($typing).submitLabel(.search).autocorrectionDisabled().textInputAutocapitalization(.never)
                .onSubmit { if let first = FindIndex.matches(entries, query: query).first { pick(first) } }
                .accessibilityIdentifier("card-search")
            if !query.isEmpty {
                Button { query = "" } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                        .frame(width: Style.row, height: Style.row).contentShape(Rectangle())
                }
                .buttonStyle(.plain).padding(.trailing, -Style.rowGap)
                .accessibilityLabel("Clear").accessibilityIdentifier("card-search-clear")
            }
        }
    }

    /// The account, sync and Help, which the phone keeps at the top left of every tab.
    private var account: some View {
        Button { query = ""; page = .account; if size == .rest { size = .home } } label: {
            Image(systemName: "person.fill").font(.body.weight(.medium))
                .frame(width: Style.control, height: Style.control)
                .background(Color.primary.opacity(0.08), in: Circle())
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Account and Help").accessibilityIdentifier("account")
    }

    // MARK: Home

    private var home: some View {
        VStack(spacing: 0) {
            if model.taskRole != nil, let store = model.tasks { TodayRows(model: model, store: store) { page = .tasks($0) } }
            GroupHeading(title: "Library", first: model.taskRole == nil)
            RowGroup {
                link("Waypoints", symbol: "mappin.and.ellipse", count: model.state.waypoints.count, page: .waypoints)
                RowLine()
                link("Hikes", symbol: "figure.hiking", count: model.state.hikes.count, page: .hikes)
                RowLine()
                link("Routes", symbol: "point.topleft.down.to.point.bottomright.curvepath", count: model.places.routes.count, page: .routes)
                RowLine()
                link("Trails", symbol: "signpost.right", count: model.trailCatalog.trails.filter { !$0.isPotential }.count, page: .trails)
            }
        }
        .padding(.bottom, Style.gap)
    }

    private func link(_ title: String, symbol: String, count: Int, page next: FindPage) -> some View {
        Button { page = next } label: {
            HStack(spacing: Style.rowGap) {
                Image(systemName: symbol).font(.body.weight(.medium)).frame(width: Style.glyph).accessibilityHidden(true)
                Text(title)
                Spacer(minLength: 0)
                Text("\(count)").font(.subheadline).monospacedDigit().foregroundStyle(.secondary)
                Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary).accessibilityHidden(true)
            }
            .lineLimit(1)
            .padding(.horizontal, Style.rowInset)
            .frame(height: Style.row).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("card-" + title.lowercased())
    }

    // MARK: Search

    private var entries: [FindEntry] { model.findEntries(potentialTrails: showPotentialTrails && model.mapHasPotentialTrails) }

    @ViewBuilder private var results: some View {
        let sections = FindIndex.sections(entries, query: query)
        if sections.isEmpty {
            Text("Nothing by that name.").font(.subheadline).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Style.headingInset).padding(.vertical, Style.gap)
                .accessibilityIdentifier("card-no-results")
        } else {
            VStack(spacing: 0) {
                ForEach(Array(sections.enumerated()), id: \.element.group) { index, section in
                    GroupHeading(title: section.group.title, first: index == 0)
                    RowGroup {
                        ForEach(Array(section.entries.enumerated()), id: \.element.id) { row, entry in
                            if row > 0 { RowLine() }
                            result(entry)
                        }
                    }
                }
            }
            .padding(.bottom, Style.gap)
        }
    }

    private func result(_ entry: FindEntry) -> some View {
        Button { pick(entry) } label: {
            HStack(spacing: Style.rowGap) {
                Image(systemName: entry.group.symbol).font(.body.weight(.medium)).frame(width: Style.glyph).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 0) {
                    Text(entry.name)
                    if !entry.meta.isEmpty { Text(entry.meta).font(.subheadline).monospacedDigit().foregroundStyle(.secondary) }
                }
                Spacer(minLength: 0)
            }
            .lineLimit(1)
            .padding(.horizontal, Style.rowInset)
            .frame(height: entry.meta.isEmpty ? Style.row : Style.rowTall).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("card-result")
    }

    /// A pick shows on the map and opens its page. A place has no page, so the card shrinks to show it.
    private func pick(_ entry: FindEntry) {
        typing = false
        query = ""
        switch entry.target {
        case let .trail(id):
            if let trail = model.trailCatalog.trails.first(where: { $0.id == id }) { model.focus(on: trail.line[trail.line.count / 2]) }
            model.selectedTrail = id
        case let .place(coordinate):
            model.focus(on: coordinate)
            size = .rest
        case let .route(id):
            model.selectedRoute = id
            page = .route(id)
        case let .waypoint(id):
            if let waypoint = model.state.waypoints.first(where: { $0.id == id }) { model.focus(on: waypoint.coordinate) }
            page = .waypoint(id)
        case let .task(id):
            page = .tasks(id)
        }
    }

    // MARK: Pages

    /// The lists bring their own stacks; a page that doesn't gets one here.
    @ViewBuilder private func pageView(_ page: FindPage) -> some View {
        let back = { self.page = nil }
        switch page {
        case let .tasks(id):
            if let store = model.tasks { TasksSheet(model: model, store: store, opening: id).environment(\.panelBack, back) }
        case .waypoints:
            BrowsePanel(model: model, tab: .mine, page: .constant(.waypoints), finishHike: finishHike).environment(\.panelBack, back)
        case .hikes:
            BrowsePanel(model: model, tab: .mine, page: .constant(.hikes), finishHike: finishHike).environment(\.panelBack, back)
        case .routes:
            BrowsePanel(model: model, tab: .mine, page: .constant(.routes), finishHike: finishHike).environment(\.panelBack, back)
        case .trails:
            NavigationStack { TrailList(model: model).panelPage().toolbar { backMark(back) } }
        case .account:
            NavigationStack { AccountView(model: model) { rest() }.panelPage().toolbar { backMark(back) } }
        case .trail:
            NavigationStack { TrailDetail(model: model).panelPage().toolbar { closeMark } }
        case let .waypoint(id):
            NavigationStack { WaypointDetail(model: model, waypointID: id) { rest() }.panelPage().toolbar { closeMark } }
        case let .route(id):
            NavigationStack { RouteDetail(model: model, routeID: id) { rest() }.panelPage().toolbar { closeMark } }
        }
    }

    private func backMark(_ back: @escaping () -> Void) -> some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            Button(action: back) { Image(systemName: "chevron.left").font(.body.weight(.medium)) }
                .accessibilityLabel("Back").accessibilityIdentifier("card-back")
        }
    }

    private var closeMark: some ToolbarContent {
        ToolbarItem(placement: .primaryAction) {
            Button(action: closeDetail) { Image(systemName: "xmark").font(.body.weight(.medium)) }
                .accessibilityLabel("Close").accessibilityIdentifier("card-close")
        }
    }
}

/// Rows in one rounded group inside the card, 8 in from its edge, so the corners are concentric with the card's.
struct RowGroup<Rows: View>: View {
    @ViewBuilder var rows: Rows

    var body: some View {
        VStack(spacing: 0) { rows }
            .background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: Style.cardRadius, style: .continuous))
            .padding(.horizontal, Style.gap)
    }
}

/// The hairline between two rows, from where their words start. It takes no height, so rows keep theirs.
struct RowLine: View {
    var body: some View {
        Color.clear.frame(height: 0)
            .overlay(alignment: .top) { Rectangle().fill(Color.primary.opacity(0.12)).frame(height: 1) } // layout-ok: a hairline
            .padding(.leading, Style.rowInset + Style.glyph + Style.rowGap)
    }
}

/// What's due today, the first three, with the weather over them and the way to all the work under them.
private struct TodayRows: View {
    @ObservedObject var model: AppModel
    @ObservedObject var store: TaskStore
    var open: (String?) -> Void
    @State private var checks = 0

    private var due: [WorkTask] {
        store.role == .assigner ? store.board.groups(on: store.today).due : store.board.today(for: store.me, on: store.today)
    }

    var body: some View {
        let due = due
        GroupHeading(title: "Today", first: true) { WeatherLine(model: model) }
        RowGroup {
            ForEach(due.prefix(3)) { task in
                row(task)
                RowLine()
            }
            Button { open(nil) } label: {
                HStack(spacing: Style.rowGap) {
                    Image(systemName: "checklist").font(.body.weight(.medium)).frame(width: Style.glyph).accessibilityHidden(true)
                    Text(due.isEmpty ? "Nothing Due Today" : "All Tasks")
                    Spacer(minLength: 0)
                    if due.count > 3 { Text("\(due.count) due").font(.subheadline).monospacedDigit().foregroundStyle(.secondary) }
                    Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary).accessibilityHidden(true)
                }
                .lineLimit(1)
                .padding(.horizontal, Style.rowInset)
                .frame(height: Style.row).contentShape(Rectangle())
            }
            .buttonStyle(.plain).accessibilityIdentifier("card-tasks")
        }
        .sensoryFeedback(.success, trigger: checks)
    }

    private func row(_ task: WorkTask) -> some View {
        let who = store.role == .assigner ? store.name(of: task.assignee) ?? "No one" : nil
        let overdue = task.dueOn.flatMap { $0 < store.today ? store.dueText($0) : nil }
        let facts = [store.placeText(task.place), who, overdue].compactMap { $0 }.joined(separator: " · ")
        return HStack(spacing: 0) {
            Button { if store.checkOff(task.id) != nil { checks += 1 } } label: {
                // On the rows' icon keyline, with the whole leading part of the row to tap.
                Image(systemName: "circle").font(.title3.weight(.light))
                    .frame(width: Style.glyph).padding(.leading, Style.rowInset).padding(.trailing, Style.rowGap)
                    .frame(height: Style.rowTall).contentShape(Rectangle())
            }
            .buttonStyle(.plain).accessibilityLabel("Mark Done").accessibilityIdentifier("task-check")
            Button { open(task.id) } label: {
                VStack(alignment: .leading, spacing: 0) {
                    Text(task.title)
                    if !facts.isEmpty { Text(facts).font(.subheadline).foregroundStyle(.secondary) }
                }
                .lineLimit(1)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.trailing, Style.rowInset)
                .frame(height: Style.rowTall).contentShape(Rectangle())
            }
            .buttonStyle(.plain).accessibilityIdentifier("task-row")
        }
    }
}

/// The map's trails by name, in the card. A tap selects the trail on the map, which opens its page.
struct TrailList: View {
    @ObservedObject var model: AppModel
    @AppStorage(MapSettings.showPotentialTrails) private var showPotentialTrails = false

    var body: some View {
        let trails = model.trailCatalog.trails.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        let potential = showPotentialTrails && model.mapHasPotentialTrails ? trails.filter(\.isPotential) : []
        List {
            if trails.isEmpty {
                ContentUnavailableView("No Trails", systemImage: "signpost.right", description: Text("This map has no trails."))
            }
            Section { ForEach(trails.filter { !$0.isPotential }) { row($0) } }
            if !potential.isEmpty { Section("Potential Trails") { ForEach(potential) { row($0) } } }
        }
        .navigationTitle("Trails").navigationBarTitleDisplayMode(.inline)
        .accessibilityIdentifier("trail-list")
    }

    private func row(_ trail: MapTrail) -> some View {
        Button {
            model.focus(on: trail.line[trail.line.count / 2])
            model.selectedTrail = trail.id
        } label: {
            HStack(spacing: Style.gap) {
                Text(trail.name)
                Spacer(minLength: 0)
                Text("\(HikeFormat.distance(trail.lengthMeters)) mi").font(.subheadline).monospacedDigit().foregroundStyle(.secondary)
                Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary).accessibilityHidden(true)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("trail-row")
    }
}
