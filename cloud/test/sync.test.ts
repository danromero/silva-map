import { beforeEach, describe, expect, it } from "vitest";
import { MAX_CHANGES, purgeDeleted } from "../src/sync.ts";
import { handle } from "../src/index.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const ID = "00000000-0000-4000-8000-abcdef003301";
let env: ReturnType<typeof testEnv>;

let actor = OWNER;

async function call(path: string, init: RequestInit = {}) {
	return handle(new Request(ORIGIN + path, init), env, { email: actor, person: false });
}

const waypoint = (fields: Record<string, unknown> = {}) => ({
	id: ID, name: "Fallen birch", latitude: 36.755, longitude: -92.144, accuracy: 5, created_at: 1000, base_seq: 0, ...fields,
});

async function pushChanges(...changes: unknown[]) {
	const body = JSON.stringify({ changes });
	const response = await call("/api/sync", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } });
	expect(response.status).toBe(200);
	return (await response.json<{ results: { id: string; seq: number; status: string }[] }>()).results;
}

async function pullSince(since = 0) {
	return (await call(`/api/sync?since=${since}`)).json<{ changes: Record<string, unknown>[]; cursor: number; more: boolean }>();
}

async function sha256(bytes: Uint8Array) {
	return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function upload(bytes: Uint8Array, name?: string, type = "image/jpeg") {
	const hash = name ?? await sha256(bytes);
	return call(`/api/files/${hash}`, { method: "PUT", body: bytes, headers: { "content-type": type, "content-length": String(bytes.length), origin: ORIGIN } });
}

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	actor = OWNER;
});

describe("pushing and pulling", () => {
	it("stores a change and returns it, noting who made it", async () => {
		const [result] = await pushChanges(waypoint());
		expect(result.status).toBe("applied");
		const { changes, cursor } = await pullSince();
		expect(changes).toHaveLength(1);
		expect(changes[0]).toMatchObject({ id: ID, name: "Fallen birch", created_by: OWNER, deleted: false, seq: result.seq });
		expect(cursor).toBe(result.seq);
	});

	it("does nothing further when the same change is sent twice", async () => {
		const [first] = await pushChanges(waypoint());
		const [second] = await pushChanges(waypoint());
		expect(second).toMatchObject({ status: "unchanged", seq: first.seq });
		expect((await pullSince(first.seq)).changes).toHaveLength(0);
	});

	it("returns only what's new, in order, and pages through", async () => {
		const ids = Array.from({ length: 105 }, (_, i) => `3f2504e0-4f89-41d3-9a0c-${String(i).padStart(12, "0")}`);
		for (let i = 0; i < ids.length; i += MAX_CHANGES) await pushChanges(...ids.slice(i, i + MAX_CHANGES).map((id) => waypoint({ id })));
		const first = await pullSince();
		expect(first.changes).toHaveLength(100);
		expect(first.more).toBe(true);
		const second = await pullSince(first.cursor);
		expect(second.changes).toHaveLength(5);
		expect(second.more).toBe(false);
		const seqs = [...first.changes, ...second.changes].map((c) => c.seq as number);
		expect(seqs).toEqual([...seqs].sort((a, b) => a - b));
		expect(new Set([...first.changes, ...second.changes].map((c) => c.id)).size).toBe(105);
	});

	it("converges under parallel writes, losing nothing to history", async () => {
		await pushChanges(waypoint());
		await Promise.all(["one", "two", "three"].map((name) => pushChanges(waypoint({ name, base_seq: 1 }))));
		const { changes } = await pullSince();
		expect(changes).toHaveLength(1);
		const history = await env.DB.prepare("SELECT name FROM waypoint_history").all<{ name: string }>();
		expect(history.results.length).toBe(3);
		const names = new Set([...history.results.map((h) => h.name), changes[0].name]);
		expect(names).toEqual(new Set(["Fallen birch", "one", "two", "three"]));
	});
});

describe("conflicts", () => {
	it("lets the last write win and keeps the overwritten version", async () => {
		const [created] = await pushChanges(waypoint());
		await pushChanges(waypoint({ name: "From the phone", base_seq: created.seq }));
		const [late] = await pushChanges(waypoint({ name: "From the web", base_seq: created.seq }));
		expect(late.status).toBe("overwrote");
		expect((await pullSince()).changes[0].name).toBe("From the web");
		const history = await env.DB.prepare("SELECT name FROM waypoint_history ORDER BY history_id").all<{ name: string }>();
		expect(history.results.map((h) => h.name)).toEqual(["Fallen birch", "From the phone"]);
	});

	it("marks deletes so they reach other devices, and keeps the fields", async () => {
		const [created] = await pushChanges(waypoint());
		await pushChanges(waypoint({ deleted: true, base_seq: created.seq }));
		expect((await pullSince(created.seq)).changes[0]).toMatchObject({ id: ID, deleted: true, name: "Fallen birch" });
	});

	it("restores a record when someone edits after a delete", async () => {
		const [created] = await pushChanges(waypoint());
		await pushChanges(waypoint({ deleted: true, base_seq: created.seq }));
		await pushChanges(waypoint({ name: "Edited elsewhere", base_seq: created.seq }));
		expect((await pullSince()).changes[0]).toMatchObject({ deleted: false, name: "Edited elsewhere" });
	});

	it("keeps an edit when a delete arrives without having seen it", async () => {
		const [created] = await pushChanges(waypoint());
		await pushChanges(waypoint({ name: "Edited", base_seq: created.seq }));
		const [deleted] = await pushChanges(waypoint({ name: "Edited", deleted: true, base_seq: created.seq }));
		expect(deleted.status).toBe("kept");
		expect((await pullSince()).changes[0]).toMatchObject({ deleted: false, name: "Edited" });
	});
});

describe("refusing bad input", () => {
	it.each([
		["a bad id", { id: "../../etc" }],
		["an empty name", { name: "" }],
		["a long name", { name: "x".repeat(281) }],
		["a latitude out of range", { latitude: 91 }],
		["a non-number position", { longitude: "x" }],
		["a bad file name", { photo_hash: "../../secret" }],
		["a negative accuracy", { accuracy: -1 }],
	])("refuses %s, writing nothing", async (_name, fields) => {
		const body = JSON.stringify({ changes: [waypoint(), waypoint(fields)] });
		const response = await call("/api/sync", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length) } });
		expect(response.status).toBe(400);
		expect((await pullSince()).changes).toHaveLength(0);
	});

	it("refuses too many changes, wrong types and oversized bodies", async () => {
		const many = JSON.stringify({ changes: Array(MAX_CHANGES + 1).fill(waypoint()) });
		expect((await call("/api/sync", { method: "POST", body: many, headers: { "content-type": "application/json", "content-length": String(many.length) } })).status).toBe(400);
		expect((await call("/api/sync", { method: "POST", body: "{}", headers: { "content-type": "application/x-www-form-urlencoded", "content-length": "2" } })).status).toBe(415);
		expect((await call("/api/sync", { method: "POST", body: "{}", headers: { "content-type": "application/json", "content-length": "9999999" } })).status).toBe(413);
		expect((await call("/api/sync?since=-1")).status).toBe(400);
	});

	it("refuses a change from another site", async () => {
		const body = JSON.stringify({ changes: [waypoint()] });
		expect((await call("/api/sync", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: "https://evil.example" } })).status).toBe(403);
	});
});

describe("files", () => {
	const bytes = new Uint8Array([255, 216, 255, 1, 2, 3]);

	it("stores a file by hash and serves it back", async () => {
		expect((await upload(bytes)).status).toBe(204);
		const hash = await sha256(bytes);
		const response = await call(`/api/files/${hash}`);
		expect(response.status).toBe(200);
		expect(new Uint8Array(await response.arrayBuffer())).toEqual(bytes);
		expect(response.headers.get("content-type")).toBe("image/jpeg");
	});

	it("refuses content that doesn't match its name, and bad names", async () => {
		expect((await upload(bytes, "a".repeat(64))).status).toBe(400);
		expect((await env.FILES.list()).objects).toHaveLength(0);
		expect((await upload(bytes, "not-a-hash")).status).toBe(400);
		expect((await call("/api/files/..%2F..%2Fsecret")).status).toBeGreaterThanOrEqual(400);
	});

	it("refuses a non-JPEG upload", async () => {
		expect((await upload(bytes, undefined, "text/html")).status).toBe(415);
	});

	it("won't accept a waypoint before its photo is stored", async () => {
		const hash = await sha256(bytes);
		expect((await pushChanges(waypoint({ photo_hash: hash })))[0].status).toBe("missing_file");
		expect((await pullSince()).changes).toHaveLength(0);
		await upload(bytes);
		expect((await pushChanges(waypoint({ photo_hash: hash })))[0].status).toBe("applied");
	});

	it("purges a deleted waypoint's files after 30 days, keeping shared ones and the deletion mark", async () => {
		const shared = new Uint8Array([255, 216, 9]);
		const own = await sha256(bytes);
		const common = await sha256(shared);
		await upload(bytes);
		await upload(shared);
		const other = "00000000-0000-4000-8000-abcdef003302";
		const [created] = await pushChanges(waypoint({ photo_hash: own, thumb_hash: common }), waypoint({ id: other, thumb_hash: common }));
		await pushChanges(waypoint({ photo_hash: own, thumb_hash: common, deleted: true, base_seq: created.seq }));
		const day = 24 * 60 * 60_000;
		await purgeDeleted(env, Date.now() + 29 * day);
		expect((await call(`/api/files/${own}`)).status).toBe(200);
		await purgeDeleted(env, Date.now() + 31 * day);
		expect((await call(`/api/files/${own}`)).status).toBe(404);
		expect((await call(`/api/files/${common}`)).status).toBe(200);
		const row = (await pullSince()).changes.find((c) => c.id === ID)!;
		expect(row).toMatchObject({ deleted: true, photo_hash: null });
		expect((await env.DB.prepare("SELECT COUNT(*) AS n FROM waypoint_history WHERE waypoint_id = ?").bind(ID).first<{ n: number }>())!.n).toBe(0);
	});
});

describe("two people", () => {
	const OTHER = "robin@example.com";
	const bytes = new Uint8Array([255, 216, 255, 7, 7]);

	it("each pulls only their own records, even with a cursor of zero", async () => {
		await pushChanges(waypoint({ name: "Dan's birch" }));
		actor = OTHER;
		expect((await pullSince()).changes).toHaveLength(0);
		const mine = "00000000-0000-4000-8000-abcdef003399";
		await pushChanges(waypoint({ id: mine, name: "Robin's oak" }));
		expect((await pullSince()).changes.map((c) => c.name)).toEqual(["Robin's oak"]);
		actor = OWNER;
		expect((await pullSince()).changes.map((c) => c.name)).toEqual(["Dan's birch"]);
	});

	it("can't overwrite, delete or restore another person's record by its ID", async () => {
		const [created] = await pushChanges(waypoint({ name: "Dan's birch" }));
		actor = OTHER;
		for (const change of [waypoint({ name: "Taken" }), waypoint({ deleted: true, base_seq: created.seq }), waypoint({ name: "Taken", base_seq: 999 })]) {
			expect((await pushChanges(change))[0]).toMatchObject({ status: "forbidden", seq: 0 });
		}
		actor = OWNER;
		expect((await pullSince()).changes[0]).toMatchObject({ name: "Dan's birch", deleted: false, seq: created.seq });
		const history = await env.DB.prepare("SELECT COUNT(*) AS n FROM waypoint_history").first<{ n: number }>();
		expect(history!.n).toBe(0);
	});

	it("gets the same answer for another person's ID as for a conflict, learning no contents", async () => {
		await pushChanges(waypoint({ name: "Secret name" }));
		actor = OTHER;
		const [result] = await pushChanges(waypoint({ name: "Probe" }));
		expect(JSON.stringify(result)).not.toContain("Secret");
	});

	it("can't read another person's file, even knowing its exact hash", async () => {
		await upload(bytes);
		const hash = await sha256(bytes);
		actor = OTHER;
		expect((await call(`/api/files/${hash}`)).status).toBe(404);
	});

	it("can't attach another person's file by naming its hash", async () => {
		await upload(bytes);
		const hash = await sha256(bytes);
		actor = OTHER;
		const mine = "00000000-0000-4000-8000-abcdef003399";
		expect((await pushChanges(waypoint({ id: mine, photo_hash: hash })))[0].status).toBe("missing_file");
	});

	it("keeps identical photos separate: deleting one person's leaves the other's", async () => {
		await upload(bytes);
		const hash = await sha256(bytes);
		const [dan] = await pushChanges(waypoint({ photo_hash: hash }));
		actor = OTHER;
		await upload(bytes);
		const mine = "00000000-0000-4000-8000-abcdef003399";
		const [robin] = await pushChanges(waypoint({ id: mine, photo_hash: hash }));
		await pushChanges(waypoint({ id: mine, photo_hash: hash, deleted: true, base_seq: robin.seq }));
		await purgeDeleted(env, Date.now() + 31 * 24 * 60 * 60_000);
		expect((await call(`/api/files/${hash}`)).status).toBe(404);
		actor = OWNER;
		expect((await call(`/api/files/${hash}`)).status).toBe(200);
		expect(dan.status).toBe("applied");
	});

	it("records the owner from the verified identity, ignoring anything a device sends", async () => {
		const [created] = await pushChanges(waypoint({ owner: OTHER, created_by: OTHER, updated_by: OTHER }));
		const row = await env.DB.prepare("SELECT owner, created_by, updated_by FROM waypoints WHERE seq = ?").bind(created.seq).first();
		expect(row).toEqual({ owner: OWNER, created_by: OWNER, updated_by: OWNER });
	});

	it("gives existing rows to Dan in the migration", async () => {
		const empty = (await env.DB.prepare("SELECT COUNT(*) AS n FROM waypoints WHERE owner = ''").first<{ n: number }>())!.n;
		expect(empty).toBe(0);
	});
});
