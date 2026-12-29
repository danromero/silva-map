import Foundation

/// One thing the iPad card's search finds: a trail, a place, a saved route, a waypoint or a task.
struct FindEntry: Identifiable, Equatable {
    /// In the order the list shows them, the hosted map's (`GROUPS` in cloud/src/client/find.ts) with tasks after.
    enum Group: Int, CaseIterable {
        case trails, potentialTrails, places, routes, waypoints, tasks

        var title: String {
            switch self {
            case .trails: return "Trails"
            case .potentialTrails: return "Potential Trails"
            case .places: return "Places"
            case .routes: return "Routes"
            case .waypoints: return "Waypoints"
            case .tasks: return "Tasks"
            }
        }

        var symbol: String {
            switch self {
            case .trails, .potentialTrails: return "signpost.right"
            case .places: return "mappin.circle"
            case .routes: return "point.topleft.down.to.point.bottomright.curvepath"
            case .waypoints: return "mappin.and.ellipse"
            case .tasks: return "checklist"
            }
        }
    }

    enum Target: Equatable {
        case trail(String), place(Coordinate), route(String), waypoint(UUID), task(String)
    }

    let id: String
    let name: String
    /// The line under the name: a length, a date, who and where.
    var meta = ""
    let group: Group
    /// Earlier names, and note text, that should still find this one.
    var aliases: [String] = []
    let target: Target
}

/// The hosted map's search rules (`findMatches` in cloud/src/client/find.ts): names or aliases containing what was typed,
/// whatever the case, in group order, names starting with it first, then by name with numbers in order.
enum FindIndex {
    static func matches(_ entries: [FindEntry], query: String) -> [FindEntry] {
        let wanted = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !wanted.isEmpty else { return [] }
        let later = { (entry: FindEntry) in entry.name.lowercased().hasPrefix(wanted) ? 0 : 1 }
        return entries.filter { entry in ([entry.name] + entry.aliases).contains { $0.lowercased().contains(wanted) } }
            .sorted { a, b in
                if a.group != b.group { return a.group.rawValue < b.group.rawValue }
                if later(a) != later(b) { return later(a) < later(b) }
                return a.name.localizedStandardCompare(b.name) == .orderedAscending
            }
    }

    /// The matches under their groups' names, for the list.
    static func sections(_ entries: [FindEntry], query: String) -> [(group: FindEntry.Group, entries: [FindEntry])] {
        let found = matches(entries, query: query)
        return FindEntry.Group.allCases.compactMap { group in
            let inGroup = found.filter { $0.group == group }
            return inGroup.isEmpty ? nil : (group, inGroup)
        }
    }
}

extension AppModel {
    /// Everything search covers now. Potential trails only while their layer shows them, so a pick is always on the map.
    func findEntries(potentialTrails: Bool) -> [FindEntry] {
        var entries: [FindEntry] = []
        let catalog = trailCatalog
        for trail in catalog.trails where !trail.isPotential || potentialTrails {
            entries.append(FindEntry(id: "trail-" + trail.id, name: trail.name, meta: "\(HikeFormat.distance(trail.lengthMeters)) mi",
                                     group: trail.isPotential ? .potentialTrails : .trails, aliases: trail.earlierNames, target: .trail(trail.id)))
        }
        for (index, place) in catalog.places.enumerated() {
            entries.append(FindEntry(id: "place-\(index)", name: place.name, group: .places, target: .place(place.coordinate)))
        }
        for route in places.routes {
            entries.append(FindEntry(id: "route-" + route.id, name: route.name, meta: "\(HikeFormat.distance(route.distanceMeters)) mi",
                                     group: .routes, target: .route(route.id)))
        }
        for waypoint in state.waypoints {
            entries.append(FindEntry(id: "waypoint-" + waypoint.id.uuidString, name: waypoint.name,
                                     meta: waypoint.createdAt.formatted(date: .abbreviated, time: .omitted), group: .waypoints,
                                     target: .waypoint(waypoint.id)))
        }
        if taskRole != nil, let store = tasks {
            for task in store.board.tasks.values where task.status == .open || task.status == .reported {
                let facts = [store.placeText(task.place), task.dueOn.map(store.dueText)].compactMap { $0 }
                entries.append(FindEntry(id: "task-" + task.id, name: task.title, meta: facts.joined(separator: " · "), group: .tasks,
                                         aliases: task.detail.isEmpty ? [] : [task.detail], target: .task(task.id)))
            }
        }
        return entries
    }
}
