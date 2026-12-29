import { beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const DAN = OWNER;
const ROBIN = "robin@example.com";
const LOGAN = "logan@example.com";
const OTHER = "helper@example.com";
const GUEST = "friend@example.com";
const T1 = "00000000-0000-4000-8000-abcdef003301";
const T2 = "00000000-0000-4000-8000-abcdef003302";
const C1 = "00000000-0000-4000-8000-abcdef003311";
const C2 = "00000000-0000-4000-8000-abcdef003312";
const PHOTO = new Uint8Array([0xff, 0xd8, 0xff, 1, 2, 3]);
let env: ReturnType<typeof testEnv>;

const call = (who: string, path: string, init: RequestInit = {}) => handle(new Request(ORIGIN + path, init), env, { email: who, person: false });

async function send(who: string, ...changes: unknown[]) {
	const body = JSON.stringify({ changes });
	return call(who, "/api/tasks", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } });
}
async function push(who: string, ...changes: unknown[]) {
	const response = await send(who, ...changes);
	expect(response.status).toBe(200);
	return (await response.json<{ results: { id: string; status: string }[] }>()).results.map((r) => r.status);
}
type Pulled = { role: string; people: { email: string; name: string; role: string }[]; tasks: Record<string, any>[]; completions: Record<string, any>[]; cursor: number; more: boolean };
const pull = async (who: string, since = 0) => (await call(who, `/api/tasks?since=${since}`)).json<Pulled>();
const task = (fields: Record<string, unknown> = {}) => ({ op: "save", id: T1, title: "Clear the downed birch", detail: "", kind: "once", assignee: LOGAN, due_on: "2026-11-10", ...fields });
const done = (fields: Record<string, unknown> = {}) => ({ op: "complete", id: C1, task_id: T1, done_at: 1_800_000_000_000, done_on: "2026-11-10", note: "", ...fields });

async function sha256(bytes: Uint8Array) {
	return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");
}
const upload = async (who: string) => call(who, `/api/files/${await sha256(PHOTO)}`, { method: "PUT", body: PHOTO, headers: { "content-type": "image/jpeg", "content-length": String(PHOTO.length), origin: ORIGIN } });

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	for (const [email, role, name] of [[ROBIN, "assigner", "Robin"], [LOGAN, "worker", "Logan"], [OTHER, "worker", null], [GUEST, "guest", null]]) {
		await env.DB.prepare("INSERT INTO allowed_emails (email, added_at, role, name) VALUES (?, 0, ?, ?)").bind(email, role, name).run();
	}
});

describe("roles", () => {
	it("tells each person their role", async () => {
		for (const [who, role] of [[DAN, "assigner"], [ROBIN, "assigner"], [LOGAN, "worker"], [GUEST, "guest"]]) {
			expect((await (await call(who, "/api/me")).json<{ role: string }>()).role).toBe(role);
		}
	});

	it("gives a guest nothing and takes nothing from them", async () => {
		await push(DAN, task());
		const seen = await pull(GUEST);
		expect([seen.role, seen.tasks, seen.completions, seen.people]).toEqual(["guest", [], [], []]);
		expect((await send(GUEST, task({ id: T2 }))).status).toBe(403);
		expect((await send(GUEST, done())).status).toBe(403);
	});

	it("lists the people who can be given work, by name", async () => {
		const people = (await pull(DAN)).people;
		expect(people.map((p) => p.name)).toEqual(["Dan", "helper", "Logan", "Robin"]);
		expect(people.find((p) => p.email === GUEST)).toBeUndefined();
	});

	it("still answers before the roles exist in the database", async () => {
		await env.DB.prepare("ALTER TABLE allowed_emails DROP COLUMN role").run();
		expect(await (await call(DAN, "/api/me")).json()).toEqual({ email: DAN, role: "guest" });
	});
});

describe("assigning work", () => {
	it("lets either assigner create a task the worker then sees", async () => {
		expect(await push(ROBIN, task({ title: "Rake the front beds", place_name: "House" }))).toEqual(["applied"]);
		const mine = (await pull(LOGAN)).tasks;
		expect(mine).toHaveLength(1);
		expect(mine[0]).toMatchObject({ title: "Rake the front beds", status: "open", assignee: LOGAN, created_by: ROBIN, place_name: "House", deleted: false });
		expect((await pull(DAN)).tasks).toHaveLength(1);
	});

	it("won't let a worker create or edit tasks", async () => {
		await push(DAN, task());
		expect(await push(LOGAN, task({ title: "Take the day off" }))).toEqual(["forbidden"]);
		expect((await pull(DAN)).tasks[0].title).toBe("Clear the downed birch");
	});

	it("won't assign work to a guest or a stranger", async () => {
		expect(await push(DAN, task({ assignee: GUEST }))).toEqual(["forbidden"]);
		expect(await push(DAN, task({ assignee: "nobody@example.com" }))).toEqual(["forbidden"]);
	});

	it("hides one worker's tasks from another, and takes a reassigned task off the first worker's phone", async () => {
		await push(DAN, task());
		expect((await pull(OTHER)).tasks).toEqual([expect.objectContaining({ id: T1, gone: true })]);
		const before = await pull(LOGAN);
		await push(DAN, task({ assignee: OTHER }));
		const after = await pull(LOGAN, before.cursor);
		expect(after.tasks).toEqual([expect.objectContaining({ id: T1, gone: true })]);
		expect(Object.keys(after.tasks[0]).sort()).toEqual(["gone", "id", "seq"]);
		expect((await pull(OTHER)).tasks.at(-1)).toMatchObject({ id: T1, title: "Clear the downed birch" });
	});

	it("deletes a task everywhere", async () => {
		await push(DAN, task());
		expect(await push(ROBIN, { op: "save", id: T1, deleted: true })).toEqual(["applied"]);
		expect((await pull(LOGAN)).tasks[0]).toMatchObject({ id: T1, deleted: true });
	});

	it("refuses malformed work", async () => {
		for (const bad of [task({ title: "" }), task({ kind: "weekly" }), task({ kind: "routine" }), task({ kind: "routine", every_days: 0 }), task({ due_on: "tomorrow" }),
			task({ id: "nope" }), task({ latitude: 36.68 }), task({ place_kind: "moon" }), { op: "explode", id: T1 }, done({ done_on: "11/10" })]) {
			expect((await send(DAN, bad)).status, JSON.stringify(bad)).toBe(400);
		}
	});
});

describe("checking work off", () => {
	it("finishes a one-off task, and sending the same check-off again changes nothing", async () => {
		await push(DAN, task());
		expect(await push(LOGAN, done({ note: "Bucked and stacked" }))).toEqual(["applied"]);
		expect(await push(LOGAN, done({ note: "Bucked and stacked" }))).toEqual(["unchanged"]);
		const seen = await pull(DAN);
		expect(seen.tasks[0]).toMatchObject({ status: "done" });
		expect(seen.completions).toEqual([expect.objectContaining({ id: C1, task_id: T1, done_by: LOGAN, note: "Bucked and stacked", undone: false })]);
	});

	it("moves a routine task's due date on from the day it was done, and leaves it open", async () => {
		await push(DAN, task({ kind: "routine", every_days: 14, due_on: "2026-11-10" }));
		await push(LOGAN, done({ done_on: "2026-11-12" }));
		expect((await pull(LOGAN)).tasks[0]).toMatchObject({ status: "open", due_on: "2026-11-26", kind: "routine", every_days: 14 });
		await push(LOGAN, done({ id: C2, done_on: "2026-12-30" }));
		expect((await pull(LOGAN)).tasks[0].due_on).toBe("2027-01-13");
		expect((await pull(DAN)).completions).toHaveLength(2);
	});

	it("lets the worker take a check-off back", async () => {
		await push(DAN, task(), task({ id: T2, kind: "routine", every_days: 7, due_on: "2026-11-10" }));
		await push(LOGAN, done(), done({ id: C2, task_id: T2 }));
		expect(await push(LOGAN, { op: "undo", id: C1 }, { op: "undo", id: C2 })).toEqual(["applied", "applied"]);
		expect(await push(LOGAN, { op: "undo", id: C1 })).toEqual(["unchanged"]);
		const seen = await pull(DAN);
		expect(seen.tasks.find((t) => t.id === T1)).toMatchObject({ status: "open" });
		expect(seen.tasks.find((t) => t.id === T2)).toMatchObject({ status: "open", due_on: "2026-11-10" });
		expect(seen.completions.every((c) => c.undone)).toBe(true);
	});

	it("only lets the assigned worker, or someone who assigns, check a task off", async () => {
		await push(DAN, task());
		expect(await push(OTHER, done())).toEqual(["forbidden"]);
		expect(await push(ROBIN, done())).toEqual(["applied"]);
		expect(await push(LOGAN, { op: "undo", id: C1 })).toEqual(["forbidden"]);
	});

	it("keeps work that was done offline even if the task was deleted or reassigned meanwhile", async () => {
		await push(DAN, task(), task({ id: T2 }));
		await push(DAN, { op: "save", id: T1, deleted: true });
		expect(await push(LOGAN, done())).toEqual(["applied"]);
		expect((await pull(DAN)).completions).toHaveLength(1);
		expect(await push(LOGAN, done({ id: C2, task_id: "00000000-0000-4000-8000-abcdef003399" }))).toEqual(["missing"]);
	});

	it("lets an assigner put a finished task back on the list", async () => {
		await push(DAN, task());
		await push(LOGAN, done());
		expect(await push(DAN, { op: "reopen", id: T1 })).toEqual(["applied"]);
		expect((await pull(LOGAN)).tasks[0].status).toBe("open");
		expect(await push(LOGAN, { op: "reopen", id: T1 })).toEqual(["forbidden"]);
	});

	it("doesn't reopen a finished task when its details are edited", async () => {
		await push(DAN, task());
		await push(LOGAN, done());
		await push(DAN, task({ detail: "Thanks" }));
		expect((await pull(DAN)).tasks[0]).toMatchObject({ status: "done", detail: "Thanks" });
	});
});

describe("reports from the worker", () => {
	const found = (fields: Record<string, unknown> = {}) => ({ op: "report", id: T1, title: "Tree down across Bison Way", latitude: 36.756, longitude: -92.142, ...fields });

	it("shows a report to both assigners and to its reporter, and to no other worker", async () => {
		expect(await push(LOGAN, found())).toEqual(["applied"]);
		for (const who of [DAN, ROBIN, LOGAN]) expect((await pull(who)).tasks[0]).toMatchObject({ status: "reported", created_by: LOGAN, assignee: null, latitude: 36.756 });
		expect((await pull(OTHER)).tasks[0]).toMatchObject({ gone: true });
	});

	it("becomes ordinary work when an assigner accepts it, and stays its reporter's", async () => {
		await push(LOGAN, found());
		await push(DAN, task({ title: "Clear the tree on Bison Way", assignee: LOGAN, latitude: 36.756, longitude: -92.142 }));
		expect((await pull(LOGAN)).tasks[0]).toMatchObject({ status: "open", created_by: LOGAN, assignee: LOGAN, title: "Clear the tree on Bison Way" });
		expect(await push(LOGAN, found({ title: "Never mind" }))).toEqual(["unchanged"]);
	});

	it("can be dismissed, and the reporter sees that", async () => {
		await push(LOGAN, found());
		expect(await push(LOGAN, { op: "dismiss", id: T1 })).toEqual(["forbidden"]);
		expect(await push(ROBIN, { op: "dismiss", id: T1 })).toEqual(["applied"]);
		expect((await pull(LOGAN)).tasks[0].status).toBe("dismissed");
	});

	it("lets the reporter fix or withdraw a report until it's handled, and nobody else's", async () => {
		await push(LOGAN, found());
		expect(await push(LOGAN, found({ title: "Two trees down across Bison Way" }))).toEqual(["applied"]);
		expect(await push(OTHER, found({ title: "Mine now" }))).toEqual(["forbidden"]);
		expect(await push(LOGAN, { op: "report", id: T1, deleted: true })).toEqual(["applied"]);
		expect((await pull(DAN)).tasks[0]).toMatchObject({ deleted: true });
	});
});

describe("photos", () => {
	it("shows a check-off's photo to the assigners, wherever it was uploaded from, and to nobody else", async () => {
		const hash = await sha256(PHOTO);
		await push(DAN, task());
		// The record can arrive before its photo, because a phone sends them separately once it has signal.
		expect(await push(LOGAN, done({ photo_hash: hash }))).toEqual(["applied"]);
		expect((await call(DAN, `/api/tasks/files/${hash}`)).status).toBe(404);
		expect((await upload(LOGAN)).status).toBe(204);
		for (const who of [DAN, ROBIN, LOGAN]) {
			const response = await call(who, `/api/tasks/files/${hash}`);
			expect(response.status, who).toBe(200);
			expect(new Uint8Array(await response.arrayBuffer())).toEqual(PHOTO);
		}
		for (const who of [OTHER, GUEST]) expect((await call(who, `/api/tasks/files/${hash}`)).status, who).toBe(404);
	});

	it("keeps a report's photo readable after an assigner edits the task", async () => {
		const hash = await sha256(PHOTO);
		await upload(LOGAN);
		await push(LOGAN, { op: "report", id: T1, title: "Washout", photo_hash: hash });
		await push(DAN, task({ photo_hash: hash }));
		expect((await call(ROBIN, `/api/tasks/files/${hash}`)).status).toBe(200);
	});

	it("doesn't serve a file no task names", async () => {
		await upload(LOGAN);
		expect((await call(DAN, `/api/tasks/files/${await sha256(PHOTO)}`)).status).toBe(404);
	});
});

describe("catching up", () => {
	it("pages through changes in order and reports where it got to", async () => {
		await push(DAN, task(), task({ id: T2, title: "Second" }));
		const first = await pull(LOGAN);
		expect(first.tasks.map((t) => t.id)).toEqual([T1, T2]);
		expect((await pull(LOGAN, first.cursor)).tasks).toEqual([]);
		await push(LOGAN, done());
		const next = await pull(LOGAN, first.cursor);
		expect(next.tasks.map((t) => t.id)).toEqual([T1]);
		expect(next.completions.map((c) => c.id)).toEqual([C1]);
		expect(next.cursor).toBeGreaterThan(first.cursor);
	});

	it("refuses a bad cursor", async () => {
		expect((await call(DAN, "/api/tasks?since=-1")).status).toBe(400);
	});
});
