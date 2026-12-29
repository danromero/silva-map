import { beforeEach, describe, expect, it, vi } from "vitest";
import { handle } from "../src/index.ts";
import { NUDGE_AFTER, NUDGE_UNTIL, STUCK_AFTER, nudgePublisher, startPublisher } from "../src/map-edits.ts";
import { DEPLOY } from "../src/deploy.ts";
import { resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const ID = "00000000-0000-4000-8000-3d4e5f6a7b8c";
const TRAIL = "network-0123456789abcdef";
// The fixture's editor (test/deploy.fixture.json).
const EDITOR = DEPLOY.editors[0];
let env: ReturnType<typeof testEnv>;
let actor = EDITOR;

const call = (path: string, init: RequestInit = {}) => handle(new Request(ORIGIN + path, init), env, { email: actor, person: true });

async function queue(kind: unknown, payload: unknown, id = ID) {
	const body = JSON.stringify({ id, kind, payload });
	return call("/api/map-edits", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length) } });
}

async function list() {
	return (await call("/api/map-edits")).json<{ can_edit: boolean; edits: { id: string; kind: string; status: string }[] }>();
}

const setStatus = (status: string) => env.DB.prepare("UPDATE map_edits SET status = ?").bind(status).run();

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	actor = EDITOR;
});

describe("queued map edits", () => {
	it("queues an edit and lists it", async () => {
		expect((await queue("remove", { feature_ids: [TRAIL] })).status).toBe(200);
		expect(await list()).toMatchObject({ can_edit: true, edits: [{ id: ID, kind: "remove", status: "queued" }] });
	});
	it("gives the editor each edit's payload, so the page can draw it before it's published", async () => {
		const payload = { feature_ids: [TRAIL, "network-2"], name: "Long Loop" };
		const queued = await (await queue("combine", payload)).json<{ edit: { payload: unknown } }>();
		expect(queued.edit.payload).toEqual(payload);
		expect((await list()).edits[0]).toMatchObject({ payload });
	});
	it("accepts every kind of edit", async () => {
		const cases: [string, unknown][] = [
			["labels", { positions: { [TRAIL]: [-92.13, 36.68] } }], ["remove", { feature_ids: [TRAIL] }], ["combine", { feature_ids: [TRAIL, "network-2"] }],
			["combine", { feature_ids: [TRAIL, "network-2"], name: "Long Loop" }], ["split", { feature_id: TRAIL }], ["split_all", {}],
			["cleared", { feature_id: TRAIL }], ["undo", { revision: "v0038" }],
			["parcel_name", { feature_id: "parcel-ridgeway-07-10", name: "Winslow" }], ["parcel_name", { feature_id: "parcel-ridgeway-07-10", name: "" }],
			["cut", { feature_id: TRAIL, cuts: [[-92.13, 36.68]], keep: 1, names: ["Fox Path 2", "Fox Path"] }],
			["cut", { feature_id: TRAIL, cuts: [[-92.13, 36.68], [-92.14, 36.69]], keep: 0, names: ["Fox Path", "Fox Path 2", "Fox Path 3"] }],
		];
		for (const [index, [kind, payload]] of cases.entries()) expect((await queue(kind, payload, `9b2f4c1e-7d3a-4e8b-a1c2-3d4e5f6a7b${String(index).padStart(2, "0")}`)).status).toBe(200);
	});
	it("applies a repeated request only once", async () => {
		await queue("remove", { feature_ids: [TRAIL] });
		await queue("remove", { feature_ids: [TRAIL] });
		expect((await list()).edits).toHaveLength(1);
	});
	it("takes edits only from the map's editor", async () => {
		actor = "robin@example.com";
		expect((await queue("remove", { feature_ids: [TRAIL] })).status).toBe(403);
		expect(await list()).toEqual({ can_edit: false, edits: [] });
	});
	it("refuses a malformed edit", async () => {
		const bad: [unknown, unknown][] = [
			["explode", {}], ["remove", { feature_ids: [] }], ["remove", { feature_ids: ["bad id"] }], ["remove", { feature_ids: [TRAIL, TRAIL] }], ["combine", { feature_ids: [TRAIL] }],
			["combine", { feature_ids: [TRAIL, "network-2"], name: "  " }], ["combine", { feature_ids: [TRAIL, "network-2"], name: "x".repeat(101) }], ["combine", { feature_ids: [TRAIL, "network-2"], name: 7 }],
			["split", {}], ["split", { feature_id: "bad id" }],
			...[
				{ cuts: [], keep: 0, names: ["A"] }, { cuts: [[-92.13, 36.68]], keep: 2, names: ["A", "B"] }, { cuts: [[-92.13, 36.68]], keep: 0.5, names: ["A", "B"] },
				{ cuts: [[-92.13, 36.68]], keep: 0, names: ["A"] }, { cuts: [[-92.13, 36.68]], keep: 0, names: ["A", " "] }, { cuts: [[-92.13]], keep: 0, names: ["A", "B"] },
				{ cuts: [[200, 36.68]], keep: 0, names: ["A", "B"] }, { cuts: Array(21).fill([-92.13, 36.68]), keep: 0, names: Array(22).fill("A") }, { cuts: [[-92.13, 36.68]], names: ["A", "B"] },
			].map((payload): [unknown, unknown] => ["cut", { feature_id: TRAIL, ...payload }]),
			["cut", { feature_id: "bad id", cuts: [[-92.13, 36.68]], keep: 0, names: ["A", "B"] }],
			["labels", { positions: {} }], ["labels", { positions: { [TRAIL]: [200, 0] } }], ["labels", { positions: { [TRAIL]: ["a", 0] } }], ["cleared", {}], ["undo", { revision: "latest" }],
			["parcel_name", { feature_id: "parcel-ridgeway-07-10" }], ["parcel_name", { feature_id: "parcel-ridgeway-07-10", name: 7 }],
			["parcel_name", { feature_id: "parcel-ridgeway-07-10", name: "x".repeat(61) }], ["parcel_name", { feature_id: "bad id", name: "Orrick" }],
		];
		for (const [kind, payload] of bad) expect((await queue(kind, payload)).status).toBe(400);
	});
	it("offers no editing before the table exists", async () => {
		await env.DB.prepare("DROP TABLE map_edits").run();
		expect(await list()).toEqual({ can_edit: false, edits: [] });
	});
	it("retries only a failed edit", async () => {
		await queue("remove", { feature_ids: [TRAIL] });
		expect((await call(`/api/map-edits/${ID}/retry`, { method: "POST" })).status).toBe(404);
		await setStatus("failed");
		expect((await call(`/api/map-edits/${ID}/retry`, { method: "POST" })).status).toBe(204);
		expect((await list()).edits[0].status).toBe("queued");
	});
	it("puts away a finished edit, but not one still waiting", async () => {
		await queue("remove", { feature_ids: [TRAIL] });
		expect((await call(`/api/map-edits/${ID}/dismiss`, { method: "POST" })).status).toBe(404);
		await setStatus("published");
		expect((await call(`/api/map-edits/${ID}/dismiss`, { method: "POST" })).status).toBe(204);
		expect((await list()).edits).toEqual([]);
	});
});

describe("starting the publisher", () => {
	let sent: { url: string; init: RequestInit }[];
	let answer: () => Response;
	let deferred: Promise<unknown>[];
	const send = async (url: RequestInfo | URL, init?: RequestInit) => {
		sent.push({ url: String(url), init: init ?? {} });
		return answer();
	};
	const withToken = () => ({ ...testEnv(), GITHUB_DISPATCH_TOKEN: "stand-in" });
	const queueWith = async (publisherEnv: ReturnType<typeof withToken> | ReturnType<typeof testEnv>, id = ID) => {
		const body = JSON.stringify({ id, kind: "remove", payload: { feature_ids: [TRAIL] } });
		const request = new Request(ORIGIN + "/api/map-edits", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length) } });
		const response = await handle(request, publisherEnv, { email: EDITOR, person: true }, (work) => deferred.push(work));
		await Promise.all(deferred);
		return response;
	};
	const row = (id: string, status: string, updatedAt: number) => env.DB.prepare(
		"INSERT INTO map_edits (id, owner, kind, payload, status, created_at, updated_at) VALUES (?1, ?2, 'remove', '{}', ?3, ?4, ?4)",
	).bind(id, EDITOR, status, updatedAt).run();

	beforeEach(() => {
		sent = [];
		answer = () => new Response(null, { status: 204 });
		deferred = [];
		vi.stubGlobal("fetch", send);
		return () => vi.unstubAllGlobals();
	});

	it("asks GitHub to run the publish workflow on main", async () => {
		expect(await startPublisher(withToken(), send)).toBe(true);
		expect(sent).toHaveLength(1);
		expect(sent[0].url).toBe(`https://api.github.com/repos/${DEPLOY.github_repo}/actions/workflows/map-publisher.yml/dispatches`);
		expect(new Headers(sent[0].init.headers).get("user-agent")).toBe(DEPLOY.user_agent);
		expect(JSON.parse(String(sent[0].init.body))).toEqual({ ref: "main", inputs: { mode: "publish" } });
		expect(new Headers(sent[0].init.headers).get("authorization")).toBe("Bearer stand-in");
	});
	it("starts nothing without the token, as before the move", async () => {
		expect(await startPublisher(testEnv(), send)).toBe(false);
		expect((await queueWith(testEnv())).status).toBe(200);
		expect(sent).toEqual([]);
	});
	it("starts the publisher once when an edit is queued, not again for a repeated request", async () => {
		await queueWith(withToken());
		await queueWith(withToken());
		expect(sent).toHaveLength(1);
	});
	it("still queues the edit when GitHub refuses, and says so in the log", async () => {
		answer = () => new Response("Bad credentials", { status: 401 });
		const logged = vi.spyOn(console, "error").mockImplementation(() => {});
		expect((await queueWith(withToken())).status).toBe(200);
		expect(logged).toHaveBeenCalledWith("Couldn't start the map publisher: GitHub answered 401");
		expect((await list()).edits[0].status).toBe("queued");
	});
	it("starts the publisher when a failed edit is retried", async () => {
		await queue("remove", { feature_ids: [TRAIL] });
		await setStatus("failed");
		const response = await handle(new Request(ORIGIN + `/api/map-edits/${ID}/retry`, { method: "POST" }), withToken(), { email: EDITOR, person: true }, (work) => deferred.push(work));
		await Promise.all(deferred);
		expect(response.status).toBe(204);
		expect(sent).toHaveLength(1);
	});
	it("tries again for an edit still queued after three minutes, but stops after an hour", async () => {
		const now = 10 * NUDGE_UNTIL;
		await row("00000000-0000-4000-8000-000000000001", "queued", now - 60_000);
		expect(await nudgePublisher(withToken(), now, send)).toBe(false);
		await row("00000000-0000-4000-8000-000000000002", "queued", now - NUDGE_UNTIL - 60_000);
		expect(await nudgePublisher(withToken(), now, send)).toBe(false);
		await row("00000000-0000-4000-8000-000000000003", "queued", now - NUDGE_AFTER - 60_000);
		expect(await nudgePublisher(withToken(), now, send)).toBe(true);
		expect(sent).toHaveLength(1);
	});
	it("fails an edit a stopped run left applying", async () => {
		const now = 10 * STUCK_AFTER;
		await row("00000000-0000-4000-8000-000000000004", "applying", now - STUCK_AFTER - 1);
		await row("00000000-0000-4000-8000-000000000005", "applying", now - 60_000);
		await nudgePublisher(testEnv(), now, send);
		const rows = await env.DB.prepare("SELECT id, status, detail FROM map_edits ORDER BY id").all<{ id: string; status: string; detail: string }>();
		expect(rows.results.map((r) => [r.status, r.detail])).toEqual([["failed", "Publishing was interrupted."], ["applying", null]]);
	});
});
