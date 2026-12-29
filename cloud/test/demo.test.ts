import { expect, it } from "vitest";
import { layoutFor, type MapState, type Package, parcelsFor, publish, withDistances } from "../demo/publish.ts";
import { EditRefused } from "../src/trail-edits.ts";
import type { LiveFeature } from "../src/trail-document.ts";

const trail = (id: string, name: string, coordinates: number[][], kind: LiveFeature["kind"] = "trail"): LiveFeature => ({
	id, kind, properties: { name, category: kind === "trail" ? "existing" : "potential", feature_type: "trail" },
	core: { type: "LineString", coordinates }, display: { type: "LineString", coordinates }, ...(kind === "trail" ? { length_m: 400 } : {}),
});
const place = (id: string) => ({ id, owner: null, leader: false });
const label = (id: string, line: number[][]) => ({ id: `distance:${id}`, text: "0.2", anchor: line[0] as [number, number], pinned: null, line });

function start(): { from: Package; states: MapState[] } {
	const a = [[-80, 35], [-80, 35.004]], b = [[-80, 35.004], [-80, 35.008]];
	const layout = { places: [place("pond")], distances: [label("a", a), label("b", b)], trails: [a, b], site: { utm_zone: 17 } };
	const document = withDistances({ revision: "v0002", features: [trail("a", "Alder", a), trail("b", "Birch", b), trail("p", "Someday", [[-80.01, 35], [-80.01, 35.004]], "potential")] }, layout);
	return {
		from: { document, layout, parcels: { features: [{ properties: { id: "parcel-1", name: "" } }] } },
		states: [{ revision: "v0002", document, places: {}, parcels: {} }],
	};
}

it("makes an edit into the next revision, and undoes it with another", () => {
	const { from, states } = start();
	states.push(publish(states, { kind: "combine", payload: { feature_ids: ["a", "b"] } }, from));
	expect(states[1].revision).toBe("v0003");
	expect(layoutFor(states[1], from).distances.map((distance) => distance.text)).toEqual(["0.6"]);
	expect(layoutFor(states[1], from).trails).toHaveLength(1);
	states.push(publish(states, { kind: "undo", payload: { revision: "v0003" } }, from));
	expect(states[2].revision).toBe("v0004");
	expect(layoutFor(states[2], from)).toEqual(from.layout);
	expect(() => publish(states, { kind: "undo", payload: { revision: "v0003" } }, from)).toThrow(EditRefused);
});

it("moves a place's name and a trail's distance in one save", () => {
	const { from, states } = start();
	const next = layoutFor(publish(states, { kind: "labels", payload: { positions: { pond: [-80.002, 35.001], a: [-80.001, 35.002] } } }, from), from);
	expect(next.places[0]).toMatchObject({ owner: [-80.002, 35.001], leader: true });
	expect(next.distances.map((distance) => distance.pinned)).toEqual([[-80.001, 35.002], null]);
});

it("names a neighbor's parcel, and nothing else", () => {
	const { from, states } = start();
	const named = publish(states, { kind: "parcel_name", payload: { feature_id: "parcel-1", name: "  The   Millers " } }, from);
	expect(parcelsFor(named, from).features[0].properties.name).toBe("The Millers");
	expect(() => publish(states, { kind: "parcel_name", payload: { feature_id: "a", name: "No" } }, from)).toThrow(EditRefused);
});

it("refuses to undo the map it started from, or to remove a trail that isn't there", () => {
	const { from, states } = start();
	expect(() => publish(states, { kind: "undo", payload: { revision: "v0002" } }, from)).toThrow(EditRefused);
	expect(() => publish(states, { kind: "remove", payload: { feature_ids: ["gone"] } }, from)).toThrow(EditRefused);
});
