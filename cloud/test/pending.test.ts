import { describe, expect, it } from "vitest";
import { lineMeters, previewEdits, type LineCollection, type LineFeature } from "../src/client/pending.ts";

const A = [0, 0], B = [0.001, 0], C = [0.002, 0], D = [0.003, 0], E = [0.001, 0.001];
const trail = (id: string, name: string, coordinates: number[][], length_m: number, extra = {}): LineFeature =>
	({ type: "Feature", properties: { link: false, id, name, length_m, ...extra }, geometry: { type: "LineString", coordinates } });
const lines = (...features: LineFeature[]): LineCollection => ({ type: "FeatureCollection", features });
const NONE = lines();

const west = trail("w", "West Way", [A, B], 111);
const middle = trail("m", "Middle Path", [C, B], 222);
const east = trail("e", "East Trail", [C, D], 100);
const spur = trail("s", "Spur", [B, E], 50);
const network = lines(west, middle, east, spur);
const at = (n: number) => 1000 + n;

describe("drawing a queued combine", () => {
	const combined = (edits: Parameters<typeof previewEdits>[2], pinned?: (id: string) => boolean) => previewEdits(lines(west, middle, east), NONE, edits, pinned);

	it("joins the trails into one under the longest piece, with its parts in order", () => {
		const { trails, hiddenLabels } = combined([{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "m"] } }]);
		expect(trails.features.map((f) => f.properties.id)).toEqual(["m", "e"]);
		expect(trails.features[0].properties).toMatchObject({ id: "m", name: "Middle Path", length_m: 333, parts: ["West Way", "Middle Path"] });
		expect(trails.features[0].geometry.coordinates).toEqual([A, B, C]);
		expect([...hiddenLabels]).toEqual(["distance:w", "distance:m"]);
	});
	it("uses a name typed for it", () => {
		const { trails } = combined([{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "m"], name: "  Long Loop " } }]);
		expect(trails.features[0].properties.name).toBe("Long Loop");
	});
	it("keeps the piece whose label was moved, however short", () => {
		const { trails } = combined([{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "m"] } }], (id) => id === "w");
		expect(trails.features[0].properties).toMatchObject({ id: "w", name: "West Way" });
	});
	it("joins three", () => {
		const { trails } = combined([{ kind: "combine", created_at: at(1), payload: { feature_ids: ["e", "w", "m"] } }]);
		expect(trails.features).toHaveLength(1);
		expect(trails.features[0].geometry.coordinates).toEqual([D, C, B, A]);
		expect(trails.features[0].properties.parts).toEqual(["East Trail", "Middle Path", "West Way"]);
	});
	it("keeps the parts of a trail combined before, backward when it runs backward", () => {
		const before = trail("m", "Middle Path", [C, B], 222, { parts: ["Middle North", "Middle South"] });
		const { trails } = previewEdits(lines(west, before), NONE, [{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "m"] } }]);
		expect(trails.features[0].properties.parts).toEqual(["West Way", "Middle South", "Middle North"]);
	});
		it("draws nothing for trails the Mac would refuse", () => {
		const branching = previewEdits(network, NONE, [{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "m", "s"] } }]);
		expect(branching.trails.features).toHaveLength(4);
		expect(branching.hiddenLabels.size).toBe(0);
		expect(previewEdits(network, NONE, [{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "gone"] } }]).trails.features).toHaveLength(4);
	});
});

describe("drawing other queued edits", () => {
	const potential = lines(trail("p", "Stretch 3", [D, [0.004, 0]], 0));

	it("removes a trail or a potential trail", () => {
		const shown = previewEdits(network, potential, [{ kind: "remove", created_at: at(1), payload: { feature_ids: ["s", "p"] } }]);
		expect(shown.trails.features.map((f) => f.properties.id)).toEqual(["w", "m", "e"]);
		expect(shown.potential.features).toEqual([]);
		expect(shown.hiddenLabels.has("distance:s")).toBe(true);
	});
	it("moves a cleared trail into the trails, drawn like one", () => {
		const shown = previewEdits(network, potential, [{ kind: "cleared", created_at: at(1), payload: { feature_id: "p" } }]);
		expect(shown.potential.features).toEqual([]);
		const cleared = shown.trails.features.at(-1)!;
		expect(cleared.properties).toMatchObject({ id: "p", name: "Stretch 3", link: false });
		expect(cleared.properties.length_m).toBeCloseTo(111.2, 0);
	});
	it("remembers moved label spots, the later move winning", () => {
		const shown = previewEdits(network, NONE, [
			{ kind: "labels", created_at: at(2), payload: { positions: { w: [1, 2] } } },
			{ kind: "labels", created_at: at(1), payload: { positions: { w: [3, 4], m: [5, 6] } } },
		]);
		expect(Object.fromEntries(shown.positions)).toEqual({ w: [1, 2], m: [5, 6] });
	});
	it("applies edits oldest first, so one naming a trail an earlier edit took away does nothing", () => {
		const shown = previewEdits(network, NONE, [
			{ kind: "combine", created_at: at(2), payload: { feature_ids: ["w", "m"] } },
			{ kind: "remove", created_at: at(1), payload: { feature_ids: ["w"] } },
		]);
		expect(shown.trails.features.map((f) => f.properties.id)).toEqual(["m", "e", "s"]);
	});
	it("draws a queued split as its pieces, the kept one with the trail's ID", () => {
		const long = trail("l", "Long Way", [A, B, C, D], 330, { parts: ["One", "Two"] });
		const shown = previewEdits(lines(long, spur), NONE, [{ kind: "cut", created_at: at(1), payload: { feature_id: "l", cuts: [[0.001, 0.00001]], keep: 1, names: ["Long Way 2", "Long Way"] } }]);
		const [first, second] = shown.trails.features;
		expect(first.properties).toMatchObject({ id: "pending:l:0", name: "Long Way 2", length_m: 110 });
		expect(second.properties).toMatchObject({ id: "l", name: "Long Way", length_m: 220 });
		expect(second.properties.parts).toBeUndefined();
		expect(first.geometry.coordinates.at(-1)).toEqual(second.geometry.coordinates[0]);
		expect(second.geometry.coordinates.at(-1)).toEqual(D);
		expect(shown.trails.features[2]).toEqual(spur);
		expect(shown.hiddenLabels).toEqual(new Set(["distance:l"]));
	});
	it("leaves out a split the Mac would refuse", () => {
		const long = trail("l", "Long Way", [A, B, C, D], 330);
		for (const payload of [{ feature_id: "gone", cuts: [[0.001, 0]], keep: 0, names: ["a", "b"] }, { feature_id: "l", cuts: [[0.001, 0.01]], keep: 0, names: ["a", "b"] }, { feature_id: "l", cuts: [[0.00002, 0]], keep: 0, names: ["a", "b"] }])
			expect(previewEdits(lines(long), NONE, [{ kind: "cut", created_at: at(1), payload }]).trails.features).toEqual([long]);
	});
	it("draws nothing for a break or an undo, which only the published map can show", () => {
		const shown = previewEdits(network, potential, [
			{ kind: "split", created_at: at(1), payload: { feature_id: "m" } }, { kind: "split_all", created_at: at(2), payload: {} }, { kind: "undo", created_at: at(3), payload: { revision: "v0038" } },
		]);
		expect(shown.trails).toEqual(network);
		expect(shown.potential).toEqual(potential);
	});
	it("leaves the map files' own data alone", () => {
		const before = structuredClone(network);
		previewEdits(network, NONE, [{ kind: "combine", created_at: at(1), payload: { feature_ids: ["w", "m"] } }]);
		expect(network).toEqual(before);
	});
});

describe("measuring", () => {
	it("measures a line on the ground", () => {
		expect(lineMeters([[0, 0], [0.001, 0]])).toBeCloseTo(111.2, 0);
		expect(lineMeters([[-92.13, 36.75], [-92.13, 36.751]])).toBeCloseTo(111.2, 0);
	});
});
