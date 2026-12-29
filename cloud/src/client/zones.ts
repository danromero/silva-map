import { Marker, type GeoJSONSource, type Map as MapView, type MapLayerMouseEvent, type MapMouseEvent } from "maplibre-gl";
import { mapUrl } from "./map-files.ts";
import { SignedOut } from "./api.ts";
import "./zones.css";
import { phonePadding } from "./phone.ts";
import {
	acresOf, addBend, contains, copyLayout, copyLines, crosses, fromMeters, hasCrossing, layoutProblem, lengthInside, lineIndex, MAX_ZONE_NAME, mergeZones, METERS_PER_MILE,
	moveBend, moveNode, nearestOn, nextZoneName, nodeKey, nodeKind, nodesOf, removeBend, renameZone, ringPath, same, sharedRuns, splitZone, takeTrail, toMeters, zoneColors,
	type Point, type Zone, type ZoneDocument, type ZoneLayout, type ZoneLine,
} from "../zone-model.ts";

/**
 * The maintenance zones. Everyone signed in can see them. Dan can drag their corners on a wide screen: a corner belongs
 * to the shared line, so both zones reshape together. He can also bring in a trail, split, merge and rename.
 * Only Save writes anything.
 */

export interface ZoneHost {
	map: MapView;
	theme: () => "light" | "dark";
	say: (text: string, action?: { label: string; run: () => void }) => void;
	quiet: () => void;
	/** Hides the message showing now after `ms`, unless another has replaced it. */
	quietSoon: (ms: number) => void;
	failed: (error: unknown) => void;
	/** Whether the zones own the map's clicks and cursor now; placing a pin or choosing a task's spot over them doesn't (map-mode.ts). */
	ownsMap: () => boolean;
}
export type Zones = Awaited<ReturnType<typeof createZones>>;

interface Stored { document: ZoneDocument; version: number; can_edit: boolean; ready: boolean }
interface Trail { name: string; coords: Point[]; meters: Point[]; length: number }
interface Stat { acres: number; meters: number; trails: { name: string; meters: number; part: boolean }[] }
type Corner = { kind: "bend"; line: number; index: number } | { kind: "node"; key: string };
interface Drag { base: ZoneLine[]; apply: (to: Point) => ZoneLine[] | null; moved: boolean; invalid: boolean; slides: boolean; corner: Corner; origin: { x: number; y: number } }
interface Draft { version: number; lines: ZoneLine[]; zones?: Zone[] }
type Tool = "trail" | "split" | "merge";

const EMPTY = { type: "FeatureCollection" as const, features: [] };
const DRAFT = "zones-draft-1";
const WIDE = matchMedia("(min-width: 900px) and (pointer: fine)");
const LINE_COLOR = { light: "#2b2620", dark: "#f4f0e6" };
const HALO_COLOR = { light: "#fffef9", dark: "#1c1c1c" };
const WARNING = "#d32f2f";
/** Soft washes that tell neighboring zones apart. They avoid the map's own greens and yellows. */
const TINTS = {
	light: ["#c2573f", "#3a78b0", "#8b5ca8", "#c98a1e", "#2a8f88", "#b34e7d"],
	dark: ["#ff9a80", "#79b8f0", "#c9a0ea", "#f2c060", "#6fd6cc", "#f090b8"],
};
const SNAP_PX = 10;
/** A line this close to a trail's end is at a junction, not cutting the trail. */
const NEAR_TRAIL_END_M = 15;
const MIN_LISTED_M = 15;
const DRAG_START_PX = 3;
const MAX_UNDO = 100;
/** How close a click has to be to a trail, or to a zone's edge, to count. */
const REACH_PX = 12;

const miles = (meters: number) => (meters / METERS_PER_MILE).toFixed(2);
const pathsOf = (value: { type: string; coordinates: unknown }): Point[][] => {
	if (value.type === "LineString") return [value.coordinates as Point[]];
	if (value.type === "MultiLineString" || value.type === "Polygon") return value.coordinates as Point[][];
	return [];
};
const plain = (path: number[][]): Point[] => path.map((c) => [c[0], c[1]]);

function storedDraft(): Draft | null {
	try { return JSON.parse(localStorage.getItem(DRAFT) ?? "null"); } catch { return null; }
}
function writeDraft(value: Draft | null): void {
	try {
		if (value) localStorage.setItem(DRAFT, JSON.stringify(value));
		else localStorage.removeItem(DRAFT);
	} catch { /* The draft is a convenience. */ }
}

async function request(init?: RequestInit, accept: number[] = []): Promise<Response> {
	const response = await fetch("/api/zones", { ...init, redirect: "manual" });
	if (response.type === "opaqueredirect" || response.status === 403) throw new SignedOut();
	if (!response.ok && !accept.includes(response.status)) throw new Error(`HTTP ${response.status}`);
	return response;
}

/** The same whichever order a line's fields came in, so an undone edit reads as no edit. */
const layoutKey = (layout: ZoneLayout) => JSON.stringify([layout.lines.map((l) => [l.coords, l.locked]), layout.zones.map((z) => [z.id, z.name, z.ring])]);

/** The roomiest spot inside an outline, for its label. */
function labelPoint(outline: Point[]): Point {
	const xs = outline.map((p) => p[0]), ys = outline.map((p) => p[1]);
	const [left, right, bottom, top] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
	let best: Point = outline[0], room = -1;
	for (let i = 0.5; i < 24; i++) {
		for (let j = 0.5; j < 24; j++) {
			const p: Point = [left + (right - left) * i / 24, bottom + (top - bottom) * j / 24];
			if (!contains(outline, p)) continue;
			const distance = nearestOn(outline, p).distance;
			if (distance > room) { room = distance; best = p; }
		}
	}
	return best;
}

export async function createZones(host: ZoneHost) {
	const { map } = host;
	const [stored, trailData] = await Promise.all([
		request().then((r) => r.json() as Promise<Stored>),
		fetch(mapUrl("native/trails.geojson")).then((r) => r.json()),
	]);
	let zones = stored.document.zones;
	let colors = zoneColors(zones, TINTS.light.length);
	let version = stored.version;
	let saved: ZoneLayout = { lines: stored.document.lines, zones: stored.document.zones };
	let lines = copyLines(saved.lines);
	const trails: Trail[] = (trailData.features as { properties: { name?: string }; geometry: { type: string; coordinates: number[][] } }[])
		.filter((f) => f.geometry.type === "LineString" && f.properties.name)
		.map((f) => {
			const coords = plain(f.geometry.coordinates);
			const meters = coords.map(toMeters);
			return { name: f.properties.name!, coords, meters, length: meters.slice(1).reduce((sum, p, i) => sum + Math.hypot(p[0] - meters[i][0], p[1] - meters[i][1]), 0) };
		});
	const junctions = trails.flatMap((t) => [t.meters[0], t.meters.at(-1)!]);
	let snapPaths: Point[][] | null = null;

	let showing = false;
	let editing = false;
	let selected: number | null = null;
	let corner: Corner | null = null;
	let drag: Drag | null = null;
	let snapPoint: Point | null = null;
	let undo: string[] = [];
	let redo: string[] = [];
	let dirty = false;
	let busy = false;
	let stats: Stat[] = [];
	let cuts: { point: Point; name: string; line: number }[] = [];
	let frame = 0;
	let pointer: { x: number; y: number; alt: boolean } | null = null;
	let justDragged = false;
	let tool: Tool | null = null;
	/** The split line drawn so far. */
	let cut: Point[] = [];
	/** What the tool would do at the pointer. */
	let preview: { path?: Point[]; point?: Point } | null = null;

	const card = document.createElement("section");
	card.id = "zones";
	card.setAttribute("aria-label", "Zones");
	card.hidden = true;
	const make = <K extends keyof HTMLElementTagNameMap>(tag: K, id: string, text = "") => {
		const node = document.createElement(tag);
		node.id = id;
		node.textContent = text;
		if (node instanceof HTMLButtonElement) node.type = "button";
		return node;
	};
	const header = document.createElement("header");
	const title = make("h1", "zones-title", "Zones");
	const nameInput = make("input", "zones-name");
	nameInput.maxLength = MAX_ZONE_NAME;
	nameInput.autocomplete = "off";
	nameInput.setAttribute("aria-label", "Zone name");
	const close = make("button", "zones-close", "Done");
	header.append(title, nameInput, close);
	const summary = make("p", "zones-summary");
	const body = make("div", "zones-body");
	const cutNote = make("p", "zones-cuts");
	const note = make("p", "zones-note");
	note.setAttribute("role", "status");
	const tools = make("div", "zones-tools");
	const toolButtons: [HTMLButtonElement, Tool][] = [[make("button", "zones-take", "Add Trail"), "trail"], [make("button", "zones-split", "Split"), "split"], [make("button", "zones-merge", "Merge"), "merge"]];
	tools.append(...toolButtons.map(([button]) => button));
	const actions = make("div", "zones-actions");
	const editButton = make("button", "zones-edit", "Edit");
	const undoButton = make("button", "zones-undo", "Undo");
	const redoButton = make("button", "zones-redo", "Redo");
	const discardButton = make("button", "zones-discard", "Discard");
	const saveButton = make("button", "zones-save", "Save");
	actions.append(editButton, undoButton, redoButton, discardButton, saveButton);
	card.append(header, summary, body, cutNote, note, tools, actions);
	document.body.append(card);

	let labels: { marker: Marker; key: string; id: string; name: string }[] = [];

	/** One label for each zone, remade when a split, merge or rename changes them. */
	function syncLabels(): void {
		if (labels.length === zones.length && labels.every((label, i) => label.id === zones[i].id && label.name === zones[i].name)) return;
		for (const label of labels) label.marker.remove();
		labels = zones.map((zone) => {
			const node = document.createElement("div");
			node.className = "zone-label";
			node.textContent = zone.name;
			const marker = new Marker({ element: node }).setLngLat([0, 0]);
			if (showing) marker.addTo(map);
			return { marker, key: "", id: zone.id, name: zone.name };
		});
	}
	syncLabels();

	const pathOf = (index: number) => ringPath(lines, zones[index]);
	const displayName = (index: number) => (/^\d+$/.test(zones[index].name) ? `Zone ${zones[index].name}` : zones[index].name);

	function measure(): void {
		const outlines = zones.map((_, i) => pathOf(i).map(toMeters));
		const inside = trails.map((trail) => outlines.map((outline) => lengthInside(outline, trail.meters)));
		stats = zones.map((_, i) => {
			const listed = trails.flatMap((trail, t) => {
				const here = inside[t][i];
				if (here < MIN_LISTED_M) return [];
				const elsewhere = inside[t].reduce((sum, value) => sum + value, 0) - here;
				return [{ name: trail.name, meters: here, part: elsewhere >= MIN_LISTED_M }];
			});
			return { acres: acresOf(pathOf(i)), meters: trails.reduce((sum, _trail, t) => sum + inside[t][i], 0), trails: listed.sort((a, b) => b.meters - a.meters) };
		});
		cuts = [];
		for (const [lineId, line] of lines.entries()) {
			if (line.locked) continue;
			const edge = line.coords.map(toMeters);
			for (let i = 1; i < edge.length; i++) {
				for (const trail of trails) {
					let along = 0;
					for (let j = 1; j < trail.meters.length; j++) {
						const a = trail.meters[j - 1], b = trail.meters[j];
						const step = Math.hypot(b[0] - a[0], b[1] - a[1]);
						if (crosses(edge[i - 1], edge[i], a, b)) {
							const near = nearestOn([a, b], nearestOn([edge[i - 1], edge[i]], a).point);
							if (along >= NEAR_TRAIL_END_M && trail.length - along - step >= NEAR_TRAIL_END_M) cuts.push({ point: near.point, name: trail.name, line: lineId });
						}
						along += step;
					}
				}
			}
		}
	}

	function cornerPoint(value: Corner): Point | null {
		if (value.kind === "bend") return lines[value.line]?.coords[value.index] ?? null;
		return nodesOf(lines).get(value.key)?.point ?? null;
	}

	function drawShapes(): void {
		(map.getSource("zones-areas") as GeoJSONSource | undefined)?.setData({
			type: "FeatureCollection",
			features: zones.map((_, i) => ({ type: "Feature", properties: { selected: i === selected, tint: TINTS[host.theme()][colors[i]] }, geometry: { type: "Polygon", coordinates: [pathOf(i)] } })),
		});
		(map.getSource("zones-lines") as GeoJSONSource | undefined)?.setData({
			type: "FeatureCollection",
			features: lines.map((line) => ({ type: "Feature", properties: { locked: line.locked, invalid: !!drag?.invalid && !line.locked }, geometry: { type: "LineString", coordinates: line.coords } })),
		});
		drawHandles();
		(map.getSource("zones-cuts") as GeoJSONSource | undefined)?.setData(editing ? {
			type: "FeatureCollection",
			features: cuts.map((cut) => ({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: fromMeters(cut.point) } })),
		} : EMPTY);
		(map.getSource("zones-snap") as GeoJSONSource | undefined)?.setData(snapPoint ? { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: fromMeters(snapPoint) } } : EMPTY);
		drawPreview();
	}

	function drawPreview(): void {
		const features: { type: "Feature"; properties: Record<string, unknown>; geometry: { type: "LineString"; coordinates: Point[] } | { type: "Point"; coordinates: Point } }[] = [];
		if (tool && preview?.path) features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: preview.path } });
		if (tool && preview?.point) features.push({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: preview.point } });
		(map.getSource("zones-preview") as GeoJSONSource | undefined)?.setData({ type: "FeatureCollection", features });
	}

	function drawHandles(): void {
		const features: { type: "Feature"; properties: Record<string, unknown>; geometry: { type: "Point"; coordinates: Point } }[] = [];
		if (editing && selected !== null) {
			const nodes = nodesOf(lines);
			const shown = new Set<string>();
			const add = (point: Point, kind: string, data: Record<string, unknown>, id: string) => {
				if (shown.has(id)) return;
				shown.add(id);
				features.push({ type: "Feature", properties: { kind, ...data }, geometry: { type: "Point", coordinates: point } });
			};
			for (const ref of zones[selected].ring) {
				const lineId = lineIndex(ref);
				const line = lines[lineId];
				if (line.locked) continue;
				line.coords.forEach((point, index) => {
					const isEnd = index === 0 || index === line.coords.length - 1;
					if (isEnd) {
						const key = nodeKey(point);
						const state = nodeKind(lines, nodes.get(key)!);
						if (state !== "pinned") add(point, state === "slides" ? "slide" : "corner", { key, chosen: corner?.kind === "node" && corner.key === key }, `n${key}`);
					} else {
						add(point, "corner", { line: lineId, index, chosen: corner?.kind === "bend" && corner.line === lineId && corner.index === index }, `b${lineId}-${index}`);
					}
					if (index > 0) {
						const before = line.coords[index - 1];
						add([(before[0] + point[0]) / 2, (before[1] + point[1]) / 2], "add", { line: lineId, after: index - 1 }, `m${lineId}-${index}`);
					}
				});
			}
		}
		(map.getSource("zones-handles") as GeoJSONSource | undefined)?.setData({ type: "FeatureCollection", features });
	}

	function placeLabels(): void {
		syncLabels();
		zones.forEach((_, i) => {
			const path = pathOf(i);
			const key = JSON.stringify(path);
			if (labels[i].key === key) return;
			labels[i].key = key;
			labels[i].marker.setLngLat(fromMeters(labelPoint(path.map(toMeters))));
		});
	}

	const row = (index: number) => {
		const button = document.createElement("button");
		button.type = "button";
		button.className = "row";
		const name = document.createElement("span");
		name.textContent = displayName(index);
		const amount = document.createElement("span");
		amount.className = "amount";
		amount.textContent = `${miles(stats[index].meters)} mi · ${stats[index].acres.toFixed(1)} ac`;
		button.append(name, amount);
		button.onclick = () => { select(index); fit(index); };
		return button;
	};

	function renderCard(): void {
		const canEdit = stored.can_edit && WIDE.matches;
		const naming = editing && selected !== null;
		title.hidden = naming;
		nameInput.hidden = !naming;
		if (naming && document.activeElement !== nameInput) nameInput.value = zones[selected!].name;
		tools.hidden = !naming || !canEdit;
		for (const [button, name] of toolButtons) {
			button.setAttribute("aria-pressed", String(tool === name));
			button.disabled = busy;
		}
		body.replaceChildren();
		if (selected === null) {
			title.textContent = "Zones";
			summary.textContent = "";
			body.append(...zones.map((_, i) => row(i)));
		} else {
			const stat = stats[selected];
			title.textContent = displayName(selected);
			summary.textContent = `${miles(stat.meters)} mi · ${stat.acres.toFixed(1)} ac`;
			if (stat.trails.length) {
				const list = document.createElement("ul");
				for (const trail of stat.trails) {
					const item = document.createElement("li");
					const name = document.createElement("span");
					name.textContent = trail.name;
					const amount = document.createElement("span");
					amount.className = "amount";
					amount.textContent = `${trail.part ? "part · " : ""}${miles(trail.meters)} mi`;
					item.append(name, amount);
					list.append(item);
				}
				body.append(list);
			}
			const back = document.createElement("button");
			back.type = "button";
			back.textContent = "All Zones";
			back.style.marginTop = "8px";
			back.onclick = () => select(null);
			body.append(back);
		}
		const ownLines = selected === null ? null : new Set(zones[selected].ring.map(lineIndex));
		const names = [...new Set(cuts.filter((cut) => !ownLines || ownLines.has(cut.line)).map((cut) => cut.name))];
		cutNote.textContent = editing && names.length ? `Cuts ${names.join(", ")}` : "";
		note.textContent = !stored.ready ? "Editing needs the database update." : editing && selected === null ? "Click a zone to edit it."
			: tool === "trail" ? "Click a trail." : tool === "merge" ? "Click a neighbor." : tool === "split" ? (cut.length ? "Click the far edge." : "Click an edge.") : "";
		actions.hidden = !canEdit;
		editButton.hidden = editing;
		for (const button of [undoButton, redoButton, discardButton, saveButton]) button.hidden = !editing;
		undoButton.disabled = !undo.length || busy;
		redoButton.disabled = !redo.length || busy;
		discardButton.disabled = !dirty || busy;
		saveButton.disabled = !dirty || busy;
	}

	function refresh(): void {
		colors = zoneColors(zones, TINTS.light.length);
		measure();
		drawShapes();
		placeLabels();
		renderCard();
	}

	function select(index: number | null): void {
		if (tool && index !== selected) setTool(null);
		selected = index;
		corner = null;
		drawShapes();
		renderCard();
	}

	function fit(index: number): void {
		const path = pathOf(index);
		const xs = path.map((p) => p[0]), ys = path.map((p) => p[1]);
		map.fitBounds([[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]], {
			padding: phonePadding() ?? { top: 60, bottom: 80, right: 60, left: innerWidth > 900 ? 360 : 40 }, maxZoom: 18,
			duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 500,
		});
	}

	function setVisible(): void {
		for (const id of ["zones-fill", "zones-halo", "zones-line", "zones-locked"]) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", showing ? "visible" : "none");
	}

	function addLayers(): void {
		if (map.getSource("zones-areas")) return;
		const theme = host.theme();
		const before = map.getLayer("trail-halo") ? "trail-halo" : undefined;
		for (const id of ["zones-areas", "zones-lines", "zones-handles", "zones-cuts", "zones-snap", "zones-preview"]) map.addSource(id, { type: "geojson", data: EMPTY });
		map.addLayer({ id: "zones-fill", type: "fill", source: "zones-areas", paint: { "fill-color": ["get", "tint"], "fill-opacity": ["case", ["get", "selected"], 0.5, 0.2] } }, before);
		map.addLayer({ id: "zones-halo", type: "line", source: "zones-lines", filter: ["!", ["get", "locked"]], layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": HALO_COLOR[theme], "line-width": 4.5, "line-opacity": 0.7 } }, before);
		map.addLayer({ id: "zones-line", type: "line", source: "zones-lines", filter: ["!", ["get", "locked"]], layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": ["case", ["get", "invalid"], WARNING, LINE_COLOR[theme]], "line-width": 2, "line-dasharray": [2.2, 1.6] } }, before);
		map.addLayer({ id: "zones-locked", type: "line", source: "zones-lines", filter: ["get", "locked"], layout: { "line-join": "round" }, paint: { "line-color": LINE_COLOR[theme], "line-width": 1.25, "line-opacity": 0.75 } }, before);
		map.addLayer({ id: "zones-cuts", type: "circle", source: "zones-cuts", paint: { "circle-radius": 5, "circle-color": WARNING, "circle-stroke-color": HALO_COLOR[theme], "circle-stroke-width": 1.5 } });
		map.addLayer({ id: "zones-snap", type: "circle", source: "zones-snap", paint: { "circle-radius": 11, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": LINE_COLOR[theme], "circle-stroke-width": 1.5 } });
		map.addLayer({
			id: "zones-handles", type: "circle", source: "zones-handles",
			paint: {
				"circle-radius": ["match", ["get", "kind"], "add", 3.5, 6],
				"circle-color": ["case", ["boolean", ["get", "chosen"], false], LINE_COLOR[theme], ["==", ["get", "kind"], "slide"], "#9a958c", HALO_COLOR[theme]],
				"circle-opacity": ["match", ["get", "kind"], "add", 0.75, 1],
				"circle-stroke-color": LINE_COLOR[theme], "circle-stroke-width": 1.5,
			},
		});
		map.addLayer({ id: "zones-preview-line", type: "line", source: "zones-preview", filter: ["==", ["geometry-type"], "LineString"], layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": LINE_COLOR[theme], "line-width": 3 } });
		map.addLayer({ id: "zones-preview-point", type: "circle", source: "zones-preview", filter: ["==", ["geometry-type"], "Point"], paint: { "circle-radius": 5, "circle-color": LINE_COLOR[theme], "circle-stroke-color": HALO_COLOR[theme], "circle-stroke-width": 1.5 } });
		// Larger than the handle it sits on, so a corner is easy to catch.
		map.addLayer({ id: "zones-grab", type: "circle", source: "zones-handles", paint: { "circle-radius": 11, "circle-color": "#000", "circle-opacity": 0 } });
		setVisible();
		drawShapes();
	}

	function setShowing(next: boolean): void {
		showing = next;
		card.hidden = !next;
		zonesButton.setAttribute("aria-expanded", String(next));
		setVisible();
		for (const label of labels) {
			if (next) label.marker.addTo(map);
			else label.marker.remove();
		}
		if (next) refresh();
	}

	/** Puts the selection back on the same zone after the list of zones changes. */
	function keepSelected(id: string | null): void {
		selected = id === null ? null : zones.findIndex((zone) => zone.id === id);
		if (selected !== null && selected < 0) selected = null;
		if (selected === null) clearTool();
	}

	const selectedId = () => (selected === null ? null : zones[selected].id);

	function discardChanges(): void {
		const id = selectedId();
		clearTool();
		({ lines, zones } = copyLayout(saved));
		keepSelected(id);
		undo = [];
		redo = [];
		dirty = false;
		corner = null;
		writeDraft(null);
	}

	function stopEditing(): void {
		setTool(null);
		editing = false;
		corner = null;
		snapPoint = null;
		refresh();
	}

	async function loadSnapping(): Promise<void> {
		if (snapPaths) return;
		const [left, bottom, right, top] = lines.flatMap((l) => l.coords).reduce((b, p) => [Math.min(b[0], p[0]), Math.min(b[1], p[1]), Math.max(b[2], p[0]), Math.max(b[3], p[1])], [Infinity, Infinity, -Infinity, -Infinity]);
		const near = (p: number[]) => p[0] > left - 0.002 && p[0] < right + 0.002 && p[1] > bottom - 0.002 && p[1] < top + 0.002;
		const sources = await Promise.all(["stone_walls", "water", "fields"].map((name) => fetch(mapUrl(`native/${name}.geojson`)).then((r) => r.json())));
		const features = sources.flatMap((source) => source.features as { geometry: { type: string; coordinates: unknown } }[]);
		snapPaths = [...trails.map((trail) => trail.meters), ...features.flatMap((f) => pathsOf(f.geometry)).filter((path) => path.some(near)).map((path) => plain(path).map(toMeters))];
	}

	async function startEditing(): Promise<void> {
		await loadSnapping();
		editing = true;
		const draft = storedDraft();
		if (draft?.version === version) {
			// A draft from before zones could change holds only lines.
			const restored = copyLayout({ lines: draft.lines, zones: draft.zones ?? zones });
			if (layoutProblem(restored, stored.document) === null) {
				({ lines, zones } = restored);
				dirty = true;
				host.say("Restored unsaved edits.");
				host.quietSoon(3000);
			} else writeDraft(null);
		}
		refresh();
	}

	function change(before: ZoneLayout): void {
		undo.push(JSON.stringify(before));
		if (undo.length > MAX_UNDO) undo.shift();
		redo = [];
		dirty = true;
		writeDraft({ version, lines, zones });
		refresh();
	}

	function tell(text: string): void {
		host.say(text);
		host.quietSoon(3000);
	}

	/** Takes a tool's result as the new zones, or says why not. Returns whether it worked. */
	function commit(result: ZoneLayout | string, keep: string | null): boolean {
		if (typeof result === "string") {
			tell(result);
			return false;
		}
		const before = { lines, zones };
		({ lines, zones } = result);
		corner = null;
		keepSelected(keep);
		change(before);
		return true;
	}

	function restore(from: string[], to: string[]): void {
		const value = from.pop();
		if (!value) return;
		const id = selectedId();
		to.push(JSON.stringify({ lines, zones }));
		({ lines, zones } = JSON.parse(value) as ZoneLayout);
		corner = null;
		cut = [];
		preview = null;
		keepSelected(id);
		dirty = layoutKey({ lines, zones }) !== layoutKey(saved);
		writeDraft(dirty ? { version, lines, zones } : null);
		refresh();
	}

	async function save(): Promise<void> {
		busy = true;
		renderCard();
		try {
			const body = JSON.stringify({ base_version: version, lines: lines.map(({ coords, locked }) => ({ coords, locked })), zones: zones.map(({ id, name, ring }) => ({ id, name, ring })) });
			const response = await request({ method: "PUT", headers: { "content-type": "application/json" }, body }, [400, 409]);
			if (response.status === 400) {
				host.say(`Couldn't save: ${await response.text()}.`);
				return;
			}
			const result = (await response.json()) as Stored;
			if (response.status === 409) {
				host.say("Zones changed elsewhere.", { label: "Reload", run: () => { writeDraft(null); location.reload(); } });
				return;
			}
			version = result.version;
			saved = { lines: result.document.lines, zones: result.document.zones };
			undo = [];
			redo = [];
			dirty = false;
			writeDraft(null);
			host.say("Zones saved.");
			host.quietSoon(3000);
		} catch (error) {
			host.failed(error);
		} finally {
			busy = false;
			renderCard();
		}
	}

	const metersPerPixel = () => 40075016.686 * Math.cos(map.getCenter().lat * Math.PI / 180) / (512 * 2 ** map.getZoom());

	/** Corners catch on what can be found on the ground: junctions first, then walls, streams, field edges and trails. */
	function snapped(p: Point): Point {
		snapPoint = null;
		if (!snapPaths) return p;
		const reach = SNAP_PX * metersPerPixel();
		const here = toMeters(p);
		let best: Point | null = null;
		let bestDistance = reach * 1.5;
		for (const junction of junctions) {
			const distance = Math.hypot(here[0] - junction[0], here[1] - junction[1]);
			if (distance < bestDistance) { bestDistance = distance; best = junction; }
		}
		if (!best) {
			bestDistance = reach;
			for (const path of snapPaths) {
				const hit = nearestOn(path, here);
				if (hit.distance < bestDistance) { bestDistance = hit.distance; best = hit.point; }
			}
		}
		if (!best) return p;
		snapPoint = best;
		return fromMeters(best);
	}

	function pointAt(x: number, y: number): Point {
		const rect = map.getCanvas().getBoundingClientRect();
		const { lng, lat } = map.unproject([x - rect.left, y - rect.top]);
		return fromMeters(toMeters([lng, lat]));
	}

	function moveDrag(): void {
		frame = 0;
		if (!drag || !pointer) return;
		const raw = pointAt(pointer.x, pointer.y);
		snapPoint = null;
		const next = drag.apply(drag.slides || pointer.alt ? raw : snapped(raw));
		if (!next) return;
		lines = next;
		drag.invalid = hasCrossing(lines);
		measure();
		drawShapes();
		renderCard();
	}

	function endDrag(cancel: boolean): void {
		if (!drag) return;
		const finished = drag;
		drag = null;
		if (frame) { cancelAnimationFrame(frame); frame = 0; }
		pointer = null;
		snapPoint = null;
		map.getCanvas().style.cursor = "";
		corner = finished.corner;
		if (!finished.moved) { drawShapes(); return; }
		justDragged = true;
		setTimeout(() => { justDragged = false; }, 0);
		if (cancel || finished.invalid) {
			lines = finished.base;
			corner = null;
			if (finished.invalid && !cancel) { host.say("Zone edges can't cross."); host.quietSoon(3000); }
			refresh();
			return;
		}
		if (finished.corner.kind === "node") {
			const start = finished.corner.key;
			const moved = [...nodesOf(lines).keys()].find((key) => !nodesOf(finished.base).has(key));
			corner = { kind: "node", key: moved ?? start };
		}
		change({ lines: finished.base, zones });
	}

	document.addEventListener("mousemove", (event) => {
		if (!drag) return;
		if (!drag.moved && Math.hypot(event.clientX - drag.origin.x, event.clientY - drag.origin.y) < DRAG_START_PX) return;
		drag.moved = true;
		pointer = { x: event.clientX, y: event.clientY, alt: event.altKey };
		if (!frame) frame = requestAnimationFrame(moveDrag);
	});
	document.addEventListener("mouseup", () => endDrag(false));

	const beginDrag = (event: MapLayerMouseEvent) => {
		if (!editing || busy || tool || !event.features?.length || !host.ownsMap()) return;
		const { kind, key, line, index, after } = event.features[0].properties as { kind: string; key?: string; line?: number; index?: number; after?: number };
		event.preventDefault();
		const base = copyLines(lines);
		const origin = { x: event.originalEvent.clientX, y: event.originalEvent.clientY };
		const start = (apply: Drag["apply"], target: Corner, slides = false) => {
			drag = { base, apply, moved: false, invalid: false, slides, corner: target, origin };
			map.getCanvas().style.cursor = "grabbing";
		};
		if (kind === "add") start((to) => addBend(base, line!, after!, to), { kind: "bend", line: line!, index: after! + 1 });
		else if (key !== undefined) {
			const node = nodesOf(base).get(key)!;
			start((to) => moveNode(base, node, to), { kind: "node", key }, kind === "slide");
		} else start((to) => moveBend(base, line!, index!, to), { kind: "bend", line: line!, index: index! });
	};
	map.on("mousedown", "zones-grab", beginDrag);
	map.on("mouseenter", "zones-grab", () => { if (editing && !drag && !tool && host.ownsMap()) map.getCanvas().style.cursor = "grab"; });
	map.on("mouseleave", "zones-grab", () => { if (!drag && !tool) map.getCanvas().style.cursor = ""; });

	/** Leaves the tool without redrawing, for callers about to refresh with a changed list of zones. */
	function clearTool(): void {
		tool = null;
		cut = [];
		preview = null;
		map.doubleClickZoom.enable();
		map.getCanvas().style.cursor = "";
	}

	function setTool(next: Tool | null): void {
		clearTool();
		tool = next;
		// Two quick clicks while drawing a split are two points, not a zoom.
		if (next === "split") map.doubleClickZoom.disable();
		if (next) map.getCanvas().style.cursor = "crosshair";
		drawPreview();
		renderCard();
	}

	const layout = (): ZoneLayout => ({ lines, zones });
	const zoneAt = (here: Point) => zones.findIndex((_, i) => contains(pathOf(i), here));
	const here = (event: MapMouseEvent): Point => [event.lngLat.lng, event.lngLat.lat];

	function trailAt(point: Point): Trail | null {
		const meters = toMeters(point);
		let best: Trail | null = null, nearest = REACH_PX * metersPerPixel();
		for (const trail of trails) {
			const { distance } = nearestOn(trail.meters, meters);
			if (distance < nearest) { nearest = distance; best = trail; }
		}
		return best;
	}

	/** Where a split line would go at the pointer: onto the zone's edge if it's close or outside, at a corner if there's one near. */
	function cutTarget(point: Point): { point: Point; onEdge: boolean } {
		const outline = pathOf(selected!);
		const edge = outline.map(toMeters);
		const meters = toMeters(point);
		const hit = nearestOn(edge, meters);
		const reach = REACH_PX * metersPerPixel();
		if (cut.length && hit.distance > reach && contains(outline, point)) return { point, onEdge: false };
		const nearby = edge.find((p) => Math.hypot(p[0] - hit.point[0], p[1] - hit.point[1]) < reach * 0.6);
		return { point: fromMeters(nearby ?? hit.point), onEdge: true };
	}

	function previewAt(point: Point): void {
		if (tool === "trail") {
			const trail = trailAt(point);
			preview = trail ? { path: trail.coords } : null;
		} else if (tool === "merge") {
			const found = zoneAt(point);
			preview = found >= 0 && found !== selected && sharedRuns(zones, selected!, found).length ? { path: pathOf(found) } : null;
		} else if (tool === "split") {
			const target = cutTarget(point);
			preview = { path: cut.length ? [...cut, target.point] : undefined, point: target.point };
		}
		drawPreview();
	}

	function bringInTrail(point: Point): void {
		const trail = trailAt(point);
		if (!trail) return;
		const into = selected!;
		const holders = zones.map((_, i) => ({ i, meters: i === into ? 0 : lengthInside(pathOf(i).map(toMeters), trail.meters) })).filter((holder) => holder.meters >= MIN_LISTED_M).sort((a, b) => b.meters - a.meters);
		if (!holders.length) { tell(`${trail.name} is already in this zone.`); return; }
		const from = holders.find((holder) => sharedRuns(zones, into, holder.i).length);
		if (!from) { tell(`${trail.name} isn't next to this zone.`); return; }
		commit(takeTrail(layout(), into, from.i, trail.meters), zones[into].id);
		preview = null;
		drawPreview();
	}

	function mergeAt(point: Point): void {
		const found = zoneAt(point);
		if (found < 0 || found === selected) return;
		if (commit(mergeZones(layout(), selected!, found), zones[selected!].id)) setTool(null);
	}

	function cutAt(point: Point): void {
		const target = cutTarget(point);
		if (!cut.length) cut = [target.point];
		else if (!target.onEdge) {
			if (!same(cut.at(-1)!, target.point)) cut.push(target.point);
		} else {
			const line = [...cut, target.point];
			cut = [];
			if (commit(splitZone(layout(), selected!, line, Date.now().toString(36), nextZoneName(zones)), zones[selected!].id)) setTool(null);
		}
		previewAt(point);
		renderCard();
	}

	map.on("mousemove", (event: MapMouseEvent) => {
		if (tool && editing && selected !== null && !drag && host.ownsMap()) previewAt(here(event));
	});

	/** A click on the map while the zones own it. main.ts hands it over, so nothing else acts on the same click. */
	function click(event: MapMouseEvent): void {
		if (!showing || justDragged) return;
		if (tool && selected !== null) {
			if (busy) return;
			if (tool === "trail") bringInTrail(here(event));
			else if (tool === "merge") mergeAt(here(event));
			else cutAt(here(event));
			return;
		}
		if (editing && map.queryRenderedFeatures([[event.point.x - 11, event.point.y - 11], [event.point.x + 11, event.point.y + 11]], { layers: ["zones-grab"] }).length) return;
		const found = zoneAt(here(event));
		select(found < 0 ? null : found);
	}

	/** Esc puts down the tool, a drag, the chosen corner, then the chosen zone. main.ts asks, as it does with a click. */
	function escape(): boolean {
		if (!showing) return false;
		if (tool) setTool(null);
		else if (drag) endDrag(true);
		else if (corner) { corner = null; drawShapes(); }
		else if (selected !== null) select(null);
		else return false;
		return true;
	}

	function moveCorner(east: number, north: number): void {
		if (!corner) return;
		const point = cornerPoint(corner);
		if (!point) return;
		const m = toMeters(point);
		const to = fromMeters([m[0] + east, m[1] + north]);
		let next: ZoneLine[] | null;
		let moved = corner;
		if (corner.kind === "bend") next = moveBend(lines, corner.line, corner.index, to);
		else {
			next = moveNode(lines, nodesOf(lines).get(corner.key)!, to);
			if (next) moved = { kind: "node", key: [...nodesOf(next).keys()].find((key) => !nodesOf(lines).has(key)) ?? corner.key };
		}
		if (!next || hasCrossing(next)) return;
		const before = lines;
		lines = next;
		corner = moved;
		change({ lines: before, zones });
	}

	document.addEventListener("keydown", (event) => {
		if (!showing || (event.target as HTMLElement).closest?.("input, textarea, select, dialog")) return;
		if (!editing || event.key === "Escape") return;
		if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "z") {
			event.preventDefault();
			if (event.shiftKey) restore(redo, undo);
			else restore(undo, redo);
			return;
		}
		if ((event.key === "Delete" || event.key === "Backspace") && corner?.kind === "bend") {
			event.preventDefault();
			const next = removeBend(lines, corner.line, corner.index);
			if (hasCrossing(next)) return;
			const before = lines;
			lines = next;
			corner = null;
			change({ lines: before, zones });
			return;
		}
		const step = event.shiftKey ? 5 : 1;
		const arrows: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
		if (corner && arrows[event.key]) {
			event.preventDefault();
			moveCorner(...arrows[event.key]);
		}
	});

	const zonesButton = document.getElementById("zones-button") as HTMLButtonElement;
	zonesButton.onclick = () => {
		if (showing) close.click();
		else setShowing(true);
	};
	close.onclick = () => {
		if (editing && dirty) {
			if (!confirm("Discard the unsaved zone changes?")) return;
			discardChanges();
		}
		if (editing) { stopEditing(); return; }
		selected = null;
		setShowing(false);
	};
	editButton.onclick = () => void startEditing().catch(host.failed);
	undoButton.onclick = () => restore(undo, redo);
	redoButton.onclick = () => restore(redo, undo);
	discardButton.onclick = () => {
		if (!confirm("Discard the unsaved zone changes?")) return;
		discardChanges();
		refresh();
	};
	saveButton.onclick = () => void save();
	for (const [button, name] of toolButtons) button.onclick = () => setTool(tool === name ? null : name);
	nameInput.onchange = () => {
		if (selected === null) return;
		if (nameInput.value.trim() !== zones[selected].name) commit(renameZone(layout(), selected, nameInput.value), zones[selected].id);
		renderCard();
	};
	nameInput.onkeydown = (event) => {
		if (event.key === "Enter") nameInput.blur();
		if (event.key === "Escape" && selected !== null) { nameInput.value = zones[selected].name; nameInput.blur(); }
	};
	WIDE.addEventListener("change", () => { if (showing) renderCard(); });

	map.on("style.load", addLayers);
	// Not isStyleLoaded(), which is false whenever any source is still fetching, as the map's own are while this starts.
	if (map.getLayer("trail-halo")) addLayers();

	return {
		/** True while the zones own map clicks. */
		active: () => showing,
		editing: () => editing,
		click,
		escape,
		/** Each zone as a task names it: `id` is the zone's own name, and `name` is how it reads. */
		list: () => zones.map((zone, i) => ({ id: zone.name, name: displayName(i) })),
		/** A zone's outline and a point well inside it, found by its own name. */
		place(name: string): { outline: Point[]; center: Point } | null {
			const index = zones.findIndex((zone) => zone.name === name);
			if (index < 0) return null;
			const outline = pathOf(index);
			return { outline, center: fromMeters(labelPoint(outline.map(toMeters))) };
		},
	};
}
