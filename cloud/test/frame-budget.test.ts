import { describe, expect, it } from "vitest";
import type { Map as MapView } from "maplibre-gl";
import { createFrameBudget, isEmpty, placesOf, toLift } from "../src/client/frame-budget.ts";

const EMPTY = { type: "FeatureCollection", features: [] };
const LINE = { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: [[0, 0], [1, 1]] } }] };

/** Just enough of MapLibre's map for the budget: layers in order, sources, terrain and events. */
function fakeMap(layers: { id: string; type: string; source?: string }[], sources: Record<string, unknown>) {
	let order = layers.map((layer) => layer.id), terrain: object | null = null;
	const byId = new Map(layers.map((layer) => [layer.id, { ...layer, minzoom: undefined as number | undefined, maxzoom: undefined as number | undefined }]));
	const handlers: Record<string, ((event: { sourceDataType?: string }) => void)[]> = {};
	const map = {
		on: (type: string, handler: (event: { sourceDataType?: string }) => void) => { (handlers[type] ??= []).push(handler); },
		getLayersOrder: () => [...order],
		getLayer: (id: string) => byId.get(id),
		getSource: (id: string) => (id in sources ? { type: "geojson", serialize: () => ({ data: sources[id] }) } : undefined),
		getTerrain: () => terrain,
		moveLayer: (id: string, before?: string) => {
			order = order.filter((other) => other !== id);
			order.splice(before ? order.indexOf(before) : order.length, 0, id);
		},
		setLayerZoomRange: (id: string, min: number | null, max: number | null) => {
			const layer = byId.get(id)!;
			if (min != null) layer.minzoom = min;
			if (max != null) layer.maxzoom = max;
		},
	};
	const fire = (type: string, event = {}) => handlers[type]?.forEach((handler) => handler(event));
	return {
		map: map as unknown as MapView, fire, order: () => order, layer: (id: string) => byId.get(id)!,
		/** A style loading, as MapLibre does it: its layers fresh and flat, then styledata, then style.load. */
		load: () => {
			order = layers.map((layer) => layer.id);
			terrain = null;
			for (const layer of byId.values()) layer.minzoom = layer.maxzoom = undefined;
			fire("styledata");
			fire("style.load");
		},
		tilt: (on: boolean) => { terrain = on ? { source: "dem" } : null; fire("terrain"); },
		setData: (id: string, data: unknown) => { sources[id] = data; fire("sourcedata", { sourceDataType: "content" }); },
	};
}

describe("toLift", () => {
	it("raises every undraped layer, in order, when one sits under a draped one", () => {
		const layers = [{ id: "bg", type: "background" }, { id: "names", type: "symbol" }, { id: "trail", type: "line" }, { id: "pins", type: "circle" }];
		expect(toLift(layers)).toEqual(["names", "pins"]);
	});
	it("leaves an order that's already one run", () => {
		expect(toLift([{ id: "bg", type: "background" }, { id: "trail", type: "line" }, { id: "names", type: "symbol" }, { id: "trees", type: "custom" }])).toEqual([]);
		expect(toLift([{ id: "trail", type: "line" }])).toEqual([]);
	});
});

describe("placesOf", () => {
	it("keeps the first place it learned for each layer", () => {
		const first = placesOf(["a", "s", "b"], ["s"], []);
		expect(first).toEqual([{ id: "s", next: "b" }]);
		expect(placesOf(["a", "b", "s", "t"], ["s", "t"], first)).toEqual([{ id: "s", next: "b" }, { id: "t", next: null }]);
	});
});

describe("isEmpty", () => {
	it("is only a collection with no features", () => {
		expect(isEmpty(EMPTY)).toBe(true);
		expect(isEmpty(LINE)).toBe(false);
		expect(isEmpty("/data.geojson")).toBe(false);
		expect(isEmpty(null)).toBe(false);
	});
});

describe("createFrameBudget", () => {
	const LAYERS = [
		{ id: "bg", type: "background" }, { id: "fields", type: "fill", source: "base" }, { id: "names", type: "symbol", source: "base" },
		{ id: "trail", type: "line", source: "base" }, { id: "hover", type: "line", source: "hover" }, { id: "marks", type: "symbol", source: "base" },
		{ id: "track", type: "line", source: "base" },
	];

	it("makes the flat layers one run while tilted and puts every layer back after", () => {
		const fake = fakeMap(LAYERS, { base: LINE, hover: LINE });
		createFrameBudget(fake.map);
		const flat = fake.order();
		fake.tilt(true);
		expect(fake.order()).toEqual(["bg", "fields", "trail", "hover", "track", "names", "marks"]);
		fake.tilt(false);
		expect(fake.order()).toEqual(flat);
	});

	it("leaves an empty source's layers out of the frame until it has something", () => {
		const fake = fakeMap(LAYERS, { base: LINE, hover: EMPTY });
		createFrameBudget(fake.map);
		fake.fire("styledata");
		expect([fake.layer("hover").minzoom, fake.layer("hover").maxzoom]).toEqual([24, 24]);
		expect(fake.layer("trail").minzoom).toBeUndefined();
		fake.setData("hover", LINE);
		expect([fake.layer("hover").minzoom, fake.layer("hover").maxzoom]).toEqual([0, 24]);
		fake.setData("hover", EMPTY);
		expect(fake.layer("hover").minzoom).toBe(24);
	});

	it("brings back a layer its style's first styledata left out, once its source has something", () => {
		// The hosted map's pins, December 2: empty at load, so out before style.load, and never back when the pins came.
		const fake = fakeMap(LAYERS, { base: LINE, hover: EMPTY });
		createFrameBudget(fake.map);
		fake.load();
		expect(fake.layer("hover").minzoom).toBe(24);
		fake.setData("hover", LINE);
		expect([fake.layer("hover").minzoom, fake.layer("hover").maxzoom]).toEqual([0, 24]);
	});

	it("starts over with a new style", () => {
		const fake = fakeMap(LAYERS, { base: LINE, hover: EMPTY });
		createFrameBudget(fake.map);
		const budget = () => (globalThis as unknown as { mapFrameBudget: () => { lifted: string[]; idle: string[] } }).mapFrameBudget();
		fake.tilt(true);
		expect(budget()).toEqual({ lifted: ["names", "marks"], idle: ["hover"] });
		fake.setData("hover", LINE);
		fake.load();
		expect(budget()).toEqual({ lifted: [], idle: [] });
		expect(fake.layer("hover").minzoom ?? 0).toBe(0);
	});
});
