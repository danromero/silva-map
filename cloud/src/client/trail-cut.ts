/**
 * Distances along one trail as the page draws it, for splitting it. The page's line is the smoothed one, within 2 m of the
 * Mac's, so the Mac finds each split point again on its own line: cut_trail in scripts/import_publication.py.
 */

export type LngLat = [number, number];
export interface Screen { x: number; y: number }

/** Pieces shorter than this aren't offered. The Mac refuses under 5 m on its own line, and the two lines differ by up to 2 m. */
export const MIN_PIECE_M = 8;
const EARTH_M = 6371008.8;

/** Flat meters around the trail, plenty for a few hundred meters of line. */
export function flatten(coordinates: readonly LngLat[]): Screen[] {
	const middle = (coordinates.reduce((sum, c) => sum + c[1], 0) / coordinates.length) * (Math.PI / 180);
	return coordinates.map(([lng, lat]) => ({ x: (lng * Math.PI / 180) * Math.cos(middle) * EARTH_M, y: (lat * Math.PI / 180) * EARTH_M }));
}

/** Meters from the start to each vertex. */
export function along(coordinates: readonly LngLat[]): number[] {
	const flat = flatten(coordinates);
	const out = [0];
	for (let i = 1; i < flat.length; i++) out.push(out[i - 1] + Math.hypot(flat[i].x - flat[i - 1].x, flat[i].y - flat[i - 1].y));
	return out;
}

function segmentAt(distances: readonly number[], at: number): number {
	let i = 0;
	while (i < distances.length - 2 && distances[i + 1] < at) i++;
	return i;
}

/** The spot `at` meters from the start. */
export function pointAt(coordinates: readonly LngLat[], distances: readonly number[], at: number): LngLat {
	const i = segmentAt(distances, at);
	const span = distances[i + 1] - distances[i];
	const t = span > 0 ? Math.max(0, Math.min(1, (at - distances[i]) / span)) : 0;
	const [a, b] = [coordinates[i], coordinates[i + 1]];
	return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
}

/** The line between two distances, with its ends exactly there. */
export function slice(coordinates: readonly LngLat[], distances: readonly number[], from: number, to: number): LngLat[] {
	const inside = coordinates.filter((_, i) => distances[i] > from && distances[i] < to);
	return [pointAt(coordinates, distances, from), ...inside, pointAt(coordinates, distances, to)];
}

/** The closest spot on a line drawn at these points to `p`, as a distance along it, and how far `p` is from it in the same units as the points. */
export function nearestAlong(points: readonly Screen[], distances: readonly number[], p: Screen): { at: number; away: number } {
	let best = { at: 0, away: Infinity };
	for (let i = 1; i < points.length; i++) {
		const a = points[i - 1], b = points[i];
		const dx = b.x - a.x, dy = b.y - a.y;
		const t = dx === 0 && dy === 0 ? 0 : Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)));
		const away = Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy);
		if (away < best.away) best = { at: distances[i - 1] + t * (distances[i] - distances[i - 1]), away };
	}
	return best;
}

/** Where other trails end on this one, away from its own ends, which is where a split is most often wanted. */
export function junctions(coordinates: readonly LngLat[], others: readonly (readonly LngLat[])[], within = 1.5): number[] {
	const distances = along(coordinates), total = distances.at(-1)!;
	const flat = flatten([...coordinates, ...others.flatMap((line) => [line[0], line.at(-1)!])]);
	const line = flat.slice(0, coordinates.length), ends = flat.slice(coordinates.length);
	const found: number[] = [];
	for (const end of ends) {
		const { at, away } = nearestAlong(line, distances, end);
		if (away <= within && at >= MIN_PIECE_M && at <= total - MIN_PIECE_M && !found.some((other) => Math.abs(other - at) < 1)) found.push(at);
	}
	return found.sort((a, b) => a - b);
}

/** The names of trails that touch each end, so the bar can say which way it runs. */
export function endNames(coordinates: readonly LngLat[], others: readonly { name: string; coordinates: readonly LngLat[] }[], within = 1.5): [string[], string[]] {
	const ends = [coordinates[0], coordinates.at(-1)!];
	return ends.map((end) => others.filter((other) => {
		const flat = flatten([end, ...other.coordinates]);
		return nearestAlong(flat.slice(1), along(other.coordinates), flat[0]).away <= within;
	}).map((other) => other.name)) as [string[], string[]];
}

/** Each piece as [from, to] in meters, given split points in order. */
export function piecesOf(total: number, cuts: readonly number[]): [number, number][] {
	const ends = [0, ...cuts, total];
	return ends.slice(1).map((to, i) => [ends[i], to]);
}

/** Why a split can't go at `at`, or null if it can. */
export function refusal(total: number, cuts: readonly number[], at: number, ignoring = -1): string | null {
	if (at < MIN_PIECE_M || at > total - MIN_PIECE_M) return "Too close to the end of the trail.";
	if (cuts.some((cut, i) => i !== ignoring && Math.abs(cut - at) < MIN_PIECE_M)) return "Too close to another split.";
	return null;
}

/** The longest piece, which keeps the trail's name unless another is chosen. The first of equals wins. */
export function longest(pieces: readonly [number, number][]): number {
	return pieces.reduce((best, [from, to], i) => (to - from > pieces[best][1] - pieces[best][0] ? i : best), 0);
}

/** The Mac's numbered_names: the trail's name with the next free numbers, so splitting "Fox Path 2" again gives "Fox Path 3". */
export function numberedNames(name: string, count: number, taken: ReadonlySet<string>): string[] {
	const base = name.replace(/ [1-9]\d*$/, "");
	const names: string[] = [];
	for (let number = 2; names.length < count; number++) {
		const candidate = `${base} ${number}`;
		if (!taken.has(candidate) && candidate !== name) names.push(candidate);
	}
	return names;
}

/** Every piece's name in order along the trail: the kept piece has the trail's own, and the rest are numbered from the start. */
export function pieceNames(name: string, count: number, keep: number, taken: ReadonlySet<string>): string[] {
	const fresh = numberedNames(name, count - 1, taken);
	return Array.from({ length: count }, (_, i) => (i === keep ? name : fresh.shift()!));
}

/**
 * A trail's line cut at these points, as the Mac will cut it, for drawing a queued split before it publishes. Null when a
 * point is off the line or a piece would be too short, which the Mac refuses too.
 */
export function cutLine(coordinates: readonly LngLat[], points: readonly LngLat[]): { lines: LngLat[][]; lengths: number[] } | null {
	const flat = flatten([...coordinates, ...points]);
	const line = flat.slice(0, coordinates.length), distances = along(coordinates), total = distances.at(-1)!;
	const spots = flat.slice(coordinates.length).map((p) => nearestAlong(line, distances, p));
	if (spots.some((spot) => spot.away > 15)) return null;
	const cuts = spots.map((spot) => spot.at).sort((a, b) => a - b);
	const pieces = piecesOf(total, cuts);
	if (pieces.some(([from, to]) => to - from < 5)) return null;
	return { lines: pieces.map(([from, to]) => slice(coordinates, distances, from, to)), lengths: pieces.map(([from, to]) => to - from) };
}
