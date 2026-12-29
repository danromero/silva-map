import { describe, expect, it } from "vitest";
import type { Route } from "../src/client/api.ts";
import { routesChanged } from "../src/client/route-changes.ts";

const route = (name: string, ids: string[], deleted = false): Route => ({
	id: name, name, map_revision: "v0054", created_at: 1, updated_at: 1, deleted, version: 1,
	segments: ids.map((feature_id) => ({ feature_id, name: feature_id, traversals: 1, length_m: 10, geometry: { type: "LineString", coordinates: [] } })),
});

describe("the warning a trail edit gives about saved routes", () => {
	it("says nothing when no saved route uses the trails", () => {
		expect(routesChanged([route("Loop", ["a"])], ["b", "c"])).toBe("");
	});
	it("names the one route that uses any of them", () => {
		expect(routesChanged([route("Loop", ["a", "x"]), route("Other", ["y"])], ["b", "x"])).toBe(" This changes the saved route “Loop”.");
	});
	it("names several, and counts the rest past three", () => {
		const routes = ["A", "B", "C", "D", "E"].map((name) => route(name, ["t"]));
		expect(routesChanged(routes.slice(0, 2), ["t"])).toBe(" This changes the saved routes “A”, “B”.");
		expect(routesChanged(routes, ["t"])).toBe(" This changes the saved routes “A”, “B”, “C” and 2 more.");
	});
	it("leaves out a deleted route", () => {
		expect(routesChanged([route("Gone", ["a"], true)], ["a"])).toBe("");
	});
});
