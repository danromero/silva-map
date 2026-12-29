import type { GeoJSONSource, Map as MapView } from "maplibre-gl";

/**
 * Keeps each frame of the map cheap, mostly while it's tilted (December 2, Dan's "make tree rendering faster"). In 3D MapLibre
 * draws the flat layers (fills, lines, rasters) into each terrain tile's texture in runs, and any other layer ends a run, so each
 * run draws every terrain tile again; each frame it also checks every source a flat layer reads, even an empty one. So while the
 * map is tilted, every layer of another type (symbols, circles, the 3D trees) is raised above the flat ones, in its own order,
 * and is put back when the map is flat again. And a layer whose GeoJSON source is empty, such as a route not chosen or zones
 * not being edited, is left out of the frame by its zoom range, which nothing else on the page sets, until its source has
 * something in it. Beside a building in 3D on an M4 Pro, MapLibre's frame went from 12.5 ms to 9.9 with one run, and to 7.0 with
 * the empty sources out too.
 */

/** The layer types MapLibre draws into the terrain's textures (LAYERS_TO_TEXTURES in its render_to_texture.ts). */
export const DRAPED: ReadonlySet<string> = new Set(["background", "fill", "line", "raster", "hillshade", "color-relief"]);
/** A zoom range no view reaches, for a layer with nothing to draw. */
const NEVER: [number, number] = [24, 24];

/** The layers to raise to the top, in order, so the draped ones are one run: every other layer, unless they already are. */
export function toLift(layers: readonly { id: string; type: string }[]): string[] {
	let lastDraped = -1;
	layers.forEach((layer, i) => { if (DRAPED.has(layer.type)) lastDraped = i; });
	const firstOther = layers.findIndex((layer) => !DRAPED.has(layer.type));
	if (firstOther < 0 || lastDraped < firstOther) return [];
	return layers.filter((layer) => !DRAPED.has(layer.type)).map((layer) => layer.id);
}

/** A raised layer and the one that followed it, where it goes back to. */
export interface Lifted { id: string; next: string | null }

/** Each raised layer's place, from the order before raising. Ones already known keep the place they had first. */
export function placesOf(order: readonly string[], ids: readonly string[], known: readonly Lifted[]): Lifted[] {
	const seen = new Set(known.map((item) => item.id));
	return [...known, ...ids.filter((id) => !seen.has(id)).map((id) => ({ id, next: order[order.indexOf(id) + 1] ?? null }))];
}

/** Whether a GeoJSON source's data is a collection with no features. A URL, or anything else, counts as something. */
export function isEmpty(data: unknown): boolean {
	return typeof data === "object" && data !== null && Array.isArray((data as { features?: unknown }).features) && (data as { features: unknown[] }).features.length === 0;
}

export function createFrameBudget(map: MapView) {
	let lifted: Lifted[] = [];
	/** Layers out of the frame for an empty source, with their own zoom ranges. */
	const idle = new Map<string, [number, number]>();
	let busy = false;

	function arrange(): void {
		const order = map.getLayersOrder();
		if (map.getTerrain()) {
			const ids = toLift(order.map((id) => ({ id, type: map.getLayer(id)!.type })));
			if (!ids.length) return;
			lifted = placesOf(order, ids, lifted);
			for (const id of ids) map.moveLayer(id);
		} else if (lifted.length) {
			const back = lifted;
			lifted = [];
			// Last first, so each layer's `next` is already back in place.
			for (const { id, next } of back.reverse()) if (map.getLayer(id)) map.moveLayer(id, next && map.getLayer(next) ? next : undefined);
		}
	}

	function idleCheck(): void {
		const empty = new Map<string, boolean>();
		for (const id of map.getLayersOrder()) {
			const layer = map.getLayer(id)!, sourceId = layer.source;
			if (!sourceId) continue;
			if (!empty.has(sourceId)) {
				const source = map.getSource(sourceId);
				empty.set(sourceId, source?.type === "geojson" && isEmpty((source as GeoJSONSource).serialize().data));
			}
			if (empty.get(sourceId) && !idle.has(id)) {
				idle.set(id, [layer.minzoom ?? 0, layer.maxzoom ?? 24]);
				map.setLayerZoomRange(id, ...NEVER);
			} else if (!empty.get(sourceId) && idle.has(id)) {
				map.setLayerZoomRange(id, ...idle.get(id)!);
				idle.delete(id);
			}
		}
	}

	function update(): void {
		if (busy) return;
		busy = true;
		try {
			idleCheck();
			arrange();
		} finally {
			busy = false;
		}
	}

	// A new style brings every layer back in its own order and range. But MapLibre fires a style's first styledata before its
	// style.load, so layers that styledata already left out keep their place here: forgotten, they'd stay out for good, as the
	// hosted map's pins did on December 2 (their source is empty until the pins arrive).
	map.on("style.load", () => {
		lifted = [];
		for (const id of [...idle.keys()]) {
			const layer = map.getLayer(id);
			if (layer?.minzoom !== NEVER[0] || layer.maxzoom !== NEVER[1]) idle.delete(id);
		}
		update();
	});
	map.on("styledata", update);
	map.on("terrain", update);
	map.on("sourcedata", (event) => { if (event.sourceDataType === "content") update(); });

	// For the browser checks.
	(globalThis as unknown as { mapFrameBudget: () => unknown }).mapFrameBudget = () => ({ lifted: lifted.map((item) => item.id), idle: [...idle.keys()] });

	return { update };
}
