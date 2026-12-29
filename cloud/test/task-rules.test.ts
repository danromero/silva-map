import { beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { applyTaskChange, type CheckOff, type Role, type Task, type TaskChange } from "../src/task-rules.ts";
import { resetDatabase, testEnv } from "./setup.ts";

/**
 * The page draws a task change before the Worker answers, and the browser checks' stand-in answers for the Worker, both with
 * `applyTaskChange`. These run one set of changes through the real Worker and through it, and expect the same answers and the
 * same tasks and check-offs from both.
 */

const ORIGIN = "https://map.example.com";
const ROBIN = "robin@example.com";
const LOGAN = "logan@example.com";
const OTHER = "helper@example.com";
const GUEST = "friend@example.com";
const ROLES: Record<string, Role> = { [ROBIN]: "assigner", [LOGAN]: "worker", [OTHER]: "worker", [GUEST]: "guest" };
const id = (n: number) => `3f2504e0-4f89-41d3-9a0c-0305e82c${String(n).padStart(4, "0")}`;
const [T1, T2, R1, R2, C1, C2, C3, NOWHERE] = [1, 2, 3, 4, 11, 12, 13, 99].map(id);
const place = { place_kind: null, place_id: null, place_name: null, latitude: null, longitude: null };
const save = (fields: Partial<TaskChange & { op: "save" }>): TaskChange =>
	({ op: "save", id: T1, title: "Clear the downed birch", detail: "", kind: "once", every_days: null, due_on: "2026-11-10", assignee: LOGAN, photo_hash: null, ...place, ...fields } as TaskChange);
const report = (fields: Record<string, unknown> = {}): TaskChange => ({ op: "report", id: R1, title: "Culvert blocked", detail: "", photo_hash: null, ...place, ...fields } as TaskChange);
const complete = (doneId: string, taskId: string, doneOn = "2026-11-12"): TaskChange => ({ op: "complete", id: doneId, task_id: taskId, done_at: 1_800_000_000_000, done_on: doneOn, note: "", photo_hash: null });

/** Every rule, in an order where each change depends on the ones before it. */
const SCRIPT: [who: string, change: TaskChange][] = [
	[ROBIN, save({})],
	[ROBIN, save({ id: T2, title: "Mow the orchard", kind: "routine", every_days: 7 })],
	[LOGAN, save({ id: id(5) })],
	[ROBIN, save({ id: id(6), assignee: GUEST })],
	[LOGAN, complete(C1, T1)],
	[LOGAN, complete(C1, T1)],
	[OTHER, complete(id(14), T1)],
	[LOGAN, complete(C2, T2)],
	[LOGAN, { op: "undo", id: C2 }],
	[LOGAN, complete(id(15), T2, "2026-11-20")],
	[OTHER, { op: "undo", id: C1 }],
	[ROBIN, complete(C3, T1)],
	[LOGAN, { op: "undo", id: C1 }],
	[ROBIN, { op: "undo", id: C3 }],
	[ROBIN, { op: "undo", id: C3 }],
	[ROBIN, save({ title: "Clear the downed birch and the ash" })],
	[ROBIN, { op: "reopen", id: T1 }],
	[LOGAN, report()],
	[OTHER, report({ title: "Not mine" })],
	[LOGAN, report({ detail: "Leaves and a branch." })],
	[ROBIN, { op: "dismiss", id: R1 }],
	[ROBIN, { op: "dismiss", id: R1 }],
	[LOGAN, report({ detail: "Too late" })],
	[ROBIN, { op: "reopen", id: R1 }],
	[LOGAN, complete(id(16), R1)],
	[LOGAN, report({ id: R2, title: "Fence down" })],
	[LOGAN, { op: "report", id: R2, deleted: true }],
	[LOGAN, { op: "report", id: R2, deleted: true }],
	[ROBIN, { op: "save", id: T2, deleted: true }],
	[ROBIN, { op: "save", id: T2, deleted: true }],
	[ROBIN, { op: "save", id: NOWHERE, deleted: true }],
	[LOGAN, complete(id(17), T2)],
	[ROBIN, { op: "undo", id: NOWHERE }],
	[ROBIN, { op: "dismiss", id: NOWHERE }],
	[ROBIN, complete(id(18), NOWHERE)],
];

let env: ReturnType<typeof testEnv>;
const call = (who: string, path: string, init: RequestInit = {}) => handle(new Request(ORIGIN + path, init), env, { email: who, person: false });

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	for (const [email, role] of Object.entries(ROLES)) {
		await env.DB.prepare("INSERT INTO allowed_emails (email, added_at, role, name) VALUES (?, 0, ?, NULL)").bind(email, role).run();
	}
});

/** What both should agree on, leaving out the clocks and sequence numbers each keeps its own way. */
const taskFacts = ({ seq, created_at, updated_at, ...task }: Task) => task;
const doneFacts = ({ seq, ...done }: CheckOff) => done;
const byId = <T extends { id: string }>(items: T[]) => [...items].sort((a, b) => a.id.localeCompare(b.id));

describe("the page's and the stand-in's task rules", () => {
	it("answer and change tasks as the Worker does", async () => {
		const store = { tasks: new Map<string, Task>(), checkOffs: new Map<string, CheckOff>(), roleOf: (email: string) => ROLES[email] ?? "guest" };
		let seq = 0;
		const seen = new Set<string>();
		for (const [step, [who, change]] of SCRIPT.entries()) {
			const body = JSON.stringify({ changes: [change] });
			const response = await call(who, "/api/tasks", { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } });
			const [worker] = (await response.json<{ results: { status: string }[] }>()).results.map((result) => result.status);
			const local = applyTaskChange(store, change, who, ROLES[who], Date.now(), () => ++seq);
			expect(`${step} ${local}`, `${who} ${change.op} ${change.id}`).toBe(`${step} ${worker}`);
			seen.add(worker);
			// After every change, since a later one can bring a wrong record back into line.
			const pulled = await (await call(ROBIN, "/api/tasks?since=0")).json<{ tasks: Task[]; completions: CheckOff[] }>();
			expect(byId([...store.tasks.values()]).map(taskFacts), `tasks after step ${step}`).toEqual(byId(pulled.tasks).map(taskFacts));
			expect(byId([...store.checkOffs.values()]).map(doneFacts), `check-offs after step ${step}`).toEqual(byId(pulled.completions).map(doneFacts));
		}
		expect(seen, "The script reaches every answer").toEqual(new Set(["applied", "unchanged", "forbidden", "missing"]));
	});
});
