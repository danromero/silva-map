import { beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { purgeDeletedRoutes } from "../src/routes.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const ID = "00000000-0000-4000-8000-3d4e5f6a7b8c";
const OTHER = "robin@example.com";
let env: ReturnType<typeof testEnv>;
let actor = OWNER;

const segment = (fields: Record<string, unknown> = {}) => ({
	feature_id: "network-0123456789abcdef", name: "Armadillo Path", traversals: 1, length_m: 150.5,
	geometry: { type: "LineString", coordinates: [[-92.144, 36.755], [-92.1435, 36.7555, 210]] }, ...fields,
});

const route = (fields: Record<string, unknown> = {}) => ({
	name: "Brook loop", map_revision: "v0033", base_version: 0,
	segments: [segment(), segment({ feature_id: "network-fedcba9876543210", name: "Possum Path", traversals: 2, length_m: 60.5 })], ...fields,
});

async function call(path: string, init: RequestInit = {}) {
	return handle(new Request(ORIGIN + path, init), env, { email: actor, person: true });
}

async function put(body: unknown, id = ID, headers: Record<string, string> = {}) {
	const text = JSON.stringify(body);
	return call(`/api/routes/${id}`, { method: "PUT", body: text, headers: { "content-type": "application/json", "content-length": String(text.length), origin: ORIGIN, ...headers } });
}

async function list() {
	const response = await call("/api/routes");
	expect(response.status).toBe(200);
	return (await response.json<{ routes: Record<string, unknown>[] }>()).routes;
}

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	actor = OWNER;
});

describe("saving routes", () => {
	it("stores a route and lists it with its trails as saved", async () => {
		const response = await put(route());
		expect(response.status).toBe(200);
		const routes = await list();
		expect(routes).toHaveLength(1);
		expect(routes[0]).toMatchObject({ id: ID, name: "Brook loop", map_revision: "v0033", version: 1, deleted: false });
		const segments = routes[0].segments as { traversals: number; geometry: { coordinates: number[][] } }[];
		expect(segments.map((s) => s.traversals)).toEqual([1, 2]);
		// Only longitude and latitude are kept.
		expect(segments[0].geometry.coordinates[1]).toEqual([-92.1435, 36.7555]);
	});

	it("edits from the current version and refuses one based on an older version", async () => {
		await put(route());
		const edited = await put(route({ name: "Brook and waterfall", base_version: 1 }));
		expect(edited.status).toBe(200);
		expect((await edited.json<{ route: { version: number } }>()).route.version).toBe(2);
		const stale = await put(route({ name: "Lost edit", base_version: 1 }));
		expect(stale.status).toBe(409);
		expect((await stale.json<{ route: { name: string; version: number } }>()).route).toMatchObject({ name: "Brook and waterfall", version: 2 });
		expect((await put(route({ name: "Again" }))).status).toBe(409);
	});

	it("hides a deleted route and restores it", async () => {
		await put(route());
		const deleted = await put(route({ deleted: true, base_version: 1 }));
		const { version } = (await deleted.json<{ route: { version: number } }>()).route;
		expect(await list()).toHaveLength(0);
		expect((await put(route({ base_version: version }))).status).toBe(200);
		expect(await list()).toHaveLength(1);
	});

	it("keeps each person's routes private, even by ID", async () => {
		await put(route());
		actor = OTHER;
		expect(await list()).toHaveLength(0);
		expect((await put(route({ name: "Taken" }))).status).toBe(404);
		expect((await put(route({ name: "Taken", base_version: 1 }))).status).toBe(404);
		expect((await put(route({ deleted: true, base_version: 1 }))).status).toBe(404);
		actor = OWNER;
		expect((await list())[0]).toMatchObject({ name: "Brook loop", version: 1, deleted: false });
	});

	it("refuses malformed routes", async () => {
		const bad = [
			route({ name: "  " }), route({ name: "x".repeat(121) }), route({ map_revision: "latest" }), route({ segments: [] }),
			route({ segments: [segment({ traversals: 3 })] }), route({ segments: [segment(), segment()] }),
			route({ segments: [segment({ feature_id: "../../x" })] }), route({ segments: [segment({ length_m: -1 })] }),
			route({ segments: [segment({ geometry: { type: "Point", coordinates: [0, 0] } })] }),
			route({ segments: [segment({ geometry: { type: "LineString", coordinates: [[0, 0], [0, 91]] } })] }),
			route({ segments: Array.from({ length: 201 }, (_, i) => segment({ feature_id: `trail-${i}` })) }),
			route({ base_version: -1 }), null,
		];
		for (const body of bad) expect((await put(body)).status, JSON.stringify(body)?.slice(0, 80)).toBe(400);
		expect((await put(route(), "not-a-uuid")).status).toBe(400);
		expect((await put(route(), ID, { "content-type": "text/plain" })).status).toBe(415);
		expect((await put(route(), ID, { origin: "https://example.com" })).status).toBe(403);
		expect(await list()).toHaveLength(0);
	});

	it("takes the writes the desktop map sends, from Dan's device token", async () => {
		const asDevice = (id: string, body: unknown) => {
			const text = JSON.stringify(body);
			return handle(new Request(`${ORIGIN}/api/routes/${id}`, { method: "PUT", body: text, headers: { "content-type": "application/json", "content-length": String(text.length) } }), env, { email: OWNER, person: false });
		};
		const sent = await asDevice(ID, { ...route(), deleted: false, segments: [segment({ geometry: { type: "LineString", coordinates: [[-92.144, 36.755], [-92.1435, 36.7555]] } })] });
		expect(sent.status).toBe(200);
		const [listed] = await list();
		expect(listed).toMatchObject({ version: 1, deleted: false, map_revision: "v0033" });
		// A delete is the listed copy sent back.
		const deleted = await asDevice(ID, { name: listed.name, map_revision: listed.map_revision, segments: listed.segments, deleted: true, base_version: listed.version });
		expect(deleted.status).toBe(200);
		expect(await list()).toHaveLength(0);
		// The list doesn't say a route was deleted, so a write to one finds out.
		const late = await asDevice(ID, { ...route(), deleted: false });
		expect(late.status).toBe(409);
		expect(await late.json<{ route: { deleted: boolean } }>()).toMatchObject({ route: { deleted: true } });
	});

	it("purges routes 30 days after they're deleted", async () => {
		await put(route());
		await put(route({ deleted: true, base_version: 1 }));
		await purgeDeletedRoutes(env, Date.now() + 29 * 24 * 60 * 60_000);
		expect(await env.DB.prepare("SELECT COUNT(*) AS n FROM routes").first("n")).toBe(1);
		await purgeDeletedRoutes(env, Date.now() + 31 * 24 * 60 * 60_000);
		expect(await env.DB.prepare("SELECT COUNT(*) AS n FROM routes").first("n")).toBe(0);
	});
});
