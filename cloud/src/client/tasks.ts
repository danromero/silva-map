import type { GeoJSONSource, Map as MapView } from "maplibre-gl";
import { applyTaskChange } from "../task-rules.ts";
import { pullTasks, pushTasks, taskPhotoUrl, type CheckOff, type Person, type Task, type TaskChange } from "./api.ts";
import { boundsOf } from "./find.ts";
import { COLORS } from "./routes.ts";
import {
	completeChange, defaultAssignee, DETAIL_LIMIT, dueText, groupTasks, localDay, MAX_EVERY_DAYS, nameOf, PLACE_LIMIT, placeText, reportChange, restoreChange, saveChange, taskMeta,
	TITLE_LIMIT, whereOf, type DoneRow, type Viewer, type Where,
} from "./task-list.ts";
import "./tasks.css";
import { phonePadding } from "./phone.ts";

/**
 * Work on the property, in the side panel. Someone who assigns work sees all of it, adds and edits tasks, and turns reports into
 * tasks. A worker sees their own list, checks things off and files reports. This file loads only for those two, so a guest's page
 * has none of it. The phone is where work gets done offline; this is the desk.
 */

export interface TaskHost {
	map: MapView;
	viewer: Viewer;
	theme: () => "light" | "dark";
	/** The map's paper color, which fills a pin. */
	paper: () => string;
	say: (text: string, action?: { label: string; run: () => void }) => void;
	quiet: () => void;
	failed: (error: unknown) => void;
	/** Whether the panel is open on tasks. */
	showing: () => boolean;
	openPanel: () => void;
	closePanel: () => void;
	/** Hides the panel where it covers the map, leaving the task that's open as it is. */
	hidePanelOnNarrow: () => void;
	/** Width the side panel covers, so a place isn't shown under it. */
	panelWidth: () => number;
	/** Runs as a click on the map is asked for, to end anything else waiting on one. */
	pickStarting: () => void;
	/** Runs once a click is asked for or no longer is, so the page's one owner of the map (map-mode.ts) sets the cursor. */
	modeChanged: () => void;
	/** The one trail chosen on the map, if there is one. */
	selectedTrail: () => { id: string } | null;
	/** The trail a click at this point on the page would choose. */
	trailAt: (point: { x: number; y: number }) => { id: string } | null;
	trail: (id: string) => { name: string; coordinates: [number, number][] } | null;
	/** Zones as a task names them: `id` is the zone's own name. */
	zones: () => { id: string; name: string }[];
	zone: (id: string) => { outline: [number, number][]; center: [number, number] } | null;
}

export type Tasks = ReturnType<typeof createTasks>;

type View =
	| { kind: "list" }
	/** Adding, editing, or filing a report. `task` is the one being edited or the report being made into a task. */
	| { kind: "form"; id: string; task: Task | null; report: boolean }
	| { kind: "task" | "report"; id: string }
	| { kind: "done"; id: string };

const EMPTY = { type: "FeatureCollection" as const, features: [] };
const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const quoted = (title: string) => `“${title.slice(0, 40)}”`;
const timeText = (at: number) => new Date(at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function make<K extends keyof HTMLElementTagNameMap>(tag: K, id: string, text = ""): HTMLElementTagNameMap[K] {
	const node = document.createElement(tag);
	if (id) node.id = id;
	node.textContent = text;
	if (node instanceof HTMLButtonElement) node.type = "button";
	return node;
}

function labelFor(control: HTMLElement, text: string): HTMLLabelElement {
	const label = document.createElement("label");
	label.htmlFor = control.id;
	label.textContent = text;
	return label;
}

function options(select: HTMLSelectElement, items: [value: string, text: string][]): void {
	select.replaceChildren(...items.map(([value, text]) => new Option(text, value)));
}

function paragraph(className: string, text: string): HTMLParagraphElement | null {
	if (!text) return null;
	const node = document.createElement("p");
	node.className = className;
	node.textContent = text;
	return node;
}

/** The phone sends a photo after the record that names it, so one that isn't there yet reads as no photo. */
function photo(hash: string | null): HTMLImageElement | null {
	const url = hash ? taskPhotoUrl(hash) : null;
	if (!url) return null;
	const image = document.createElement("img");
	image.alt = "Photo";
	image.onerror = () => image.remove();
	image.src = url;
	return image;
}

export function createTasks(host: TaskHost) {
	const { map } = host;
	const tasks = new Map<string, Task>();
	const checkOffs = new Map<string, CheckOff>();
	let viewer = host.viewer;
	let people: Person[] = [];
	let cursor = 0;
	/** False until the server has answered once, so an empty list isn't called empty before then. */
	let loaded = false;
	let pulls: Promise<boolean> = Promise.resolve(true);
	let sends: Promise<unknown> = Promise.resolve();
	let view: View = { kind: "list" };
	/** The place the open form holds. */
	let where: Where = { kind: "none" };
	/** What the form's Where list shows, which runs ahead of `where` until a trail, zone or spot is chosen. */
	let whereKind: Where["kind"] = "none";
	/** What the next click on the map chooses, while one is being asked for. */
	let picking: "trail" | "point" | null = null;
	/** True while the panel is out of the way for that click, on a narrow screen. */
	let away = false;
	let marked: Where | null = null;
	let showEarlier = false;
	let busy = false;
	let undoTimer = 0;
	let offering = false;
	let retired = false;

	const assigns = () => viewer.role === "assigner";
	const list = element("panel-list");
	const title = element("panel-title");

	const button = make("button", "tasks-button", "Tasks");
	button.setAttribute("aria-expanded", "false");
	element("lists").append(button);
	// The row of buttons makes room for this one on a narrow screen.
	document.body.classList.add("has-tasks");

	const bar = make("div", "task-bar");
	const addButton = make("button", "task-add");
	bar.append(addButton);
	bar.hidden = true;
	list.before(bar);

	const form = make("form", "task-form");
	form.hidden = true;
	const formPhoto = make("div", "task-photo");
	const titleInput = make("input", "task-title");
	titleInput.maxLength = TITLE_LIMIT;
	titleInput.autocomplete = "off";
	titleInput.required = true;
	const detailInput = make("textarea", "task-detail");
	detailInput.rows = 3;
	detailInput.maxLength = DETAIL_LIMIT;
	const assigneeInput = make("select", "task-assignee");
	const dueInput = make("input", "task-due");
	dueInput.type = "date";
	const kindInput = make("select", "task-kind");
	options(kindInput, [["once", "One-off"], ["routine", "Routine"]]);
	const everyInput = make("input", "task-every");
	everyInput.type = "number";
	everyInput.min = "1";
	everyInput.max = String(MAX_EVERY_DAYS);
	everyInput.step = "1";
	everyInput.inputMode = "numeric";
	const everyRow = make("div", "task-every-row");
	everyRow.append(labelFor(everyInput, "Every"), everyInput, "days");
	const whereInput = make("select", "task-where");
	const placeInput = make("input", "task-place");
	placeInput.maxLength = PLACE_LIMIT;
	placeInput.autocomplete = "off";
	placeInput.placeholder = "House";
	placeInput.setAttribute("aria-label", "Place");
	const zoneInput = make("select", "task-zone");
	zoneInput.setAttribute("aria-label", "Zone");
	const chosen = make("p", "task-chosen");
	chosen.className = "meta";
	const pickButton = make("button", "task-pick", "Choose on Map");
	const saveButton = make("button", "task-save", "Save");
	saveButton.type = "submit";
	const checkButton = make("button", "task-check", "Check Off");
	const formShow = make("button", "task-show", "Show on Map");
	formShow.className = "task-on-map";
	const deleteButton = make("button", "task-delete", "Delete");
	const assignerFields = [labelFor(assigneeInput, "For"), assigneeInput, labelFor(dueInput, "Due"), dueInput, labelFor(kindInput, "Kind"), kindInput, everyRow];
	form.append(
		formPhoto, labelFor(titleInput, "Title"), titleInput, labelFor(detailInput, "Details"), detailInput, ...assignerFields,
		labelFor(whereInput, "Where"), whereInput, placeInput, zoneInput, chosen, pickButton, saveButton, checkButton, formShow, deleteButton,
	);
	const detail = make("div", "task-view");
	detail.hidden = true;
	// At the panel's end, where Sign Out was until it moved to the menu.
	element("panel").append(form, detail);

	// --- The map: one place marked at a time, in the color a chosen trail has. ---

	function shape(target: Where | null) {
		if (!target || target.kind === "none" || target.kind === "named") return null;
		const trail = target.kind === "trail" ? host.trail(target.id) : null;
		if (trail) return { type: "Feature" as const, properties: {}, geometry: { type: "LineString" as const, coordinates: trail.coordinates } };
		const zone = target.kind === "zone" ? host.zone(target.id) : null;
		if (zone) return { type: "Feature" as const, properties: {}, geometry: { type: "Polygon" as const, coordinates: [zone.outline] } };
		// A trail or zone this map no longer has still shows where it was.
		return target.at ? { type: "Feature" as const, properties: {}, geometry: { type: "Point" as const, coordinates: target.at } } : null;
	}

	function draw(): void {
		(map.getSource("task-place") as GeoJSONSource | undefined)?.setData(shape(marked) ?? EMPTY);
	}

	function mark(target: Where | null, move = false): void {
		marked = target;
		draw();
		if (move) fit();
	}

	function fit(): void {
		const feature = shape(marked);
		if (!feature) return;
		const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 600;
		if (feature.geometry.type === "Point") {
			map.flyTo({ center: feature.geometry.coordinates, zoom: Math.max(17, map.getZoom()), duration });
			return;
		}
		const [west, south, east, north] = boundsOf(feature.geometry.type === "Polygon" ? feature.geometry.coordinates[0] : feature.geometry.coordinates);
		map.fitBounds([[west, south], [east, north]], { padding: phonePadding() ?? { top: 56, bottom: 96, left: 56, right: 56 + host.panelWidth() }, maxZoom: 18, duration });
	}

	function addLayers(): void {
		if (map.getSource("task-place")) return;
		const color = COLORS[host.theme()];
		const width = ["interpolate", ["linear"], ["zoom"], 14, 5, 16, 6, 19, 8] as unknown as number;
		const under = map.getLayer("trail-halo") ? "trail-halo" : undefined;
		map.addSource("task-place", { type: "geojson", data: EMPTY });
		map.addLayer({ id: "task-zone", type: "fill", source: "task-place", filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": color, "fill-opacity": 0.2 } }, under);
		map.addLayer({ id: "task-zone-edge", type: "line", source: "task-place", filter: ["==", ["geometry-type"], "Polygon"], layout: { "line-join": "round" }, paint: { "line-color": color, "line-width": 2 } }, under);
		map.addLayer({ id: "task-trail", type: "line", source: "task-place", filter: ["==", ["geometry-type"], "LineString"], layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": width } }, map.getLayer("crossings") ? "crossings" : undefined);
		// A pin, ringed in that color so it reads apart from the saved pins.
		map.addLayer({ id: "task-spot", type: "circle", source: "task-place", filter: ["==", ["geometry-type"], "Point"], paint: { "circle-radius": 7, "circle-color": host.paper(), "circle-stroke-color": color, "circle-stroke-width": 3 } });
		draw();
	}

	const onMap = (target: Where) => shape(target) !== null;

	function showOnMap(): void {
		host.hidePanelOnNarrow();
		fit();
	}

	// --- Messages. ---

	function settle(): void {
		clearTimeout(undoTimer);
		if (offering) host.quiet();
		offering = false;
	}

	/** Says something went wrong, in place of whatever this had up, so that message's timer can't clear the failure. */
	function failed(error: unknown): void {
		clearTimeout(undoTimer);
		offering = false;
		host.failed(error);
	}

	function tell(text: string): void {
		settle();
		offering = true;
		host.say(text);
		undoTimer = setTimeout(settle, 3000);
	}

	function offerUndo(text: string, change: TaskChange): void {
		settle();
		offering = true;
		host.say(text, {
			label: "Undo",
			run: () => {
				settle();
				void send(change);
			},
		});
		undoTimer = setTimeout(settle, 8000);
	}

	// --- The server. ---

	async function pull(): Promise<boolean> {
		if (retired) return false;
		try {
			for (let more = true; more; ) {
				const page = await pullTasks(cursor);
				for (const change of page.tasks) {
					if ("gone" in change) tasks.delete(change.id);
					else tasks.set(change.id, change);
				}
				for (const done of page.completions) checkOffs.set(done.id, done);
				people = page.people;
				viewer = { email: page.email, role: page.role };
				cursor = page.cursor;
				more = page.more;
			}
		} catch (error) {
			failed(error);
			return false;
		}
		loaded = true;
		if (viewer.role === "guest") retire();
		else if (host.showing() && (view.kind === "list" || vanished())) renderList();
		return true;
	}

	/** One at a time, so two answers can't land out of order. */
	function refresh(): Promise<boolean> {
		pulls = pulls.then(pull);
		return pulls;
	}

	/** Whether what's open was deleted, handed to someone else or dealt with while it was open. */
	function vanished(): boolean {
		if (view.kind === "list") return false;
		if (view.kind === "done") {
			const done = checkOffs.get(view.id);
			return !done || done.undone || !tasks.has(done.task_id);
		}
		if (view.kind === "form" && !view.task) return false;
		const task = tasks.get(view.id);
		if (!task || task.deleted) return true;
		return view.kind === "report" ? task.status !== "reported" : view.kind === "task" && task.status !== "open";
	}

	/** Someone whose role was taken away loses the button and everything behind it. */
	function retire(): void {
		retired = true;
		const wasShowing = host.showing();
		leave(false);
		if (wasShowing) host.closePanel();
		tasks.clear();
		checkOffs.clear();
		for (const node of [button, bar, form, detail]) node.remove();
		document.body.classList.remove("has-tasks");
	}

	function setBusy(next: boolean): void {
		busy = next;
		for (const node of [...form.querySelectorAll("button"), ...detail.querySelectorAll("button"), addButton]) node.disabled = next;
	}

	/** Draws the list again if it's showing, or if what's open has gone. */
	function redraw(): void {
		if (host.showing() && (view.kind === "list" || vanished())) renderList();
	}

	/**
	 * Applies one change to this page's copy by the Worker's own rules (task-rules.ts), so it shows at once, as pins do, then
	 * sends it. Sends go one at a time, so Undo can't reach the Worker before what it undoes. If the Worker refuses the change or
	 * can't be reached, the records it touched go back as they were. True if the change was drawn, or, when this page's copy
	 * couldn't apply it, once the Worker has; until December 2 every change waited for the send and a refresh.
	 */
	async function send(change: TaskChange): Promise<boolean> {
		if (busy) return false;
		const doneId = change.op === "complete" || change.op === "undo" ? change.id : null;
		const taskIds = [change.op === "complete" ? change.task_id : change.op === "undo" ? checkOffs.get(change.id)?.task_id : change.id].filter((id): id is string => !!id);
		const before = { tasks: taskIds.map((id) => [id, tasks.get(id)] as const), done: doneId ? [doneId, checkOffs.get(doneId)] as const : null };
		const roleOf = (email: string) => people.find((person) => person.email === email)?.role ?? "guest";
		const drawn = applyTaskChange({ tasks, checkOffs, roleOf }, change, viewer.email, viewer.role, Date.now(), () => 0) === "applied";
		const after = { tasks: taskIds.map((id) => tasks.get(id)), done: doneId ? checkOffs.get(doneId) : undefined };
		// Only a record still as this change left it: one a refresh has brought in since is the Worker's and stays.
		const putBack = () => {
			before.tasks.forEach(([id, task], index) => {
				if (tasks.get(id) !== after.tasks[index]) return;
				if (task) tasks.set(id, task);
				else tasks.delete(id);
			});
			if (!before.done || checkOffs.get(before.done[0]) !== after.done) return;
			if (before.done[1]) checkOffs.set(before.done[0], before.done[1]);
			else checkOffs.delete(before.done[0]);
		};
		const delivered = sends.then(async () => {
			try {
				const [result] = await pushTasks([change]);
				// Unchanged means the Worker had something else, which the refresh brings in.
				if (drawn && result !== "applied") putBack();
				await refresh();
				if (result === "forbidden" || result === "missing") {
					tell(result === "forbidden" ? "You can’t change that." : "That’s no longer there.");
					if (host.showing()) renderList();
					return false;
				}
				if (drawn) redraw();
				return true;
			} catch (error) {
				if (drawn) {
					putBack();
					redraw();
				}
				failed(error);
				return false;
			}
		});
		sends = delivered;
		if (drawn) {
			redraw();
			return true;
		}
		setBusy(true);
		try {
			return await delivered;
		} finally {
			setBusy(false);
		}
	}

	// --- The list. ---

	function row(name: string, meta: string, open: () => void): HTMLButtonElement {
		const node = make("button", "");
		const text = document.createElement("span");
		const first = document.createElement("span");
		first.textContent = name;
		text.append(first);
		if (meta) {
			const second = document.createElement("span");
			second.className = "meta";
			second.textContent = meta;
			text.append(second);
		}
		node.append(text);
		node.onclick = open;
		return node;
	}

	function showOnly(shown: HTMLElement): void {
		element("panel-detail").hidden = true;
		element("hike-detail").hidden = true;
		for (const node of [list, bar, form, detail]) node.hidden = node !== shown && !(shown === list && node === bar);
	}

	function renderList(): void {
		// A change can finish after the panel has moved on to something else, and the list isn't this one's to draw then.
		if (retired || !host.showing()) return;
		endPick(false);
		view = { kind: "list" };
		mark(null);
		title.textContent = "Tasks";
		addButton.textContent = assigns() ? "Add Task" : "Report";
		showOnly(list);
		list.replaceChildren();
		const today = localDay(new Date());
		const groups = groupTasks(tasks.values(), checkOffs.values(), viewer, today);
		const section = (name: string, rows: HTMLElement[]) => {
			if (!rows.length) return;
			const heading = document.createElement("h2");
			heading.textContent = name;
			list.append(heading, ...rows);
		};
		const work = (items: Task[]) => items.map((task) => row(task.title, taskMeta(task, people, viewer, today), () => (assigns() ? openForm(task) : openTask(task.id))));
		const finished = (items: DoneRow[]) => items.map(({ task, done }) => row(task.title, `${nameOf(done.done_by, people)} · ${dueText(done.done_on, today)}`, () => openDone(done.id)));
		const reports = groups.reports.map((task) => row(
			task.title, [assigns() ? nameOf(task.created_by, people) : "", placeText(task), dueText(localDay(new Date(task.created_at)), today)].filter(Boolean).join(" · "), () => openReport(task.id),
		));
		if (assigns()) section("Reports", reports);
		section("Today", work(groups.due));
		section("Later", work(groups.later));
		section("Routine", work(groups.routine));
		if (!assigns()) section("Reported", reports);
		const done = finished(groups.done);
		if (groups.earlier.length && showEarlier) done.push(...finished(groups.earlier));
		else if (groups.earlier.length) done.push(row("Earlier", "", () => { showEarlier = true; renderList(); }));
		section("Done", done);
		if (!list.childElementCount && loaded) list.append(paragraph("", assigns() ? "No tasks yet." : "Nothing to do.")!);
	}

	// --- Adding, editing and reporting. ---

	function trailWhere(id: string): Where | null {
		const trail = host.trail(id);
		return trail ? { kind: "trail", id, name: trail.name, at: trail.coordinates[Math.floor(trail.coordinates.length / 2)] } : null;
	}

	/** The place the form would save: nothing while a trail, zone or spot has been asked for but not chosen. */
	const settled = (): Where => (whereKind === where.kind ? where : { kind: "none" });

	function paintWhere(): void {
		const place = settled();
		whereInput.value = whereKind;
		placeInput.hidden = whereKind !== "named";
		zoneInput.hidden = whereKind !== "zone";
		zoneInput.required = whereKind === "zone";
		if (place.kind === "named" && placeInput.value !== place.name) placeInput.value = place.name;
		if (place.kind === "zone") {
			// A zone renamed since still shows under the name the task has.
			if (![...zoneInput.options].some((option) => option.value === place.id)) zoneInput.add(new Option(place.name, place.id));
			zoneInput.value = place.id;
		} else zoneInput.value = "";
		chosen.textContent = picking ? "" : place.kind === "trail" ? place.name : place.kind === "point" ? place.name ?? place.at.map((n) => n.toFixed(5).replace("-", "−")).reverse().join(", ") : "";
		chosen.hidden = !chosen.textContent;
		pickButton.hidden = whereKind !== "trail" && whereKind !== "point";
		formShow.hidden = !onMap(place);
	}

	function paintKind(): void {
		everyRow.hidden = kindInput.value !== "routine";
		everyInput.required = kindInput.value === "routine";
	}

	function showForm(): void {
		if (view.kind !== "form") return;
		const made = view.task?.status === "reported";
		title.textContent = view.report ? "Report" : !view.task || made ? "New Task" : "Task";
		showOnly(form);
		for (const node of assignerFields) node.hidden = view.report;
		const existing = !view.report && !!view.task && !made;
		checkButton.hidden = !existing || view.task!.status !== "open";
		deleteButton.hidden = !existing;
		paintKind();
		paintWhere();
	}

	/** Opens the form on a new task, one being edited, a report being made into a task, or a worker's new report. */
	function openForm(task: Task | null, report = false): void {
		endPick(false);
		view = { kind: "form", id: task?.id ?? crypto.randomUUID(), task, report };
		titleInput.value = task?.title ?? "";
		detailInput.value = task?.detail ?? "";
		const workers = people.filter((person) => person.role === "worker"), others = people.filter((person) => person.role !== "worker");
		options(assigneeInput, [...[...workers, ...others].map((person): [string, string] => [person.email, person.name]), ["", "Unassigned"]]);
		const assignee = task && task.status !== "reported" ? task.assignee ?? "" : defaultAssignee(people);
		// Someone since taken off the list still shows, so opening the task doesn't quietly move it.
		if (![...assigneeInput.options].some((option) => option.value === assignee)) assigneeInput.add(new Option(nameOf(assignee, people), assignee));
		assigneeInput.value = assignee;
		dueInput.value = task?.due_on ?? "";
		kindInput.value = task?.kind ?? "once";
		everyInput.value = task?.every_days ? String(task.every_days) : "";
		const zones = host.zones();
		options(whereInput, [["none", "None"], ["named", "Place"], ["trail", "Trail"], ...(zones.length || task?.place_kind === "zone" ? [["zone", "Zone"] as [string, string]] : []), ["point", "Spot on Map"]]);
		options(zoneInput, [["", "Choose"], ...zones.map((zone): [string, string] => [zone.id, zone.name])]);
		zoneInput.options[0].disabled = true;
		where = task ? whereOf(task) : { kind: "none" };
		whereKind = where.kind;
		placeInput.value = "";
		formPhoto.replaceChildren(...[photo(task?.photo_hash ?? null)].filter((node) => node !== null));
		showForm();
		mark(where, true);
		if (!task && innerWidth > 480) titleInput.focus();
	}

	function startPick(kind: "trail" | "point"): void {
		settle();
		host.pickStarting();
		picking = kind;
		host.modeChanged();
		offering = true;
		host.say(kind === "trail" ? "Click a trail." : "Click the map.");
		paintWhere();
		away = innerWidth <= 480;
		host.hidePanelOnNarrow();
	}

	/** Stops waiting for a click. `back` brings the panel back to the form where it had stepped aside. */
	function endPick(back = true): void {
		if (!picking) return;
		picking = null;
		whereKind = where.kind;
		host.modeChanged();
		settle();
		paintWhere();
		if (away && back) host.openPanel();
		away = false;
	}

	whereInput.onchange = () => {
		const kind = whereInput.value as Where["kind"];
		endPick();
		whereKind = kind;
		// The trail already chosen on the map is the likely one.
		const selected = kind === "trail" ? host.selectedTrail() : null;
		const taken = selected ? trailWhere(selected.id) : null;
		if (kind === "none") where = { kind: "none" };
		else if (kind === "named") where = { kind: "named", name: placeInput.value };
		else if (taken) where = taken;
		else if (kind !== "zone") startPick(kind);
		paintWhere();
		mark(settled());
		if (kind === "named") placeInput.focus();
	};
	placeInput.oninput = () => { where = { kind: "named", name: placeInput.value }; };
	zoneInput.onchange = () => {
		const zone = host.zones().find((item) => item.id === zoneInput.value);
		if (!zone) return;
		where = { kind: "zone", id: zone.id, name: zone.name, at: host.zone(zone.id)?.center ?? null };
		paintWhere();
		mark(where, true);
	};
	pickButton.onclick = () => { if (whereKind === "trail" || whereKind === "point") startPick(whereKind); };
	kindInput.onchange = paintKind;
	formShow.onclick = showOnMap;
	addButton.onclick = async () => {
		// The form offers the people the server lists, so it waits out a load that's still on its way.
		await pulls;
		if (host.showing() && view.kind === "list") openForm(null, !assigns());
	};

	form.addEventListener("submit", async (event) => {
		event.preventDefault();
		if (view.kind !== "form") return;
		endPick();
		const fields = { title: titleInput.value, detail: detailInput.value, kind: kindInput.value as "once" | "routine", everyDays: everyInput.value, dueOn: dueInput.value, assignee: assigneeInput.value, where: settled() };
		const change = view.report ? reportChange(view.id, fields) : saveChange(view.id, fields, view.task?.photo_hash ?? null);
		if (!change) {
			titleInput.focus();
			return;
		}
		if (await send(change)) renderList();
	});

	checkButton.onclick = () => { if (view.kind === "form" && view.task) void checkOff(view.task, ""); };

	deleteButton.onclick = async () => {
		const task = view.kind === "form" ? view.task : null;
		if (!task || !(await send({ op: "save", id: task.id, deleted: true }))) return;
		renderList();
		offerUndo(`Deleted ${quoted(task.title)}.`, restoreChange(task));
	};

	async function checkOff(task: Task, note: string): Promise<void> {
		const change = completeChange(crypto.randomUUID(), task.id, note, new Date());
		if (!(await send(change))) return;
		renderList();
		offerUndo(`Checked off ${quoted(task.title)}.`, { op: "undo", id: change.id });
	}

	// --- Reading a task, a report, or a check-off. ---

	function act(label: string, run: () => void, className = ""): HTMLButtonElement {
		const node = make("button", "", label);
		node.className = className;
		node.onclick = run;
		return node;
	}

	function showDetail(heading: string, target: Where, ...children: (Node | null)[]): void {
		title.textContent = heading;
		showOnly(detail);
		const show = onMap(target) ? act("Show on Map", showOnMap, "task-on-map") : null;
		detail.replaceChildren(...[...children, show].filter((node) => node !== null));
		mark(target, true);
	}

	/** A worker's own task: what it is, and checking it off. */
	function openTask(id: string): void {
		const task = tasks.get(id);
		if (!task) return;
		view = { kind: "task", id };
		const note = make("textarea", "task-note");
		note.rows = 2;
		note.maxLength = DETAIL_LIMIT;
		showDetail(
			"Task", whereOf(task), photo(task.photo_hash), paragraph("task-name", task.title), paragraph("task-text", task.detail),
			paragraph("meta", taskMeta(task, people, viewer, localDay(new Date()))), labelFor(note, "Note"), note, act("Check Off", () => void checkOff(task, note.value), "primary"),
		);
	}

	function openReport(id: string): void {
		const task = tasks.get(id);
		if (!task) return;
		view = { kind: "report", id };
		const dismiss = async () => { if (confirm(`Dismiss ${quoted(task.title)}?`) && (await send({ op: "dismiss", id }))) renderList(); };
		const withdraw = async () => { if (confirm(`Withdraw ${quoted(task.title)}?`) && (await send({ op: "report", id, deleted: true }))) renderList(); };
		showDetail(
			"Report", whereOf(task), photo(task.photo_hash), paragraph("task-name", task.title), paragraph("task-text", task.detail),
			paragraph("meta", [nameOf(task.created_by, people), timeText(task.created_at), placeText(task)].filter(Boolean).join(" · ")),
			...(assigns() ? [act("Make Task", () => openForm(task), "primary"), act("Dismiss", () => void dismiss())] : task.created_by === viewer.email ? [act("Withdraw", () => void withdraw())] : []),
		);
	}

	function openDone(id: string): void {
		const done = checkOffs.get(id), task = done && tasks.get(done.task_id);
		if (!done || !task) return;
		view = { kind: "done", id };
		const back = async (change: TaskChange) => { if (await send(change)) renderList(); };
		// Reopening keeps the record that it was done. Taking back says it wasn't.
		const again = assigns() && task.kind === "once" ? act("Reopen", () => void back({ op: "reopen", id: task.id }))
			: assigns() || done.done_by === viewer.email ? act("Take Back", () => void back({ op: "undo", id })) : null;
		showDetail(
			"Task", whereOf(task), paragraph("task-name", task.title), paragraph("task-text", task.detail),
			paragraph("meta", [nameOf(done.done_by, people), timeText(done.done_at), placeText(task)].filter(Boolean).join(" · ")),
			paragraph("task-text", done.note), photo(done.photo_hash), again,
		);
	}

	function leave(keep: boolean): void {
		button.setAttribute("aria-expanded", "false");
		for (const node of [bar, form, detail]) node.hidden = true;
		if (keep) return;
		endPick(false);
		view = { kind: "list" };
		showEarlier = false;
		mark(null);
	}

	map.on("style.load", addLayers);
	// Not isStyleLoaded(), which is false whenever any source is still fetching.
	if (map.getLayer("trail-halo")) addLayers();
	void refresh();

	return {
		refresh,
		/** The panel has opened on tasks, or come back after stepping aside for a click on the map. */
		open(): void {
			if (retired) return;
			button.setAttribute("aria-expanded", "true");
			if (away && view.kind === "form") {
				away = false;
				endPick(false);
				showForm();
				return;
			}
			renderList();
			void refresh();
		},
		/** The panel has closed or moved on. `keep` leaves the open task and its mark, while the panel only steps aside. */
		leave,
		renderList,
		isOpen: () => view.kind !== "list",
		/** What a click on the map is being asked to choose, if anything. */
		picking: () => picking,
		pick(lngLat: { lng: number; lat: number }, point: { x: number; y: number }): void {
			if (picking === "point") where = { kind: "point", name: null, at: [lngLat.lng, lngLat.lat] };
			else {
				const trail = host.trailAt(point);
				const taken = trail ? trailWhere(trail.id) : null;
				// A click that misses every trail keeps waiting for one.
				if (!taken) return;
				where = taken;
			}
			endPick();
			mark(where);
		},
		/** Esc stops waiting for a click. Returns whether it did anything. */
		escape(): boolean {
			if (!picking) return false;
			endPick();
			return true;
		},
		/** True while this has a message up that a routine refresh shouldn't clear. */
		holding: () => offering,
	};
}
