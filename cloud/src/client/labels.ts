// Chooses where each name goes, ported from the phone's LabelPlanner.swift so both maps place names by the same rules:
// none at the opening view, then each beside its feature and never across a trail, with a short leader past a small gap.
// Positions are in screen pixels relative to the feature. A plan only uses the current view and earlier placements,
// so names hold still where they fit.

export type Point = { x: number; y: number };
type Rect = { x0: number; y0: number; x1: number; y1: number };
type Segment = [Point, Point];
type Size = { width: number; height: number };

export interface LabelLayout {
	labelStyle: { size: number; overview_margin: number; fade_duration_ms: number; max_gap: number; leader_gap: number };
	distanceZoom: number;
	places: { id: string; name: string; kind: string; anchor: number[]; area: number[] | null; minZoom: number; owner?: number[]; mark?: string }[];
	distances: { id: string; text: string; anchor: number[]; line: number[][] }[];
	trails: number[][][];
	water: number[][][];
	boundary: number[][][];
	fields: { id: string; rings: number[][][] }[];
	structures: number[][];
	crossings: number[][];
	/** Marks such as a named rock's ([features] rock_markers), which names keep clear of like crossings. Older map files don't have them. */
	landmarks?: number[][];
}

export interface Placement {
	id: string;
	/** Label center relative to the anchor. */
	offset: Point;
	/** Where a line from the anchor should stop, relative to the anchor; null for no line. */
	leaderEnd: Point | null;
}

interface Spot { center: Point; rect: Rect; gap: number; score: number }

const COARSE_STEP = 6, FINE_STEP = 4, CLEAN_SCORE = 40;
const CROSSING_COST = 100, WATER_COST = 40, BOUNDARY_COST = 8, FOREIGN_FIELD_COST = 60, CONTINUITY_COST = 0.25;
const RELEASE_ZOOM = 0.5, RELEASE_GAIN = 16, MARK_CLEARANCE = 8;

/** Web Mercator in a unit square, so a zoom only needs a multiplication. */
export function unit(c: number[]): Point {
	const latitude = (c[1] * Math.PI) / 180;
	return { x: (c[0] + 180) / 360, y: (1 - Math.log(Math.tan(latitude) + 1 / Math.cos(latitude)) / Math.PI) / 2 };
}

export const rectAt = (c: Point, size: Size): Rect => ({ x0: c.x - size.width / 2, y0: c.y - size.height / 2, x1: c.x + size.width / 2, y1: c.y + size.height / 2 });
const grow = (r: Rect, d: number): Rect => ({ x0: r.x0 - d, y0: r.y0 - d, x1: r.x1 + d, y1: r.y1 + d });
const overlaps = (a: Rect, b: Rect) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
const encloses = (outer: Rect, inner: Rect) => inner.x0 >= outer.x0 && inner.x1 <= outer.x1 && inner.y0 >= outer.y0 && inner.y1 <= outer.y1;
const holds = (r: Rect, p: Point) => p.x >= r.x0 && p.x < r.x1 && p.y >= r.y0 && p.y < r.y1;
const minus = (a: Point, b: Point): Point => ({ x: a.x - b.x, y: a.y - b.y });

export function createLabelPlanner(layout: LabelLayout, measure: (text: string, size: number) => Size) {
	const style = layout.labelStyle;
	const units = (lines: number[][][]) => lines.map((line) => line.map(unit));
	const trailUnits = units(layout.trails), waterUnits = units(layout.water), boundaryUnits = units(layout.boundary);
	const fieldUnits = layout.fields.map((field) => ({ id: field.id, rings: units(field.rings) }));
	const memory = new Map<string, { offset: Point; zoom: number }>();
	const distanceMemory = new Map<string, number>();

	/** `worldSize` is the width of the world in pixels at this zoom. `visible` is the part of the screen free of controls, in world pixels. */
	function plan(zoom: number, overviewZoom: number, worldSize: number, visible: Rect, controls: Rect[] = []): Placement[] {
		if (zoom < overviewZoom + style.overview_margin) return [];
		const project = (p: Point): Point => ({ x: p.x * worldSize, y: p.y * worldSize });
		const trails = trailUnits.map(thinned(project));
		const structures = layout.structures.map((box) => ({ box, rect: projectedBox(box, project) }));
		const marks = [...layout.crossings, ...(layout.landmarks ?? [])];
		const occupied = [...controls, ...marks.map((c) => rectAt(project(unit(c)), { width: 24, height: 24 }))];
		const results: Placement[] = [];
		// Neighbors' names come last, after every place and field, as on the phone since December 2.
		const last = (place: { kind: string }) => Number(place.kind === "parcel");
		for (const place of [...layout.places].sort((a, b) => last(a) - last(b) || a.minZoom - b.minZoom)) {
			if (zoom < place.minZoom) continue;
			const box = measure(place.name, style.size);
			const anchor = project(unit(place.anchor));
			const own = (box: number[]) => place.kind === "structure" && place.area !== null && box.every((value, i) => value === place.area![i]);
			const obstacles = [...occupied, ...structures.filter((s) => !own(s.box)).map((s) => s.rect)];
			if (!holds(grow(visible, style.max_gap), anchor)) continue;
			const spot = nearbySpot(place, anchor, box, zoom, trails, obstacles, project, visible);
			if (!spot) continue;
			results.push({ id: place.id, offset: minus(spot.center, anchor), leaderEnd: spot.gap > style.leader_gap ? minus(edge(anchor, spot.rect), anchor) : null });
			occupied.push(spot.rect);
		}
		if (zoom < layout.distanceZoom) return results;
		occupied.push(...structures.map((s) => s.rect));
		for (const distance of layout.distances) {
			const anchor = project(unit(distance.anchor));
			if (!holds(visible, anchor)) continue;
			const box = measure(distance.text, style.size);
			const normal = normalAt(anchor, distance.line.map((c) => project(unit(c))));
			if (!normal) continue;
			const candidates = [12, -12, 19, -19, 27, -27];
			const remembered = distanceMemory.get(distance.id);
			if (remembered !== undefined) candidates.unshift(remembered);
			for (const offset of candidates) {
				const point = { x: anchor.x + normal.x * offset, y: anchor.y + normal.y * offset };
				const rect = rectAt(point, box);
				if (!encloses(visible, rect) || occupied.some((o) => overlaps(grow(o, 3), rect)) || hits(rect, segmentsNear(trails, rect))) continue;
				distanceMemory.set(distance.id, offset);
				results.push({ id: distance.id, offset: minus(point, anchor), leaderEnd: null });
				occupied.push(rect);
				break;
			}
		}
		return results;
	}

	function nearbySpot(place: LabelLayout["places"][number], anchor: Point, box: Size, zoom: number, trails: Point[][], occupied: Rect[],
		project: (p: Point) => Point, visible: Rect): Spot | null {
		const reachX = style.max_gap + box.width / 2, reachY = style.max_gap + box.height / 2;
		const reach = { x0: anchor.x - reachX - box.width / 2, y0: anchor.y - reachY - box.height / 2, x1: anchor.x + reachX + box.width / 2, y1: anchor.y + reachY + box.height / 2 };
		const near = segmentsNear(trails, reach);
		const water = segmentsNear(waterUnits.map(thinned(project)), reach), boundary = segmentsNear(boundaryUnits.map(thinned(project)), reach);
		const others = place.kind === "meadow" ? fieldUnits.filter((f) => f.id !== place.id).map((f) => f.rings.map((ring) => ring.map(project))) : [];
		const area = place.area ? projectedBox(place.area, project) : null;
		const gapTo = (r: Rect) => Math.hypot(Math.max(r.x0 - anchor.x, 0, anchor.x - r.x1), Math.max(r.y0 - anchor.y, 0, anchor.y - r.y1));
		const assess = (center: Point): Spot | null => {
			const rect = rectAt(center, box);
			if (occupied.some((o) => overlaps(grow(o, 3), rect))) return null;
			// A name never breaks up a trail. With no clear spot it waits for a closer zoom.
			if (hits(rect, near)) return null;
			const onArea = area !== null && encloses(area, rect);
			if (place.kind === "structure" && area && overlaps(grow(area, 3), rect) && !onArea) return null;
			let gap = gapTo(rect);
			if (gap === 0 && !onArea) return null;
			if (onArea) gap = 0;
			if (gap > style.max_gap) return null;
			const end = edge(anchor, rect), length = Math.hypot(end.x - anchor.x, end.y - anchor.y);
			const start = length > MARK_CLEARANCE ? { x: anchor.x + ((end.x - anchor.x) * MARK_CLEARANCE) / length, y: anchor.y + ((end.y - anchor.y) * MARK_CLEARANCE) / length } : end;
			const crossings = gap > style.leader_gap ? crossingCount(start, end, near) : 0;
			// A name on another field reads as that field's name, even if a line says otherwise.
			const probes = [center, { x: rect.x0, y: rect.y0 }, { x: rect.x1, y: rect.y0 }, { x: rect.x0, y: rect.y1 }, { x: rect.x1, y: rect.y1 }];
			const foreign = others.some((rings) => rings.some((ring) => probes.some((p) => inside(p, ring))));
			let score = gap + crossings * CROSSING_COST;
			if (foreign) score += FOREIGN_FIELD_COST;
			if (hits(rect, water)) score += WATER_COST;
			if (hits(rect, boundary)) score += BOUNDARY_COST;
			return { center, rect, gap, score };
		};
		const search = (previous: Point | null, step: number): Spot | null => {
			const candidates = [{ center: anchor, gap: 0 }];
			for (let dx = -reachX; dx <= reachX; dx += step) {
				for (let dy = -reachY; dy <= reachY; dy += step) {
					const center = { x: anchor.x + dx, y: anchor.y + dy };
					candidates.push({ center, gap: gapTo(rectAt(center, box)) });
				}
			}
			candidates.sort((a, b) => a.gap - b.gap);
			let best: Spot | null = null;
			for (const candidate of candidates) {
				// Cost only adds to the gap, so no later candidate can beat this best.
				if (best && candidate.gap >= best.score) break;
				if (!encloses(visible, rectAt(candidate.center, box))) continue;
				const spot = assess(candidate.center);
				if (!spot) continue;
				if (previous) spot.score += CONTINUITY_COST * Math.hypot(candidate.center.x - previous.x, candidate.center.y - previous.y);
				if (!best || spot.score < best.score) best = spot;
			}
			return best;
		};
		const solve = (previous: Point | null) => {
			const coarse = search(previous, COARSE_STEP);
			if (coarse && coarse.score < CLEAN_SCORE) return coarse;
			return search(previous, FINE_STEP) ?? coarse;
		};
		const remember = (spot: Spot) => {
			memory.set(place.id, { offset: minus(spot.center, anchor), zoom });
			return spot;
		};
		let previous: Point | null = null;
		const known = memory.get(place.id);
		if (known) {
			const center = { x: anchor.x + known.offset.x, y: anchor.y + known.offset.y };
			previous = center;
			const kept = encloses(visible, rectAt(center, box)) ? assess(center) : null;
			if (kept) {
				// Stay put across ordinary zooming. Move only for a clearly better spot, and only when zooming in has opened up space.
				if (zoom < known.zoom) known.zoom = zoom;
				if (kept.gap <= style.leader_gap || zoom - known.zoom < RELEASE_ZOOM) return kept;
				known.zoom = zoom;
				const better = solve(previous);
				if (better && better.score < kept.score - RELEASE_GAIN) return remember(better);
				return kept;
			}
		}
		const spot = solve(previous);
		if (spot) return remember(spot);
		memory.delete(place.id);
		return null;
	}

	return { plan };
}

function projectedBox(box: number[], project: (p: Point) => Point): Rect {
	const a = project(unit([box[0], box[3]])), b = project(unit([box[2], box[1]]));
	return { x0: a.x, y0: a.y, x1: b.x, y1: b.y };
}

function thinned(project: (p: Point) => Point) {
	return (line: Point[]): Point[] => {
		const out: Point[] = [];
		line.forEach((u, index) => {
			const point = project(u), last = out.at(-1);
			if (last && index !== line.length - 1 && Math.abs(point.x - last.x) + Math.abs(point.y - last.y) < 1.5) return;
			out.push(point);
		});
		return out;
	};
}

export function segmentsNear(lines: Point[][], box: Rect): Segment[] {
	const out: Segment[] = [];
	for (const line of lines) {
		for (let i = 1; i < line.length; i++) {
			const a = line[i - 1], b = line[i];
			if (Math.max(a.x, b.x) >= box.x0 && Math.min(a.x, b.x) <= box.x1 && Math.max(a.y, b.y) >= box.y0 && Math.min(a.y, b.y) <= box.y1) out.push([a, b]);
		}
	}
	return out;
}

/** Liang-Barsky rectangle clipping. */
export function hits(rect: Rect, segments: Segment[]): boolean {
	return segments.some(([a, b]) => {
		const dx = b.x - a.x, dy = b.y - a.y;
		let low = 0, high = 1;
		for (const [p, q] of [[-dx, a.x - rect.x0], [dx, rect.x1 - a.x], [-dy, a.y - rect.y0], [dy, rect.y1 - a.y]]) {
			if (p === 0) {
				if (q < 0) return false;
				continue;
			}
			const t = q / p;
			if (p < 0) low = Math.max(low, t);
			else high = Math.min(high, t);
			if (low > high) return false;
		}
		return true;
	});
}

function crossingCount(a: Point, b: Point, segments: Segment[]): number {
	const side = (p: Point, q: Point, r: Point) => (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x);
	return segments.filter(([c, d]) => side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0).length;
}

function inside(point: Point, ring: Point[]): boolean {
	let result = false;
	for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
		const a = ring[i], b = ring[j];
		if (a.y > point.y !== b.y > point.y && point.x < ((b.x - a.x) * (point.y - a.y)) / (b.y - a.y) + a.x) result = !result;
	}
	return result;
}

/** Where a line from `anchor` toward the box's center meets the box. */
function edge(anchor: Point, rect: Rect): Point {
	const midX = (rect.x0 + rect.x1) / 2, midY = (rect.y0 + rect.y1) / 2;
	const dx = midX - anchor.x, dy = midY - anchor.y;
	const scale = Math.max(Math.abs(dx) / Math.max((rect.x1 - rect.x0) / 2, 0.01), Math.abs(dy) / Math.max((rect.y1 - rect.y0) / 2, 0.01));
	if (scale <= 0) return anchor;
	return { x: midX - dx / scale, y: midY - dy / scale };
}

function normalAt(point: Point, line: Point[]): Point | null {
	let best: Point | null = null, distance = Infinity;
	for (let i = 1; i < line.length; i++) {
		const a = line[i - 1], b = line[i], dx = b.x - a.x, dy = b.y - a.y, length = dx * dx + dy * dy;
		if (length === 0) continue;
		const t = Math.max(0, Math.min(1, ((point.x - a.x) * dx + (point.y - a.y) * dy) / length));
		const d = Math.hypot(point.x - a.x - t * dx, point.y - a.y - t * dy);
		if (d < distance) {
			distance = d;
			best = { x: -dy / Math.sqrt(length), y: dx / Math.sqrt(length) };
		}
	}
	return best;
}
