import { AttributionControl, Map as MapView, Marker, setWorkerUrl, type GeoJSONSource, type MapMouseEvent, type StyleSpecification } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { getMe, getTrails, pushChange, pullChanges, photoUrl, SignedOut, type MapEdit, type Waypoint } from "./api.ts";
import { boundsOf, createPlace, frame, type FindEntry, type Place } from "./find.ts";
import { createEdits, type Edits } from "./edits.ts";
import { createHikes, type Hikes } from "./hikes.ts";
import { createLabelEdit, featureOfLabel, type LabelEdit } from "./label-edit.ts";
import { createLabelPlanner, unit, type LabelLayout, type Placement } from "./labels.ts";
import { createCorners } from "./corners.ts";
import { createFrameBudget } from "./frame-budget.ts";
import { createRelief, type Relief } from "./relief.ts";
import { createTrees3d, type Trees3d } from "./trees3d.ts";
import { createLook3d, type Look3d } from "./look3d.ts";
import { createLayers, savedState, showsScenery, switchTable, trimStyle, type Layers, type Overlay, type Switch } from "./layers.ts";
import { createPhone, phoneCovers } from "./phone.ts";
import { mapJson, mapUrl, servedRevision, useRevision } from "./map-files.ts";
import { createNotes, noteElements } from "./notes.ts";
import { createParcels, NO_PARCELS, type ParcelCollection, type Parcels } from "./parcels.ts";
import { previewEdits, type LineCollection, type Preview } from "./pending.ts";
import { setUpPrint } from "./print.ts";
import { drawRoadNames, type RoadNames } from "./roads.ts";
import { loadSceneryImages, styleFile, type SceneryImages, type SeasonStart } from "./scenery.ts";
import { COLORS, createRoutes, milesText, type Routes } from "./routes.ts";
import { createSearch, type Search } from "./search.ts";
import type { Tasks } from "./tasks.ts";
import { createZones, type Zones } from "./zones.ts";
import { createMapMode } from "./map-mode.ts";
import { site, useSite, type Site } from "./site.ts";

interface Layout extends LabelLayout {
	distances: (LabelLayout["distances"][number] & { pinned?: number[] | null })[];
	fit: [number, number, number, number];
	terrain: [number, number, number, number];
	colors: Record<"light" | "dark", Record<string, string>>;
	/** The package's switches for its style's layers. A package from before them has none. */
	overlays?: Overlay[];
	/** Every switch in Layers, in its group. A package from before November 11 has only `overlays`. */
	switches?: Switch[];
	/** The scenery's seasons by starting date. A package from before November 11 has one style a theme. */
	seasons?: SeasonStart[];
	/** The property: its name, imagery and latitude. A package from before December 20, 2026 has none. */
	site?: Site;
}

setWorkerUrl(workerUrl);

const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const scheme = matchMedia("(prefers-color-scheme: dark)");
const theme = () => (scheme.matches ? "dark" : "light");

const waypoints = new Map<string, Waypoint>();
let cursor = 0;
let layout: Layout;
let roadNames: RoadNames;
let sceneryImages: SceneryImages | null = null;
let sceneryLoadedFor = "";
let sceneryLoading: Promise<void> | null = null;

function addSceneryImages(): void {
	for (const [name, image] of sceneryImages?.images ?? []) {
		if (map.hasImage(name)) map.removeImage(name);
		map.addImage(name, image, { pixelRatio: sceneryImages!.pixelRatio });
	}
}

function ensureScenery(): boolean | Promise<void> {
	const key = `${theme()}|${pageRevision}`;
	if (sceneryLoadedFor === key) {
		addSceneryImages();
		return true;
	}
	sceneryLoading ??= loadSceneryImages(theme(), (file) => mapUrl(file)).then((loaded) => {
		sceneryImages = loaded;
		sceneryLoadedFor = key;
		addSceneryImages();
	}).finally(() => { sceneryLoading = null; });
	return sceneryLoading;
}
let map: MapView;
let placing = false;
/** Who gets a click on the map, Esc and the map's cursor: every site asks this (map-mode.ts). */
const mode = createMapMode(() => element("map"));
let pending: { latitude: number; longitude: number } | null = null;
let openId: string | null = null;
let undo: Waypoint | null = null;
let undoTimer = 0;
let routes: Routes | undefined;
let hikes: Hikes | undefined;
let zones: Zones | undefined;
let tasks: Tasks | undefined;
let placePanel: Place | undefined;
let search: Search | undefined;
let layers: Layers | undefined;
let corners: ReturnType<typeof createCorners> | undefined;
let relief: Relief | undefined;
let trees3d: Trees3d | undefined;
let look3d: Look3d | undefined;
let treesShown = false;

/**
 * The 3D trees stand on the tilted map with the Scenery switch, the drawn trees' switch, in place of its flat tree drawings, which
 * come back when the trees go. A package without drawn trees (its `stands` module is off) has no such switch: tilting shows them.
 */
function syncTrees(): void {
	if (!relief || !layers || !trees3d) return;
	const drawn = (layout.overlays ?? []).some((overlay) => overlay.key === "scenery");
	const shown = relief.on() && (!drawn || layers.switchOn("scenery"));
	try {
		if (!shown && treesShown) layers.apply();
		trees3d.apply(shown);
		treesShown = shown;
	} catch (error) {
		// Before the first style is ready; its style.load runs this again.
		console.warn(error);
	}
}

/** Tilted, trails take the 3D view's lane and names stand as cards (look3d.ts); flat, both are as the package draws them. */
function syncLook(): void {
	if (!relief || !look3d) return;
	try {
		look3d.apply(relief.on());
	} catch (error) {
		// Before the first style is ready; its style.load runs this again.
		console.warn(error);
	}
	placeLabels(false);
}
/** The style as the package wrote it, before switched-off layers were left out. */
let wholeStyle: StyleSpecification;
let edits: Edits | undefined;
let labelEdit: LabelEdit | undefined;
let editingLabels = false;
const notes = createNotes();
let potentialEntries: FindEntry[] = [];
let print: { reset: () => void } | undefined;
let parcels: Parcels | undefined;
// The map files this page shows, and the edits drawn over them until the Mac publishes them.
let pageRevision = "";
let baseTrails: LineCollection;
let basePotential: LineCollection;
let pendingEdits: MapEdit[] = [];
let shown: Preview | undefined;
let drawnKey = "";
/** Whether the trails came from saved edits, so the map files' own, which the style draws, have to be drawn over. */
let trailsLive = false;
const NO_LINES: LineCollection = { type: "FeatureCollection", features: [] };
// Everything else the style draws from the map files, which a published revision can also change.
const MAP_SOURCES = ["contours", "fields", "boundary", "stone_walls", "water", "site", "structures", "crossings", "landmarks", "forest", "fall_line", "roads", "scenery"];
type PanelMode = "place" | "pins" | "routes" | "hikes" | "tasks";
let panelMode: PanelMode = "pins";

// Counts messages shown, so a timer set for one doesn't hide the next.
let said = 0;

function say(text: string, action?: { label: string; run: () => void }): void {
	said++;
	const message = element("message");
	message.textContent = text;
	if (action) {
		const button = document.createElement("button");
		button.textContent = action.label;
		button.onclick = action.run;
		message.append(button);
	}
	message.hidden = false;
}

function quiet(): void {
	element("message").hidden = true;
}

/** Hides the message showing now after `ms`, unless another has taken its place by then. */
function quietSoon(ms: number): void {
	const showing = said;
	setTimeout(() => { if (said === showing) quiet(); }, ms);
}

function failed(error: unknown): void {
	// The page says only that the server couldn't be reached; the console says what actually went wrong.
	console.error(error);
	say(error instanceof SignedOut ? "Signed out." : "Couldn't reach the server.", error instanceof SignedOut ? { label: "Sign In", run: () => location.reload() } : undefined);
}

/** The phone's style file for the theme and today's season, falling back to the theme's one style if that season's is missing. */
function fetchStyle(seasons: Layout["seasons"]): Promise<StyleSpecification> {
	const mode = theme();
	return mapJson<StyleSpecification>(styleFile(mode, new Date(), seasons)).catch(() => mapJson<StyleSpecification>(`native/style-${mode}.json`));
}

/**
 * The phone's style, pointed at this site's copy of the same data for the revision showing, without the layers that start
 * hidden. Layers puts one back when it shows.
 */
async function loadStyle(): Promise<StyleSpecification> {
	return styleFrom(await fetchStyle(layout.seasons));
}

function styleFrom(style: StyleSpecification): StyleSpecification {
	const mode = theme();
	wholeStyle = JSON.parse(JSON.stringify(style).replace(/asset:\/\/Map\/([^"?]+)/g, (_, file: string) => `${location.origin}${mapUrl(file)}`));
	wholeStyle.sources.roads = { type: "geojson", data: `${location.origin}${mapUrl("native/roads.geojson")}` };
	wholeStyle.layers.splice(wholeStyle.layers.findIndex((layer) => layer.id === "boundary"), 0, {
		id: "roads", type: "line", source: "roads", layout: { "line-cap": "round", "line-join": "round" },
		paint: { "line-color": roadNames.colors[mode].road, "line-width": ["interpolate", ["linear"], ["zoom"], 14, 0.9, 16, 1.5, 19, 3.2] },
	});
	return trimStyle(wholeStyle, layout.overlays ?? [], savedState());
}

/** The phone draws this mark the same way: a filled diamond in the map's color. */
function crossingImage(): ImageData {
	const size = 22;
	const canvas = document.createElement("canvas");
	canvas.width = canvas.height = size;
	const context = canvas.getContext("2d")!;
	const colors = layout.colors[theme()];
	context.beginPath();
	context.moveTo(3, 11);
	context.lineTo(11, 6.4);
	context.lineTo(19, 11);
	context.lineTo(11, 15.6);
	context.closePath();
	context.fillStyle = colors.map;
	context.strokeStyle = colors.ink;
	context.lineWidth = 1.4;
	context.fill();
	context.stroke();
	return context.getImageData(0, 0, size, size);
}

/** A named rock's mark ([features] rock_markers): a boulder in ink, edged in the map's paper, with two cracks in the map's color. The phone draws the same. */
const ROCK_OUTLINE: [number, number][] = [[2.4, 18.6], [2.8, 14.6], [5, 10.8], [8.2, 7.6], [12.4, 5.8], [15.6, 6.8], [17.4, 9.4], [20.6, 10.6], [22.9, 14.2], [23.4, 18.6]];
const ROCK_CRACKS: [number, number][][] = [[[12.4, 5.8], [13.2, 10.6], [12, 14.2], [12.8, 18.6]], [[13.2, 10.6], [17.4, 9.4]]];
function rockImage(): { image: ImageData; pixelRatio: number } {
	const size = 26, ratio = Math.max(1, Math.round(window.devicePixelRatio || 1));
	const canvas = document.createElement("canvas");
	canvas.width = canvas.height = size * ratio;
	const context = canvas.getContext("2d")!;
	context.scale(ratio, ratio);
	context.lineJoin = context.lineCap = "round";
	const colors = layout.colors[theme()];
	context.beginPath();
	ROCK_OUTLINE.forEach(([x, y], i) => (i ? context.lineTo(x, y) : context.moveTo(x, y)));
	context.closePath();
	context.strokeStyle = colors.paper;
	context.lineWidth = 1.5;
	context.stroke();
	context.fillStyle = colors.ink;
	context.fill();
	context.beginPath();
	for (const crack of ROCK_CRACKS) crack.forEach(([x, y], i) => (i ? context.lineTo(x, y) : context.moveTo(x, y)));
	context.strokeStyle = colors.map;
	context.lineWidth = 1;
	context.stroke();
	return { image: context.getImageData(0, 0, size * ratio, size * ratio), pixelRatio: ratio };
}

function drawPins(): void {
	const source = map.getSource("pins") as GeoJSONSource | undefined;
	source?.setData({
		type: "FeatureCollection",
		features: [...waypoints.values()].filter((pin) => !pin.deleted).map((pin) => ({
			type: "Feature", properties: { id: pin.id }, geometry: { type: "Point", coordinates: [pin.longitude, pin.latitude] },
		})),
	});
}

// Names are ordinary text over the map, like the phone's native label views, since this style has no web fonts.
// Each sits in a zero-size marker at its feature, offset to the spot the planner chose, with its leader line beside it.
const labels = new Map<string, { node: HTMLElement; line: SVGLineElement; kind: string; shown: boolean; marker: Marker }>();
let planner: ReturnType<typeof createLabelPlanner> | undefined;
let overviewZoom = Infinity;
const SVG = "http://www.w3.org/2000/svg";

/** The places the label planner names: the package's, then the neighbors' parcels with the names showing now. */
function labelLayout(): Layout {
	return { ...layout, places: [...layout.places, ...(parcels?.labels() ?? [])] };
}

function createLabels(): void {
	const context = document.createElement("canvas").getContext("2d")!;
	const font = getComputedStyle(document.body).fontFamily;
	const widths = new Map<string, number>();
	// The text's own box, plus the padding .place-label gives it, as the phone measures it.
	const planned = labelLayout();
	planner = createLabelPlanner(planned, (text, size) => {
		const key = `${size} ${text}`;
		if (!widths.has(key)) {
			context.font = `500 ${size}px ${font}`;
			widths.set(key, Math.ceil(context.measureText(text).width));
		}
		return { width: widths.get(key)! + 8, height: Math.ceil(size * 1.2) + 2 };
	});
	const add = (id: string, text: string, anchor: number[], kind: string) => {
		const holder = document.createElement("div");
		holder.className = "label";
		const svg = document.createElementNS(SVG, "svg");
		const line = document.createElementNS(SVG, "line");
		svg.append(line);
		const node = document.createElement("div");
		node.className = "place-label";
		node.textContent = text;
		holder.append(svg, node);
		const marker = new Marker({ element: holder }).setLngLat(anchor as [number, number]).addTo(map);
		labels.set(id, { node, line, kind, shown: false, marker });
		if (kind === "distance") return;
		node.classList.add("pick");
		node.onclick = (event) => {
			// Otherwise the click goes on to the map, where a spot being chosen takes it.
			if (mode.owner() !== "browse") return;
			event.stopPropagation();
			search?.remember(id);
			showPlace(id);
		};
	};
	for (const place of planned.places) add(place.id, place.name, place.anchor, place.kind);
	for (const distance of layout.distances) add(distance.id, distance.text, distance.anchor, "distance");
}

/** Every name made again, for a new map or a neighbor renamed. */
function rebuildLabels(): void {
	if (!planner) return;
	for (const label of labels.values()) label.marker.remove();
	labels.clear();
	createLabels();
	styleLabels();
	placeLabels(false);
}

function styleLabels(): void {
	const colors = layout.colors[theme()];
	const size = layout.labelStyle.size;
	for (const label of labels.values()) {
		label.node.style.fontSize = `${size}px`;
		label.node.style.lineHeight = `${Math.ceil(size * 1.2)}px`;
		label.node.style.color = label.kind === "neighbor_field" || label.kind === "parcel" ? colors.neighbor_label : label.kind === "distance" ? colors.distance : colors.ink;
		label.node.style.textShadow = `0 0 3px ${colors.paper}, 0 0 3px ${colors.paper}, 0 0 2px ${colors.paper}`;
		label.line.style.stroke = colors.leader;
	}
}

/** Places names for the current view, as the phone does after each move, keeping clear of the buttons and cards. */
function placeLabels(animate: boolean): void {
	if (!planner) return;
	// Tilted, names are cards standing on their spots, and these, placed for the flat map, step aside, distances with them. The
	// map's own places only, as in the approved mockup: the neighbors' parcel names, which can be hundreds, would bury the land under cards.
	if (relief?.on()) {
		for (const label of labels.values()) {
			if (!label.shown) continue;
			label.shown = false;
			label.node.parentElement!.classList.remove("shown");
		}
		look3d?.setCards(editingLabels ? [] : layout.places.filter((place) => layers?.showsLabel(place.kind) !== false && !shown?.hiddenLabels.has(place.id)));
		return;
	}
	const zoom = map.getZoom();
	const world = 512 * 2 ** zoom;
	const center = unit(map.getCenter().toArray());
	const { clientWidth: width, clientHeight: height } = map.getContainer();
	const left = center.x * world - width / 2, top = center.y * world - height / 2;
	const visible = { x0: left + 4, y0: top + 4, x1: left + width - 4, y1: top + height - 4 };
	// Layers sits at the top right on a phone, out of the row, so it and the menu are named here.
	const covers = [...element("controls").children, element("layers-button"), element("layers"), element("menu-button"), element("menu"),
		element("route"), element("panel"), element("message"), ...phoneCovers()]
		.filter((node) => !(node as HTMLElement).hidden)
		.map((node) => node.getBoundingClientRect())
		.filter((box) => box.width > 0)
		.map((box) => ({ x0: left + box.left, y0: top + box.top, x1: left + box.right, y1: top + box.bottom }));
	const plan = new Map(planner.plan(zoom, overviewZoom, world, visible, covers).map((placement) => [placement.id, placement]));
	for (const [id, label] of labels) {
		const placement = plan.get(id);
		// A trail changed by an edit still publishing loses its distance until the new map places one.
		if (placement && layers?.showsLabel(label.kind) !== false && !editingLabels && !shown?.hiddenLabels.has(id)) showLabel(label, placement, animate);
		else if (label.shown) {
			label.shown = false;
			label.node.parentElement!.classList.remove("shown");
		}
	}
}

function showLabel(label: { node: HTMLElement; line: SVGLineElement; shown: boolean }, placement: Placement, animate: boolean): void {
	const holder = label.node.parentElement!;
	// A name that was hidden appears in place and fades in; one already showing slides to its new spot.
	const jump = !label.shown || !animate;
	if (jump) holder.classList.add("still");
	label.node.style.transform = `translate(-50%, -50%) translate(${placement.offset.x}px, ${placement.offset.y}px)`;
	const end = placement.leaderEnd;
	if (end) {
		const start = Math.min(8 / Math.max(1, Math.hypot(end.x, end.y)), 1);
		label.line.setAttribute("x1", String(start * end.x));
		label.line.setAttribute("y1", String(start * end.y));
		label.line.setAttribute("x2", String(end.x));
		label.line.setAttribute("y2", String(end.y));
	}
	label.line.style.display = end ? "" : "none";
	if (!animate) holder.classList.add("shown");
	if (jump) {
		void holder.offsetWidth;
		holder.classList.remove("still");
	}
	holder.classList.add("shown");
	label.shown = true;
}

/** Every pin changed since the last pull, drawn, and listed if the list is showing. */
async function pullPins(): Promise<void> {
	for (let more = true; more; ) {
		const page = await pullChanges(cursor);
		for (const change of page.changes) waypoints.set(change.id, change);
		cursor = page.cursor;
		more = page.more;
	}
	drawPins();
	if (!element("panel").hidden && panelMode === "pins" && !openId) renderList();
}

async function refresh(): Promise<void> {
	try {
		await pullPins();
		await notes.refresh();
		await hikes?.refresh();
		if (tasksShowing()) await tasks?.refresh();
		if (element("message").textContent !== "" && !undo && !hikes?.undoing() && !placing && !tasks?.holding()) quiet();
	} catch (error) {
		failed(error);
	}
}

/**
 * A new, renamed or deleted pin shows at once, as on the phone, then is sent, and only pins are pulled back. If the Worker
 * refuses it or can't be reached, the pin goes back to how it was. Until December 2 the map waited for the send and then a
 * full refresh: every sync page, notes, hikes and tasks.
 */
async function save(pin: Waypoint): Promise<boolean> {
	const before = waypoints.get(pin.id);
	waypoints.set(pin.id, pin);
	drawPins();
	try {
		const result = await pushChange(pin);
		// Kept means the Worker held on to a later edit, which the pull brings back.
		if (result.status === "missing_file" || result.status === "forbidden") throw new Error(result.status);
		await pullPins();
		return true;
	} catch (error) {
		if (before) waypoints.set(pin.id, before);
		else waypoints.delete(pin.id);
		drawPins();
		if (!element("panel").hidden && panelMode === "pins" && !openId) renderList();
		failed(error);
		return false;
	}
}

function setPlacing(on: boolean): void {
	if (on) mode.enter("add-pin");
	placing = on;
	if (on) routes?.clearHover();
	mode.sync();
	const button = element<HTMLButtonElement>("add-button");
	button.textContent = on ? "Cancel" : "Add Pin";
	button.classList.toggle("placing", on);
	if (on) say(`${innerWidth <= 480 ? "Tap" : "Click"} the map where the pin goes.`);
	else quiet();
}

const PLACE_KINDS: Record<string, string> = { crossing: "Crossing", meadow: "Meadow", neighbor_field: "Neighbor field", structure: "Building" };

/** Everything the search box finds. Potential trails appear only while they're switched on, as on the map. */
function searchEntries(): FindEntry[] {
	const potential = layers?.showsPotential() ? potentialEntries : [];
	const withNote = (entry: FindEntry): FindEntry => {
		const note = notes.text(entry.id).trim();
		return note ? { ...entry, note: note.split("\n")[0].slice(0, 80), aliases: [...(entry.aliases ?? []), note] } : entry;
	};
	return [
		...(routes?.trailList() ?? []).map((trail): FindEntry => ({ id: trail.id, name: trail.name, meta: milesText(trail.length_m), group: "Trails", bounds: boundsOf(trail.coordinates), trail: true, aliases: trail.earlier_names })),
		...potential,
		...layout.places.map((place): FindEntry => {
			const [x, y] = place.anchor;
			// A meadow with a rock's mark is named for the rock.
			const meta = place.mark === "rock" ? "Rock and meadow" : PLACE_KINDS[place.kind] ?? "";
			return { id: place.id, name: place.name, meta, group: "Places", bounds: (place.area ?? [x, y, x, y]) as FindEntry["bounds"] };
		}),
		...(routes?.searchEntries() ?? []),
		...[...waypoints.values()].filter((pin) => !pin.deleted).map((pin): FindEntry => ({
			id: pin.id, name: pin.name, meta: new Date(pin.created_at).toLocaleDateString(undefined, { dateStyle: "medium" }), group: "Pins",
			bounds: [pin.longitude, pin.latitude, pin.longitude, pin.latitude],
		})),
		...(parcels?.entries() ?? []),
	].map(withNote);
}

function queueEdit(kind: string, payload: unknown): void {
	void edits?.queue(kind, payload).catch(failed);
}

/** A place, potential trail or neighbor in the panel, from the search box or its name on the map. */
function showPlace(entry: FindEntry | string): void {
	const found = typeof entry === "string" ? searchEntries().find((item) => item.id === entry) : entry;
	if (!found || !placePanel) return;
	showPanel("place");
	openId = null;
	element("panel-title").textContent = found.name;
	element("panel-detail").hidden = true;
	element("panel-list").hidden = false;
	placePanel.open(found);
}

function showPanel(mode: PanelMode | null, keepTrack = false): void {
	panelMode = mode ?? panelMode;
	element("panel").hidden = mode === null;
	element("hike-detail").hidden = true;
	element("list-button").setAttribute("aria-expanded", String(mode === "pins"));
	element("routes-button").setAttribute("aria-expanded", String(mode === "routes"));
	element("hikes-button").setAttribute("aria-expanded", String(mode === "hikes"));
	if (mode !== "hikes" && !keepTrack) hikes?.clear();
	if (mode !== "tasks") tasks?.leave(keepTrack);
	if (mode !== "place") placePanel?.close();
	if (mode === "pins") renderList();
	if (mode === "routes") void showRoutes();
	if (mode === "hikes") hikes?.renderList();
	if (mode === "tasks") {
		openId = null;
		tasks?.open();
	}
	// Names the panel covered come back where it was, without waiting for the map to move.
	if (mode === null) placeLabels(false);
}

const tasksShowing = () => !element("panel").hidden && panelMode === "tasks";

async function showRoutes(): Promise<void> {
	if (!routes) return;
	openId = null;
	element("panel-title").textContent = "Routes";
	element("panel-detail").hidden = true;
	const list = element("panel-list");
	list.hidden = false;
	const showing = () => !element("panel").hidden && panelMode === "routes";
	routes.renderList(list, showing);
	await routes.refresh();
	if (showing()) routes.renderList(list, showing);
}

function renderList(): void {
	openId = null;
	element("panel-title").textContent = "Pins";
	element("panel-detail").hidden = true;
	const list = element("panel-list");
	list.hidden = false;
	list.replaceChildren();
	const pins = [...waypoints.values()].filter((pin) => !pin.deleted).sort((a, b) => b.created_at - a.created_at);
	if (pins.length === 0) {
		const empty = document.createElement("p");
		empty.textContent = "No pins yet.";
		list.append(empty);
	}
	for (const pin of pins) {
		const row = document.createElement("button");
		row.type = "button";
		const url = pin.thumb_hash ? photoUrl(pin.thumb_hash) : pin.photo_hash ? photoUrl(pin.photo_hash) : null;
		if (url) {
			const image = document.createElement("img");
			image.src = url;
			image.alt = "";
			row.append(image);
		}
		const name = document.createElement("span");
		name.textContent = pin.name;
		row.append(name);
		row.onclick = () => openDetail(pin.id);
		list.append(row);
	}
}

function openDetail(id: string): void {
	const pin = waypoints.get(id);
	if (!pin) return;
	showPanel("pins");
	openId = id;
	element("panel-title").textContent = "Pin";
	element("panel-list").hidden = true;
	element("panel-detail").hidden = false;
	element<HTMLTextAreaElement>("detail-name").value = pin.name;
	const when = new Date(pin.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
	element("detail-meta").textContent = `${when} · ${pin.created_by}${pin.accuracy === null ? "" : ` · ±${Math.ceil(pin.accuracy * 3.28084)} ft`}`;
	const photo = element<HTMLImageElement>("detail-photo");
	const url = pin.photo_hash ? photoUrl(pin.photo_hash) : null;
	photo.hidden = !url;
	if (url) photo.src = url;
	else photo.removeAttribute("src");
}

/** The map files with the edits still publishing drawn over them, on the map, in the trail picker and in the search box. */
function drawEdits(): void {
	const pinned = new Set(layout.distances.filter((distance) => distance.pinned).map((distance) => featureOfLabel(distance.id)));
	shown = previewEdits(baseTrails, basePotential, pendingEdits, (id) => pinned.has(id));
	parcels?.setPending(pendingEdits);
	drawnKey = pendingEdits.map((edit) => edit.id).join(" ");
	(map.getSource("trails") as GeoJSONSource | undefined)?.setData(shown.trails);
	trees3d?.trailsChanged();
	(map.getSource("potential") as GeoJSONSource | undefined)?.setData(shown.potential);
	routes?.setTrails(shown.trails, pageRevision);
	potentialEntries = shown.potential.features.map((f) => ({ id: f.properties.id, name: f.properties.name, meta: "Not cleared", group: "Potential Trails", bounds: boundsOf(f.geometry.coordinates), aliases: f.properties.earlier_names }));
	search?.refresh();
	placeLabels(false);
}

/**
 * The trails and potential trails for a revision, from the live trails API. A Worker without it, or a document from another
 * revision before trails are saved live, falls back to the package's files, which draw the same trails.
 */
async function trailsFor(revision: string): Promise<[LineCollection, LineCollection]> {
	try {
		const live = await getTrails();
		if (live.live || live.revision === revision) {
			trailsLive = live.live;
			return [live.trails, live.potential];
		}
	} catch (error) {
		if (error instanceof SignedOut) throw error;
	}
	return Promise.all([
		mapJson<LineCollection>("native/trails.geojson", revision),
		mapJson<LineCollection>("native/potential.geojson", revision).catch(() => NO_LINES),
	]);
}

/** Swaps in the map that's served now where the page stands: same view, same panels, no reload. Drawing waits for drawEdits. */
async function loadServedMap(): Promise<string> {
	const served = await servedRevision();
	if (served === pageRevision) return served;
	const [nextLayout, [trails, potential], nextRoadNames, nextParcels] = await Promise.all([
		mapJson<Layout>("native/layout.json", served),
		trailsFor(served),
		mapJson<RoadNames>("native/names.json", served),
		mapJson<ParcelCollection>("native/parcels.geojson", served).catch(() => NO_PARCELS),
	]);
	useRevision(served);
	pageRevision = served;
	layout = nextLayout;
	useSite(layout.site, layout.fit);
	document.documentElement.style.setProperty("--brand", site().brand.color); // A phone's main button (phone.css).
	baseTrails = trails;
	basePotential = potential;
	roadNames = nextRoadNames;
	for (const name of MAP_SOURCES) {
		const data = `${location.origin}${mapUrl(`native/${name}.geojson`)}`;
		// A layer left out of the style until it shows, such as the scenery, draws this revision's file when it's put back.
		const spec = wholeStyle.sources[name];
		if (spec?.type === "geojson") spec.data = data;
		(map.getSource(name) as GeoJSONSource | undefined)?.setData(data);
	}
	drawRoadNames(map, roadNames, theme());
	parcels?.setData(nextParcels);
	rebuildLabels();
	layers?.rebuild();
	print?.reset();
	drawnKey = "a new map";
	return served;
}

async function start(): Promise<void> {
	mode.add("add-pin", { on: () => placing, crosshair: () => true, leave: () => setPlacing(false) });
	mode.add("task-pick", { on: () => tasks?.picking() != null, crosshair: () => tasks?.picking() === "point", leave: () => tasks?.escape() });
	mode.add("labels", { on: () => editingLabels });
	mode.add("split", { on: () => routes?.splitting() === true });
	mode.add("zones", { on: () => zones?.active() === true });
	pageRevision = await servedRevision();
	useRevision(pageRevision);
	// The map starts once the files it draws from are in, which the browser keeps: the style is asked for as soon as the layout
	// names today's season, and the trails API, which asks D1, is awaited only where the trails are first needed. Until
	// December 2 the style waited for all of them, and the map for the trails API too.
	const layoutLoaded = mapJson<Layout>("native/layout.json");
	const trailsLoaded = trailsFor(pageRevision);
	trailsLoaded.catch(() => {}); // Reported where it's awaited, below.
	let firstParcels: ParcelCollection, firstStyle: StyleSpecification;
	[layout, roadNames, firstParcels, sceneryImages, firstStyle] = await Promise.all([
		layoutLoaded,
		mapJson<RoadNames>("native/names.json"),
		// A map published before neighbors had names has no parcels file.
		mapJson<ParcelCollection>("native/parcels.geojson").catch(() => NO_PARCELS),
		layoutLoaded.then((loaded) => (showsScenery(savedState(), loaded.overlays ?? []) ? loadSceneryImages(theme(), (file) => mapUrl(file)) : null)),
		layoutLoaded.then((loaded) => fetchStyle(loaded.seasons)),
	]);
	useSite(layout.site, layout.fit);
	if (sceneryImages) sceneryLoadedFor = `${theme()}|${pageRevision}`;
	const [west, south, east, north] = layout.fit;
	map = new MapView({
		container: "map", style: styleFrom(firstStyle), bounds: [[west, south], [east, north]], fitBoundsOptions: { padding: 40 },
		// Turning and tilting wait for the 3D button, which switches them on; pitchWithRotate lets a drag that turns also tilt then.
		maxZoom: 21, maxPitch: 70, dragRotate: false, pitchWithRotate: true, touchPitch: false, attributionControl: false,
	});
	map.touchZoomRotate.disableRotation();
	document.getElementById("paint-open")!.onclick = async () => {
		const { openPainting } = await import("./painter/ui.ts");
		openPainting(map, shown?.trails ?? baseTrails, layout);
	};
	// Pins and who's looking are asked for now, beside the routes, zones and edits set up below, instead of after them: pins
	// showed only once all of those had answered one after another until December 2. Pins drawn before the style has loaded
	// are drawn again when it has.
	const pinsFirst = pullPins().catch(failed);
	const meLoaded = getMe();
	meLoaded.catch(() => {}); // Reported where it's awaited, below.
	// The opening view, as the constructor just fitted it. Taken here rather than on "load", which waits for every source and
	// image and can come after someone has zoomed in, leaving the minimum zoom stuck close in.
	overviewZoom = map.getZoom();
	map.setMinZoom(overviewZoom - 0.4);
	// For the browser checks: resolves once the map has drawn everything asked of it, so a check needn't compare screenshots.
	(window as unknown as { mapIdle: () => Promise<void> }).mapIdle = () => new Promise((resolve) => {
		map.once("idle", () => resolve());
		map.triggerRepaint();
	});
	// Also for them: where a place on the map is on the screen, to point at a neighbor's parcel.
	(window as unknown as { mapPoint: (at: [number, number]) => { x: number; y: number } }).mapPoint = (at) => {
		const { x, y } = map.project(at);
		return { x, y };
	};
	// Shows only while a background that needs crediting is on.
	map.addControl(new AttributionControl({ compact: true }), "top-left");
	corners = createCorners({ map, say, terrain: layout.terrain });
	createPhone({ closePanel: () => showPanel(null), closeLayers: corners.closeLayers, addPin: () => setPlacing(true), moved: () => placeLabels(true) });
	parcels = createParcels({
		map, color: () => COLORS[theme()],
		canHover: () => mode.owner() === "browse",
		busyAt: (point) => routes?.trailAt(point) != null
			|| (!!map.getLayer("pins") && map.queryRenderedFeatures([[point.x - 12, point.y - 12], [point.x + 12, point.y + 12]], { layers: ["pins"] }).length > 0),
		canEdit: () => edits?.canEdit() === true,
		rename: (id, name) => queueEdit("parcel_name", { feature_id: id, name }),
		namesChanged: () => {
			rebuildLabels();
			search?.refresh();
			// A neighbor open in the panel takes its new name there too, leaving the rest as it is.
			const open = placePanel?.shown();
			if (open && panelMode === "place" && !element("panel").hidden) element("panel-title").textContent = searchEntries().find((item) => item.id === open.id)?.name ?? open.name;
		},
	}, firstParcels);
	layers = createLayers({
		map, overlays: () => layout.overlays ?? [], switches: () => switchTable(layout), style: () => wholeStyle, labelsChanged: () => placeLabels(false), say,
		potentialChanged: () => search?.refresh(),
		ensureScenery,
		// A new background can change what the 3D view stands on and its sky.
		changed: () => { relief?.apply(); syncTrees(); },
	});
	relief = createRelief({ map, background: () => layers!.background(), theme, say, trees: () => layers!.switchOn("scenery"), canopy: () => site().modules.includes("canopy"), toggled: () => { syncTrees(); syncLook(); } });
	trees3d = createTrees3d({ map, ground: () => relief!.ground(), say, trails: () => (shown?.trails ?? baseTrails)?.features.map((f) => f.geometry.coordinates) ?? [] });
	look3d = createLook3d({ map, canHover: () => mode.owner() === "browse", theme, colors: () => layout.colors[theme()] as { ink: string; paper: string; neighbor_label: string }, font: () => getComputedStyle(document.body).fontFamily });
	// Before the style.load below, so a new style's layers are taken in their own order before 3D comes back.
	createFrameBudget(map);
	const [tw, ts, te, tn] = layout.terrain;
	map.setMaxBounds([[tw, ts], [te, tn]]);
	map.on("style.load", () => {
		if (map.hasImage("crossing")) map.removeImage("crossing");
		map.addImage("crossing", crossingImage(), { pixelRatio: 1 });
		const rock = rockImage();
		if (map.hasImage("rock")) map.removeImage("rock");
		map.addImage("rock", rock.image, { pixelRatio: rock.pixelRatio });
		// The scenery's trees, small things and tiles, for this theme.
		addSceneryImages();
		drawRoadNames(map, roadNames, theme());
		drawPins();
		hikes?.draw();
		styleLabels();
		layers?.apply();
		relief?.apply();
		syncTrees();
		syncLook();
		// A new style brings back the map files' own trails, without live ones or the edits still publishing.
		if (pendingEdits.length || (trailsLive && baseTrails)) drawEdits();
	});
	map.once("load", () => {
		relief?.restore();
		// Names wait until the view is a little closer than the opening one, as on the phone.
		createLabels();
		styleLabels();
		placeLabels(false);
	});
	map.on("moveend", () => placeLabels(true));
	map.on("resize", () => placeLabels(false));
	map.on("mouseenter", "pins", () => { if (mode.owner() === "browse") map.getCanvas().style.cursor = "pointer"; });
	map.on("mouseleave", "pins", () => { map.getCanvas().style.cursor = ""; });
	map.on("click", (event: MapMouseEvent) => {
		// The crossing's marker opens its own card.
		if (layers?.tractorTrails.owns(event.originalEvent.target)) return;
		// So does a forest stand's.
		if (layers?.forest.owns(event.originalEvent.target)) return;
		// The one place a click on the map is handed out, to whichever mode owns it.
		switch (mode.owner()) {
			case "task-pick":
				tasks?.pick(event.lngLat, event.point);
				return;
			case "add-pin": {
				pending = { latitude: event.lngLat.lat, longitude: event.lngLat.lng };
				setPlacing(false);
				const name = element<HTMLInputElement>("new-pin-name");
				name.value = "";
				element<HTMLDialogElement>("new-pin").showModal();
				name.focus();
				return;
			}
			// Names are dragged, not clicked.
			case "labels": return;
			case "split":
				routes?.click(event.point);
				return;
			case "zones":
				zones?.click(event);
				return;
		}
		// A name standing in 3D opens its place, as a name on the flat map does.
		const card = look3d?.cardAt(event.point);
		if (card) {
			search?.remember(card);
			showPlace(card);
			return;
		}
		const box: [[number, number], [number, number]] = [[event.point.x - 12, event.point.y - 12], [event.point.x + 12, event.point.y + 12]];
		const id = map.queryRenderedFeatures(box, { layers: ["pins"] })[0]?.properties?.id as string | undefined;
		if (id) openDetail(id);
		else {
			// With Tractor slopes on, a click off the trails checks the ground there.
			const onTrail = routes?.trailAt(event.point);
			routes?.click(event.point);
			// A neighbor's parcel opens its card. Dan's land isn't one, so a click there still checks the slope.
			const parcel = !onTrail ? parcels?.at(event.lngLat) : null;
			if (parcel) {
				search?.remember(parcel.id);
				showPlace(parcel.id);
				return;
			}
			if (parcels?.selected() && !element("panel").hidden && panelMode === "place") showPanel(null);
			if (!onTrail) {
				layers?.tractor.check(event.lngLat.lng, event.lngLat.lat);
				// With Treetops on and Tractor slopes off, it says how tall the trees are there.
				layers?.canopy.check(event.lngLat.lng, event.lngLat.lat);
			}
		}
	});
	// After the map's own handlers, so its first load can't finish before they're listening.
	const trailNote = notes.attach({ field: element("trail-note"), status: element("trail-note-status") });
	const placeNote = noteElements();
	const placeNoteBox = notes.attach(placeNote);
	[baseTrails, basePotential] = await trailsLoaded;
	if (trailsLive) drawnKey = "live trails"; // Not yet drawn, so the first look at the queue below draws them.
	// The woods stand back from the trails in 3D, so trees built before the trails arrived are built again around them.
	trees3d?.trailsChanged();
	routes = await createRoutes({
		map, theme, say, quiet, quietSoon, failed, canSelect: () => {
			// Choosing a task's trail lights trails up as choosing one to look at does.
			const owner = mode.owner();
			return owner === "browse" || owner === "split" || (owner === "task-pick" && tasks?.picking() === "trail");
		},
		showNote: (id) => { element("trail-note-field").hidden = !id; trailNote.show(id); },
		canEditMap: () => edits?.canEdit() === true,
		queueEdit,
		panelWidth: () => (element("panel").hidden || innerWidth <= 480 ? 0 : element("panel").offsetWidth),
		closePanelOnNarrow: () => { if (innerWidth <= 480) showPanel(null); },
	}, baseTrails, pageRevision);
	placePanel = createPlace({
		map,
		noteField: (id) => { placeNoteBox.show(id); return placeNote.root; },
		details: (entry) => parcels?.details(entry.id) ?? [],
		opened: (id) => parcels?.select(id),
		actions: (entry) => {
			if (entry.group !== "Potential Trails" || !edits?.canEdit()) return [];
			const action = (text: string, kind: string, payload: unknown, question: string) => {
				const button = document.createElement("button");
				button.type = "button";
				button.textContent = text;
				button.onclick = () => { if (confirm(question)) queueEdit(kind, payload); };
				return button;
			};
			return [
				action("Mark Cleared", "cleared", { feature_id: entry.id }, `Mark ${entry.name} cleared?`),
				action("Remove", "remove", { feature_ids: [entry.id] }, `Remove ${entry.name} from the map?`),
			];
		},
		closePanelOnNarrow: () => { if (innerWidth <= 480) showPanel(null); },
	});
	potentialEntries = basePotential.features.map((f) => ({ id: f.properties.id, name: f.properties.name, meta: "Not cleared", group: "Potential Trails", bounds: boundsOf(f.geometry.coordinates), aliases: f.properties.earlier_names }));
	hikes = createHikes({
		map, say, quiet, quietSoon, failed,
		showing: () => !element("panel").hidden && panelMode === "hikes",
		panelWidth: () => (element("panel").hidden || innerWidth <= 480 ? 0 : element("panel").offsetWidth),
		hidePanelOnNarrow: () => { if (innerWidth <= 480) showPanel(null, true); },
		inTerrain: (longitude, latitude) => longitude >= tw && longitude <= te && latitude >= ts && latitude <= tn,
		setLimited: (limited) => {
			map.setMaxBounds(limited ? [[tw, ts], [te, tn]] : null);
			if (Number.isFinite(overviewZoom)) map.setMinZoom(limited ? overviewZoom - 0.4 : null);
		},
	});
	zones = await createZones({ map, theme, say, quiet, quietSoon, failed, ownsMap: () => mode.owner() === "zones" }).catch((error) => { failed(error); return undefined; });
	const inDetail = () => openId !== null || (panelMode === "hikes" && hikes?.isOpen() === true) || (panelMode === "tasks" && tasks?.isOpen() === true);
	const toggle = (mode: PanelMode) => showPanel(!element("panel").hidden && panelMode === mode && !inDetail() ? null : mode);
	// Work on the property is for the people who assign it and do it. Nobody else's page loads any of it.
	try {
		const me = await meLoaded;
		corners?.account(me.email);
		if (me.role !== "guest") {
			const { createTasks } = await import("./tasks.ts");
			tasks = createTasks({
				map, viewer: me, theme, paper: () => layout.colors[theme()].paper, say, quiet, failed,
				showing: tasksShowing, openPanel: () => showPanel("tasks"), closePanel: () => showPanel(null),
				hidePanelOnNarrow: () => { if (innerWidth <= 480) showPanel(null, true); },
				panelWidth: () => (element("panel").hidden || innerWidth <= 480 ? 0 : element("panel").offsetWidth),
				pickStarting: () => { mode.enter("task-pick"); routes?.clearHover(); },
				modeChanged: () => mode.sync(),
				selectedTrail: () => routes?.selected() ?? null, trailAt: (point) => routes?.trailAt(point) ?? null, trail: (id) => routes?.trail(id) ?? null,
				zones: () => zones?.list() ?? [], zone: (id) => zones?.place(id) ?? null,
			});
			element("tasks-button").onclick = () => toggle("tasks");
		}
	} catch (error) {
		// The map still works without them.
		failed(error);
	}
	scheme.addEventListener("change", async () => {
		// A full reload, so the pins, crossing marks and route lines are all drawn again in the new colors.
		sceneryImages = null;
		sceneryLoadedFor = "";
		if (showsScenery(savedState(), layout.overlays ?? [])) {
			sceneryImages = await loadSceneryImages(theme(), (file) => mapUrl(file));
			sceneryLoadedFor = `${theme()}|${pageRevision}`;
		}
		map.setStyle(await loadStyle(), { diff: false });
		styleLabels();
	});

	print = setUpPrint();
	edits = await createEdits({
		failed,
		ready: (canEdit) => { element("edit-labels").hidden = !canEdit; },
		preview: (list) => {
			pendingEdits = list;
			if (list.map((edit) => edit.id).join(" ") !== drawnKey) drawEdits();
		},
		load: loadServedMap,
	}, pageRevision).catch((error) => { failed(error); return undefined; });
	labelEdit = createLabelEdit({
		map,
		// Spots saved but still publishing come first, so moving a name again starts where it was left.
		labels: () => [
			...layout.places.map((place) => ({ id: place.id, text: place.name, at: shown?.positions.get(place.id) ?? place.owner ?? place.anchor })),
			...layout.distances.filter((distance) => !shown?.hiddenLabels.has(distance.id))
				.map((distance) => ({ id: distance.id, text: distance.text, at: shown?.positions.get(featureOfLabel(distance.id)) ?? distance.pinned ?? distance.anchor })),
		],
		setEditing: (editing) => { editingLabels = editing; placeLabels(false); },
		save: (positions) => edits ? edits.queue("labels", { positions }) : Promise.resolve(),
		failed,
	});
	element("edit-labels").onclick = () => {
		mode.enter("labels");
		showPanel(null);
		labelEdit?.start();
	};
	element("add-button").onclick = () => setPlacing(!placing);
	document.addEventListener("keydown", (event) => {
		const typing = (event.target as HTMLElement).matches("textarea, select, input:not([type=checkbox]):not([type=radio])");
		if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey && !element<HTMLDialogElement>("new-pin").open) {
			event.preventDefault();
			search?.focus();
			return;
		}
		if (event.key !== "Escape" || element<HTMLDialogElement>("new-pin").open) return;
		// The menu and Layers sit over everything, so they go first. Then Esc is the owner's, as a click is.
		if (corners?.escape()) return;
		switch (mode.owner()) {
			case "add-pin": setPlacing(false); return;
			case "task-pick": tasks?.escape(); return;
			case "labels": return;
			case "split": routes?.escape(); return;
			// A zone's name field has its own Esc; with nothing of the zones' to put down, Esc goes on to the rest of the page.
			case "zones": if (!typing && zones?.escape()) return; break;
		}
		if (!element("panel").hidden && panelMode === "place") showPanel(null);
		else routes?.escape();
	});
	// The search box last, so a check can wait for its handlers to know the page is ready.
	const panelWidth = () => (element("panel").hidden || innerWidth <= 480 ? 0 : element("panel").offsetWidth);
	search = createSearch({
		entries: searchEntries,
		opening: async () => { await routes?.refresh(true); },
		go: (entry) => {
			if (entry.group === "Routes") return routes?.openSaved(entry.id);
			if (entry.trail) routes?.show(entry.id);
			else if (entry.group === "Pins") openDetail(entry.id);
			else showPlace(entry);
			frame(map, entry.bounds, panelWidth());
		},
	});
	element("list-button").onclick = () => toggle("pins");
	element("routes-button").onclick = () => toggle("routes");
	element("hikes-button").onclick = () => toggle("hikes");
	element("panel-close").onclick = () => {
		if (openId) renderList();
		else if (panelMode === "hikes" && hikes?.isOpen()) hikes.renderList();
		else if (panelMode === "tasks" && tasks?.isOpen()) tasks.renderList();
		else showPanel(null);
	};
	element("new-pin-cancel").onclick = () => element<HTMLDialogElement>("new-pin").close();
	element("new-pin-form").addEventListener("submit", async () => {
		const name = element<HTMLInputElement>("new-pin-name").value.trim();
		if (!name || !pending) return;
		const pin: Waypoint = {
			id: crypto.randomUUID(), name, ...pending, accuracy: null, photo_hash: null, thumb_hash: null,
			created_at: Date.now(), created_by: "", deleted: false, seq: 0,
		};
		pending = null;
		await save(pin);
	});
	element("panel-detail").addEventListener("submit", async (event) => {
		event.preventDefault();
		const pin = openId && waypoints.get(openId);
		const name = element<HTMLTextAreaElement>("detail-name").value.trim();
		if (pin && name && (await save({ ...pin, name }))) renderList();
	});
	element("detail-show").onclick = () => {
		const pin = openId && waypoints.get(openId);
		if (!pin) return;
		map.flyTo({ center: [pin.longitude, pin.latitude], zoom: Math.max(17, map.getZoom()), duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 600 });
		if (innerWidth <= 480) showPanel(null);
	};
	element("detail-delete").onclick = async () => {
		const pin = openId && waypoints.get(openId);
		if (!pin || !(await save({ ...pin, deleted: true }))) return;
		renderList();
		undo = pin;
		clearTimeout(undoTimer);
		say(`Deleted “${pin.name.slice(0, 40)}”.`, {
			label: "Undo",
			run: async () => {
				const restored = undo && waypoints.get(undo.id);
				clearTimeout(undoTimer);
				undo = null;
				quiet();
				if (restored) {
					await save({ ...restored, deleted: false });
					renderList();
				}
			},
		});
		undoTimer = setTimeout(() => { undo = null; }, 8000);
		quietSoon(8000);
	};
	await pinsFirst;
	await refresh();
	addEventListener("focus", () => { void refresh(); void edits?.refresh().catch(failed); });
	setInterval(() => { if (document.visibilityState === "visible") void refresh(); }, 60_000);
}

start().catch(failed);
