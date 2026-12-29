/**
 * Maintenance zones as shared lines. Each line between two zones is stored once and each zone is a ring of lines,
 * so moving a line reshapes both sides and can't open a gap. Used by the page and by the Worker's check on a save.
 */

export type Point = [number, number];
export interface ZoneLine { coords: Point[]; locked: boolean }
/** A ring lists lines in order. A negative entry, ~i, means line i walked backwards. */
export interface Zone { id: string; name: string; ring: number[] }
export interface ZoneDocument { schema: 1; map_revision: string; lines: ZoneLine[]; zones: Zone[] }
/** The part of the record the editor changes. */
export interface ZoneLayout { lines: ZoneLine[]; zones: Zone[] }

// Meters per degree at the property, so every distance here is plain arithmetic. Unset until setLatitude, so nothing is
// measured at the wrong place: the Worker sets it from its deploy settings (zones.ts), the page from the map package's `site`.
let M_LAT = NaN;
let M_LON = NaN;

/** The property's latitude in degrees, [area] center_lat: the map package's `site.center_lat`. */
export function setLatitude(degrees: number): void {
	if (!Number.isFinite(degrees) || Math.abs(degrees) > 90) throw new RangeError(`No latitude ${degrees}`);
	const latitude = degrees * Math.PI / 180;
	M_LAT = 111132.92 - 559.82 * Math.cos(2 * latitude) + 1.175 * Math.cos(4 * latitude);
	M_LON = 111412.84 * Math.cos(latitude) - 93.5 * Math.cos(3 * latitude);
}

function scale(): void {
	if (Number.isNaN(M_LAT)) throw new Error("zone-model: setLatitude() comes first.");
}
export const toMeters = (p: Point): Point => (scale(), [p[0] * M_LON, p[1] * M_LAT]);
export const fromMeters = (p: Point): Point => (scale(), [Math.round(p[0] / M_LON * 1e7) / 1e7, Math.round(p[1] / M_LAT * 1e7) / 1e7]);
export const METERS_PER_MILE = 1609.344;
const SQUARE_METERS_PER_ACRE = 4046.8564;
const MAX_VERTICES = 2000;
const MAX_ZONES = 100;
export const MAX_ZONE_NAME = 40;
/** How far a slid corner, rounded for storage, may sit from the locked line it slides on. */
const ON_LOCKED_M = 0.5;
/** How much the zones together may differ from the land. Rounding moves it by far less; a real gap by more. */
const COVER_ACRES = 0.1;
/** A split that leaves less than this is a slip of the mouse. */
const MIN_PIECE_ACRES = 0.1;
/** How far a redrawn line stays off the trail it goes around, widest first. Under 15 m, it crosses other trails near their ends. */
const TRAIL_MARGINS_M = [10, 6, 3];
/** A bend this small on a redrawn line isn't worth a handle. */
const REDRAWN_DETAIL_M = 4;
const GRID_M = 4;
const CLEAR_OF_EDGES_M = 3;
/** Bringing in less of a trail than this isn't what was asked, so nothing changes instead. */
const MOST_OF_TRAIL = 0.6;

export const same = (a: Point, b: Point) => a[0] === b[0] && a[1] === b[1];
export const nodeKey = (p: Point) => `${p[0]},${p[1]}`;
export const lineIndex = (ref: number) => (ref >= 0 ? ref : ~ref);

/** A zone's outline in map coordinates, closed. */
export function ringPath(lines: ZoneLine[], zone: Zone): Point[] {
	const path: Point[] = [];
	for (const ref of zone.ring) {
		const coords = ref >= 0 ? lines[ref].coords : [...lines[~ref].coords].reverse();
		path.push(...(path.length ? coords.slice(1) : coords));
	}
	return path;
}

/** One of `count` colors for each zone, so zones sharing a line always differ. Least-used first, to spread them evenly. */
export function zoneColors(zones: Zone[], count: number): number[] {
	const owners = new Map<number, number[]>();
	zones.forEach((zone, i) => zone.ring.forEach((ref) => owners.set(lineIndex(ref), [...(owners.get(lineIndex(ref)) ?? []), i])));
	const neighbors = zones.map((zone, i) => new Set(zone.ring.flatMap((ref) => owners.get(lineIndex(ref))!).filter((other) => other !== i)));
	const colors: number[] = new Array(zones.length).fill(-1);
	const used = new Array<number>(count).fill(0);
	// Most neighbors first, while the most colors are still open to them.
	for (const i of zones.map((_, index) => index).sort((a, b) => neighbors[b].size - neighbors[a].size || a - b)) {
		const taken = new Set([...neighbors[i]].map((other) => colors[other]));
		let pick = -1;
		for (let color = 0; color < count; color++) if (!taken.has(color) && (pick < 0 || used[color] < used[pick])) pick = color;
		// Splits can box a zone in. A repeated color is better than no map.
		if (pick < 0) pick = used.indexOf(Math.min(...used));
		colors[i] = pick;
		used[pick]++;
	}
	return colors;
}

export function acresOf(path: Point[]): number {
	const m = path.map(toMeters);
	let twice = 0;
	for (let i = 1; i < m.length; i++) twice += m[i - 1][0] * m[i][1] - m[i][0] * m[i - 1][1];
	return Math.abs(twice) / 2 / SQUARE_METERS_PER_ACRE;
}

export function contains(path: Point[], p: Point): boolean {
	let inside = false;
	for (let i = 1; i < path.length; i++) {
		const [ax, ay] = path[i - 1], [bx, by] = path[i];
		if (ay > p[1] !== by > p[1] && p[0] < ax + (p[1] - ay) / (by - ay) * (bx - ax)) inside = !inside;
	}
	return inside;
}

const side = (a: Point, b: Point, c: Point) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);

/** Whether two segments truly cross. Touching at an end doesn't count, since neighboring segments do. */
export function crosses(a: Point, b: Point, c: Point, d: Point): boolean {
	const one = side(a, b, c), two = side(a, b, d), three = side(c, d, a), four = side(c, d, b);
	return one * two < 0 && three * four < 0;
}

/** Where a segment meets a segment, as a fraction along the first, or null. */
function meet(a: Point, b: Point, c: Point, d: Point): number | null {
	const rx = b[0] - a[0], ry = b[1] - a[1], sx = d[0] - c[0], sy = d[1] - c[1];
	const denominator = rx * sy - ry * sx;
	if (denominator === 0) return null;
	const t = ((c[0] - a[0]) * sy - (c[1] - a[1]) * sx) / denominator;
	const u = ((c[0] - a[0]) * ry - (c[1] - a[1]) * rx) / denominator;
	return t >= 0 && t <= 1 && u >= 0 && u <= 1 ? t : null;
}

/** Meters of a line inside a zone's outline, both already in meters. */
export function lengthInside(outline: Point[], line: Point[]): number {
	let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
	for (const [x, y] of outline) {
		minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y);
	}
	let total = 0;
	for (let i = 1; i < line.length; i++) {
		const a = line[i - 1], b = line[i];
		if (Math.max(a[0], b[0]) < minX || Math.min(a[0], b[0]) > maxX || Math.max(a[1], b[1]) < minY || Math.min(a[1], b[1]) > maxY) continue;
		const stops = [0, 1];
		for (let j = 1; j < outline.length; j++) {
			const t = meet(a, b, outline[j - 1], outline[j]);
			if (t !== null) stops.push(t);
		}
		stops.sort((p, q) => p - q);
		const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
		for (let k = 1; k < stops.length; k++) {
			const middle = (stops[k - 1] + stops[k]) / 2;
			if (contains(outline, [a[0] + (b[0] - a[0]) * middle, a[1] + (b[1] - a[1]) * middle])) total += (stops[k] - stops[k - 1]) * length;
		}
	}
	return total;
}

/** The closest point on a path in meters, and the segment it falls on. */
export function nearestOn(path: Point[], p: Point): { point: Point; segment: number; distance: number } {
	let best = { point: path[0], segment: 0, distance: Infinity };
	for (let i = 1; i < path.length; i++) {
		const [ax, ay] = path[i - 1], [bx, by] = path[i];
		const dx = bx - ax, dy = by - ay;
		const t = dx === 0 && dy === 0 ? 0 : Math.max(0, Math.min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / (dx * dx + dy * dy)));
		const point: Point = [ax + t * dx, ay + t * dy];
		const distance = Math.hypot(p[0] - point[0], p[1] - point[1]);
		if (distance < best.distance) best = { point, segment: i - 1, distance };
	}
	return best;
}

/** Whether any two segments in the network cross. */
export function hasCrossing(lines: ZoneLine[]): boolean {
	const segments: { a: Point; b: Point; left: number; right: number; bottom: number; top: number }[] = [];
	for (const { coords } of lines) {
		for (let i = 1; i < coords.length; i++) {
			const a = coords[i - 1], b = coords[i];
			segments.push({ a, b, left: Math.min(a[0], b[0]), right: Math.max(a[0], b[0]), bottom: Math.min(a[1], b[1]), top: Math.max(a[1], b[1]) });
		}
	}
	segments.sort((p, q) => p.left - q.left);
	for (let i = 0; i < segments.length; i++) {
		const s = segments[i];
		for (let j = i + 1; j < segments.length && segments[j].left <= s.right; j++) {
			const o = segments[j];
			if (o.top < s.bottom || o.bottom > s.top) continue;
			if (crosses(s.a, s.b, o.a, o.b)) return true;
		}
	}
	return false;
}

export interface ZoneNode { point: Point; ends: { line: number; last: boolean }[] }

/** The places where lines end, each with the lines that end there. */
export function nodesOf(lines: ZoneLine[]): Map<string, ZoneNode> {
	const nodes = new Map<string, ZoneNode>();
	lines.forEach(({ coords }, line) => {
		for (const last of [false, true]) {
			const point = last ? coords.at(-1)! : coords[0];
			const key = nodeKey(point);
			if (!nodes.has(key)) nodes.set(key, { point, ends: [] });
			nodes.get(key)!.ends.push({ line, last });
		}
	});
	return nodes;
}

export const copyLines = (lines: ZoneLine[]): ZoneLine[] => lines.map((l) => ({ locked: l.locked, coords: l.coords.map((c) => [c[0], c[1]] as Point) }));

/** Whether a corner can be dragged: free, or sliding along the one locked line through it. */
export function nodeKind(lines: ZoneLine[], node: ZoneNode): "free" | "slides" | "pinned" {
	const locked = node.ends.filter((e) => lines[e.line].locked).length;
	return locked === 0 ? "free" : locked === 2 && node.ends.length > 2 ? "slides" : "pinned";
}

const nearlyStraight = (a: Point, b: Point, c: Point) => {
	const [ma, mb, mc] = [a, b, c].map(toMeters) as [Point, Point, Point];
	return nearestOn([ma, mc], mb).distance < 0.05;
};

/** Moves a corner where lines meet. Returns new lines, or null if it can't go there. Sliding keeps the locked line's shape. */
export function moveNode(lines: ZoneLine[], node: ZoneNode, to: Point): ZoneLine[] | null {
	const kind = nodeKind(lines, node);
	if (kind === "pinned") return null;
	const next = copyLines(lines);
	let target = to;
	if (kind === "slides") {
		const [first, second] = node.ends.filter((e) => lines[e.line].locked);
		const before = first.last ? next[first.line].coords : [...next[first.line].coords].reverse();
		const after = second.last ? [...next[second.line].coords].reverse() : next[second.line].coords;
		let path: Point[] = [...before.slice(0, -1), ...after.slice(1)];
		// The corner stays in the locked line if the line truly bends there.
		if (!nearlyStraight(before.at(-2)!, node.point, after[1])) path = [...before, ...after.slice(1)];
		const meters = path.map(toMeters);
		const hit = nearestOn(meters, toMeters(to));
		const onEnd = (i: number) => Math.hypot(hit.point[0] - meters[i][0], hit.point[1] - meters[i][1]) < 1;
		if (onEnd(0) || onEnd(meters.length - 1)) return null;
		target = fromMeters(hit.point);
		const head = [...path.slice(0, hit.segment + 1), target].filter((c, i, all) => i === 0 || !same(c, all[i - 1]));
		const tail = [target, ...path.slice(hit.segment + 1)].filter((c, i, all) => i === 0 || !same(c, all[i - 1]));
		next[first.line].coords = first.last ? head : head.reverse();
		next[second.line].coords = second.last ? tail.reverse() : tail;
	}
	for (const end of node.ends) {
		if (next[end.line].locked) continue;
		next[end.line].coords[end.last ? next[end.line].coords.length - 1 : 0] = target;
	}
	return next;
}

export function moveBend(lines: ZoneLine[], line: number, index: number, to: Point): ZoneLine[] {
	const next = copyLines(lines);
	next[line].coords[index] = to;
	return next;
}

export function addBend(lines: ZoneLine[], line: number, after: number, at: Point): ZoneLine[] {
	const next = copyLines(lines);
	next[line].coords.splice(after + 1, 0, at);
	return next;
}

export function removeBend(lines: ZoneLine[], line: number, index: number): ZoneLine[] {
	const next = copyLines(lines);
	next[line].coords.splice(index, 1);
	return next;
}

export const copyLayout = (layout: ZoneLayout): ZoneLayout => ({
	lines: copyLines(layout.lines),
	zones: layout.zones.map((z) => ({ id: z.id, name: z.name, ring: [...z.ring] })),
});

const twiceArea = (path: Point[]) => {
	const m = path.map(toMeters);
	let twice = 0;
	for (let i = 1; i < m.length; i++) twice += m[i - 1][0] * m[i][1] - m[i][0] * m[i - 1][1];
	return twice;
};
const ends = (lines: ZoneLine[], ref: number): [Point, Point] => {
	const coords = lines[lineIndex(ref)].coords;
	return ref >= 0 ? [coords[0], coords.at(-1)!] : [coords.at(-1)!, coords[0]];
};

/**
 * Whether lines and rings fit together. Every free line must lie between exactly two zones, one on each side, so
 * nothing is left uncovered or covered twice, and each ring must be one unbroken loop, so each zone is one piece.
 * The draft's rings run both clockwise and counterclockwise, so a ring's direction is read from its own area.
 */
function fitProblem({ lines, zones }: ZoneLayout): string | null {
	for (const zone of zones) {
		const seen = new Set<string>();
		let at: Point | null = null;
		for (const ref of zone.ring) {
			const [start, end] = ends(lines, ref);
			if (at && !same(at, start)) return "zone doesn't close";
			if (seen.has(nodeKey(start))) return "zone isn't one piece";
			seen.add(nodeKey(start));
			at = end;
		}
		if (!at || !same(at, ends(lines, zone.ring[0])[0])) return "zone doesn't close";
	}
	if (hasCrossing(lines)) return "lines cross";
	const sides = lines.map(() => [] as number[]);
	for (const zone of zones) {
		const turn = Math.sign(twiceArea(ringPath(lines, zone)));
		if (!turn) return "zone is empty";
		for (const ref of zone.ring) sides[lineIndex(ref)].push(ref >= 0 ? turn : -turn);
	}
	for (const [i, uses] of sides.entries()) {
		if (!uses.length) return "unused line";
		if (uses.length > 2 || (uses.length === 2 && uses[0] === uses[1])) return "zones overlap";
		if (uses.length === 1 && !lines[i].locked) return "zones leave a gap";
	}
	return null;
}

/** The zones on each line, by id: one on the edge of the land, two between zones. */
function zonesOnLines({ lines, zones }: ZoneLayout): string[][] {
	const owners = lines.map(() => [] as string[]);
	for (const zone of zones) for (const ref of zone.ring) owners[lineIndex(ref)].push(zone.id);
	return owners.map((ids) => ids.sort());
}

const lengthOf = (m: Point[]) => m.slice(1).reduce((total, p, i) => total + Math.hypot(p[0] - m[i][0], p[1] - m[i][1]), 0);

/**
 * Whether the land's edge is still where it was and the zones still add up to the land. A locked line between two zones
 * can go, since a merge takes it out, but it has to go: a free line can't take its place between the same two zones.
 * The reference is what the land started as, so a line merged away stays allowed to be gone on every later save.
 */
function landProblem(layout: ZoneLayout, reference: ZoneDocument): string | null {
	const owners = zonesOnLines(layout), referenceOwners = zonesOnLines(reference);
	const rails = reference.lines.flatMap((line, i) => (line.locked ? [{ path: line.coords.map(toMeters), owners: referenceOwners[i] }] : []));
	const edge = rails.filter((rail) => rail.owners.length === 1);
	const between = rails.filter((rail) => rail.owners.length === 2);
	const on = (rail: { path: Point[] }, p: Point) => nearestOn(rail.path, p).distance <= ON_LOCKED_M;
	for (const [i, line] of layout.lines.entries()) {
		const points = line.coords.map(toMeters);
		if (line.locked) {
			const allowed = owners[i].length === 1 ? edge : rails;
			if (!points.every((p) => allowed.some((rail) => on(rail, p)))) return "locked line moved";
			continue;
		}
		const middles = points.slice(1).map((p, k): Point => [(p[0] + points[k][0]) / 2, (p[1] + points[k][1]) / 2]);
		const sameZones = between.filter((rail) => rail.owners.join() === owners[i].join());
		if (sameZones.some((rail) => [...points, ...middles].every((p) => on(rail, p)))) return "locked line moved";
	}
	const edgeLength = (lines: ZoneLine[], ids: string[][]) => lines.reduce((sum, line, i) => sum + (line.locked && ids[i].length === 1 ? lengthOf(line.coords.map(toMeters)) : 0), 0);
	if (Math.abs(edgeLength(layout.lines, owners) - edgeLength(reference.lines, referenceOwners)) > 3) return "locked line moved";
	const land = (value: ZoneLayout) => value.zones.reduce((sum, zone) => sum + acresOf(ringPath(value.lines, zone)), 0);
	if (Math.abs(land(layout) - land(reference)) > COVER_ACRES) return "zones don't cover the land";
	return null;
}

function validPoint(p: unknown): p is Point {
	return Array.isArray(p) && p.length === 2 && p.every((v) => typeof v === "number" && Number.isFinite(v));
}

/** Reads posted lines, or says what's wrong with them. */
function readLines(candidate: unknown[], locked: (i: number, line: { locked?: unknown }) => boolean | null): ZoneLine[] | string {
	let vertices = 0;
	const lines: ZoneLine[] = [];
	for (let i = 0; i < candidate.length; i++) {
		const line = (candidate[i] ?? {}) as { coords?: unknown; locked?: unknown };
		const { coords } = line;
		if (!Array.isArray(coords) || coords.length < 2 || !coords.every(validPoint)) return "bad line";
		if (coords.some((c, k) => k > 0 && same(c as Point, coords[k - 1] as Point))) return "repeated point";
		vertices += coords.length;
		if (vertices > MAX_VERTICES) return "too many points";
		const isLocked = locked(i, line);
		if (isLocked === null) return "bad line";
		lines.push({ coords: coords as Point[], locked: isLocked });
	}
	return lines;
}

/**
 * Whether edited lines can replace the current ones, with the zones as they are: the same lines in the same places,
 * every zone still closed, nothing crossing, and the land's edge unchanged. Returns the problem, or null.
 */
export function problemWith(candidate: unknown, current: ZoneDocument, reference: ZoneDocument): string | null {
	if (!Array.isArray(candidate) || candidate.length !== current.lines.length) return "wrong lines";
	const lines = readLines(candidate, (i) => current.lines[i].locked);
	if (typeof lines === "string") return lines;
	const layout = { lines, zones: current.zones };
	return fitProblem(layout) ?? landProblem(layout, reference);
}

/** Whether a new set of lines and zones can replace the current one. It has to cover the same land exactly. */
export function layoutProblem(candidate: { lines?: unknown; zones?: unknown }, reference: ZoneDocument): string | null {
	if (!Array.isArray(candidate.lines) || !candidate.lines.length) return "wrong lines";
	if (!Array.isArray(candidate.zones) || !candidate.zones.length || candidate.zones.length > MAX_ZONES) return "wrong zones";
	const lines = readLines(candidate.lines, (_, line) => (typeof line.locked === "boolean" ? line.locked : null));
	if (typeof lines === "string") return lines;
	const ids = new Set<string>(), names = new Set<string>();
	for (const zone of candidate.zones as Partial<Zone>[]) {
		const { id, name, ring } = zone ?? {};
		if (typeof id !== "string" || !id || id.length > 64 || ids.has(id)) return "bad zone id";
		if (typeof name !== "string" || !name || name !== name.trim() || name.length > MAX_ZONE_NAME || names.has(name)) return "bad zone name";
		if (!Array.isArray(ring) || !ring.length || !ring.every((ref) => Number.isSafeInteger(ref) && lineIndex(ref) < lines.length)) return "bad ring";
		ids.add(id);
		names.add(name);
	}
	const layout = { lines, zones: candidate.zones as Zone[] };
	return fitProblem(layout) ?? landProblem(layout, reference);
}

/** The next free number for a new zone. */
export function nextZoneName(zones: Zone[]): string {
	return String(Math.max(0, ...zones.filter((z) => /^\d+$/.test(z.name)).map((z) => Number(z.name))) + 1);
}

export function renameZone(layout: ZoneLayout, index: number, name: string): ZoneLayout | string {
	const clean = name.trim().replace(/\s+/g, " ");
	if (!clean) return "A zone needs a name.";
	if (clean.length > MAX_ZONE_NAME) return "That name is too long.";
	if (layout.zones.some((zone, i) => i !== index && zone.name === clean)) return "Another zone has that name.";
	const next = copyLayout(layout);
	next.zones[index].name = clean;
	return next;
}

/** The stretches two zones share, as runs of entries in the first zone's ring, in that ring's order. */
export function sharedRuns(zones: Zone[], first: number, second: number): number[][] {
	const theirs = new Set(zones[second].ring.map(lineIndex));
	const { ring } = zones[first];
	const from = ring.findIndex((ref) => !theirs.has(lineIndex(ref)));
	if (from < 0) return [];
	const runs: number[][] = [];
	let run: number[] = [];
	for (let i = 0; i < ring.length; i++) {
		const ref = ring[(from + i) % ring.length];
		if (theirs.has(lineIndex(ref))) run.push(ref);
		else if (run.length) { runs.push(run); run = []; }
	}
	if (run.length) runs.push(run);
	return runs;
}

/** What's left of a ring without a run of its lines, starting just after the run. */
function ringWithout(ring: number[], run: Set<number>): number[] {
	const start = ring.findIndex((ref, i) => run.has(lineIndex(ref)) && !run.has(lineIndex(ring[(i + 1) % ring.length]))) + 1;
	return [...ring.slice(start), ...ring.slice(0, start)].filter((ref) => !run.has(lineIndex(ref)));
}

function withoutLines(layout: ZoneLayout, drop: Set<number>): ZoneLayout {
	const moved = new Map<number, number>();
	const lines = layout.lines.filter((_, i) => {
		if (drop.has(i)) return false;
		moved.set(i, moved.size);
		return true;
	});
	const zones = layout.zones.map((zone) => ({ ...zone, ring: zone.ring.map((ref) => (ref >= 0 ? moved.get(ref)! : ~moved.get(~ref)!)) }));
	return { lines, zones };
}

/** The first zone takes in the second, and keeps its name and id. The line between them goes, even a parcel line. */
export function mergeZones(layout: ZoneLayout, keep: number, other: number): ZoneLayout | string {
	const runs = sharedRuns(layout.zones, keep, other);
	if (!runs.length) return "Those zones aren't neighbors.";
	if (runs.length > 1) return "Those zones meet in more than one place.";
	const next = copyLayout(layout);
	const run = new Set(runs[0].map(lineIndex));
	const area = (zone: Zone) => twiceArea(ringPath(next.lines, zone));
	const theirs = next.zones[other];
	if (Math.sign(area(next.zones[keep])) !== Math.sign(area(theirs))) theirs.ring = theirs.ring.map((ref) => ~ref).reverse();
	const ring = [...ringWithout(next.zones[keep].ring, run), ...ringWithout(theirs.ring, run)];
	if (!ring.length) return "Those zones can't merge.";
	next.zones[keep].ring = ring;
	next.zones.splice(other, 1);
	const merged = withoutLines(next, run);
	const problem = fitProblem(merged);
	return problem ? "Those zones can't merge." : merged;
}

/** Makes a corner in a line at a point on it. The new piece goes at the end of the list and every ring using the line gets both pieces. */
function breakLine(layout: ZoneLayout, line: number, segment: number, at: Point): ZoneLayout {
	const next = copyLayout(layout);
	const { coords, locked } = next.lines[line];
	const onCorner = same(coords[segment], at);
	const head = coords.slice(0, segment + 1).concat(onCorner ? [] : [at]);
	const tail = [at, ...coords.slice(segment + 1)];
	next.lines[line].coords = head;
	const added = next.lines.push({ coords: tail, locked }) - 1;
	for (const zone of next.zones) zone.ring = zone.ring.flatMap((ref) => (ref === line ? [line, added] : ref === ~line ? [~added, ~line] : [ref]));
	return next;
}

/** Makes sure a point on a zone's edge is a place where lines end, breaking a line there if needed. */
function cornerAt(layout: ZoneLayout, zone: number, at: Point): { layout: ZoneLayout; corner: Point } {
	const here = toMeters(at);
	let best = { line: 0, segment: 0, point: here, distance: Infinity };
	for (const ref of layout.zones[zone].ring) {
		const line = lineIndex(ref);
		const hit = nearestOn(layout.lines[line].coords.map(toMeters), here);
		if (hit.distance < best.distance) best = { line, segment: hit.segment, point: hit.point, distance: hit.distance };
	}
	const { coords } = layout.lines[best.line];
	const close = (p: Point) => Math.hypot(...(toMeters(p).map((v, i) => v - best.point[i]) as [number, number])) < 1;
	const start = coords[best.segment], end = coords[best.segment + 1];
	const corner = close(start) ? start : close(end) ? end : fromMeters(best.point);
	if (same(corner, coords[0]) || same(corner, coords.at(-1)!)) return { layout, corner };
	return { layout: breakLine(layout, best.line, same(corner, end) ? best.segment + 1 : best.segment, corner), corner };
}

/**
 * Cuts a zone in two along a line from one point on its edge to another, through any bends between. The bigger piece
 * keeps the zone's name and id.
 */
export function splitZone(layout: ZoneLayout, index: number, cut: Point[], id: string, name: string): ZoneLayout | string {
	if (cut.length < 2) return "Draw across the zone.";
	const outline = ringPath(layout.lines, layout.zones[index]);
	const first = cornerAt(layout, index, cut[0]);
	const last = cornerAt(first.layout, index, cut.at(-1)!);
	if (same(first.corner, last.corner)) return "Draw across the zone.";
	const middle = cut.slice(1, -1);
	const coords = [first.corner, ...middle, last.corner].filter((p, i, all) => i === 0 || !same(p, all[i - 1]));
	for (let i = 1; i < coords.length; i++) {
		if (!contains(outline, [(coords[i - 1][0] + coords[i][0]) / 2, (coords[i - 1][1] + coords[i][1]) / 2])) return "That line leaves the zone.";
	}
	const next = copyLayout(last.layout);
	const added = next.lines.push({ coords, locked: false }) - 1;
	const { ring } = next.zones[index];
	const place = (corner: Point) => ring.findIndex((ref) => same(ends(next.lines, ref)[0], corner));
	const from = place(first.corner), to = place(last.corner);
	if (from < 0 || to < 0) return "Draw across the zone.";
	const walk = (start: number, stop: number) => (start < stop ? ring.slice(start, stop) : [...ring.slice(start), ...ring.slice(0, stop)]);
	const pieces = [[...walk(from, to), ~added], [...walk(to, from), added]];
	const acres = pieces.map((piece) => acresOf(ringPath(next.lines, { id, name, ring: piece })));
	if (Math.min(...acres) < MIN_PIECE_ACRES) return "That piece would be too small.";
	const bigger = acres[0] >= acres[1] ? 0 : 1;
	next.zones[index].ring = pieces[bigger];
	next.zones.push({ id, name, ring: pieces[1 - bigger] });
	const problem = fitProblem(next);
	return problem ? (problem === "lines cross" ? "That line crosses a zone edge." : "That split doesn't work.") : next;
}

/** Drops corners a line can do without, keeping its ends. Douglas-Peucker. */
function simplified(path: Point[], tolerance: number): Point[] {
	if (path.length < 3) return path;
	let far = 0, index = 0;
	for (let i = 1; i < path.length - 1; i++) {
		const distance = nearestOn([path[0], path.at(-1)!], path[i]).distance;
		if (distance > far) { far = distance; index = i; }
	}
	if (far <= tolerance) return [path[0], path.at(-1)!];
	return [...simplified(path.slice(0, index + 1), tolerance).slice(0, -1), ...simplified(path.slice(index), tolerance)];
}

const pathLengths = (path: Point[]) => {
	const along = [0];
	for (let i = 1; i < path.length; i++) along.push(along[i - 1] + Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]));
	return along;
};

/** Points every few meters along a path. */
function densified(path: Point[], step = 4): Point[] {
	const dense: Point[] = [];
	for (let i = 1; i < path.length; i++) {
		const [a, b] = [path[i - 1], path[i]];
		const count = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / step));
		for (let k = 0; k < count; k++) dense.push([a[0] + (b[0] - a[0]) * k / count, a[1] + (b[1] - a[1]) * k / count]);
	}
	dense.push(path.at(-1)!);
	return dense;
}

/**
 * The shortest way from a to b inside an outline, kept off the points to avoid, and off the outline's other sides so
 * a zone's edges never touch. Worked out on a grid and pulled tight. All in meters. Null if there's no way through.
 */
function wayAround(outline: Point[], others: Point[], a: Point, b: Point, avoid: Point[], margin: number): Point[] | null {
	const size = GRID_M;
	const xs = outline.map((p) => p[0]), ys = outline.map((p) => p[1]);
	const left = Math.min(...xs) - size, bottom = Math.min(...ys) - size;
	const width = Math.ceil((Math.max(...xs) - left) / size) + 2, height = Math.ceil((Math.max(...ys) - bottom) / size) + 2;
	const open = new Uint8Array(width * height);
	const place = (at: number): Point => [left + (at % width) * size, bottom + Math.floor(at / width) * size];
	for (let at = 0; at < open.length; at++) if (contains(outline, place(at))) open[at] = 1;
	const block = (center: Point, radius: number) => {
		const ci = (center[0] - left) / size, cj = (center[1] - bottom) / size, reach = Math.ceil(radius / size);
		for (let j = Math.max(0, Math.floor(cj - reach)); j <= Math.min(height - 1, Math.ceil(cj + reach)); j++) {
			for (let i = Math.max(0, Math.floor(ci - reach)); i <= Math.min(width - 1, Math.ceil(ci + reach)); i++) {
				if (Math.hypot(left + i * size - center[0], bottom + j * size - center[1]) <= radius) open[j * width + i] = 0;
			}
		}
	};
	for (const p of others) block(p, CLEAR_OF_EDGES_M);
	for (const p of avoid) block(p, margin);
	const isOpen = (p: Point) => {
		const i = Math.round((p[0] - left) / size), j = Math.round((p[1] - bottom) / size);
		return i >= 0 && j >= 0 && i < width && j < height && open[j * width + i] === 1;
	};
	const closest = (p: Point) => {
		let found = -1, best = margin * 2 + size * 3;
		for (let at = 0; at < open.length; at++) {
			if (!open[at]) continue;
			const [x, y] = place(at);
			const distance = Math.hypot(x - p[0], y - p[1]);
			if (distance < best) { best = distance; found = at; }
		}
		return found;
	};
	const start = closest(a), goal = closest(b);
	if (start < 0 || goal < 0) return null;
	const previous = new Int32Array(open.length).fill(-1);
	previous[start] = start;
	const queue = [start];
	for (let head = 0; head < queue.length && previous[goal] < 0; head++) {
		const at = queue[head], i = at % width, j = Math.floor(at / width);
		for (const [di, dj] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]]) {
			const ni = i + di, nj = j + dj;
			if (ni < 0 || nj < 0 || ni >= width || nj >= height) continue;
			const next = nj * width + ni;
			if (open[next] && previous[next] < 0) { previous[next] = at; queue.push(next); }
		}
	}
	if (previous[goal] < 0) return null;
	const cells: Point[] = [];
	for (let at = goal; ; at = previous[at]) {
		cells.unshift(place(at));
		if (at === start) break;
	}
	const clear = (p: Point, q: Point) => densified([p, q], size / 2).every(isOpen);
	const tight = [cells[0]];
	for (let i = 0; i < cells.length - 1;) {
		let far = cells.length - 1;
		while (far > i + 1 && !clear(cells[i], cells[far])) far--;
		tight.push(cells[far]);
		i = far;
	}
	return [a, ...tight, b];
}

/**
 * Brings a trail into a zone from a neighbor by redrawing only the line between them. The line swings around the far
 * side of the trail, and its ends stay put, so no other zone moves. The trail is in meters.
 */
export function takeTrail(layout: ZoneLayout, into: number, from: number, trail: Point[]): ZoneLayout | string {
	const runs = sharedRuns(layout.zones, into, from).filter((run) => run.every((ref) => !layout.lines[lineIndex(ref)].locked));
	if (!runs.length) return "That trail isn't next to this zone.";
	const donor = ringPath(layout.lines, layout.zones[from]).map(toMeters);
	const dense = densified(trail);
	const inDonor = dense.map((p) => contains(donor, p));
	if (!inDonor.includes(true)) return "That trail is already in this zone.";
	const runPath = (run: number[]) => run.flatMap((ref, i) => {
		const coords = ref >= 0 ? layout.lines[ref].coords : [...layout.lines[~ref].coords].reverse();
		return i ? coords.slice(1) : coords;
	});
	// The closest stretch, if the two zones meet in more than one place.
	const part = dense.filter((_, i) => inDonor[i]);
	const distanceTo = (run: number[]) => { const path = runPath(run).map(toMeters); return Math.min(...part.map((p) => nearestOn(path, p).distance)); };
	const run = runs.reduce((best, candidate) => (distanceTo(candidate) < distanceTo(best) ? candidate : best));
	const course = runPath(run);
	const line = course.map(toMeters);
	const along = pathLengths(line);
	const total = along.at(-1)!;
	const drop = new Set(run.map(lineIndex));
	// The donor's other sides, sampled so the grid can see them.
	const others = ringWithout(layout.zones[from].ring, drop).flatMap((ref, i) => {
		const coords = (ref >= 0 ? layout.lines[ref].coords : [...layout.lines[~ref].coords].reverse()).map(toMeters);
		return i ? coords.slice(1) : coords;
	});
	const sampled = densified(others);
	const onLine = (distance: number): { point: Point; segment: number } => {
		let segment = along.findIndex((value, i) => i > 0 && distance <= value) - 1;
		if (segment < 0) segment = along.length - 2;
		const t = (distance - along[segment]) / (along[segment + 1] - along[segment] || 1);
		return { point: [line[segment][0] + (line[segment + 1][0] - line[segment][0]) * t, line[segment][1] + (line[segment + 1][1] - line[segment][1]) * t], segment };
	};
	const before = lengthInside(ringPath(layout.lines, layout.zones[into]).map(toMeters), trail);
	const wanted = lengthInside(donor, trail);
	let result = "Can't bring that trail in from here.";
	for (const margin of TRAIL_MARGINS_M) {
		// A trail ending on the donor's far side stops short of it, as at a junction, so a neck of land stays.
		const near = margin * 2;
		const pieces: Point[][] = [[]];
		for (const [i, p] of dense.entries()) {
			if (inDonor[i] && nearestOn(others, p).distance >= near) pieces.at(-1)!.push(p);
			else if (pieces.at(-1)!.length) pieces.push([]);
		}
		const kept = pieces.filter((piece) => piece.length);
		if (!kept.length) continue;
		// Each piece is tied to the line, so the new line has to go around it rather than between it and the old line.
		const ties = kept.flatMap((piece) => {
			const closest = piece.map((p) => ({ p, hit: nearestOn(line, p) })).reduce((best, item) => (item.hit.distance < best.hit.distance ? item : best));
			return closest.hit.distance > margin ? densified([closest.p, closest.hit.point]) : [];
		});
		const avoid = [...kept.flat(), ...ties];
		const spots = avoid.map((p) => {
			const hit = nearestOn(line, p);
			return along[hit.segment] + Math.hypot(hit.point[0] - line[hit.segment][0], hit.point[1] - line[hit.segment][1]);
		});
		const low = Math.min(...spots) - margin * 2, high = Math.max(...spots) + margin * 2;
		const fromStart = low <= 2, toEnd = high >= total - 2;
		const a = fromStart ? { point: line[0], segment: 0 } : onLine(low);
		const b = toEnd ? { point: line.at(-1)!, segment: line.length - 2 } : onLine(high);
		const way = wayAround(donor, sampled, a.point, b.point, avoid, margin);
		if (!way) continue;
		const middle = simplified(way, REDRAWN_DETAIL_M).map(fromMeters);
		if (fromStart) middle[0] = course[0];
		if (toEnd) middle[middle.length - 1] = course.at(-1)!;
		const coords = [...course.slice(0, fromStart ? 0 : a.segment + 1), ...middle, ...course.slice(toEnd ? course.length : b.segment + 1)].filter((p, i, all) => i === 0 || !same(p, all[i - 1]));
		if (coords.length < 2) continue;
		// The redrawn stretch becomes one line, in the slot of the run's first, stored the way that line was.
		const next = copyLayout(layout);
		const first = lineIndex(run[0]);
		const forward = run[0] >= 0;
		next.lines[first].coords = forward ? coords : coords.reverse();
		const own = forward ? first : ~first;
		const sameWay = (next.zones[from].ring.find((ref) => lineIndex(ref) === first)! >= 0) === forward;
		next.zones[into].ring = [own, ...ringWithout(next.zones[into].ring, drop)];
		next.zones[from].ring = [sameWay ? own : ~own, ...ringWithout(next.zones[from].ring, drop)];
		const rest = new Set(drop);
		rest.delete(first);
		const redone = withoutLines(next, rest);
		const problem = fitProblem(redone);
		if (problem) { if (problem === "lines cross") result = "Redrawing that line would cross another."; continue; }
		const gained = lengthInside(ringPath(redone.lines, redone.zones[into]).map(toMeters), trail) - before;
		if (gained >= wanted * MOST_OF_TRAIL) return redone;
	}
	return result;
}
