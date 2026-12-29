import { describe, expect, it } from "vitest";
import { boundsOf, findMatches, type FindEntry } from "../src/client/find.ts";

const entry = (name: string, group: FindEntry["group"], aliases?: string[]): FindEntry => ({ id: name, name, meta: "", group, bounds: [0, 0, 0, 0], aliases });
const names = (found: FindEntry[]) => found.map((item) => item.name);
const entries = [entry("Spring Crossing", "Places"), entry("Bay Fox Path", "Trails", ["Columbine"]), entry("Stretch 3", "Potential Trails"), entry("Fox Hollow", "Trails"), entry("House", "Places")];

describe("the Find list", () => {
	it("lists everything by group and name when there's no query", () => {
		expect(names(findMatches(entries, "  "))).toEqual(["Bay Fox Path", "Fox Hollow", "Stretch 3", "House", "Spring Crossing"]);
	});
	it("ignores case and puts names starting with the query first", () => {
		expect(names(findMatches(entries, "FOX"))).toEqual(["Fox Hollow", "Bay Fox Path"]);
	});
	it("still finds a trail by an earlier name", () => {
		expect(names(findMatches(entries, "columb"))).toEqual(["Bay Fox Path"]);
	});
	it("finds nothing for a name that isn't there", () => {
		expect(findMatches(entries, "zzz")).toEqual([]);
	});
	it("frames a line's whole extent", () => {
		expect(boundsOf([[1, 5], [3, 2], [2, 9]])).toEqual([1, 2, 3, 9]);
	});
});
