import { beforeEach, describe, expect, it } from "vitest";
import { purgeDeletedHikes } from "../src/hikes.ts";
import { handle } from "../src/index.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const ID = "00000000-0000-4000-8000-abcdef003301";
const OTHER_ID = "00000000-0000-4000-8000-abcdef003302";
const TRACK = new Uint8Array([0x1f, 0x8b, 8, 0, 1, 2, 3]);
let env: ReturnType<typeof testEnv>;
let actor = OWNER;
let hash: string;

const call = (path: string, init: RequestInit = {}) => handle(new Request(ORIGIN + path, init), env, { email: actor, person: false });

async function sha256(bytes: Uint8Array) {
	return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

const upload = async (bytes = TRACK, type = "application/gzip") =>
	call(`/api/files/${await sha256(bytes)}`, { method: "PUT", body: bytes, headers: { "content-type": type, "content-length": String(bytes.length), origin: ORIGIN } });

const hike = (fields: Record<string, unknown> = {}) => ({
	id: ID, name: "Hike, Nov 7", activity: "drive", map_revision: "v0033", started_at: 1_000_000, ended_at: 2_000_000, distance_m: 7171.5, active_seconds: 900.25,
	point_count: 1358, segment_count: 8, track_hash: hash, base_seq: 0, ...fields,
});

const post = (changes: unknown[]) => {
	const body = JSON.stringify({ changes });
	return call("/api/hikes", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } });
};

async function push(...changes: unknown[]) {
	const response = await post(changes);
	expect(response.status).toBe(200);
	return (await response.json<{ results: { id: string; seq: number; status: string }[] }>()).results;
}

const pull = async (since = 0) => (await call(`/api/hikes?since=${since}`)).json<{ changes: Record<string, unknown>[]; cursor: number; more: boolean }>();
const history = async () => (await env.DB.prepare("SELECT name FROM hike_history ORDER BY history_id").all<{ name: string }>()).results.map((h) => h.name);

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	actor = OWNER;
	hash = await sha256(TRACK);
});

describe("uploading a finished hike", () => {
	it("won't accept the details before the track is stored", async () => {
		expect((await push(hike()))[0].status).toBe("missing_file");
		expect((await pull()).changes).toHaveLength(0);
		expect((await upload()).status).toBe(204);
		expect((await push(hike()))[0].status).toBe("applied");
	});

	it("lists the details and serves the track as it was stored", async () => {
		await upload();
		const [result] = await push(hike());
		const { changes, cursor } = await pull();
		expect(changes[0]).toMatchObject({
			id: ID, name: "Hike, Nov 7", activity: "drive", map_revision: "v0033", started_at: 1_000_000, ended_at: 2_000_000, distance_m: 7171.5, active_seconds: 900.25,
			point_count: 1358, segment_count: 8, track_hash: hash, created_by: OWNER, deleted: false, seq: result.seq,
		});
		expect(cursor).toBe(result.seq);
		const track = await call(`/api/files/${hash}`);
		expect(track.headers.get("content-type")).toBe("application/gzip");
		expect(new Uint8Array(await track.arrayBuffer())).toEqual(TRACK);
	});

	it("reads a hike with no kind as a hike", async () => {
		await upload();
		const { activity: _dropped, ...older } = hike();
		await push(older);
		expect((await pull()).changes[0].activity).toBe("hike");
	});

	it("keeps a kind from a later version instead of refusing it", async () => {
		await upload();
		expect((await push(hike({ activity: "ski" })))[0].status).toBe("applied");
		expect((await pull()).changes[0].activity).toBe("ski");
	});

	it("does nothing further when the same hike is sent twice", async () => {
		await upload();
		const [first] = await push(hike());
		const [second] = await push(hike());
		expect(second).toMatchObject({ status: "unchanged", seq: first.seq });
		expect((await pull(first.seq)).changes).toHaveLength(0);
	});

	it("takes hikes in its own list, leaving what older phones read alone", async () => {
		await upload();
		await push(hike());
		const waypoints = await (await call("/api/sync?since=0")).json<{ changes: unknown[] }>();
		expect(waypoints.changes).toHaveLength(0);
	});

	it("pages through everything", async () => {
		await upload();
		const ids = Array.from({ length: 105 }, (_, i) => `3f2504e0-4f89-41d3-9a0c-${String(i).padStart(12, "0")}`);
		for (let i = 0; i < ids.length; i += 100) await push(...ids.slice(i, i + 100).map((id) => hike({ id })));
		const first = await pull();
		expect(first.changes).toHaveLength(100);
		expect(first.more).toBe(true);
		const second = await pull(first.cursor);
		expect(second.changes).toHaveLength(5);
		expect(second.more).toBe(false);
		expect(new Set([...first.changes, ...second.changes].map((c) => c.id)).size).toBe(105);
	});
});

describe("tracks are fixed once finished", () => {
	it("keeps the first track and details when a later push differs", async () => {
		await upload();
		const other = new Uint8Array([0x1f, 0x8b, 8, 0, 9]);
		await upload(other);
		const [created] = await push(hike());
		await push(hike({ name: "Renamed", track_hash: await sha256(other), distance_m: 1, point_count: 1, base_seq: created.seq }));
		expect((await pull()).changes[0]).toMatchObject({ name: "Renamed", track_hash: hash, distance_m: 7171.5, point_count: 1358 });
	});
});

describe("renames and kinds", () => {
	it("lets a rename from the web reach a device past its position, keeping the old name", async () => {
		await upload();
		const [created] = await push(hike());
		const [renamed] = await push(hike({ name: "UTV ride", base_seq: created.seq }));
		expect(renamed.status).toBe("applied");
		const { changes } = await pull(created.seq);
		expect(changes).toHaveLength(1);
		expect(changes[0]).toMatchObject({ id: ID, name: "UTV ride", seq: renamed.seq });
		expect(await history()).toEqual(["Hike, Nov 7"]);
	});

	it("changes the kind the same way", async () => {
		await upload();
		const [created] = await push(hike());
		await push(hike({ activity: "walk", base_seq: created.seq }));
		expect((await pull()).changes[0].activity).toBe("walk");
	});

	it("lets the last write win and keeps the overwritten version", async () => {
		await upload();
		const [created] = await push(hike());
		await push(hike({ name: "From the phone", base_seq: created.seq }));
		const [late] = await push(hike({ name: "From the web", base_seq: created.seq }));
		expect(late.status).toBe("overwrote");
		expect((await pull()).changes[0].name).toBe("From the web");
		expect(await history()).toEqual(["Hike, Nov 7", "From the phone"]);
	});

	it("converges under parallel writes, losing nothing to history", async () => {
		await upload();
		const [created] = await push(hike());
		await Promise.all(["one", "two", "three"].map((name) => push(hike({ name, base_seq: created.seq }))));
		const names = new Set([...await history(), (await pull()).changes[0].name]);
		expect(names).toEqual(new Set(["Hike, Nov 7", "one", "two", "three"]));
	});

	it("doesn't let a second phone's first copy undo a rename", async () => {
		await upload();
		const [created] = await push(hike());
		const [renamed] = await push(hike({ name: "UTV ride", base_seq: created.seq }));
		const [second] = await push(hike());
		expect(second).toMatchObject({ status: "exists", seq: renamed.seq });
		expect((await pull()).changes[0].name).toBe("UTV ride");
		expect(await history()).toEqual(["Hike, Nov 7"]);
	});
});

describe("deleting", () => {
	it("marks a delete so it reaches other devices, and keeps the details", async () => {
		await upload();
		const [created] = await push(hike());
		await push(hike({ deleted: true, base_seq: created.seq }));
		expect((await pull(created.seq)).changes[0]).toMatchObject({ id: ID, deleted: true, name: "Hike, Nov 7" });
	});

	it("restores a hike when someone edits after a delete", async () => {
		await upload();
		const [created] = await push(hike());
		const [deleted] = await push(hike({ deleted: true, base_seq: created.seq }));
		await push(hike({ name: "Undone", base_seq: deleted.seq }));
		expect((await pull()).changes[0]).toMatchObject({ deleted: false, name: "Undone" });
	});

	it("keeps an edit when a delete arrives without having seen it", async () => {
		await upload();
		const [created] = await push(hike());
		await push(hike({ name: "Edited", base_seq: created.seq }));
		const [deleted] = await push(hike({ name: "Edited", deleted: true, base_seq: created.seq }));
		expect(deleted.status).toBe("kept");
		expect((await pull()).changes[0]).toMatchObject({ deleted: false, name: "Edited" });
	});

	it("treats a delete of a hike that never arrived as nothing to do", async () => {
		const [result] = await push(hike({ deleted: true, track_hash: null }));
		expect(result).toMatchObject({ status: "unchanged", seq: 0 });
		expect((await pull()).changes).toHaveLength(0);
	});

	it("purges the track after 30 days, keeping the deletion mark", async () => {
		await upload();
		const [created] = await push(hike());
		await push(hike({ name: "Renamed", base_seq: created.seq }));
		const seq = (await pull()).cursor;
		await push(hike({ name: "Renamed", deleted: true, base_seq: seq }));
		const day = 24 * 60 * 60_000;
		await purgeDeletedHikes(env, Date.now() + 29 * day);
		expect((await call(`/api/files/${hash}`)).status).toBe(200);
		await purgeDeletedHikes(env, Date.now() + 31 * day);
		expect((await call(`/api/files/${hash}`)).status).toBe(404);
		expect((await pull()).changes[0]).toMatchObject({ deleted: true, track_hash: null });
		expect(await history()).toEqual([]);
	});

	it("keeps a track another of the person's hikes still uses", async () => {
		await upload();
		const [created] = await push(hike(), hike({ id: OTHER_ID }));
		await push(hike({ deleted: true, base_seq: created.seq }));
		await purgeDeletedHikes(env, Date.now() + 31 * 24 * 60 * 60_000);
		expect((await call(`/api/files/${hash}`)).status).toBe(200);
	});

	it("takes a hike back after its track was purged, once the track is sent again", async () => {
		await upload();
		const [created] = await push(hike());
		const [deleted] = await push(hike({ deleted: true, base_seq: created.seq }));
		await purgeDeletedHikes(env, Date.now() + 31 * 24 * 60 * 60_000);
		expect((await push(hike({ base_seq: deleted.seq })))[0].status).toBe("missing_file");
		await upload();
		expect((await push(hike({ base_seq: deleted.seq })))[0].status).toBe("applied");
		expect((await pull()).changes[0]).toMatchObject({ deleted: false, track_hash: hash });
	});
});

describe("refusing bad input", () => {
	it.each([
		["a bad id", { id: "../../etc" }],
		["an empty name", { name: "" }],
		["a long name", { name: "x".repeat(281) }],
		["a kind that isn't a word", { activity: "<b>" }],
		["no map revision", { map_revision: "" }],
		["an end before the start", { ended_at: 1 }],
		["a negative distance", { distance_m: -1 }],
		["a fractional point count", { point_count: 1.5 }],
		["a bad track name", { track_hash: "../../secret" }],
		["no track on a hike that isn't deleted", { track_hash: null }],
		["a bad position", { base_seq: -1 }],
	])("refuses %s, writing nothing", async (_name, fields) => {
		await upload();
		expect((await post([hike(), hike(fields)])).status).toBe(400);
		expect((await pull()).changes).toHaveLength(0);
	});

	it("refuses too many changes, wrong types, bad cursors and other sites", async () => {
		const many = JSON.stringify({ changes: Array(101).fill(hike()) });
		const json = { "content-type": "application/json" };
		expect((await call("/api/hikes", { method: "POST", body: many, headers: { ...json, "content-length": String(many.length) } })).status).toBe(400);
		expect((await call("/api/hikes", { method: "POST", body: "{}", headers: { "content-type": "text/plain", "content-length": "2" } })).status).toBe(415);
		expect((await call("/api/hikes", { method: "POST", body: "{}", headers: { ...json, "content-length": "9999999" } })).status).toBe(413);
		expect((await call("/api/hikes?since=-1")).status).toBe(400);
		const body = JSON.stringify({ changes: [hike()] });
		expect((await call("/api/hikes", { method: "POST", body, headers: { ...json, "content-length": String(body.length), origin: "https://evil.example" } })).status).toBe(403);
	});

	it("takes only JPEGs and gzip tracks as files", async () => {
		expect((await upload(TRACK, "text/html")).status).toBe(415);
	});
});

describe("two people", () => {
	const OTHER = "robin@example.com";

	it("each lists only their own hikes", async () => {
		await upload();
		await push(hike());
		actor = OTHER;
		expect((await pull()).changes).toHaveLength(0);
	});

	it("can't rename, delete or discover another person's hike by its ID", async () => {
		await upload();
		const [created] = await push(hike({ name: "Dan's walk" }));
		actor = OTHER;
		await upload();
		for (const change of [hike({ name: "Taken" }), hike({ deleted: true, base_seq: created.seq }), hike({ name: "Taken", base_seq: 999 })]) {
			const [result] = await push(change);
			expect(result).toMatchObject({ status: "forbidden", seq: 0 });
			expect(JSON.stringify(result)).not.toContain("Dan's");
		}
		actor = OWNER;
		expect((await pull()).changes[0]).toMatchObject({ name: "Dan's walk", deleted: false, seq: created.seq });
		expect(await history()).toEqual([]);
	});

	it("can't read or attach another person's track by naming its hash", async () => {
		await upload();
		actor = OTHER;
		expect((await call(`/api/files/${hash}`)).status).toBe(404);
		expect((await push(hike({ id: OTHER_ID })))[0].status).toBe("missing_file");
	});

	it("records the owner from the verified identity, ignoring anything a device sends", async () => {
		await upload();
		const [created] = await push(hike({ owner: OTHER, created_by: OTHER, updated_by: OTHER }));
		const row = await env.DB.prepare("SELECT owner, created_by, updated_by FROM hikes WHERE seq = ?").bind(created.seq).first();
		expect(row).toEqual({ owner: OWNER, created_by: OWNER, updated_by: OWNER });
	});
});
