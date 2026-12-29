/**
 * The live trails document: every trail and potential trail, with its maintained (unsmoothed) line, its smoothed line as
 * drawn, and all its properties, so edits can be applied to it and exported back to a revision. See plans/live-trails-plan.md.
 * Shared by the Worker, the page and the build, so nothing here may touch the DOM or Node.
 */

export type Position = number[];
export interface LineString { type: "LineString"; coordinates: Position[] }

export interface LiveFeature {
	id: string;
	kind: "trail" | "potential";
	/** The revision's core properties, kept whole: names, parts, label placement, history. */
	properties: Record<string, unknown>;
	/** The maintained line, what edits act on. */
	core: LineString;
	/** The smoothed line the maps draw. Never smoothed again here; the nightly build does that from `core`. */
	display: LineString;
	/** Measured from `core` by the publishing code, to a tenth of a meter. */
	length_m?: number;
}

export interface TrailDocument {
	/** The revision the document started from, such as v0051. */
	revision: string;
	features: LiveFeature[];
}

export interface ClientLine {
	type: "Feature";
	geometry: LineString;
	properties: { id: string; name: string; link?: boolean; length_m?: number; parts?: string[]; earlier_names?: string[] };
}
export interface ClientCollection { type: "FeatureCollection"; features: ClientLine[] }

/**
 * scripts/build_ios_map.py `earlier_names`: the names a trail had before, each once and not its name now, so search still finds
 * it by them. The source name it was imported under, a former species name, then the names of trails combined into it.
 */
export function earlierNames(properties: Record<string, unknown>): string[] {
	const merged = Array.isArray(properties.merged_old_names) ? properties.merged_old_names : [];
	const names = [properties.previous_name, properties.former_species_name, ...merged]
		.filter((name): name is string => typeof name === "string" && name.trim() !== "").map((name) => name.trim());
	return [...new Set(names)].filter((name) => name !== properties.name);
}

/** What the maps draw: the same shape as the package's native/trails.geojson and native/potential.geojson. */
export function clientView(document: TrailDocument): { trails: ClientCollection; potential: ClientCollection } {
	const collection = (features: ClientLine[]): ClientCollection => ({ type: "FeatureCollection", features });
	const name = (f: LiveFeature) => String(f.properties.name ?? "");
	const parts = (f: LiveFeature) => {
		const list = f.properties.parts;
		return Array.isArray(list) && list.length ? { parts: list.map((part) => String((part as { name?: unknown }).name ?? "")) } : {};
	};
	const earlier = (f: LiveFeature) => {
		const names = earlierNames(f.properties);
		return names.length ? { earlier_names: names } : {};
	};
	return {
		trails: collection(document.features.filter((f) => f.kind === "trail").map((f) => ({
			type: "Feature", geometry: f.display,
			properties: { link: Boolean(f.properties.meadow_connector), id: f.id, name: name(f), length_m: f.length_m, ...parts(f), ...earlier(f) },
		}))),
		potential: collection(document.features.filter((f) => f.kind === "potential").map((f) => ({
			type: "Feature", geometry: f.display, properties: { id: f.id, name: name(f), ...earlier(f) },
		}))),
	};
}

interface PackageLine { geometry: LineString; properties: { id: string; length_m?: number } }
interface CoreFeature { id: string; geometry: LineString; properties: Record<string, unknown> }

/**
 * The document for a revision, from its core.geojson and the package's native trails and potential trails, which carry the
 * smoothed lines and the measured lengths. Every feature the package draws must be in core.
 */
export function documentFrom(
	revision: string, core: { features: CoreFeature[] }, trails: { features: PackageLine[] }, potential: { features: PackageLine[] },
): TrailDocument {
	const byId = new Map(core.features.map((f) => [f.id, f]));
	const live = (kind: LiveFeature["kind"]) => (line: PackageLine): LiveFeature => {
		const source = byId.get(line.properties.id);
		if (!source) throw new Error(`${line.properties.id} is in the map package but not in ${revision}'s core.geojson.`);
		const feature: LiveFeature = { id: source.id, kind, properties: source.properties, core: source.geometry, display: line.geometry };
		if (line.properties.length_m !== undefined) feature.length_m = line.properties.length_m;
		return feature;
	};
	return { revision, features: [...trails.features.map(live("trail")), ...potential.features.map(live("potential"))] };
}

/** JSON with keys in order, so two views compare by content. */
export function canonical(value: unknown): string {
	return JSON.stringify(value, (_key, item: unknown) => item && typeof item === "object" && !Array.isArray(item)
		? Object.fromEntries(Object.entries(item as Record<string, unknown>).filter(([, v]) => v !== undefined).sort(([a], [b]) => a.localeCompare(b)))
		: item);
}
