import { describe, expect, it } from "vitest";
import type { FindEntry } from "../src/client/find.ts";
import { RECENT_LIMIT, remembered, restoredRecent, sections } from "../src/client/search.ts";

const entry = (id: string, name: string, group: FindEntry["group"], searchOnly = false): FindEntry => ({ id, name, meta: "", group, bounds: [0, 0, 0, 0], searchOnly });
const entries = [
	entry("t1", "Bay Fox Path", "Trails"), entry("t2", "Fox Hollow", "Trails"), entry("p1", "Cabin Meadow", "Places"),
	entry("r1", "Morning Loop", "Routes"), entry("r2", "Fox Run", "Routes"), entry("n1", "Tansley", "Neighbors", true),
];
const shown = (found: ReturnType<typeof sections>) => found.map(({ group, entries: items }) => [group, items.map((item) => item.name)]);

describe("the search box's list", () => {
	it("holds what was opened lately, then the saved routes not already in it, before anything is typed", () => {
		expect(shown(sections(entries, "", ["n1", "r2", "t1"]))).toEqual([["Recent", ["Tansley", "Fox Run", "Bay Fox Path"]], ["Routes", ["Morning Loop"]]]);
	});
	it("leaves out what's gone from the map, and shows nothing at all with nothing to show", () => {
		expect(shown(sections(entries, " ", ["gone", "p1"]))).toEqual([["Recent", ["Cabin Meadow"]], ["Routes", ["Fox Run", "Morning Loop"]]]);
		expect(sections(entries.filter((item) => item.group !== "Routes"), "", ["gone"])).toEqual([]);
	});
	it("searches everything once something is typed, a neighbor included, in groups", () => {
		expect(shown(sections(entries, "fox", ["p1"]))).toEqual([["Trails", ["Fox Hollow", "Bay Fox Path"]], ["Routes", ["Fox Run"]]]);
		expect(shown(sections(entries, "sle", []))).toEqual([["Neighbors", ["Tansley"]]]);
		expect(sections(entries, "zzz", ["p1"])).toEqual([]);
	});
});

describe("the recent list", () => {
	it("puts the latest first, once, and keeps only a few", () => {
		expect(remembered(["a", "b", "c"], "b")).toEqual(["b", "a", "c"]);
		const full = Array.from({ length: RECENT_LIMIT }, (_, i) => `id${i}`);
		expect(remembered(full, "new")).toEqual(["new", ...full.slice(0, RECENT_LIMIT - 1)]);
	});
	it("repairs a damaged saved list", () => {
		expect(restoredRecent(null)).toEqual([]);
		expect(restoredRecent({ a: 1 })).toEqual([]);
		expect(restoredRecent(["a", 3, "a", "b"])).toEqual(["a", "b"]);
	});
});
