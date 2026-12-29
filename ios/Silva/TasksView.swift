import CoreLocation
import SwiftUI

// The task screens. A worker gets Today: what's due, what's done, what's coming. An assigner gets all the work, grouped.
// Everything shown comes from the phone's own copy, so it opens at once with no signal.

private struct TaskLink: Hashable { var id: String }

extension TaskStore {
    func repeatText(_ days: Int) -> String { days == 1 ? "Every day" : "Every \(days) days" }

    func dueText(_ day: String) -> String {
        let label = TaskDay.label(day, today: today)
        return "Due " + (["Today", "Tomorrow", "Yesterday"].contains(label) ? label.lowercased() : label)
    }

    /// A place as one line: its name, or what kind of place it is.
    func placeText(_ place: TaskPlace) -> String? {
        if let name = place.name { return name }
        switch place.kind {
        case "zone": return place.id.map { $0.allSatisfy(\.isNumber) ? "Zone \($0)" : $0 }
        case "trail": return "A trail"
        default: return place.coordinate == nil ? nil : "Marked on the map"
        }
    }

    func when(_ done: TaskCheckOff) -> String {
        done.doneOn == today ? done.date.formatted(date: .omitted, time: .shortened) : TaskDay.label(done.doneOn, today: today)
    }
}

extension TaskDraft: Identifiable {
    /// A new task on a trail, for the only worker when there's just one.
    @MainActor init(trail: MapTrail, for store: TaskStore) {
        self.init(store: store)
        place = TaskPlace(kind: "trail", id: trail.id, name: trail.name, latitude: trail.line[trail.line.count / 2].latitude,
                          longitude: trail.line[trail.line.count / 2].longitude)
    }

    @MainActor init(store: TaskStore) {
        self.init()
        assignee = store.workers.count == 1 ? store.workers[0].email : nil
    }

    /// A report on its way to becoming a task. It keeps its words, place and photo.
    @MainActor init(accepting report: WorkTask, store: TaskStore) {
        self.init(report)
        assignee = store.workers.count == 1 ? store.workers[0].email : nil
    }
}

struct TasksSheet: View {
    @ObservedObject var model: AppModel
    @ObservedObject var store: TaskStore
    /// A task to open straight to, from its mark on the map.
    var opening: String?
    @State private var path: [TaskLink] = []
    @Environment(\.dismiss) private var dismiss
    /// In the panel over the map, closing it; as a sheet, dismissing it.
    @Environment(\.panelClose) private var panelClose
    private func close() { if let panelClose { panelClose() } else { dismiss() } }

    var body: some View {
        NavigationStack(path: $path) {
            TaskList(model: model, store: store)
                .navigationDestination(for: TaskLink.self) { TaskDetail(model: model, store: store, taskID: $0.id) { close() }.panelPage() }
                .panelPage()
                // The same header as Layers and Mine: the account at the left, the title, and Done.
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    PanelLead(model: model) { close() }
                    DoneButton()
                }
        }
        .tint(.primary)
        .onAppear { if let opening, path.isEmpty { path = [TaskLink(id: opening)] } }
        // Someone whose part in tasks has ended has nothing to see here.
        .onChange(of: model.taskRole) { _, role in if role == nil { close() } }
    }
}

/// One line of work: a large mark to check it off, and the rest opens its page.
private struct TaskRow: View {
    let id: String
    let title: String
    var subtitle = ""
    var checked = false
    var toggle: (() -> Void)?
    var note: (() -> Void)?

    var body: some View {
        NavigationLink(value: TaskLink(id: id)) {
            HStack(spacing: 4) {
                if let toggle {
                    // Big enough to hit with gloves on, and apart from the row's own tap.
                    Button(action: toggle) {
                        Image(systemName: checked ? "checkmark.circle.fill" : "circle")
                            .font(.title.weight(.light)).foregroundStyle(checked ? Color.secondary : Color.primary)
                            .frame(minWidth: 52, minHeight: 52).contentShape(Rectangle())
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel(checked ? "Mark Not Done" : "Mark Done")
                    .accessibilityIdentifier(checked ? "task-uncheck" : "task-check")
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).foregroundStyle(checked ? Color.secondary : Color.primary)
                    if !subtitle.isEmpty { Text(subtitle).font(.subheadline).foregroundStyle(.secondary) }
                }
                .padding(.leading, toggle == nil ? 0 : 4).padding(.vertical, 4)
                Spacer(minLength: 0)
                if let note {
                    Button(action: note) {
                        Image(systemName: "square.and.pencil").font(.body.weight(.medium)).foregroundStyle(Color.primary)
                            .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.borderless).accessibilityLabel("Add Note or Photo").accessibilityIdentifier("task-note")
                }
            }
        }
        // Named, or the row takes the name of the button inside it.
        .accessibilityIdentifier("task-row")
        .listRowInsets(EdgeInsets(top: 4, leading: toggle == nil ? 20 : 8, bottom: 4, trailing: 16))
    }
}

private struct TaskList: View {
    @ObservedObject var model: AppModel
    @ObservedObject var store: TaskStore
    @State private var draft: TaskDraft?
    @State private var reporting = false
    @State private var noting: TaskDone?
    @State private var takingBack: TaskDone?
    @State private var checks = 0

    private var assigner: Bool { store.role == .assigner }

    var body: some View {
        List {
            if let issue = store.issue { Section { Text(issue).accessibilityIdentifier("tasks-issue") } }
            if assigner { everything } else { mine }
        }
        .navigationTitle(assigner ? "Tasks" : "Today")
        .accessibilityIdentifier("task-list")
        .refreshable { await store.sync(userAsked: true) }
        // Only for checking off, which has just moved a row in front of you.
        .sensoryFeedback(.success, trigger: checks)
        .toolbar {
            // As in Mail: a quiet line in the bottom bar, always in view, with the one action beside it.
            statusItem
            ToolbarItemGroup(placement: .bottomBar) {
                Spacer()
                if assigner {
                    Button("New Task") { draft = TaskDraft(store: store) }.accessibilityIdentifier("new-task")
                } else {
                    Button("Report") { reporting = true }.accessibilityIdentifier("new-report")
                }
            }
        }
        .sheet(item: $draft) { TaskEditor(model: model, store: store, draft: $0, heading: store.board.tasks[$0.id] == nil ? "New Task" : "Accept Report") }
        .sheet(isPresented: $reporting) { ReportSheet(model: model, store: store) }
        .sheet(item: $noting) { CheckOffNoteSheet(store: store, done: $0) }
        .confirmationDialog("Mark this not done?", isPresented: Binding(get: { takingBack != nil }, set: { if !$0 { takingBack = nil } }), titleVisibility: .visible) {
            Button("Mark Not Done", role: .destructive) { if let takingBack { store.takeBack(takingBack.id) } }
            Button("Keep", role: .cancel) { }
        } message: {
            Text("Its note and photo go with it.")
        }
    }

    // MARK: A worker's day

    @ViewBuilder private var mine: some View {
        let today = store.today, me = store.me
        let due = store.board.today(for: me, on: today)
        let done = store.board.doneToday(for: me, on: today)
        let upcoming = store.board.upcoming(for: me, on: today)
        let reports = store.board.reports(by: me, at: store.clock().timeIntervalSince1970 * 1000)
        if due.isEmpty && done.isEmpty && upcoming.isEmpty && reports.isEmpty {
            ContentUnavailableView("Nothing to Do", systemImage: "checkmark.circle", description: Text("Work assigned to you appears here."))
        } else {
            Section {
                if due.isEmpty { Text("Nothing due today.").foregroundStyle(.secondary).accessibilityIdentifier("nothing-due") }
                ForEach(due) { task in open(task, facts: [task.dueOn.flatMap { $0 < today ? store.dueText($0) : nil }, store.placeText(task.place)]) }
            }
            if !done.isEmpty { Section("Done") { ForEach(done) { finished($0, who: false) } } }
            if !upcoming.isEmpty {
                Section("Upcoming") {
                    ForEach(upcoming) { task in open(task, facts: [task.dueOn.map(store.dueText), store.placeText(task.place)]) }
                }
            }
            if !reports.isEmpty {
                Section("Reported") {
                    ForEach(reports) { TaskRow(id: $0.id, title: $0.title, subtitle: $0.status == .dismissed ? "Dismissed" : "Waiting for an answer") }
                }
            }
        }
    }

    // MARK: All the work

    @ViewBuilder private var everything: some View {
        let today = store.today
        let groups = store.board.groups(on: today)
        if groups.isEmpty {
            ContentUnavailableView("No Tasks", systemImage: "checklist", description: Text("Tap New Task to assign work."))
        } else {
            if !groups.reports.isEmpty {
                Section("Reports") {
                    ForEach(groups.reports) { report in
                        TaskRow(id: report.id, title: report.title,
                                subtitle: line([store.name(of: report.createdBy), TaskDay.label(TaskDay.string(Date(timeIntervalSince1970: report.createdAt / 1000), in: store.timeZone()), today: today),
                                                store.placeText(report.place)]))
                            .swipeActions {
                                Button("Dismiss", role: .destructive) { store.dismiss(report.id) }
                                Button("Accept") { draft = TaskDraft(accepting: report, store: store) }
                            }
                    }
                }
            }
            if !groups.due.isEmpty { Section("Today") { ForEach(groups.due) { open($0, facts: whoAndWhen($0)) } } }
            if !groups.later.isEmpty { Section("Later") { ForEach(groups.later) { open($0, facts: whoAndWhen($0)) } } }
            if !groups.routine.isEmpty {
                Section("Routine") {
                    ForEach(groups.routine) { task in
                        open(task, facts: [store.name(of: task.assignee) ?? "No one", task.everyDays.map(store.repeatText), task.dueOn.map(store.dueText)])
                    }
                }
            }
            if !groups.done.isEmpty { Section("Recently Done") { ForEach(groups.done) { finished($0, who: true) } } }
        }
    }

    private func whoAndWhen(_ task: WorkTask) -> [String?] {
        [store.name(of: task.assignee) ?? "No one", task.dueOn.map(store.dueText), task.isRoutine ? task.everyDays.map(store.repeatText) : nil, store.placeText(task.place)]
    }

    private func line(_ facts: [String?]) -> String { facts.compactMap { $0 }.joined(separator: " · ") }

    private func open(_ task: WorkTask, facts: [String?]) -> some View {
        TaskRow(id: task.id, title: task.title, subtitle: line(facts), toggle: {
            if store.checkOff(task.id) != nil { checks += 1 }
        })
    }

    private func finished(_ done: TaskDone, who: Bool) -> some View {
        let mine = done.checkOff.doneBy == store.me
        let facts = [who ? store.name(of: done.checkOff.doneBy) : nil, store.when(done.checkOff), done.checkOff.photoHash == nil ? nil : "Photo",
                     done.checkOff.note.isEmpty ? nil : done.checkOff.note]
        let bare = done.checkOff.note.isEmpty && done.checkOff.photoHash == nil
        // Something written or photographed isn't lost to a stray tap.
        let toggle: (() -> Void)? = mine || assigner ? { if bare { store.takeBack(done.id) } else { takingBack = done } } : nil
        let note: (() -> Void)? = mine && bare ? { noting = done } : nil
        return TaskRow(id: done.task.id, title: done.task.title, subtitle: line(facts), checked: true, toggle: toggle, note: note)
    }

    /// Plain words, not a glass capsule, so the line doesn't read as a button.
    @ToolbarContentBuilder private var statusItem: some ToolbarContent {
        if #available(iOS 26.0, *) {
            ToolbarItem(placement: .status) { status }.sharedBackgroundVisibility(.hidden)
        } else {
            ToolbarItem(placement: .status) { status }
        }
    }

    /// A quiet line: what's still to go up, or when the list was last read.
    private var status: some View {
        let waiting = store.waiting
        var text = ""
        if waiting > 0 {
            text = waiting == 1 ? "1 change waiting to upload" : "\(waiting) changes waiting to upload"
        } else if let read = store.state.pulledAt {
            text = "Updated " + (Calendar.current.isDateInToday(read) ? read.formatted(date: .omitted, time: .shortened)
                                 : read.formatted(date: .abbreviated, time: .shortened))
        }
        return Text(text).font(.footnote).foregroundStyle(.secondary).monospacedDigit().lineLimit(2).multilineTextAlignment(.center)
            .accessibilityIdentifier("tasks-status")
    }
}

private struct TaskDetail: View {
    @ObservedObject var model: AppModel
    @ObservedObject var store: TaskStore
    let taskID: String
    var collapse: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var draft: TaskDraft?
    @State private var editingReport = false
    @State private var noting: TaskDone?
    @State private var confirmDelete = false
    @State private var photos: [String: URL] = [:]
    @State private var checks = 0

    var body: some View {
        if let task = store.board.tasks[taskID] {
            let assigner = store.role == .assigner
            let history = store.board.history(of: taskID)
            let isReport = task.status == .reported || task.status == .dismissed
            let ownReport = task.status == .reported && task.createdBy == store.me
            List {
                Section {
                    // Long titles wrap here instead of truncating in the title bar.
                    Text(task.title).font(.headline)
                    if !task.detail.isEmpty { Text(task.detail) }
                }
                Section {
                    if task.status == .done { LabeledContent("Status", value: "Done") }
                    if task.status == .dismissed { LabeledContent("Status", value: "Dismissed") }
                    if task.status == .reported { LabeledContent("Status", value: "Waiting for an answer") }
                    if task.status == .open, let due = task.dueOn { LabeledContent("Due", value: TaskDay.label(due, today: store.today)) }
                    if task.isRoutine, let every = task.everyDays { LabeledContent("Repeats", value: store.repeatText(every)) }
                    if let place = store.placeText(task.place) { LabeledContent("Where", value: place) }
                    if !isReport, assigner || task.assignee != store.me { LabeledContent("For", value: store.name(of: task.assignee) ?? "No one") }
                    if let from = store.name(of: task.createdBy), assigner || task.createdBy != store.me {
                        LabeledContent(isReport ? "Reported By" : "From", value: from)
                    }
                }
                if let hash = task.photoHash, let url = photos[hash] { photo(url) }
                if model.canShowOnMap(task) {
                    Section {
                        Button("Show on Map") { model.showOnMap(task); collapse() }.accessibilityIdentifier("task-show-on-map")
                    }
                }
                actions(task, latest: history.first, assigner: assigner, ownReport: ownReport)
                if !history.isEmpty {
                    Section("Done") {
                        ForEach(history) { done in
                            VStack(alignment: .leading, spacing: 4) {
                                Text([store.name(of: done.doneBy), done.date.formatted(date: .abbreviated, time: .shortened)].compactMap { $0 }.joined(separator: " · "))
                                if !done.note.isEmpty { Text(done.note).font(.subheadline).foregroundStyle(.secondary) }
                            }
                            if let hash = done.photoHash, let url = photos[hash] {
                                WaypointPhoto(url: url, maxPixels: 1200)
                                    .frame(maxWidth: .infinity).clipShape(RoundedRectangle(cornerRadius: 8)).accessibilityLabel("Photo")
                            }
                        }
                    }
                }
                if assigner || ownReport {
                    Section {
                        Button(ownReport && !assigner ? "Withdraw Report" : isReport ? "Delete Report" : "Delete Task", role: .destructive) { confirmDelete = true }
                            .foregroundStyle(.red).accessibilityIdentifier("delete-task")
                    }
                }
            }
            .navigationTitle(isReport ? "Report" : "Task").navigationBarTitleDisplayMode(.inline)
            .accessibilityIdentifier("task-detail")
            .sensoryFeedback(.success, trigger: checks)
            .toolbar {
                if assigner && !isReport {
                    ToolbarItem(placement: .primaryAction) { Button("Edit") { draft = TaskDraft(task) }.accessibilityIdentifier("edit-task") }
                } else if ownReport {
                    ToolbarItem(placement: .primaryAction) { Button("Edit") { editingReport = true }.accessibilityIdentifier("edit-report") }
                }
            }
            .sheet(item: $draft) { TaskEditor(model: model, store: store, draft: $0, heading: task.status == .reported ? "Accept Report" : "Edit Task") }
            .sheet(isPresented: $editingReport) { ReportSheet(model: model, store: store, existing: task) }
            .sheet(item: $noting) { CheckOffNoteSheet(store: store, done: $0) }
            .confirmationDialog(ownReport && !assigner ? "Withdraw this report?" : isReport ? "Delete this report?" : "Delete this task?", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button(ownReport && !assigner ? "Withdraw Report" : isReport ? "Delete Report" : "Delete Task", role: .destructive) {
                    let removed = ownReport && !assigner ? store.withdraw(task.id) : store.delete(task.id)
                    if removed { dismiss() }
                }
                Button("Keep", role: .cancel) { }
            } message: {
                if assigner { Text("It's removed for everyone.") }
            }
            // A photo taken on another phone may not have arrived yet. It's simply absent until it has.
            .task(id: ([task.photoHash] + history.map(\.photoHash)).compactMap { $0 }) {
                for hash in ([task.photoHash] + history.map(\.photoHash)).compactMap({ $0 }) where photos[hash] == nil {
                    if let url = await store.photo(hash) { photos[hash] = url }
                }
            }
        } else {
            ContentUnavailableView("No Longer Here", systemImage: "checklist", description: Text("It was removed or given to someone else."))
        }
    }

    private func photo(_ url: URL) -> some View {
        Section {
            WaypointPhoto(url: url, maxPixels: 1200)
                .frame(maxWidth: .infinity).clipShape(RoundedRectangle(cornerRadius: 8))
                .accessibilityLabel("Photo").accessibilityIdentifier("task-photo")
                .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
        }
    }

    @ViewBuilder private func actions(_ task: WorkTask, latest: TaskCheckOff?, assigner: Bool, ownReport: Bool) -> some View {
        let mayCheck = task.status == .open && (assigner || task.assignee == store.me)
        // A finished task's check-off, or today's on a routine one. An old round of routine work isn't offered for taking back.
        let mayTakeBack = latest.map { store.mayTakeBack($0) && (task.status == .done || $0.doneOn == store.today) } ?? false
        if mayCheck || mayTakeBack || (assigner && task.status != .open) {
            Section {
                if mayCheck {
                    Button("Mark Done") { if store.checkOff(task.id) != nil { checks += 1 } }.accessibilityIdentifier("task-mark-done")
                }
                if let latest, mayTakeBack {
                    if latest.doneBy == store.me { Button(latest.note.isEmpty && latest.photoHash == nil ? "Add Note or Photo" : "Change Note or Photo") { noting = TaskDone(checkOff: latest, task: task) } }
                    Button("Mark Not Done") { store.takeBack(latest.id) }.accessibilityIdentifier("task-mark-not-done")
                }
                if assigner && task.status == .reported {
                    Button("Accept") { draft = TaskDraft(accepting: task, store: store) }.accessibilityIdentifier("accept-report")
                    Button("Dismiss") { if store.dismiss(task.id) { dismiss() } }.accessibilityIdentifier("dismiss-report")
                }
                if assigner && (task.status == .done || task.status == .dismissed) {
                    Button("Reopen") { store.reopen(task.id) }.accessibilityIdentifier("reopen-task")
                }
            }
        }
    }
}

/// A photo to go with a report or a check-off: none yet, or the one just taken. The sheet it's in opens the camera.
private struct PhotoField: View {
    @Binding var image: UIImage?
    @Binding var cameraOpen: Bool
    @State private var denied = false

    var body: some View {
        Section {
            if let image {
                Image(uiImage: image).resizable().scaledToFit()
                    .frame(maxWidth: .infinity, maxHeight: 240).clipShape(RoundedRectangle(cornerRadius: 8))
                    .accessibilityLabel("Photo")
                Button("Remove Photo", role: .destructive) { self.image = nil }.foregroundStyle(.red)
            } else {
                Button { take() } label: { Label("Take Photo", systemImage: "camera") }.accessibilityIdentifier("task-take-photo")
            }
        } footer: {
            if denied { Text("Turn on camera access in Settings to take photos.") }
        }
    }

    private func take() {
        #if targetEnvironment(simulator)
        image = .simulatedPhoto
        #else
        if cameraDenied || !UIImagePickerController.isSourceTypeAvailable(.camera) { denied = true } else { cameraOpen = true }
        #endif
    }
}

private extension View {
    /// The system camera over a sheet, for `PhotoField`.
    func taskCamera(isOpen: Binding<Bool>, image: Binding<UIImage?>) -> some View {
        fullScreenCover(isPresented: isOpen) {
            CameraPicker { taken in
                if let taken { image.wrappedValue = taken }
                isOpen.wrappedValue = false
            }
            .ignoresSafeArea()
        }
    }
}

/// Adds a note or a photo to something already checked off. Neither is ever asked for.
private struct CheckOffNoteSheet: View {
    @ObservedObject var store: TaskStore
    let done: TaskDone
    @Environment(\.dismiss) private var dismiss
    @State private var note = ""
    @State private var image: UIImage?
    @State private var cameraOpen = false
    @State private var saving = false
    @FocusState private var focused: Bool

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Note", text: $note, axis: .vertical).lineLimit(2...6).focused($focused)
                        .accessibilityIdentifier("check-off-note")
                } header: {
                    Text(done.task.title)
                }
                PhotoField(image: $image, cameraOpen: $cameraOpen)
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("Note").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        saving = true
                        Task {
                            let photo = await TaskStore.encodedPhoto(image)
                            saving = false
                            if store.annotate(done.id, note: note, photo: photo) != nil { dismiss() }
                        }
                    }
                    .disabled(saving || note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && image == nil && done.checkOff.note.isEmpty)
                    .accessibilityIdentifier("save-check-off-note")
                }
            }
        }
        .tint(.primary)
        .presentationDetents([.medium, .large])
        .taskCamera(isOpen: $cameraOpen, image: $image)
        .onAppear { note = done.checkOff.note; focused = true }
    }
}

/// Something found on the property, with a photo and the spot, for an assigner to accept or dismiss.
/// Also opened from the map's Report button, for a worker.
struct ReportSheet: View {
    @ObservedObject var model: AppModel
    @ObservedObject var store: TaskStore
    var existing: WorkTask?
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var detail = ""
    @State private var image: UIImage?
    @State private var cameraOpen = false
    @State private var fix: CLLocation?
    @State private var saving = false
    @FocusState private var focused: Bool

    private var location: String {
        if let existing { return store.placeText(existing.place).map { "Where: " + $0 } ?? "No location" }
        if model.gps.denied { return "Location access is off, so this has no spot." }
        return fix.map { "Location ±\(Int(ceil($0.horizontalAccuracy * 3.28084))) ft" } ?? "Waiting for GPS…"
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("What did you find?", text: $title, axis: .vertical).lineLimit(1...3).focused($focused)
                        .accessibilityIdentifier("report-title")
                    TextField("Details", text: $detail, axis: .vertical).lineLimit(2...6).accessibilityIdentifier("report-detail")
                } footer: {
                    Text(location).monospacedDigit().accessibilityIdentifier("report-location")
                }
                PhotoField(image: $image, cameraOpen: $cameraOpen)
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle(existing == nil ? "Report" : "Edit Report").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save", action: save).disabled(saving || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        .accessibilityIdentifier("save-report")
                }
            }
        }
        .tint(.primary)
        .taskCamera(isOpen: $cameraOpen, image: $image)
        .onAppear {
            title = existing?.title ?? ""
            detail = existing?.detail ?? ""
            fix = model.taskFix
            focused = true
            if existing == nil { model.gps.request() }
        }
        // Keep the first location, so walking on while typing doesn't move the spot.
        .onChange(of: model.latestFix) { _, _ in if fix == nil { fix = model.taskFix } }
    }

    private func save() {
        var place = existing?.place ?? TaskPlace()
        if existing == nil, let fix {
            let spot = Coordinate(latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude)
            place = TaskPlace(kind: "point", name: model.zone(at: spot)?.title, latitude: spot.latitude, longitude: spot.longitude)
        }
        saving = true
        Task {
            let photo = await TaskStore.encodedPhoto(image)
            saving = false
            if store.report(id: existing?.id ?? TaskOp.newID(), title: title, detail: detail, place: place,
                            photo: photo, photoHash: existing?.photoHash) { dismiss() }
        }
    }
}

/// Adds a task, changes one, or accepts a report as one.
struct TaskEditor: View {
    private enum Spot: Hashable { case nowhere, named, here, trail, kept }

    @ObservedObject var model: AppModel
    @ObservedObject var store: TaskStore
    @State var draft: TaskDraft
    var heading: String
    @Environment(\.dismiss) private var dismiss
    @State private var hasDue = false
    @State private var due = Date()
    @State private var spot = Spot.nowhere
    @State private var placeName = ""
    @State private var here: Coordinate?
    @State private var trailID: String?
    @State private var original = TaskPlace()
    @State private var loaded = false
    @FocusState private var focused: Bool

    /// The usual intervals, and whatever this task already has.
    private var intervals: [Int] {
        Array(Set([1, 2, 3, 7, 14, 30, 60, 90, 180, 365] + [draft.everyDays].compactMap { $0 })).sorted()
    }

    private var people: [TaskPerson] {
        let known = store.state.people.sorted { ($0.role == .worker ? 0 : 1, $0.name) < ($1.role == .worker ? 0 : 1, $1.name) }
        guard let assignee = draft.assignee, !known.contains(where: { $0.email == assignee }) else { return known }
        return known + [TaskPerson(email: assignee, name: store.name(of: assignee) ?? assignee, role: .worker)]
    }

    private var trails: [MapTrail] { model.trailCatalog.trails.filter { !$0.isPotential || $0.id == trailID }.sorted { $0.name < $1.name } }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Title", text: $draft.title, axis: .vertical).lineLimit(1...3).focused($focused)
                        .accessibilityIdentifier("task-title")
                    TextField("Details", text: $draft.detail, axis: .vertical).lineLimit(2...6).accessibilityIdentifier("task-details")
                }
                Section {
                    Picker("For", selection: $draft.assignee) {
                        Text("No One").tag(String?.none)
                        ForEach(people) { Text($0.name).tag(Optional($0.email)) }
                    }
                    .accessibilityIdentifier("task-assignee")
                    Picker("Repeat", selection: $draft.everyDays) {
                        Text("Never").tag(Int?.none)
                        ForEach(intervals, id: \.self) { Text(store.repeatText($0)).tag(Optional($0)) }
                    }
                    .accessibilityIdentifier("task-repeat")
                    // The app's tint is white in dark mode, which would hide the switch's white knob.
                    Toggle(draft.everyDays == nil ? "Due Date" : "First Due", isOn: $hasDue).tint(.silvaSwitch).accessibilityIdentifier("task-has-due")
                    if hasDue { DatePicker("Date", selection: $due, displayedComponents: .date).accessibilityIdentifier("task-due") }
                } footer: {
                    if !hasDue { Text(draft.everyDays == nil ? "With no date, it's on the list until it's done." : "With no date, it's on the list now, then repeats from the day it's done.") }
                }
                Section {
                    Picker("Where", selection: $spot) {
                        Text("None").tag(Spot.nowhere)
                        Text("Named Place").tag(Spot.named)
                        if !model.gps.denied { Text("Current Location").tag(Spot.here) }
                        if !trails.isEmpty { Text("Trail").tag(Spot.trail) }
                        if spot == .kept, let kept = store.placeText(original) { Text(kept).tag(Spot.kept) }
                    }
                    .accessibilityIdentifier("task-where")
                    switch spot {
                    case .named:
                        TextField("Place", text: $placeName).accessibilityIdentifier("task-place-name")
                    case .trail:
                        Picker("Trail", selection: $trailID) {
                            Text("Choose").tag(String?.none)
                            ForEach(trails) { Text($0.name).tag(Optional($0.id)) }
                        }
                        .pickerStyle(.navigationLink).accessibilityIdentifier("task-trail")
                    case .nowhere, .here, .kept:
                        EmptyView()
                    }
                } footer: {
                    if spot == .here {
                        Text(here == nil ? "Waiting for GPS…" : "Marks where you are now.").accessibilityIdentifier("task-here")
                    }
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle(heading).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save", action: save)
                        .disabled(draft.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || (spot == .trail && trailID == nil))
                        .accessibilityIdentifier("save-task")
                }
            }
        }
        .tint(.primary)
        .onAppear(perform: load)
        .onChange(of: spot) { _, new in
            guard new == .here else { return }
            model.gps.request()
            here = model.taskFix.map { Coordinate(latitude: $0.coordinate.latitude, longitude: $0.coordinate.longitude) }
        }
        .onChange(of: model.latestFix) { _, _ in
            if spot == .here, here == nil { here = model.taskFix.map { Coordinate(latitude: $0.coordinate.latitude, longitude: $0.coordinate.longitude) } }
        }
    }

    private func load() {
        guard !loaded else { return }
        loaded = true
        original = draft.place
        if let day = draft.dueOn, let date = TaskDay.date(day) { hasDue = true; due = date }
        if original.kind == "trail", let found = model.trailCatalog.trails.first(where: { $0.id == original.id }) {
            spot = .trail
            trailID = found.id
        } else if original.kind == nil, original.coordinate == nil, let name = original.name {
            spot = .named
            placeName = name
        } else if !original.isEmpty {
            spot = .kept
        }
        if draft.title.isEmpty { focused = true }
    }

    private func save() {
        draft.dueOn = hasDue ? TaskDay.string(due) : nil
        switch spot {
        case .nowhere: draft.place = TaskPlace()
        case .named: draft.place = TaskPlace(name: placeName)
        case .here:
            draft.place = here.map { TaskPlace(kind: "point", name: model.zone(at: $0)?.title, latitude: $0.latitude, longitude: $0.longitude) } ?? TaskPlace()
        case .trail:
            guard let trail = model.trailCatalog.trails.first(where: { $0.id == trailID }) else { return }
            draft.place = original.id == trail.id ? original : TaskDraft(trail: trail, for: store).place
        case .kept: draft.place = original
        }
        if store.save(draft) { dismiss() }
    }
}
