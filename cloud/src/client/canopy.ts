import type { Map as MapView } from "maplibre-gl";
import { mapUrl } from "./map-files.ts";
import { site } from "./site.ts";

/** What scripts/canopy_package.py writes to native/canopy_height.json. */
export interface CanopyInfo {
	west: number;
	south: number;
	east: number;
	north: number;
	rows: number;
	cols: number;
	cell_m: number;
	step_m: number;
	none: number;
	source: string;
}

export interface CanopyGrid {
	info: CanopyInfo;
	/** Rows from the north, one byte a cell: the tallest return in `step_m` steps, or `none` off Dan's land. */
	cells: Uint8Array;
}

/** A stand from native/forest.geojson, as much as the card says of it. */
export interface Stand {
	name?: string;
	cover_name?: string;
	size_class?: string | null;
}
type Ring = [number, number][];
export interface StandFeature {
	properties: Stand;
	geometry: { type: "Polygon"; coordinates: Ring[] } | { type: "MultiPolygon"; coordinates: Ring[][] };
}

const FEET = 3.28084;
/** Under this many feet is open ground: the same edge the mockup's Openings used. */
export const OPEN_FT = 6;

/** Meters at a point, or null off the grid or off Dan's land. */
export function heightAt(grid: CanopyGrid, longitude: number, latitude: number): number | null {
	const { info, cells } = grid;
	const col = Math.floor(((longitude - info.west) / (info.east - info.west)) * info.cols);
	const row = Math.floor(((info.north - latitude) / (info.north - info.south)) * info.rows);
	if (row < 0 || col < 0 || row >= info.rows || col >= info.cols) return null;
	const value = cells[row * info.cols + col];
	return value === info.none ? null : value * info.step_m;
}

function inside([x, y]: [number, number], ring: Ring): boolean {
	let hit = false;
	for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
		const [xi, yi] = ring[i], [xj, yj] = ring[j];
		if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
	}
	return hit;
}

/** The forest plan's stand at a point, if any. */
export function standAt(features: StandFeature[], longitude: number, latitude: number): Stand | null {
	const point: [number, number] = [longitude, latitude];
	const found = features.find(({ geometry }) => {
		const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
		return polygons.some(([outer, ...holes]) => inside(point, outer) && !holes.some((hole) => inside(point, hole)));
	});
	return found?.properties ?? null;
}

/** The card's words. Heights in feet, to the nearest 5 above 10 ft, since one cell's tallest return isn't exact. */
export function canopyText(meters: number | null, stand: Stand | null): { headline: string; stand: string | null } {
	const standLine = stand ? [stand.name, stand.cover_name, stand.size_class].filter(Boolean).join(" · ") : null;
	if (meters === null) return { headline: "No canopy data here", stand: "It covers the property only." };
	const feet = meters * FEET;
	if (feet < OPEN_FT) return { headline: "Open ground", stand: standLine };
	return { headline: `Trees about ${feet >= 10 ? Math.round(feet / 5) * 5 : Math.round(feet)} ft`, stand: standLine };
}

export interface CanopyHost {
	map: MapView;
	say: (text: string) => void;
	/** Tractor Slopes' card answers a click first, so the two never open together. */
	tractorOn: () => boolean;
}

/** The Treetops switch's card: what the lidar says stands at a spot picked on the map. The style draws the image. */
export function createCanopy({ say, tractorOn }: CanopyHost) {
	let grid: CanopyGrid | null = null;
	let stands: StandFeature[] = [];
	let loading: Promise<void> | null = null;
	let wanted = false;
	const card = document.getElementById("canopy") as HTMLElement;
	const headline = document.getElementById("canopy-headline")!;
	const standLine = document.getElementById("canopy-stand")!;
	const sourceLine = document.getElementById("canopy-source")!;

	function load(): Promise<void> {
		loading ??= (async () => {
			const [info, bytes, forest] = await Promise.all([
				fetch(mapUrl("native/canopy_height.json")).then((r) => (r.ok ? (r.json() as Promise<CanopyInfo>) : Promise.reject(new Error(`canopy_height.json: ${r.status}`)))),
				fetch(mapUrl("native/canopy_height.bin")).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(`canopy_height.bin: ${r.status}`)))),
				// A map from before the stands has none, and the card just leaves the stand out.
				fetch(mapUrl("native/forest.geojson")).then((r) => (r.ok ? (r.json() as Promise<{ features: StandFeature[] }>) : { features: [] })),
			]);
			if (bytes.byteLength !== info.rows * info.cols) throw new Error("canopy_height.bin is the wrong size.");
			grid = { info, cells: new Uint8Array(bytes) };
			stands = forest.features;
		})().catch((error: unknown) => {
			// A dropped connection shouldn't leave the layer broken until a reload: the next use fetches again.
			loading = null;
			throw error;
		});
		return loading;
	}

	function close(): void {
		card.hidden = true;
	}
	document.getElementById("canopy-close")!.onclick = close;

	return {
		show(on: boolean): void {
			wanted = on;
			if (!on) return close();
			void load().catch(() => say("Treetops' heights aren't in this map yet."));
		},
		/** A click on the map that didn't choose a trail, a pin or a parcel. */
		check(longitude: number, latitude: number): void {
			if (!wanted || !grid || tractorOn()) return;
			const text = canopyText(heightAt(grid, longitude, latitude), standAt(stands, longitude, latitude));
			headline.textContent = text.headline;
			standLine.textContent = text.stand ?? "";
			standLine.hidden = !text.stand;
			const source = site().lidar_source ?? site().lidar_label;
			sourceLine.textContent = source;
			sourceLine.hidden = !source;
			card.hidden = false;
		},
	};
}

export type Canopy = ReturnType<typeof createCanopy>;
