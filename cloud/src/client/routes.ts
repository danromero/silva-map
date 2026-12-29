import { LngLatBounds, type GeoJSONSource, type Map as MapView, type PointLike } from "maplibre-gl";
import { listRoutes, saveRoute, type Route, type Segment } from "./api.ts";
import { boundsOf, type FindEntry } from "./find.ts";
import { joinsEndToEnd } from "./trail-chain.ts";
import { site } from "./site.ts";
import { downloadGpx } from "./trail-export.ts";
import { routesChanged } from "./route-changes.ts";
import { createSplit } from "./trail-split.ts";

/**
 * Click trails to build a route, as on the desktop map: a click selects a trail, another adds it, clicking a
 * selected trail removes it, and only Save writes anything. Mileage counts each trail's full maintained length.
 */

interface Trail { id: string; name: string; length_m: number; coordinates: [number, number][]; nodes: string[]; parts?: string[]; earlier_names?: string[] }

export interface RouteHost {
	map: MapView;
	theme: () => "light" | "dark";
	say: (text: string, action?: { label: string; run: () => void }) => void;
	quiet: () => void;
	/** Hides the message showing now after `ms`, unless another has replaced it. */
	quietSoon: (ms: number) => void;
	failed: (error: unknown) => void;
	/** False while something else owns map clicks, such as placing a pin. */
	canSelect: () => boolean;
	/** Width the side panel covers, so a route isn't fitted under it. */
	panelWidth: () => number;
	closePanelOnNarrow: () => void;
	/** Shows the note box for the one trail on the card, or hides it. */
	showNote: (trailId: string | null) => void;
	canEditMap: () => boolean;
	queueEdit: (kind: string, payload: unknown) => void;
}

export type Routes = Awaited<ReturnType<typeof createRoutes>>;

/** The color of whatever is chosen on the map. */
export const COLORS = { light: "#287bb5", dark: "#6cb0e0" };
const DOUBLE_CLICK_MS = 300;
const TRAIL_NAME_LIMIT = 100;
const coarse = matchMedia("(pointer: coarse)");
/** What a phone's layout calls a click. */
const press = () => (innerWidth <= 480 ? "Tap" : "Click");
const EMPTY = { type: "FeatureCollection" as const, features: [] };

export function milesText(meters: number): string {
	const miles = meters / 1609.344;
	return miles < 0.01 ? "under 0.01 mi" : `${miles.toFixed(2)} mi`;
}

const totalOf = (segments: Segment[]) => segments.reduce((sum, s) => sum + s.length_m * s.traversals, 0);
const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;
const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

function segmentDistance(p: { x: number; y: number }, a: { x: number; y: number }, b: { x: number; y: number }): number {
	const dx = b.x - a.x, dy = b.y - a.y;
	const t = dx === 0 && dy === 0 ? 0 : Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)));
	return Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy);
}

type TrailCollection = { features: { properties: { id?: string; name?: string; length_m?: number; parts?: string[]; earlier_names?: string[]; link?: boolean }; geometry: { type: string; coordinates: number[][] } }[] };

/** `collection` is the trails as drawn, including edits still publishing, and `revision` the map files they came from. */
export async function createRoutes(host: RouteHost, collection: TrailCollection, revision: string) {
	const { map } = host;
	const nodeKey = (c: number[]) => `${c[0].toFixed(8)},${c[1].toFixed(8)}`;
	let junctions = new Set<string>();
	const nodesOf = (coordinates: number[][]) => coordinates.filter((c, i) => i === 0 || i === coordinates.length - 1 || junctions.has(nodeKey(c))).map(nodeKey);
	let trails: Trail[] = [];
	let byId = new Map<string, Trail>();
	let combinedTrails = 0;
	let linkIds = new Set<string | undefined>();

	function useTrails(next: TrailCollection): void {
		const features = next.features.filter((f) => f.geometry.type === "LineString" && f.properties.id && f.properties.name);
		// A trail can end part way along another, so any trail end on a line is a junction on it.
		junctions = new Set(features.flatMap((f) => [nodeKey(f.geometry.coordinates[0]), nodeKey(f.geometry.coordinates.at(-1)!)]));
		trails = features.map((f) => ({
			id: f.properties.id!, name: f.properties.name!, length_m: f.properties.length_m ?? 0,
			coordinates: f.geometry.coordinates.map((c) => [c[0], c[1]] as [number, number]), nodes: nodesOf(f.geometry.coordinates), parts: f.properties.parts,
			earlier_names: f.properties.earlier_names,
		}));
		byId = new Map(trails.map((trail) => [trail.id, trail]));
		combinedTrails = trails.filter((trail) => trail.parts?.length).length;
		// Short links across a meadow are part of the network, but nobody looks for one by name.
		linkIds = new Set(next.features.filter((f) => f.properties.link).map((f) => f.properties.id));
	}
	useTrails(collection);

	let saved: Route[] = [];
	let segments: Segment[] = [];
	let record: Route | null = null;
	let historical = false;
	let dirty = false;
	let busy = false;
	let naming = false;
	let note = "";
	let hoverId: string | null = null;
	let lastClick = { id: "", at: 0 };
	let listChanged = () => {};

	const card = element("route");
	const nameInput = element<HTMLInputElement>("route-name");
	const tip = document.createElement("div");
	tip.id = "trail-tip";
	tip.setAttribute("aria-hidden", "true");
	tip.hidden = true;
	document.body.append(tip);
	const split = createSplit({
		map, theme: host.theme, keptColor: () => COLORS[host.theme()], trails: () => trails, miles: milesText,
		finish: (payload) => {
			if (payload) {
				host.queueEdit("cut", payload);
				reset();
			}
			render();
			draw();
		},
		routesChanged: (id) => routesChanged(saved, [id]),
	});

	const segmentOf = (trail: Trail, traversals: 1 | 2 = 1): Segment => ({
		feature_id: trail.id, name: trail.name, traversals, length_m: trail.length_m, geometry: { type: "LineString", coordinates: trail.coordinates },
	});
	const single = () => segments.length === 1 && !record && !historical;
	const missing = () => segments.filter((s) => !byId.has(s.feature_id)).length;
	const hasWork = () => dirty && (!!record || segments.length > 1);
	const canReplace = () => !hasWork() || confirm("Discard the unsaved route changes?");

	function connectionStatus(): string {
		const degrees = new Map<string, number>();
		const adjacent = new Map<string, Set<string>>();
		const link = (a: string, b: string) => {
			for (const [x, y] of [[a, b], [b, a]]) {
				if (!adjacent.has(x)) adjacent.set(x, new Set());
				adjacent.get(x)!.add(y);
			}
		};
		for (const s of segments) {
			const nodes = nodesOf(s.geometry.coordinates);
			nodes.slice(1).forEach((node, i) => {
				link(nodes[i], node);
				degrees.set(nodes[i], (degrees.get(nodes[i]) ?? 0) + s.traversals);
				degrees.set(node, (degrees.get(node) ?? 0) + s.traversals);
			});
		}
		const seen = new Set<string>();
		let sections = 0;
		for (const start of adjacent.keys()) {
			if (seen.has(start)) continue;
			sections++;
			for (const queue = [start]; queue.length; ) {
				const node = queue.pop()!;
				if (seen.has(node)) continue;
				seen.add(node);
				queue.push(...adjacent.get(node)!);
			}
		}
		if (sections > 1) return `${sections} separate sections — choose connecting segments if you want one walk.`;
		const odd = [...degrees.values()].filter((n) => n % 2).length;
		return odd === 0 ? "Connected · closed walk possible" : odd === 2 ? "Connected path · start and finish differ" : "Connected selection with branches · some segments may need a return traversal";
	}

	function connectsTo(trail: Trail): string[] {
		const keys = new Set(trail.nodes);
		return trails.filter((other) => other !== trail && other.nodes.some((node) => keys.has(node))).map((other) => other.name);
	}

	/** The pointer belongs to the closest trail within reach, since lines meet at junctions. */
	function nearest(point: { x: number; y: number }): string | null {
		let best: string | null = null;
		let bestDistance = coarse.matches ? 18 : 10;
		for (const trail of trails) {
			let previous = map.project(trail.coordinates[0]);
			for (let i = 1; i < trail.coordinates.length; i++) {
				const next = map.project(trail.coordinates[i]);
				const distance = segmentDistance(point, previous, next);
				if (distance < bestDistance) {
					bestDistance = distance;
					best = trail.id;
				}
				previous = next;
			}
		}
		return best;
	}

	/** A chosen trail as drawn: as it is now, or as it was saved while showing a route from an earlier map. */
	function drawnCoordinates(s: Segment): number[][] {
		const current = byId.get(s.feature_id);
		return historical || !current ? s.geometry.coordinates : current.coordinates;
	}

	function draw(): void {
		(map.getSource("route-selection") as GeoJSONSource | undefined)?.setData({
			type: "FeatureCollection",
			features: segments.map((s) => ({ type: "Feature", properties: { twice: s.traversals === 2 }, geometry: { type: "LineString", coordinates: drawnCoordinates(s) } })),
		});
		drawHover();
	}

	function drawHover(): void {
		const trail = hoverId && !segments.some((s) => s.feature_id === hoverId) ? byId.get(hoverId) : undefined;
		(map.getSource("route-hover") as GeoJSONSource | undefined)?.setData(trail
			? { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: trail.coordinates } }
			: EMPTY);
	}

	function addLayers(): void {
		if (map.getSource("route-selection")) return;
		const color = COLORS[host.theme()];
		const width = ["interpolate", ["linear"], ["zoom"], 14, 5, 16, 6, 19, 8] as unknown as number;
		const before = map.getLayer("crossings") ? "crossings" : undefined;
		map.addSource("route-hover", { type: "geojson", data: EMPTY });
		map.addSource("route-selection", { type: "geojson", data: EMPTY });
		map.addLayer({ id: "route-hover", type: "line", source: "route-hover", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": width, "line-opacity": 0.5 } }, before);
		map.addLayer({ id: "route-selected", type: "line", source: "route-selection", filter: ["!", ["get", "twice"]], layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": width } }, before);
		// Walked twice reads as a dashed line, as on the desktop map.
		map.addLayer({ id: "route-selected-twice", type: "line", source: "route-selection", filter: ["get", "twice"], layout: { "line-join": "round" }, paint: { "line-color": color, "line-width": width, "line-dasharray": [1.6, 0.6] } }, before);
		draw();
	}

	function setHover(id: string | null, point?: { x: number; y: number }): void {
		if (id !== hoverId) {
			if (id || hoverId) map.getCanvas().style.cursor = id ? "pointer" : "";
			hoverId = id;
			drawHover();
		}
		const trail = id ? byId.get(id) : undefined;
		tip.hidden = !trail || !point;
		if (!trail || !point) return;
		tip.textContent = `${trail.name} · ${milesText(trail.length_m)}`;
		const flip = point.x + 16 + tip.offsetWidth > innerWidth - 8;
		tip.style.left = `${flip ? point.x - 16 - tip.offsetWidth : point.x + 16}px`;
		tip.style.top = `${point.y - tip.offsetHeight / 2}px`;
	}

	function renderSegments(): void {
		const list = element("route-segments");
		list.replaceChildren();
		segments.forEach((s, index) => {
			const item = document.createElement("li");
			const head = document.createElement("div");
			const name = document.createElement("span");
			name.textContent = s.name + (byId.has(s.feature_id) || historical ? "" : " (not on this map)");
			const miles = document.createElement("span");
			miles.className = "miles";
			miles.textContent = milesText(s.length_m * s.traversals);
			head.append(name, miles);
			const controls = document.createElement("div");
			const label = document.createElement("label");
			const twice = document.createElement("input");
			twice.type = "checkbox";
			twice.checked = s.traversals === 2;
			twice.setAttribute("aria-label", `Walk ${s.name} twice`);
			twice.disabled = busy || historical;
			twice.onchange = () => {
				s.traversals = twice.checked ? 2 : 1;
				changed();
			};
			label.append(twice, document.createTextNode("Walk twice"));
			const remove = document.createElement("button");
			remove.type = "button";
			remove.textContent = "Remove";
			remove.setAttribute("aria-label", `Remove ${s.name}`);
			remove.disabled = busy || historical;
			remove.onclick = () => {
				segments.splice(index, 1);
				changed();
			};
			controls.append(label, remove);
			item.append(head, controls);
			list.append(item);
		});
	}

	function render(): void {
		card.hidden = segments.length === 0 && !record;
		const splitting = split.active();
		host.showNote(single() && !splitting ? segments[0].feature_id : null);
		if (card.hidden) return;
		const one = single();
		const gone = missing();
		const total = totalOf(segments);
		element("route-title").textContent = one ? segments[0].name : record?.name ?? "Route";
		element("route-total").textContent = one ? milesText(total) : `${milesText(total)} · ${plural(segments.length, "trail")}`;
		const links = one && byId.has(segments[0].feature_id) ? connectsTo(byId.get(segments[0].feature_id)!) : [];
		element("route-status").textContent = one ? (links.length ? `Connects to ${links.join(", ")}` : "") : segments.length ? connectionStatus() : "";
		element("route-note").textContent = note || (historical
			? `Saved with ${record?.map_revision}, showing its trails as they were.`
			: gone ? "Remove trails not on this map to save." : one ? `${press()} another trail to add it.` : record && dirty ? "Unsaved changes." : "");
		element("route-segments").hidden = one;
		renderSegments();
		element("route-start").hidden = !one || naming;
		element("route-export").hidden = segments.length === 0;
		// A piece of a split still publishing has no ID on the Mac yet, so it can't be edited until it arrives.
		const unpublished = segments.some((s) => s.feature_id.startsWith("pending:"));
		element("route-remove").hidden = !one || naming || !host.canEditMap() || unpublished;
		element("route-combine").hidden = one || segments.length < 2 || !!record || historical || !host.canEditMap() || unpublished || !joinsEndToEnd(segments.map((s) => s.geometry.coordinates));
		const parts = one && !record && !historical && host.canEditMap() ? byId.get(segments[0].feature_id)?.parts : undefined;
		element("route-parts").textContent = parts ? `Parts: ${parts.join(", ")}` : "";
		element("route-break").hidden = !parts || naming;
		element("route-break-all").hidden = !parts || naming || combinedTrails < 2;
		element("route-rebase").hidden = !historical;
		element("route-form").hidden = one && !naming;
		element("route-split").hidden = !one || naming || !host.canEditMap() || unpublished;
		// Splitting has the card to itself, apart from the trail's name and length.
		if (splitting) for (const id of ["route-status", "route-parts", "route-note", "route-start", "route-export", "route-remove", "route-break", "route-break-all", "route-split", "route-form"]) element(id).hidden = true;
		nameInput.disabled = busy || historical;
		const save = element<HTMLButtonElement>("route-save");
		save.textContent = busy ? "Saving…" : record ? "Save Changes" : "Save Route";
		save.disabled = busy || historical || segments.length === 0 || gone > 0 || !nameInput.value.trim();
		const copy = element<HTMLButtonElement>("route-copy");
		copy.hidden = !record;
		copy.disabled = save.disabled;
		const remove = element<HTMLButtonElement>("route-delete");
		remove.hidden = !record;
		remove.disabled = busy;
		element<HTMLButtonElement>("route-close").disabled = busy;
	}

	function changed(): void {
		dirty = true;
		note = "";
		if (segments.length === 0 && !record) reset();
		render();
		draw();
	}

	function reset(): void {
		segments = [];
		record = null;
		historical = false;
		dirty = false;
		naming = false;
		note = "";
		nameInput.value = "";
	}

	function close(): void {
		if (busy || !canReplace()) return;
		split.stop();
		reset();
		render();
		draw();
	}

	function toggle(id: string): void {
		const trail = byId.get(id);
		if (!trail || busy) return;
		if (historical) {
			note = "Choose Edit Using Current Map before changing this route.";
			render();
			return;
		}
		const index = segments.findIndex((s) => s.feature_id === id);
		if (index >= 0) segments.splice(index, 1);
		else segments.push(segmentOf(trail));
		changed();
	}

	function adopt(route: Route): void {
		record = route;
		segments = structuredClone(route.segments);
		historical = route.map_revision !== revision;
		dirty = false;
		naming = true;
		note = "";
		nameInput.value = route.name;
		saved = [...saved.filter((r) => r.id !== route.id), route].sort((a, b) => a.name.localeCompare(b.name));
	}

	function fit(): void {
		const bounds = new LngLatBounds();
		for (const s of segments) for (const c of s.geometry.coordinates) bounds.extend(c);
		if (bounds.isEmpty()) return;
		const narrow = innerWidth <= 480;
		const box = card.getBoundingClientRect();
		map.fitBounds(bounds, {
			padding: { top: narrow ? 88 : 60, left: narrow ? 30 : box.right + 24, right: 30 + host.panelWidth(), bottom: narrow ? innerHeight - box.top + 24 : 90 },
			maxZoom: 18, duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 600,
		});
	}

	function open(route: Route): void {
		if (!canReplace()) return;
		adopt(route);
		host.closePanelOnNarrow();
		render();
		draw();
		fit();
	}

	async function write(route: Route | null, fields: { name: string; segments: Segment[]; map_revision: string; deleted: boolean }, asNew: boolean) {
		const id = asNew || !route ? crypto.randomUUID() : route.id;
		return saveRoute(id, { ...fields, base_version: asNew || !route ? 0 : route.version });
	}

	function conflict(latest: Route): void {
		if (latest.deleted) {
			record = null;
			note = "Deleted in another window. Save to keep it as a new route.";
		} else {
			host.say("Changed in another window.", { label: "Show It", run: () => { host.quiet(); dirty = false; open(latest); } });
		}
	}

	async function save(asNew = false): Promise<void> {
		const name = nameInput.value.trim();
		if (busy || historical || !name || segments.length === 0 || missing()) return;
		busy = true;
		render();
		try {
			const result = await write(record, { name, segments, map_revision: revision, deleted: false }, asNew);
			if (result.conflict) conflict(result.route);
			else {
				adopt(result.route);
				listChanged();
				note = asNew ? "Saved as a copy." : "Saved.";
			}
		} catch (error) {
			host.failed(error);
		} finally {
			busy = false;
			render();
			draw();
		}
	}

	async function remove(): Promise<void> {
		const route = record;
		if (!route || busy) return;
		busy = true;
		render();
		try {
			const result = await write(route, { name: route.name, segments: route.segments, map_revision: route.map_revision, deleted: true }, false);
			if (result.conflict) {
				conflict(result.route);
				return;
			}
			saved = saved.filter((r) => r.id !== route.id);
			reset();
			listChanged();
			host.say(`Deleted “${route.name.slice(0, 40)}”.`, {
				label: "Undo",
				run: async () => {
					host.quiet();
					try {
						const restored = await write(result.route, { name: route.name, segments: route.segments, map_revision: route.map_revision, deleted: false }, false);
						if (!restored.conflict) {
							adopt(restored.route);
							listChanged();
							render();
							draw();
						}
					} catch (error) {
						host.failed(error);
					}
				},
			});
			host.quietSoon(8000);
		} catch (error) {
			host.failed(error);
		} finally {
			busy = false;
			render();
			draw();
		}
	}

	/** Lists saved routes in the shared side panel. `showing` says whether the panel still shows them. */
	function renderList(list: HTMLElement, showing: () => boolean): void {
		listChanged = () => { if (showing()) renderList(list, showing); };
		list.replaceChildren();
		if (saved.length === 0) {
			const empty = document.createElement("p");
			empty.textContent = `No routes yet. ${press()} trails on the map to build one.`;
			list.append(empty);
		}
		for (const route of saved) {
			const row = document.createElement("button");
			row.type = "button";
			const text = document.createElement("span");
			const name = document.createElement("span");
			name.textContent = route.name;
			const meta = document.createElement("span");
			meta.className = "meta";
			meta.textContent = routeMeta(route);
			text.append(name, meta);
			row.append(text);
			row.onclick = () => open(route);
			list.append(row);
		}
	}

	/** One line about a saved route: its miles, its trails, and the map it was made on if that's an earlier one. */
	function routeMeta(route: Route): string {
		return [milesText(totalOf(route.segments)), plural(route.segments.length, "trail"), route.map_revision === revision ? "" : route.map_revision].filter(Boolean).join(" · ");
	}

	/** Fetches the saved routes. `quiet` for a refresh in the background, such as the search box's, which keeps what it has. */
	async function refresh(quiet = false): Promise<void> {
		try {
			saved = (await listRoutes()).sort((a, b) => a.name.localeCompare(b.name));
		} catch (error) {
			if (!quiet) host.failed(error);
		}
	}

	map.on("style.load", addLayers);
	// Not isStyleLoaded(), which is false whenever any source is still fetching, as the map's own are while this starts.
	if (map.getLayer("trail-halo")) addLayers();
	if (matchMedia("(hover: hover)").matches) {
		map.on("mousemove", (event) => {
			if (split.active()) split.hover(host.canSelect() ? event.point : null);
			else setHover(host.canSelect() && !map.isMoving() ? nearest(event.point) : null, event.point);
		});
		map.on("mouseout", () => { setHover(null); split.hover(null); });
		map.on("movestart", () => setHover(null));
	}
	element("route-close").onclick = close;
	const finishEdit = () => {
		reset();
		render();
		draw();
	};
	element("route-remove").onclick = () => {
		const [trail] = segments;
		if (!trail || !confirm(`Remove ${trail.name} from the map?`)) return;
		host.queueEdit("remove", { feature_ids: [trail.feature_id] });
		finishEdit();
	};
	element("route-combine").onclick = () => {
		const name = nameInput.value.trim();
		if (name.length > TRAIL_NAME_LIMIT) {
			note = `Use ${TRAIL_NAME_LIMIT} characters or fewer to name a trail.`;
			render();
			return;
		}
		const question = name ? `Combine these ${segments.length} trails into one called ${name}?` : `Combine these ${segments.length} trails into one? It keeps one piece's name. To choose a name, type it in the Name box first.`;
		if (!confirm(question + routesChanged(saved, segments.map((s) => s.feature_id)))) return;
		host.queueEdit("combine", { feature_ids: segments.map((s) => s.feature_id), ...(name ? { name } : {}) });
		finishEdit();
	};
	element("route-break").onclick = () => {
		const [trail] = segments;
		const count = byId.get(trail?.feature_id)?.parts?.length;
		if (!count || !confirm(`Break ${trail.name} back into its ${count} parts?${routesChanged(saved, [trail.feature_id])}`)) return;
		host.queueEdit("split", { feature_id: trail.feature_id });
		finishEdit();
	};
	element("route-split").onclick = () => {
		const trail = byId.get(segments[0]?.feature_id);
		if (!trail) return;
		setHover(null);
		split.start(trail);
		render();
		fit();
	};
	element("route-break-all").onclick = () => {
		const combined = trails.filter((trail) => trail.parts?.length).map((trail) => trail.id);
		if (!confirm(`Break every combined trail back into its parts?${routesChanged(saved, combined)}`)) return;
		host.queueEdit("split_all", {});
		finishEdit();
	};
	element("route-export").onclick = () => {
		const title = single() ? segments[0].name : nameInput.value.trim() || record?.name || `${site().name || "Property"} trails`;
		downloadGpx(title, segments.map((s) => ({ name: s.name, coordinates: drawnCoordinates(s), traversals: s.traversals })), site().brand.app_name);
	};
	element("route-start").onclick = () => {
		naming = true;
		render();
		nameInput.focus();
	};
	element("route-rebase").onclick = () => {
		segments = segments.map((s) => (byId.has(s.feature_id) ? segmentOf(byId.get(s.feature_id)!, s.traversals) : s));
		historical = false;
		changed();
	};
	nameInput.addEventListener("input", () => {
		dirty = true;
		note = "";
		render();
	});
	element("route-form").addEventListener("submit", (event) => {
		event.preventDefault();
		void save();
	});
	element("route-copy").onclick = () => void save(true);
	element("route-delete").onclick = () => void remove();
	addEventListener("beforeunload", (event) => { if (hasWork()) event.preventDefault(); });

	return {
		/** Whether Split Trail owns map clicks now. */
		splitting: () => split.active(),
		/** A map click that didn't land on a pin. Clicking empty map only clears a lone trail, so a stray click can't lose a route. */
		click(point: PointLike & { x: number; y: number }): void {
			if (!host.canSelect()) return;
			if (split.active()) {
				split.click(point);
				return;
			}
			const id = nearest(point);
			if (!id) {
				if (single()) close();
				return;
			}
			const now = performance.now();
			if (id === lastClick.id && now - lastClick.at < DOUBLE_CLICK_MS) return;
			lastClick = { id, at: now };
			toggle(id);
		},
		/** Esc leaves the name field first, then clears the selection. Returns whether it did anything. */
		escape(): boolean {
			if (card.hidden) return false;
			if (split.escape()) return true;
			if (document.activeElement && card.contains(document.activeElement) && /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName)) {
				(document.activeElement as HTMLElement).blur();
				return true;
			}
			close();
			return true;
		},
		clearHover: () => setHover(null),
		trailList: (): readonly Trail[] => trails.filter((trail) => !linkIds.has(trail.id)),
		trail: (id: string): Trail | null => byId.get(id) ?? null,
		/** The one trail on the card, when that's all that's chosen. */
		selected: (): Trail | null => (single() ? byId.get(segments[0].feature_id) ?? null : null),
		/** The trail a click at this point on the page would choose. */
		trailAt: (point: { x: number; y: number }): Trail | null => byId.get(nearest(point) ?? "") ?? null,
		/** Puts one trail on the card from the Find list, leaving a route that's being built alone. */
		show(id: string): void {
			if (!host.canSelect() || hasWork()) return;
			close();
			if (segments.length === 0) toggle(id);
		},
		renderList,
		refresh,
		/** The saved routes, for the search box. */
		searchEntries: (): FindEntry[] => saved.filter((route) => route.segments.length > 0).map((route) => ({
			id: route.id, name: route.name, meta: routeMeta(route), group: "Routes",
			bounds: boundsOf(route.segments.flatMap((segment) => segment.geometry.coordinates)),
		})),
		/** Puts a saved route on the card, as its row in Routes does. */
		openSaved(id: string): void {
			const route = saved.find((item) => item.id === id);
			if (route) open(route);
		},
		/** New trails to choose from: a queued edit drawn early, or a newly published map. A chosen trail that's gone says so. */
		setTrails(next: TrailCollection, nextRevision: string): void {
			useTrails(next);
			revision = nextRevision;
			if (hoverId && !byId.has(hoverId)) setHover(null);
			if (split.active() && !byId.has(split.trailId()!)) split.stop();
			render();
			draw();
		},
	};
}
