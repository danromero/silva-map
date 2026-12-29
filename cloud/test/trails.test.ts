import { beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { canonical, clientView, documentFrom, type LineString, type TrailDocument } from "../src/trail-document.ts";
import { DEPLOY } from "../src/deploy.ts";
import { resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const line = (...coordinates: number[][]): LineString => ({ type: "LineString", coordinates });

const core = {
	features: [
		{ id: "a", geometry: line([0, 0], [1, 0], [2, 0]), properties: { name: "Marten Path", meadow_connector: true, parts: [{ name: "One" }, { name: "Two" }], previous_name: "Creek trails · 01", merged_old_names: ["Foxglove Path", "Marten Path"] } },
		{ id: "b", geometry: line([2, 0], [3, 1]), properties: { name: "Bison Way", label_pinned: true } },
		{ id: "p", geometry: line([5, 5], [6, 6]), properties: { name: "Stretch 3" } },
		{ id: "parcel", geometry: line([9, 9], [9, 8]), properties: { name: "Not a trail" } },
	],
};
// The package's files: smoothed lines and measured lengths.
const trails = {
	type: "FeatureCollection",
	features: [
		{ type: "Feature", geometry: line([0, 0], [1, 0.1], [2, 0]), properties: { link: true, id: "a", name: "Marten Path", length_m: 120.4, parts: ["One", "Two"], earlier_names: ["Creek trails · 01", "Foxglove Path"] } },
		{ type: "Feature", geometry: line([2, 0], [3, 1]), properties: { link: false, id: "b", name: "Bison Way", length_m: 80 } },
	],
};
const potential = { type: "FeatureCollection", features: [{ type: "Feature", geometry: line([5, 5], [6, 6]), properties: { id: "p", name: "Stretch 3" } }] };
const seed: TrailDocument = documentFrom("v0051", core, trails, potential);

describe("the trails document", () => {
	it("keeps core lines and properties beside the drawn lines", () => {
		const otter = seed.features.find((f) => f.id === "a")!;
		expect(otter.core.coordinates).toEqual([[0, 0], [1, 0], [2, 0]]);
		expect(otter.display.coordinates).toEqual([[0, 0], [1, 0.1], [2, 0]]);
		expect(otter.properties.parts).toEqual([{ name: "One" }, { name: "Two" }]);
		expect(seed.features.map((f) => [f.id, f.kind])).toEqual([["a", "trail"], ["b", "trail"], ["p", "potential"]]);
	});

	it("draws exactly what the package draws", () => {
		const view = clientView(seed);
		expect(canonical(view.trails)).toBe(canonical(trails));
		expect(canonical(view.potential)).toBe(canonical(potential));
	});

	it("refuses a drawn trail missing from core", () => {
		const extra = { ...trails, features: [...trails.features, { type: "Feature", geometry: line([0, 0], [0, 1]), properties: { id: "z", name: "Ghost" } }] };
		expect(() => documentFrom("v0051", core, extra, potential)).toThrow(/z is in the map package/);
	});
});

describe("GET /api/trails", () => {
	let env: ReturnType<typeof testEnv>;
	let seedFetches: string[];
	beforeEach(async () => {
		await resetDatabase();
		seedFetches = [];
		env = { ...testEnv(), ASSETS: { fetch: async (request: Request) => {
			seedFetches.push(new URL(request.url).pathname);
			return Response.json(seed);
		} } as unknown as Fetcher };
	});
	const get = (query = "") => handle(new Request(`${ORIGIN}/api/trails${query}`), env, { email: "someone@example.com", person: true });

	it("serves the shipped revision's trails as version 0 before any are saved", async () => {
		const response = await get();
		expect(response.status).toBe(200);
		const body = await response.json() as { tag: string; version: number; revision: string; live: boolean; trails: unknown; potential: unknown };
		expect(seedFetches).toEqual(["/trails/seed.json"]);
		expect(body).toMatchObject({ tag: "v0051:0", version: 0, revision: "v0051", live: false });
		expect(canonical(body.trails)).toBe(canonical(trails));
		expect(canonical(body.potential)).toBe(canonical(potential));
	});

	it("answers 204 when the page already has that tag", async () => {
		expect((await get("?since=v0051:0")).status).toBe(204);
		expect((await get("?since=v0050:0")).status).toBe(200);
	});
});

describe("POST /api/trails/build", () => {
	const editor = DEPLOY.editors[0];
	const sent: { url: string; body: unknown }[] = [];
	const send = (async (url: string, init: RequestInit) => {
		sent.push({ url, body: JSON.parse(String(init.body)) });
		return new Response(null, { status: 204 });
	}) as unknown as typeof fetch;

	it("starts the nightly build for the editor only", async () => {
		const { buildTrails } = await import("../src/trails.ts");
		const env = { ...testEnv(), GITHUB_DISPATCH_TOKEN: "token" };
		expect((await buildTrails(env, "someone@example.com", send)).status).toBe(403);
		const response = await buildTrails(env, editor, send);
		expect(response.status).toBe(202);
		expect(await response.json()).toEqual({ started: true });
		expect(sent).toEqual([{ url: expect.stringContaining("/actions/workflows/map-publisher.yml/dispatches"), body: { ref: "main", inputs: { mode: "nightly" } } }]);
	});

	it("says so when nothing can be started", async () => {
		const { buildTrails } = await import("../src/trails.ts");
		const response = await buildTrails(testEnv(), editor, send);
		expect(response.status).toBe(503);
	});
});
