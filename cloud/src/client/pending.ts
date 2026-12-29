import { chainOrder, joinPieces } from "./trail-chain.ts";
import { cutLine, type LngLat } from "./trail-cut.ts";

/**
 * A queued map edit, drawn on the page at once while the Mac publishes it. The Mac's Python stays the one that makes the
 * revision; this only shows what it will make, by the same rules, and the published files replace it when they arrive.
 * Breaking a trail apart changes nothing drawn, and an undo needs the earlier map, so those two show nothing until published.
 */

export interface TrailProperties { id: string; name: string; length_m?: number; link?: boolean; parts?: string[]; earlier_names?: string[] }
export interface LineFeature { type: "Feature"; properties: TrailProperties; geometry: { type: "LineString"; coordinates: number[][] } }
export interface LineCollection { type: "FeatureCollection"; features: LineFeature[] }
export interface QueuedEdit { kind: string; created_at: number; payload?: Record<string, unknown> }

export interface Preview {
	trails: LineCollection;
	potential: LineCollection;
	/** Distance labels to leave off until the new map arrives, since their trail has changed. */
	hiddenLabels: Set<string>;
	/** Label spots saved but not yet published, by feature ID. */
	positions: Map<string, [number, number]>;
}

const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []);

/** Meters along a line, close enough for a label that the published map soon replaces. */
export function lineMeters(coordinates: number[][]): number {
	let meters = 0;
	for (let i = 1; i < coordinates.length; i++) {
		const [x0, y0] = coordinates[i - 1], [x1, y1] = coordinates[i];
		const across = ((x1 - x0) * Math.PI) / 180 * Math.cos((((y0 + y1) / 2) * Math.PI) / 180);
		meters += 6371008.8 * Math.hypot(across, ((y1 - y0) * Math.PI) / 180);
	}
	return meters;
}

/** The Mac's combine: the pieces in chain order, kept under the one with a moved label, else the longest, unless a name is given. */
function combine(trails: LineFeature[], ids: string[], name: unknown, pinned: (id: string) => boolean): { trails: LineFeature[]; changed: string[] } | null {
	const chosen = [...new Set(ids)].map((id) => trails.find((f) => f.properties.id === id));
	if (chosen.length < 2 || chosen.some((f) => !f)) return null;
	const lines = chosen.map((f) => f!.geometry.coordinates);
	const order = chainOrder(lines);
	if (!order) return null;
	const pieces = order.map((index) => chosen[index]!);
	const rank = (f: LineFeature) => [pinned(f.properties.id) ? 1 : 0, f.properties.length_m ?? lineMeters(f.geometry.coordinates)];
	// The first of equals wins, as Python's max does.
	const keep = pieces.reduce((best, f) => {
		const [a, b] = rank(f), [c, d] = rank(best);
		return a > c || (a === c && b > d) ? f : best;
	});
	const { line: coordinates, reversed } = joinPieces(pieces.map((f) => f.geometry.coordinates));
	// A piece combined before lends its own parts, backward if it runs backward, so the list stays flat as the Mac keeps it.
	const parts = pieces.flatMap((f, i) => {
		const own = f.properties.parts?.length ? f.properties.parts : [f.properties.name];
		return reversed[i] ? [...own].reverse() : own;
	});
	const given = typeof name === "string" && name.trim() ? name.trim() : null;
	const finalName = given ?? keep.properties.name;
	// The others' names, and the kept one's if a new name replaces it, become earlier names, as merged_old_names keeps them.
	const earlier = [...(keep.properties.earlier_names ?? []), ...pieces.filter((f) => f !== keep).map((f) => f.properties.name), keep.properties.name];
	const joined: LineFeature = {
		type: "Feature",
		properties: {
			...keep.properties,
			name: finalName,
			length_m: Math.round(pieces.reduce((sum, f) => sum + (f.properties.length_m ?? lineMeters(f.geometry.coordinates)), 0) * 10) / 10,
			parts,
			earlier_names: [...new Set(earlier)].filter((n) => n !== finalName),
		},
		geometry: { type: "LineString", coordinates },
	};
	const leaving = new Set(pieces.filter((f) => f !== keep).map((f) => f.properties.id));
	return { trails: trails.filter((f) => !leaving.has(f.properties.id)).map((f) => (f === keep ? joined : f)), changed: pieces.map((f) => f.properties.id) };
}

/** The Mac's cut_trail: the trail in pieces at the points given, the piece at `keep` with its ID and the rest with the names given. */
function cut(trails: LineFeature[], payload: Record<string, unknown>): { trails: LineFeature[]; changed: string[] } | null {
	const whole = trails.find((f) => f.properties.id === payload.feature_id);
	const points = Array.isArray(payload.cuts) ? (payload.cuts as LngLat[]) : [];
	const names = strings(payload.names), keep = payload.keep;
	if (!whole || !points.length || names.length !== points.length + 1 || typeof keep !== "number") return null;
	const result = cutLine(whole.geometry.coordinates as LngLat[], points);
	if (!result) return null;
	// Lengths in proportion to the trail's maintained one, which the published files replace with the Mac's own.
	const total = result.lengths.reduce((sum, length) => sum + length, 0), maintained = whole.properties.length_m ?? total;
	const { parts: _forgotten, ...kept } = whole.properties;
	const pieces = result.lines.map((coordinates, index): LineFeature => ({
		type: "Feature",
		properties: { ...kept, id: index === keep ? whole.properties.id : `pending:${whole.properties.id}:${index}`, name: names[index], length_m: Math.round((result.lengths[index] / total) * maintained * 10) / 10 },
		geometry: { type: "LineString", coordinates },
	}));
	return { trails: trails.flatMap((f) => (f === whole ? pieces : [f])), changed: [whole.properties.id] };
}

/**
 * The map as it will be once these edits publish, oldest first. An edit that no longer fits, such as one naming a trail an
 * earlier edit took away, is left out here just as the Mac would refuse it.
 */
export function previewEdits(trails: LineCollection, potential: LineCollection, edits: QueuedEdit[], pinned: (id: string) => boolean = () => false): Preview {
	let shownTrails = trails.features, shownPotential = potential.features;
	const hiddenLabels = new Set<string>(), positions = new Map<string, [number, number]>();
	const hide = (ids: string[]) => { for (const id of ids) hiddenLabels.add(`distance:${id}`); };
	for (const edit of [...edits].sort((a, b) => a.created_at - b.created_at)) {
		const payload = edit.payload ?? {};
		if (edit.kind === "combine") {
			const result = combine(shownTrails, strings(payload.feature_ids), payload.name, pinned);
			if (!result) continue;
			shownTrails = result.trails;
			hide(result.changed);
		} else if (edit.kind === "cut") {
			const result = cut(shownTrails, payload);
			if (!result) continue;
			shownTrails = result.trails;
			hide(result.changed);
		} else if (edit.kind === "remove") {
			const ids = new Set(strings(payload.feature_ids));
			shownTrails = shownTrails.filter((f) => !ids.has(f.properties.id));
			shownPotential = shownPotential.filter((f) => !ids.has(f.properties.id));
			hide([...ids]);
		} else if (edit.kind === "cleared") {
			const cut = shownPotential.find((f) => f.properties.id === payload.feature_id);
			if (!cut) continue;
			shownPotential = shownPotential.filter((f) => f !== cut);
			shownTrails = [...shownTrails, {
				type: "Feature",
				properties: { link: false, id: cut.properties.id, name: cut.properties.name, length_m: Math.round(lineMeters(cut.geometry.coordinates) * 10) / 10 },
				geometry: cut.geometry,
			}];
		} else if (edit.kind === "labels" && payload.positions && typeof payload.positions === "object") {
			for (const [id, at] of Object.entries(payload.positions as Record<string, unknown>)) {
				if (Array.isArray(at) && at.length === 2 && at.every((value) => typeof value === "number")) positions.set(id, [at[0], at[1]]);
			}
		}
	}
	return {
		trails: { type: "FeatureCollection", features: shownTrails },
		potential: { type: "FeatureCollection", features: shownPotential },
		hiddenLabels,
		positions,
	};
}
