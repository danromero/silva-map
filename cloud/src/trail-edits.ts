/**
 * The trail edits, applied to the live trails document: the publishing code's rules (scripts/import_publication.py,
 * scripts/label_layout.py, scripts/segment_distances.py) ported line for line, so an edit made live does what a publish did.
 * scripts/test_trail_edit_parity.py runs both on real revisions and compares. Each edit acts on the maintained `core` lines;
 * the smoothed `display` lines are carried along, joined or sliced, and never smoothed again here (plans/live-trails-plan.md).
 * Shared by the Worker and the page, so nothing here may touch the DOM or Node.
 */

import { sha256Hex } from "./sha256.ts";
import type { LineString, LiveFeature, Position, TrailDocument } from "./trail-document.ts";
import { type Projection, utm, utmZoneOf } from "./utm.ts";

export type TrailEdit =
	| { kind: "labels"; positions: Record<string, unknown> }
	| { kind: "remove"; feature_ids: unknown }
	| { kind: "combine"; feature_ids: unknown; name?: unknown }
	| { kind: "split"; feature_id: unknown }
	| { kind: "split_all" }
	| { kind: "cut"; feature_id: unknown; cuts: unknown; keep?: unknown; names?: unknown }
	| { kind: "cleared"; feature_id: unknown };

/** An edit the rules turn down, with the reason the person sees. Nothing was changed. */
export class EditRefused extends Error {}

export interface EditResult {
	document: TrailDocument;
	/** The names involved, as the publisher's reason lists them: the kept or new one first. */
	names: string[];
	/** IDs that left the map, so routes and tasks on them can be told. */
	removed: string[];
}

type Properties = Record<string, unknown>;
interface Part { id: string; name: string; properties: Properties; reversed: boolean; line_digest: string; start: Position; end: Position; end_repeat: number }

const METERS_PER_MILE = 1609.344;
const CUT_REACH_M = 15.0;
const JUNCTION_SNAP_M = 4.0;
const VERTEX_SNAP_M = 1.0;
const MIN_PIECE_M = 5.0;
const MAX_CUTS = 20;
const NAME_LIMIT = 100;
// scripts/trail_import.py STATUS, for a potential trail marked cleared.
const CLEARED = {
	category: "existing", feature_type: "trail", vehicle_access: "drivable (owner reported)",
	surface_status: "Existing cleared/graded trail (owner reported)", classification_basis: "Owner marked cleared in trail review",
};

// Geometry in meters, as shapely measures it after `transform(to_m, ...)`.

type Meters = [number, number];
/** The property's UTM zone, as the publisher's [area] local_crs, for the edit being applied: set by applyEdit. */
let projection: Projection;
const toMeters = (lon: number, lat: number) => projection.toMeters(lon, lat);
const toDegrees = (x: number, y: number) => projection.toDegrees(x, y);
const meters = (coordinates: Position[]): Meters[] => coordinates.map((c) => toMeters(c[0], c[1]));
const dist = (a: Meters, b: Meters) => Math.sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2);

function lengthOf(line: Meters[]): number {
	let total = 0;
	for (let i = 1; i < line.length; i++) total += dist(line[i - 1], line[i]);
	return total;
}

/** The point `along` meters down the line, clamped to its ends. */
function interpolate(line: Meters[], along: number): Meters {
	if (along <= 0) return line[0];
	let walked = 0;
	for (let i = 1; i < line.length; i++) {
		const step = dist(line[i - 1], line[i]);
		if (walked + step >= along && step > 0) {
			const t = (along - walked) / step;
			return [line[i - 1][0] + (line[i][0] - line[i - 1][0]) * t, line[i - 1][1] + (line[i][1] - line[i - 1][1]) * t];
		}
		walked += step;
	}
	return line[line.length - 1];
}

/** The nearest point on the line to `p`: how far it is, and how far along the line it sits. */
function nearest(line: Meters[], p: Meters): { distance: number; along: number } {
	let best = Infinity, at = 0, walked = 0;
	for (let i = 1; i < line.length; i++) {
		const [a, b] = [line[i - 1], line[i]];
		const dx = b[0] - a[0], dy = b[1] - a[1], step = Math.hypot(dx, dy);
		const t = step === 0 ? 0 : Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (step * step)));
		const d = Math.hypot(a[0] + dx * t - p[0], a[1] + dy * t - p[1]);
		if (d < best) { best = d; at = walked + step * t; }
		walked += step;
	}
	if (line.length === 1) best = dist(line[0], p);
	return { distance: best, along: at };
}

// scripts/segment_distances.py

function distanceText(length: number): string | null {
	const tenths = Math.floor(length / METERS_PER_MILE * 10 + 0.5 + 1e-10);
	return tenths ? (tenths / 10).toFixed(1) : null;
}

/** `annotate` for one feature: an existing trail's length and its distance label. Others are left as they are. */
function annotate(feature: LiveFeature): void {
	const p = feature.properties;
	if (p.category !== "existing") return;
	const line = meters(feature.core.coordinates), length = lengthOf(line), text = distanceText(length);
	Object.assign(p, {
		segment_length_m: length, segment_length_miles: length / METERS_PER_MILE, distance_label_text: text,
		distance_label_visible: Boolean(text), distance_label_precision_miles: 0.1,
	});
	if (text) {
		p.label_role = "segment-distance";
		p.label_anchor_coordinates = toDegrees(...interpolate(line, length * 0.5));
		// Python's setdefault: only a field that isn't there at all.
		if (!("label_direction" in p)) p.label_direction = "top";
		if (!("label_min_distance_px" in p)) p.label_min_distance_px = 3;
		if (!("label_priority" in p)) p.label_priority = -10;
	}
}

/** `_measured`: a trail's length and label from its line. A pinned label's anchor stays where its owner put it. */
function measured(feature: LiveFeature): void {
	const p = feature.properties;
	const anchor = p.label_pinned ? p.label_anchor_coordinates : undefined;
	annotate(feature);
	if (anchor) p.label_anchor_coordinates = anchor;
}

/** The measured length the maps show, to a tenth of a meter, as scripts/illustrated_model.py `measured_trails` gives it. */
function refreshLength(feature: LiveFeature): void {
	if (feature.kind === "trail") feature.length_m = Math.round(lengthOf(meters(feature.core.coordinates)) * 10) / 10;
	else delete feature.length_m;
}

// Helpers the publisher shares.

const same2d = (a: Position, b: Position) => a[0] === b[0] && a[1] === b[1];
/** scripts/merge_short_segments.py `END_TOLERANCE`: ends this close, in degrees (about 0.1 mm), are one point. */
const END_TOLERANCE = 1e-9;
/** `meets`: two ends are one point, allowing the floating-point noise some ends on the map carry in their last digits. */
const meets = (a: Position, b: Position) => Math.abs(a[0] - b[0]) <= END_TOLERANCE && Math.abs(a[1] - b[1]) <= END_TOLERANCE;
/** `_same_line`: the same vertices, within that noise. */
const nearLine = (a: Position[], b: Position[]) => a.length === b.length && a.every((c, i) => meets(c, b[i]));
const nameOf = (f: LiveFeature) => String(f.properties.name ?? "");
const joinable = (f: LiveFeature) => f.properties.category === "existing" || f.properties.category === "potential";
const kindFor = (category: unknown): LiveFeature["kind"] => (category === "potential" ? "potential" : "trail");

function cleanName(name: unknown): string {
	if (typeof name !== "string" || !(1 <= name.trim().length && name.trim().length <= NAME_LIMIT)) throw new EditRefused("Give the trail a name of 1–100 characters.");
	return name.trim();
}

/** `_line_digest`: JSON with no spaces, as Python's json.dumps writes these coordinates. */
const lineDigest = (coordinates: Position[]) => sha256Hex(JSON.stringify(coordinates));

/** Python's `json.dumps([uid, start, end])`, with its default spaces, for a new piece's ID. */
const pieceKey = (uid: string, start: Position, end: Position) =>
	`[${JSON.stringify(uid)}, [${start[0]}, ${start[1]}], [${end[0]}, ${end[1]}]]`;

/** `chain`: trails in end-to-end order, or a refusal. */
function chain(pieces: LiveFeature[]): LiveFeature[] {
	const ends = (f: LiveFeature): [Position, Position] => [f.core.coordinates[0], f.core.coordinates[f.core.coordinates.length - 1]];
	for (const first of pieces) {
		for (const tip of ends(first)) {
			const order = [first], left = pieces.filter((f) => f !== first);
			let at = tip;
			while (left.length) {
				const following = left.filter((f) => ends(f).some((end) => meets(end, at)));
				if (following.length !== 1) break;
				const [a, b] = ends(following[0]);
				at = meets(a, at) ? b : a;
				order.push(following[0]);
				left.splice(left.indexOf(following[0]), 1);
			}
			if (!left.length) return order;
		}
	}
	throw new EditRefused("Only trails that meet end to end can be combined.");
}

/**
 * scripts/merge_short_segments.py `join`: lines in order, each flipped to meet the last at a shared point. Where the ends
 * differ in the last digits, the joined line keeps the earlier piece's.
 */
function join(lines: Position[][]): Position[] {
	const [first, second] = lines;
	const last = first[first.length - 1];
	const merged = [...(meets(last, second[0]) || meets(last, second[second.length - 1]) ? first : [...first].reverse())];
	for (const line of lines.slice(1)) {
		const tail = merged[merged.length - 1];
		if (meets(tail, line[0])) merged.push(...line.slice(1));
		else if (meets(tail, line[line.length - 1])) merged.push(...[...line].reverse().slice(1));
		else throw new Error(`Pieces do not share an endpoint at ${JSON.stringify(tail)}`);
	}
	return merged;
}

/** `_ranges`: each part's first and last vertex on the line, or null if a stored break isn't there any more. */
function ranges(coordinates: Position[], parts: Part[]): [number, number][] | null {
	const where = new Map<string, number[]>();
	coordinates.forEach((c, index) => {
		const key = `${c[0]},${c[1]}`;
		where.set(key, [...(where.get(key) ?? []), index]);
	});
	const result: [number, number][] = [];
	let at = 0;
	if (!same2d(parts[0].start, coordinates[0])) return null;
	for (const part of parts) {
		const spots = where.get(`${part.end[0]},${part.end[1]}`) ?? [];
		if (part.end_repeat >= spots.length || spots[part.end_repeat] <= at) return null;
		result.push([at, spots[part.end_repeat]]);
		at = spots[part.end_repeat];
	}
	return at === coordinates.length - 1 ? result : null;
}

const noLongerMatches = (name: string) => new EditRefused(`${name} has changed since it was combined, so its parts can't be found. Nothing was saved.`);

/** `_joined_parts`: the pieces' parts in order along the joined line, flat even when a piece was combined before. */
function joinedParts(pieces: LiveFeature[], line: Position[]): Part[] {
	const joined: Part[] = [];
	let at = 0;
	for (const f of pieces) {
		const coordinates = f.core.coordinates, last = coordinates.length - 1;
		const stored = f.properties.parts as Part[] | undefined;
		let spans: [Part | Omit<Part, "start" | "end" | "end_repeat">, [number, number]][];
		if (stored && stored.length) {
			const found = ranges(coordinates, stored);
			if (!found) throw noLongerMatches(nameOf(f));
			spans = stored.map((part, i) => [part, found[i]]);
		} else {
			spans = [[{ id: f.id, name: nameOf(f), properties: structuredClone(f.properties), reversed: false, line_digest: lineDigest(coordinates) }, [0, last]]];
		}
		// The joined line keeps one copy of an end that differed in the last digits, so this matches to within that.
		if (!nearLine(line.slice(at, at + last + 1), coordinates)) {
			spans = spans.reverse().map(([part, [a, b]]) => [{ ...part, reversed: !part.reversed }, [last - b, last - a]]);
		}
		for (const [part, [a, b]] of spans) {
			const end = line[at + b];
			// A coordinate, not a vertex count, so a vertex added later doesn't lose the break. The line can pass a point twice.
			joined.push({ ...part, start: line[at + a], end, end_repeat: line.slice(0, at + b).filter((c) => same2d(c, end)).length });
		}
		at += last;
	}
	return joined;
}

/**
 * The smoothed line cut into pieces at points on the maintained line: each boundary goes where it projects onto the smoothed
 * line, and every piece's ends are set to the maintained piece's exact ends, so pieces still meet and later edits match.
 */
function sliceDisplay(display: LineString, boundaries: Position[], pieces: Position[][]): LineString[] {
	const line = meters(display.coordinates);
	const along = [0];
	for (let i = 1; i < line.length; i++) along.push(along[i - 1] + dist(line[i - 1], line[i]));
	const cuts = [0, ...boundaries.map((b) => nearest(line, toMeters(b[0], b[1])).along), along[along.length - 1]];
	return pieces.map((core, k) => {
		const [from, to] = [cuts[k], Math.max(cuts[k], cuts[k + 1])];
		const inside = display.coordinates.filter((_c, i) => along[i] > from && along[i] < to);
		return { type: "LineString", coordinates: [core[0], ...inside, core[core.length - 1]] };
	});
}

// The edits.

function remove(document: TrailDocument, ids: unknown): EditResult {
	if (!Array.isArray(ids) || !ids.length || ids.length > 200 || !ids.every((uid) => typeof uid === "string")) {
		throw new EditRefused("Choose at least one trail segment to remove.");
	}
	const chosen = new Set(ids as string[]);
	const trails = new Map(document.features.filter(joinable).map((f) => [f.id, f]));
	if (![...chosen].every((uid) => trails.has(uid))) throw new EditRefused("Only trail segments on the current map can be removed.");
	if (![...trails.values()].some((f) => f.properties.category === "existing" && !chosen.has(f.id))) {
		throw new EditRefused("Keep at least one trail segment on the map.");
	}
	const names = [...trails.values()].filter((f) => chosen.has(f.id)).map(nameOf);
	document.features = document.features.filter((f) => !chosen.has(f.id));
	return { document, names, removed: [...chosen].sort() };
}

function cleared(document: TrailDocument, uid: unknown): EditResult {
	const f = document.features.find((g) => g.id === uid && g.properties.category === "potential");
	if (!f) throw new EditRefused("Only a potential trail on the current map can be marked cleared.");
	Object.assign(f.properties, CLEARED);
	annotate(f);
	f.kind = "trail";
	refreshLength(f);
	return { document, names: [nameOf(f)], removed: [] };
}

function combine(document: TrailDocument, ids: unknown, name: unknown): EditResult {
	if (!Array.isArray(ids) || !(2 <= new Set(ids).size && new Set(ids).size <= 20) || !ids.every((uid) => typeof uid === "string")) {
		throw new EditRefused("Choose at least two trails to combine.");
	}
	const newName = name !== undefined && name !== null ? cleanName(name) : null;
	const trails = new Map(document.features.filter(joinable).map((f) => [f.id, f]));
	if (!(ids as string[]).every((uid) => trails.has(uid))) throw new EditRefused("Only trails on the current map can be combined.");
	const chosen = [...new Set(ids as string[])].map((uid) => trails.get(uid)!);
	if (new Set(chosen.map((f) => f.properties.category)).size > 1) throw new EditRefused("Only trails of the same kind can be combined.");
	const pieces = chain(chosen);
	const rank = (f: LiveFeature): [number, number] => [f.properties.label_pinned ? 1 : 0, lengthOf(meters(f.core.coordinates))];
	let keep = pieces[0];
	for (const f of pieces.slice(1)) {
		const [a, b] = [rank(f), rank(keep)];
		if (a[0] > b[0] || (a[0] === b[0] && a[1] > b[1])) keep = f;
	}
	const others = pieces.filter((f) => f !== keep);
	const p = keep.properties;
	const line = join(pieces.map((f) => f.core.coordinates));
	const parts = joinedParts(pieces, line);
	const display = join(pieces.map((f) => f.display.coordinates));
	keep.core = { ...keep.core, coordinates: line };
	keep.display = { ...keep.display, coordinates: display };
	const oldNames = [...others.map(nameOf), ...(newName && newName !== p.name ? [String(p.name)] : [])];
	p.merged_from_ids = [...((p.merged_from_ids as string[] | undefined) ?? []), ...others.map((f) => f.id)];
	p.merged_old_names = [...((p.merged_old_names as string[] | undefined) ?? []), ...oldNames];
	p.source_ids = [...new Set(pieces.flatMap((f) => (f.properties.source_ids as string[] | undefined) ?? []))].sort();
	p.parts = parts;
	p.name = newName || p.name;
	measured(keep);
	refreshLength(keep);
	const removed = new Set(others.map((f) => f.id));
	document.features = document.features.filter((f) => !removed.has(f.id));
	return { document, names: [String(p.name), ...oldNames], removed: [...removed] };
}

function split(document: TrailDocument, uid: unknown): EditResult {
	if (typeof uid !== "string") throw new EditRefused("Choose a trail to break into parts.");
	const f = document.features.find((g) => g.id === uid && joinable(g));
	if (!f) throw new EditRefused("Only a trail on the current map can be broken into parts.");
	const name = nameOf(f), parts = f.properties.parts as Part[] | undefined;
	if (!parts || !parts.length) {
		if (f.properties.merged_from_ids && (f.properties.merged_from_ids as unknown[]).length) {
			throw new EditRefused(`${name} was merged before parts were remembered. Its breaks were never stored, so it can't be broken apart.`);
		}
		throw new EditRefused(`${name} is not a combined trail.`);
	}
	const line = f.core.coordinates;
	const found = ranges(line, parts);
	if (!found) throw noLongerMatches(name);
	const taken = new Set(document.features.filter((g) => g !== f).map((g) => g.id));
	const clash = parts.filter((part) => taken.has(part.id)).map((part) => part.name);
	if (clash.length) throw new EditRefused(`Another feature now has the same ID as ${clash.join(", ")}. Nothing was saved.`);
	const forward = found.map(([a, b]) => line.slice(a, b + 1));
	const displays = sliceDisplay(f.display, found.slice(0, -1).map(([, b]) => line[b]), forward);
	const restored = parts.map((part, k): LiveFeature => {
		const coordinates = part.reversed ? [...forward[k]].reverse() : forward[k];
		const shown = part.reversed ? [...displays[k].coordinates].reverse() : displays[k].coordinates;
		const piece: LiveFeature = {
			id: part.id, kind: kindFor(part.properties.category), properties: structuredClone(part.properties),
			core: { type: "LineString", coordinates }, display: { type: "LineString", coordinates: shown },
		};
		// A vertex added since, so its length has to follow the line. Otherwise the properties are exactly what they were.
		if (lineDigest(coordinates) !== part.line_digest) measured(piece);
		refreshLength(piece);
		return piece;
	});
	document.features.splice(document.features.indexOf(f), 1, ...restored);
	return { document, names: [name, ...parts.map((part) => part.name)], removed: [uid] };
}

function splitAll(document: TrailDocument): EditResult {
	const combined = document.features.filter((f) => Array.isArray(f.properties.parts) && (f.properties.parts as unknown[]).length).map((f) => f.id);
	if (!combined.length) throw new EditRefused("No trail on the current map has stored parts.");
	const names: string[] = [], removed: string[] = [];
	for (const uid of combined) {
		const result = split(document, uid);
		names.push(result.names[0]);
		removed.push(...result.removed);
	}
	return { document, names, removed };
}

/** `numbered_names`: the trail's name with the next free numbers, so splitting "Fox Path 2" again gives "Fox Path 3". */
function numberedNames(name: string, count: number, taken: Set<string>): string[] {
	const base = name.replace(/ [1-9]\d*$/, "");
	const names: string[] = [];
	for (let number = 2; names.length < count; number++) {
		const candidate = `${base} ${number}`;
		if (!taken.has(candidate) && candidate !== name) names.push(candidate);
	}
	return names;
}

type Chosen = [number, number | null, Position | null];

/** `_cut_points`: each split point as a distance along the trail, with the vertex it lands on or the coordinate to add there. */
function cutPoints(f: LiveFeature, cuts: Position[], others: LiveFeature[]): { chosen: Chosen[]; along: number[] } {
	const coords = f.core.coordinates;
	const line = meters(coords);
	const along = [0];
	for (let i = 1; i < line.length; i++) along.push(along[i - 1] + dist(line[i - 1], line[i]));
	// Where other trails end on this one, which is where a split is most often wanted.
	const meets = others.flatMap((g) => [g.core.coordinates[0], g.core.coordinates[g.core.coordinates.length - 1]].map((c) => [c[0], c[1]]))
		.filter((c) => nearest(line, toMeters(c[0], c[1])).distance <= 0.5);
	const name = nameOf(f), chosen: Chosen[] = [];
	const closestVertex = (at: number, among: number[]) => among.reduce((best, i) => (Math.abs(along[i] - at) < Math.abs(along[best] - at) ? i : best), among[0]);
	for (const cut of cuts) {
		const p = toMeters(cut[0], cut[1]);
		if (nearest(line, p).distance > CUT_REACH_M) throw new EditRefused(`A split point is more than ${CUT_REACH_M.toFixed(0)} m from ${name}. Nothing was saved.`);
		let meeting: Position | null = null, best = Infinity;
		for (const c of meets) {
			const d = dist(toMeters(c[0], c[1]), p);
			if (d < best) { best = d; meeting = c; }
		}
		let at: number, point: Position;
		if (meeting && best <= JUNCTION_SNAP_M) {
			at = nearest(line, toMeters(meeting[0], meeting[1])).along;
			const same = coords.map((c, i) => (same2d(c, meeting!) ? i : -1)).filter((i) => i >= 0);
			if (same.length) {
				const index = closestVertex(at, same);
				chosen.push([along[index], index, null]);
				continue;
			}
			point = meeting;
		} else {
			at = nearest(line, p).along;
			const index = closestVertex(at, coords.map((_c, i) => i));
			if (Math.abs(along[index] - at) <= VERTEX_SNAP_M) {
				chosen.push([along[index], index, null]);
				continue;
			}
			point = toDegrees(...interpolate(line, at));
		}
		const last = Math.max(...along.map((a, i) => (a < at ? i : -1)));
		chosen.push([at, null, [...point, ...coords[last].slice(2)]]);
	}
	chosen.sort((a, b) => a[0] - b[0]);
	const ends = [0, ...chosen.map((c) => c[0]), along[along.length - 1]];
	if (Math.min(...ends.slice(1).map((b, i) => b - ends[i])) < MIN_PIECE_M) {
		throw new EditRefused(`Each piece of ${name} has to be at least ${MIN_PIECE_M.toFixed(0)} m long. Nothing was saved.`);
	}
	return { chosen, along };
}

/** `_cut_lines`: the line in pieces. Each split point ends one piece and starts the next, so they meet exactly. */
function cutLines(coords: Position[], chosen: Chosen[], along: number[]): Position[][] {
	const pieces: Position[][] = [];
	let head: Position[] = [], at = 0;
	for (const [position, index, point] of chosen) {
		if (index !== null) {
			pieces.push([...head, ...coords.slice(at, index + 1).map((c) => [...c])]);
			head = [];
			at = index;
		} else {
			const last = Math.max(...along.map((a, i) => (a < position ? i : -1)));
			pieces.push([...head, ...coords.slice(at, last + 1).map((c) => [...c]), point!]);
			head = [point!];
			at = last + 1;
		}
	}
	pieces.push([...head, ...coords.slice(at).map((c) => [...c])]);
	return pieces;
}

const finitePoint = (c: unknown): c is Position => Array.isArray(c) && c.length === 2 && c.every((v) => typeof v === "number" && Number.isFinite(v));

function cut(document: TrailDocument, uid: unknown, cuts: unknown, keepGiven: unknown, namesGiven: unknown): EditResult {
	const f = document.features.find((g) => g.id === uid && joinable(g));
	if (!f) throw new EditRefused("Only a trail on the current map can be split.");
	if (!Array.isArray(cuts) || !(1 <= cuts.length && cuts.length <= MAX_CUTS) || !cuts.every(finitePoint)) throw new EditRefused("Choose where to split the trail.");
	const others = document.features.filter((g) => g !== f && joinable(g));
	const { chosen, along } = cutPoints(f, cuts as Position[], others);
	const lines = cutLines(f.core.coordinates, chosen, along);
	const stops = chosen.map((c) => c[0]);
	const lengths = [0, ...stops].map((a, k) => [...stops, along[along.length - 1]][k] - a);
	let keep = keepGiven;
	if (keep === undefined || keep === null) keep = lengths.reduce((best, l, k) => (l > lengths[best] ? k : best), 0);
	if (typeof keep !== "number" || !Number.isInteger(keep) || !(0 <= keep && keep < lines.length)) throw new EditRefused("Choose which piece keeps the name.");
	const p = f.properties, name = nameOf(f);
	const taken = new Set(document.features.filter((g) => g !== f).map((g) => String(g.properties.name ?? "")));
	let names = namesGiven;
	if (names === undefined || names === null) {
		const fresh = numberedNames(name, lines.length - 1, taken)[Symbol.iterator]();
		names = lines.map((_l, k) => (k === keep ? name : fresh.next().value));
	}
	if (!Array.isArray(names) || names.length !== lines.length) throw new EditRefused("Give each piece a name.");
	const cleaned = names.map(cleanName);
	if (new Set(cleaned).size !== cleaned.length) throw new EditRefused("Give each piece its own name.");
	// A moved distance label stays with the piece it sits on.
	const pinned = p.label_pinned ? p.label_position_coordinates as Position | undefined : undefined;
	let near: number | null = null;
	if (pinned) {
		const target = toMeters(pinned[0], pinned[1]);
		const gaps = lines.map((coordinates) => nearest(meters(coordinates), target).distance);
		near = gaps.reduce((best, g, k) => (g < gaps[best] ? k : best), 0);
	}
	const ids = new Set(document.features.map((g) => g.id));
	const boundaries = chosen.map(([, index, point]) => (index !== null ? f.core.coordinates[index] : point!));
	const displays = sliceDisplay(f.display, boundaries, lines);
	const pieces = lines.map((coordinates, k): LiveFeature => {
		const props: Properties = structuredClone(p);
		delete props.parts; // Stored breaks no longer match the line. Undo brings them back.
		let pieceId = uid as string;
		if (k !== keep) {
			pieceId = `split-${sha256Hex(pieceKey(uid as string, coordinates[0], coordinates[coordinates.length - 1])).slice(0, 16)}`;
			if (ids.has(pieceId)) throw new EditRefused(`A feature already has the ID ${pieceId}. Nothing was saved.`);
			ids.add(pieceId);
			for (const field of ["merged_from_ids", "merged_old_names", "previous_name", "former_species_name"]) delete props[field];
			Object.assign(props, { split_from_id: uid, split_from_name: name }); // Its source fields still say where the line came from.
		}
		if (k !== near) for (const field of ["label_pinned", "label_position_coordinates", "label_anchor_coordinates"]) delete props[field];
		props.name = cleaned[k];
		if ("vertex_count" in props) props.vertex_count = coordinates.length;
		const piece: LiveFeature = { id: pieceId, kind: f.kind, properties: props, core: { ...f.core, coordinates }, display: displays[k] };
		measured(piece);
		refreshLength(piece);
		return piece;
	});
	document.features.splice(document.features.indexOf(f), 1, ...pieces);
	return { document, names: [cleaned[keep], ...cleaned.filter((_n, k) => k !== keep)], removed: [uid as string] };
}

/** `save_layout` for trails: a moved distance label, pinned where it was put, with a leader to the line's middle. */
function labels(document: TrailDocument, positions: unknown): EditResult {
	if (!positions || typeof positions !== "object" || Array.isArray(positions) || !Object.keys(positions).length || Object.keys(positions).length > 200) {
		throw new EditRefused("Expected label positions keyed by feature ID.");
	}
	const byId = new Map(document.features.map((f) => [f.id, f]));
	for (const [uid, coords] of Object.entries(positions as Record<string, unknown>)) {
		const f = byId.get(uid);
		if (!f || f.properties.render_on_map === false || !(f.properties.category === "existing" && f.properties.distance_label_visible)) {
			throw new EditRefused("A label refers to a feature that is not displayed.");
		}
		if (!finitePoint(coords)) throw new EditRefused("Label coordinates must be finite longitude and latitude.");
		if (!(-180 <= coords[0] && coords[0] <= 180 && -85 <= coords[1] && coords[1] <= 85)) throw new EditRefused("Label coordinates are outside the map coordinate range.");
		const line = meters(f.core.coordinates);
		Object.assign(f.properties, {
			label_position_coordinates: coords, label_anchor_coordinates: toDegrees(...interpolate(line, lengthOf(line) * 0.5)),
			label_pinned: true, label_leader: true,
		});
	}
	return { document, names: Object.keys(positions as Record<string, unknown>).map((uid) => nameOf(byId.get(uid)!)), removed: [] };
}

/** The zone the document's first trail point falls in: the property's own, unless it straddles two zones. */
function zoneOfDocument(document: TrailDocument): number {
	return utmZoneOf(document.features.find((f) => f.core.coordinates.length)?.core.coordinates[0][0] ?? 0);
}

/**
 * One edit, on a copy: the document after it, or EditRefused with why. Measured in `utmZone`, the map package's
 * `site.utm_zone`; without it, in the zone of the document's first trail point.
 */
export function applyEdit(current: TrailDocument, edit: TrailEdit, utmZone?: number): EditResult {
	projection = utm(utmZone ?? zoneOfDocument(current));
	const document = structuredClone(current);
	switch (edit.kind) {
		case "remove": return remove(document, edit.feature_ids);
		case "cleared": return cleared(document, edit.feature_id);
		case "combine": return combine(document, edit.feature_ids, edit.name);
		case "split": return split(document, edit.feature_id);
		case "split_all": return splitAll(document);
		case "cut": return cut(document, edit.feature_id, edit.cuts, edit.keep, edit.names);
		case "labels": return labels(document, edit.positions);
	}
	throw new EditRefused("That edit isn't one the map knows.");
}
