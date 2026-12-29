import { describe, expect, it } from "vitest";
import type { MapEdit } from "../src/client/api.ts";
import { findMatches, type FindEntry } from "../src/client/find.ts";
import { addressText, contains, parcelAt, parcelLabels, parcelTitle, pendingNames, PARCEL_LABEL_ZOOM, type ParcelCollection, type ParcelProperties } from "../src/client/parcels.ts";

const parcel = (id: string, ring: [number, number][], extra: Partial<ParcelProperties> = {}) => {
	const xs = ring.map((p) => p[0]), ys = ring.map((p) => p[1]);
	return {
		type: "Feature" as const, geometry: { type: "Polygon" as const, coordinates: [ring] },
		properties: { id, name: id, owner: null, address: null, acres: null, town: "Fairview", parcel_id: "02-000-01", field_name: null,
			anchor: [xs[0], ys[0]] as [number, number], area: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] as [number, number, number, number], ...extra },
	};
};
const square = (x: number, y: number, size: number): [number, number][] => [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]];
const edit = (kind: string, payload: Record<string, unknown>, created_at: number): MapEdit =>
	({ id: String(created_at), kind, status: "queued", detail: null, revision: null, created_at, updated_at: created_at, payload });

describe("neighbors' parcels", () => {
	it("finds the parcel under a point, leaving out holes, and the smaller where two overlap", () => {
		const big = parcel("big", square(0, 0, 10)), small = parcel("small", square(2, 2, 2));
		const holed = { ...parcel("holed", square(20, 0, 10)), geometry: { type: "Polygon" as const, coordinates: [square(20, 0, 10), square(24, 4, 2)] } };
		const parcels: ParcelCollection = { type: "FeatureCollection", features: [big, small, holed] };
		expect(parcelAt(parcels, [1, 1])?.id).toBe("big");
		expect(parcelAt(parcels, [3, 3])?.id).toBe("small");
		expect(parcelAt(parcels, [21, 1])?.id).toBe("holed");
		expect(parcelAt(parcels, [25, 5])).toBeNull();
		expect(parcelAt(parcels, [15, 5])).toBeNull();
		expect(contains({ type: "MultiPolygon", coordinates: [[square(0, 0, 1)], [square(5, 5, 1)]] }, [5.5, 5.5])).toBe(true);
	});

	it("draws a name still publishing at once, the newest one winning", () => {
		const names = pendingNames([
			edit("parcel_name", { feature_id: "a", name: "  Tansley   family " }, 2),
			edit("parcel_name", { feature_id: "a", name: "Tansley" }, 3),
			edit("parcel_name", { feature_id: "b", name: "" }, 1),
			edit("cleared", { feature_id: "c" }, 4),
		]);
		expect([...names]).toEqual([["b", ""], ["a", "Tansley"]]);
	});

	it("calls a parcel by Dan's name, else its address, else the town's number", () => {
		const p = parcel("x", square(0, 0, 1), { address: "11 QUARRY  RD", town: "Fairview", parcel_id: "01-033-01" }).properties;
		expect(parcelTitle(p, "Tansley")).toBe("Tansley");
		expect(parcelTitle(p, "")).toBe("11 Quarry Rd");
		expect(parcelTitle({ ...p, address: null }, "")).toBe("Fairview 01-033-01");
		expect(addressText("0 COPPER KETTLE LN")).toBe("0 Copper Kettle Ln");
	});

	it("names a parcel unless it has none or Dan's field of the same name already labels it", () => {
		const parcels: ParcelCollection = { type: "FeatureCollection", features: [
			parcel("a", square(0, 0, 1), { name: "Orrick" }), parcel("b", square(2, 0, 1), { name: "" }),
			parcel("c", square(4, 0, 1), { name: "Brindle", field_name: "Brindle" }), parcel("d", square(6, 0, 1), { name: "Brindle", field_name: "Brindle" }),
		] };
		const renamed = new Map([["d", "Wetherby"]]);
		const labels = parcelLabels(parcels, (id) => renamed.get(id) ?? parcels.features.find((f) => f.properties.id === id)!.properties.name);
		expect(labels.map((label) => [label.id, label.name])).toEqual([["a", "Orrick"], ["d", "Wetherby"]]);
		expect(labels.every((label) => label.kind === "parcel" && label.minZoom === PARCEL_LABEL_ZOOM)).toBe(true);
	});

	it("lists neighbors in Find only for a search, or while one is open", () => {
		const entries: FindEntry[] = [
			{ id: "t", name: "Fox Path", meta: "", group: "Trails", bounds: [0, 0, 0, 0] },
			{ id: "p", name: "Green Gate Trust", meta: "", group: "Neighbors", bounds: [0, 0, 0, 0], searchOnly: true, aliases: ["GREEN GATE TRUST"] },
		];
		expect(findMatches(entries, "").map((e) => e.id)).toEqual(["t"]);
		expect(findMatches(entries, "", "p").map((e) => e.id)).toEqual(["t", "p"]);
		expect(findMatches(entries, "gate").map((e) => e.id)).toEqual(["p"]);
	});
});
