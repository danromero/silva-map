import type { GeoJSONSource, Map as MapView, MapLayerMouseEvent, MapLayerTouchEvent } from "maplibre-gl";
import { along, endNames, junctions, longest, nearestAlong, pieceNames, piecesOf, pointAt, refusal, slice, MIN_PIECE_M, type LngLat, type Screen } from "./trail-cut.ts";

/**
 * Splitting one trail into pieces, the way a clip is cut on a video timeline. The trail shows twice: on the map, where a click
 * on the line puts a split point and points drag along it, and as a bar on the card from one end to the other, where pressing
 * and sliding places a point exactly. Both snap to where another trail meets this one. The longest piece keeps the trail's
 * name, ID and notes unless another is chosen; the others get numbered names. Only Split queues anything.
 */

export interface SplitTrail { id: string; name: string; length_m: number; coordinates: [number, number][]; parts?: string[] }
export interface CutPayload { feature_id: string; cuts: LngLat[]; keep: number; names: string[] }

export interface SplitHost {
	map: MapView;
	theme: () => "light" | "dark";
	/** The color the kept piece draws in, the map's chosen-trail blue. */
	keptColor: () => string;
	/** Every trail on the map, for where others meet this one and which names are taken. */
	trails: () => readonly SplitTrail[];
	miles: (meters: number) => string;
	/** Queue the split, or with null, go back to the trail's card. Splitting has already stopped. */
	finish: (payload: CutPayload | null) => void;
	/** A sentence naming the saved routes a change to this trail changes, or "". */
	routesChanged: (id: string) => string;
}

export type Split = ReturnType<typeof createSplit>;

const NEW_COLORS = { light: "#c4621c", dark: "#f0a050" };
const INK = { light: "#111", dark: "#f2f2f2" };
const PAPER = { light: "#fff", dark: "#1c1c1c" };
const EMPTY = { type: "FeatureCollection" as const, features: [] };
const BAR_SNAP_PX = 8;
const coarse = matchMedia("(pointer: coarse)");
const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

export function createSplit(host: SplitHost) {
	const { map } = host;
	const root = element("split"), track = element("split-track"), list = element("split-pieces");
	const save = element<HTMLButtonElement>("split-save"), remove = element<HTMLButtonElement>("split-remove");

	let trail: SplitTrail | null = null;
	let distances: number[] = [], total = 0, meets: number[] = [], ends: [string[], string[]] = [[], []];
	/** Split points as meters from the start, always in order. */
	let cuts: number[] = [];
	/** The piece chosen to keep the name, or null for the longest. */
	let keep: number | null = null;
	let chosen: number | null = null;
	let ghost: number | null = null;
	let dragging: { index: number; from: "map" | "bar"; moved: boolean } | null = null;
	let justDragged = false;
	let hint = "";

	const reach = () => (coarse.matches ? 22 : 14);
	const grabReach = () => (coarse.matches ? 22 : 12);
	const snapReach = () => (coarse.matches ? 22 : 16);
	const at = (meters: number) => pointAt(trail!.coordinates, distances, meters);
	// Shown lengths add up to the trail's maintained length, which the Mac measures on its own line.
	const scale = () => (total > 0 && trail!.length_m > 0 ? trail!.length_m / total : 1);
	const keeper = () => Math.min(keep ?? longest(piecesOf(total, cuts)), cuts.length);
	const names = () => pieceNames(trail!.name, cuts.length + 1, keeper(), new Set(host.trails().filter((t) => t.id !== trail!.id).map((t) => t.name)));
	const colorOf = (index: number) => (index === keeper() ? host.keptColor() : NEW_COLORS[host.theme()]);

	function onTrail(point: Screen): { at: number; away: number } {
		return nearestAlong(trail!.coordinates.map((c) => map.project(c)), distances, point);
	}

	/** A spot on the map moves to a junction within a few pixels of it. */
	function snapOnMap(meters: number): number {
		const p = map.project(at(meters));
		let best = meters, nearest = snapReach();
		for (const junction of meets) {
			const q = map.project(at(junction));
			const away = Math.hypot(q.x - p.x, q.y - p.y);
			if (away < nearest) { nearest = away; best = junction; }
		}
		return best;
	}

	function snapOnBar(meters: number): number {
		const perMeter = track.clientWidth / total;
		const junction = meets.reduce<number | null>((best, m) => (Math.abs(m - meters) * perMeter <= BAR_SNAP_PX && (best === null || Math.abs(m - meters) < Math.abs(best - meters)) ? m : best), null);
		return junction ?? meters;
	}

	function barMeters(event: PointerEvent): number {
		const box = track.getBoundingClientRect();
		return Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * total;
	}

	function cutNearOnMap(point: Screen): number {
		let best = -1, nearest = grabReach();
		cuts.forEach((cut, index) => {
			const p = map.project(at(cut));
			const away = Math.hypot(p.x - point.x, p.y - point.y);
			if (away < nearest) { nearest = away; best = index; }
		});
		return best;
	}

	function cutNearOnBar(meters: number): number {
		const perMeter = track.clientWidth / total;
		let best = -1, nearest = 10;
		cuts.forEach((cut, index) => {
			const away = Math.abs(cut - meters) * perMeter;
			if (away < nearest) { nearest = away; best = index; }
		});
		return best;
	}

	/** Adds a point and returns its place in order. A new point inside the kept piece leaves its first half with the name. */
	function addCut(meters: number): number {
		const index = cuts.filter((cut) => cut < meters).length;
		cuts.splice(index, 0, meters);
		if (keep !== null && keep > index) keep++;
		return index;
	}

	function removeCut(index: number): void {
		cuts.splice(index, 1);
		if (keep !== null && keep > index) keep--;
		chosen = null;
		hint = "";
		draw();
	}

	/** Moves a point along the line, keeping it in order and each piece long enough. */
	function moveCut(index: number, meters: number): void {
		const low = (index > 0 ? cuts[index - 1] : 0) + MIN_PIECE_M;
		const high = (index < cuts.length - 1 ? cuts[index + 1] : total) - MIN_PIECE_M;
		if (low > high) return;
		cuts[index] = Math.max(low, Math.min(high, meters));
		hint = "";
		draw();
	}

	function addLayers(): void {
		if (map.getSource("split-pieces")) return;
		const theme = host.theme();
		const width = ["interpolate", ["linear"], ["zoom"], 14, 5, 16, 6, 19, 8] as unknown as number;
		for (const id of ["split-pieces", "split-marks", "split-ghost"]) map.addSource(id, { type: "geojson", data: EMPTY });
		map.addLayer({ id: "split-pieces", type: "line", source: "split-pieces", layout: { "line-cap": "butt", "line-join": "round" }, paint: { "line-color": ["get", "color"], "line-width": width } });
		map.addLayer({ id: "split-junctions", type: "circle", source: "split-marks", filter: ["==", ["get", "kind"], "junction"], paint: { "circle-radius": 3, "circle-color": PAPER[theme], "circle-stroke-color": INK[theme], "circle-stroke-width": 1.25 } });
		map.addLayer({ id: "split-ghost", type: "circle", source: "split-ghost", paint: { "circle-radius": 6.5, "circle-color": PAPER[theme], "circle-opacity": 0.8, "circle-stroke-color": INK[theme], "circle-stroke-width": 2, "circle-stroke-opacity": 0.55 } });
		map.addLayer({
			id: "split-cuts", type: "circle", source: "split-marks", filter: ["==", ["get", "kind"], "cut"],
			paint: { "circle-radius": ["case", ["get", "chosen"], 8, 6.5], "circle-color": ["case", ["get", "chosen"], INK[theme], PAPER[theme]], "circle-stroke-color": ["case", ["get", "chosen"], PAPER[theme], INK[theme]], "circle-stroke-width": 2.5 },
		});
		map.addLayer({ id: "split-grab", type: "circle", source: "split-marks", filter: ["==", ["get", "kind"], "cut"], paint: { "circle-radius": 16, "circle-color": "#000", "circle-opacity": 0 } });
	}

	function drawMap(): void {
		const source = (id: string) => map.getSource(id) as GeoJSONSource | undefined;
		if (!trail) {
			for (const id of ["split-pieces", "split-marks", "split-ghost"]) source(id)?.setData(EMPTY);
			return;
		}
		source("split-pieces")?.setData({
			type: "FeatureCollection",
			features: piecesOf(total, cuts).map(([from, to], index) => ({ type: "Feature", properties: { color: colorOf(index) }, geometry: { type: "LineString", coordinates: slice(trail!.coordinates, distances, from, to) } })),
		});
		source("split-marks")?.setData({
			type: "FeatureCollection",
			features: [
				...meets.map((m) => ({ type: "Feature" as const, properties: { kind: "junction", chosen: false }, geometry: { type: "Point" as const, coordinates: at(m) } })),
				...cuts.map((cut, index) => ({ type: "Feature" as const, properties: { kind: "cut", chosen: index === chosen }, geometry: { type: "Point" as const, coordinates: at(cut) } })),
			],
		});
		source("split-ghost")?.setData(ghost === null || dragging ? EMPTY : { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: at(ghost) } });
	}

	function readout(meters: number): HTMLElement {
		const bubble = document.createElement("span");
		bubble.className = "split-readout";
		bubble.textContent = host.miles(meters * scale());
		return bubble;
	}

	function drawBar(): void {
		const hadFocus = track.contains(document.activeElement) && document.activeElement !== track;
		track.replaceChildren();
		if (!trail) return;
		const share = (meters: number) => `${(meters / total) * 100}%`;
		const width = track.clientWidth;
		piecesOf(total, cuts).forEach(([from, to], index) => {
			const piece = document.createElement("div");
			piece.className = "split-piece";
			piece.style.left = share(from);
			piece.style.width = share(to - from);
			piece.style.background = colorOf(index);
			if (((to - from) / total) * width >= 64) piece.textContent = host.miles((to - from) * scale());
			track.append(piece);
		});
		for (const junction of meets) {
			const tick = document.createElement("div");
			tick.className = "split-junction";
			tick.style.left = share(junction);
			track.append(tick);
		}
		if (ghost !== null && !dragging) {
			const line = document.createElement("div");
			line.className = "split-ghost";
			line.style.left = share(ghost);
			line.append(readout(ghost));
			track.append(line);
		}
		cuts.forEach((cut, index) => {
			const handle = document.createElement("button");
			handle.type = "button";
			handle.className = `split-cut${index === chosen ? " chosen" : ""}`;
			handle.style.left = share(cut);
			handle.setAttribute("role", "slider");
			handle.setAttribute("aria-label", `Split point ${index + 1}`);
			handle.setAttribute("aria-valuemin", "0");
			handle.setAttribute("aria-valuemax", String(Math.round(total)));
			handle.setAttribute("aria-valuenow", String(Math.round(cut)));
			handle.setAttribute("aria-valuetext", `${host.miles(cut * scale())} from the start`);
			if (dragging?.index === index) handle.append(readout(cut));
			handle.addEventListener("pointerdown", (event) => {
				if (event.button !== 0) return;
				event.stopPropagation();
				startBarDrag(index, event);
			});
			handle.addEventListener("focus", () => {
				if (chosen === index) return;
				chosen = index;
				drawMap();
				drawCard();
				for (const [other, node] of [...track.querySelectorAll(".split-cut")].entries()) node.classList.toggle("chosen", other === index);
			});
			handle.addEventListener("keydown", (event) => {
				const step = (event.shiftKey ? 10 : 1) * ({ ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 } as Record<string, number>)[event.key];
				if (step) moveCut(index, cuts[index] + step);
				else if (event.key === "Delete" || event.key === "Backspace") removeCut(index);
				else return;
				event.preventDefault();
			});
			track.append(handle);
		});
		if (hadFocus && chosen !== null) (track.querySelectorAll<HTMLElement>(".split-cut")[chosen])?.focus({ preventScroll: true });
	}

	function drawCard(): void {
		if (!trail) return;
		const [start, end] = ends;
		element("split-start").textContent = start.length ? start.join(", ") : "Trail end";
		element("split-end").textContent = end.length ? end.join(", ") : "Trail end";
		element("split-hint").textContent = hint || (cuts.length === 0
			? `${coarse.matches ? "Tap" : "Click"} the trail where it should split, or press on the bar and slide.`
			: chosen !== null ? "Drag the point to move it." : "Add another point, or drag one to move it.");
		list.replaceChildren();
		list.hidden = cuts.length === 0;
		if (cuts.length) {
			const legend = document.createElement("legend");
			legend.textContent = "Keeps the trail’s name and notes";
			list.append(legend);
			const labels = names(), kept = keeper();
			piecesOf(total, cuts).forEach(([from, to], index) => {
				const row = document.createElement("label");
				const radio = document.createElement("input");
				radio.type = "radio";
				radio.name = "split-keep";
				radio.checked = index === kept;
				radio.onchange = () => { keep = index; draw(); };
				const swatch = document.createElement("span");
				swatch.className = "split-swatch";
				swatch.style.background = colorOf(index);
				const name = document.createElement("span");
				name.className = "split-name";
				name.textContent = labels[index];
				const miles = document.createElement("span");
				miles.className = "miles";
				miles.textContent = host.miles((to - from) * scale());
				row.append(radio, swatch, name, miles);
				list.append(row);
			});
		}
		save.textContent = cuts.length ? `Split Into ${cuts.length + 1} Trails` : "Split Trail";
		save.disabled = cuts.length === 0;
		remove.hidden = chosen === null;
	}

	function draw(): void {
		drawMap();
		drawBar();
		drawCard();
	}

	function startBarDrag(index: number, event: PointerEvent): void {
		chosen = index;
		dragging = { index, from: "bar", moved: false };
		ghost = null;
		track.setPointerCapture(event.pointerId);
		event.preventDefault();
		draw();
	}

	function endDrag(): void {
		if (!dragging) return;
		const finished = dragging;
		dragging = null;
		if (finished.from === "map") {
			map.getCanvas().style.cursor = "";
			if (finished.moved) {
				justDragged = true;
				setTimeout(() => { justDragged = false; }, 0);
			}
		}
		draw();
		// So the arrow keys move the point that was just placed.
		if (finished.from === "bar") track.querySelectorAll<HTMLElement>(".split-cut")[finished.index]?.focus({ preventScroll: true });
	}

	track.addEventListener("pointermove", (event) => {
		if (!trail) return;
		if (dragging?.from === "bar") {
			dragging.moved = true;
			moveCut(dragging.index, snapOnBar(barMeters(event)));
			return;
		}
		if (event.pointerType !== "mouse" || dragging) return;
		ghost = snapOnBar(barMeters(event));
		drawMap();
		drawBar();
	});
	track.addEventListener("pointerleave", () => {
		if (ghost === null || dragging) return;
		ghost = null;
		drawMap();
		drawBar();
	});
	track.addEventListener("pointerdown", (event) => {
		if (!trail || event.button !== 0) return;
		const meters = snapOnBar(barMeters(event));
		const near = cutNearOnBar(meters);
		if (near >= 0) { startBarDrag(near, event); return; }
		const reason = refusal(total, cuts, meters);
		if (reason) { hint = reason; drawCard(); return; }
		startBarDrag(addCut(meters), event);
	});
	track.addEventListener("pointerup", endDrag);
	track.addEventListener("pointercancel", endDrag);

	const beginMapDrag = (event: MapLayerMouseEvent | MapLayerTouchEvent) => {
		if (!trail || dragging) return;
		const index = cutNearOnMap(event.point);
		if (index < 0) return;
		event.preventDefault(); // Not a pan.
		chosen = index;
		dragging = { index, from: "map", moved: false };
		ghost = null;
		map.getCanvas().style.cursor = "grabbing";
		draw();
	};
	map.on("mousedown", "split-grab", beginMapDrag);
	map.on("touchstart", "split-grab", beginMapDrag);
	const moveMapDrag = (clientX: number, clientY: number) => {
		if (dragging?.from !== "map") return;
		const box = map.getCanvas().getBoundingClientRect();
		dragging.moved = true;
		moveCut(dragging.index, snapOnMap(onTrail({ x: clientX - box.left, y: clientY - box.top }).at));
	};
	document.addEventListener("mousemove", (event) => moveMapDrag(event.clientX, event.clientY));
	document.addEventListener("touchmove", (event) => { if (event.touches.length === 1) moveMapDrag(event.touches[0].clientX, event.touches[0].clientY); }, { passive: true });
	document.addEventListener("mouseup", () => { if (dragging?.from === "map") endDrag(); });
	document.addEventListener("touchend", () => { if (dragging?.from === "map") endDrag(); });
	document.addEventListener("keydown", (event) => {
		const typing = (event.target as HTMLElement).matches("textarea, input:not([type=radio]), select, .split-cut");
		if (!trail || chosen === null || typing || (event.key !== "Delete" && event.key !== "Backspace")) return;
		event.preventDefault();
		removeCut(chosen);
	});
	map.on("style.load", () => {
		if (!trail) return;
		addLayers();
		drawMap();
	});

	function stop(): void {
		trail = null;
		cuts = [];
		dragging = null;
		ghost = null;
		chosen = null;
		root.hidden = true;
		map.doubleClickZoom.enable();
		map.getCanvas().style.cursor = "";
		drawMap();
		track.replaceChildren();
	}

	element("split-cancel").onclick = () => { stop(); host.finish(null); };
	remove.onclick = () => { if (chosen !== null) removeCut(chosen); };
	save.onclick = () => {
		if (!trail || cuts.length === 0) return;
		const labels = names(), kept = keeper();
		const others = labels.filter((_, index) => index !== kept);
		const question = `Split ${trail.name} into ${labels.length} trails? The blue piece keeps the name and notes; the new ${others.length === 1 ? "trail is" : "trails are"} called ${others.join(", ")}.`
			+ (trail.parts?.length ? " Its stored parts are forgotten, though Undo brings them back." : "") + host.routesChanged(trail.id);
		if (!confirm(question)) return;
		const payload: CutPayload = { feature_id: trail.id, cuts: cuts.map(at), keep: kept, names: labels };
		stop();
		host.finish(payload);
	};

	return {
		start(next: SplitTrail): void {
			trail = next;
			distances = along(next.coordinates);
			total = distances.at(-1)!;
			const others = host.trails().filter((other) => other.id !== next.id);
			meets = junctions(next.coordinates, others.map((other) => other.coordinates));
			ends = endNames(next.coordinates, others);
			cuts = [];
			keep = null;
			chosen = null;
			ghost = null;
			hint = "";
			root.hidden = false;
			// Two quick clicks on the line are two points, not a zoom.
			map.doubleClickZoom.disable();
			addLayers();
			draw();
		},
		stop,
		active: () => trail !== null,
		trailId: () => trail?.id ?? null,
		/** The pointer over the map, or null when it leaves. */
		hover(point: Screen | null): void {
			if (!trail || dragging) return;
			const canvas = map.getCanvas();
			let next: number | null = null;
			if (point && cutNearOnMap(point) >= 0) canvas.style.cursor = "grab";
			else if (point) {
				const { at: meters, away } = onTrail(point);
				if (away <= reach()) next = snapOnMap(meters);
				canvas.style.cursor = next === null ? "" : "crosshair";
			} else canvas.style.cursor = "";
			if (next === ghost) return;
			ghost = next;
			drawMap();
			drawBar();
		},
		/** A click on the map: on a point chooses it, on the trail adds one. */
		click(point: Screen): void {
			if (!trail || justDragged) return;
			const near = cutNearOnMap(point);
			if (near >= 0) {
				chosen = near;
				draw();
				return;
			}
			const { at: meters, away } = onTrail(point);
			if (away > reach()) return;
			const spot = snapOnMap(meters);
			const reason = refusal(total, cuts, spot);
			if (reason) { hint = reason; drawCard(); return; }
			chosen = addCut(spot);
			ghost = null;
			hint = "";
			draw();
		},
		/** Esc lets go of a drag, then leaves splitting. */
		escape(): boolean {
			if (!trail) return false;
			if (dragging) { endDrag(); return true; }
			stop();
			host.finish(null);
			return true;
		},
	};
}
