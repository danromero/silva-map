import { describe, expect, it } from "vitest";
import type { CheckOff, Person, Task } from "../src/client/api.ts";
import {
	completeChange, defaultAssignee, dueText, groupTasks, isDue, localDay, placeFields, reportChange, restoreChange, saveChange, taskMeta, whereOf, type TaskFields, type Where,
} from "../src/client/task-list.ts";

const ASSIGNER = "owner@example.com";
const WORKER = "worker@example.com";
const HELPER = "helper@example.com";
const TODAY = "2026-11-09";
const people: Person[] = [{ email: ASSIGNER, name: "Owner", role: "assigner" }, { email: WORKER, name: "Sam", role: "worker" }];
const asAssigner = { email: ASSIGNER, role: "assigner" as const };
const asWorker = { email: WORKER, role: "worker" as const };

let made = 0;
const task = (fields: Partial<Task> = {}): Task => ({
	id: `task-${++made}`, title: "Clear the downed birch", detail: "", kind: "once", every_days: null, due_on: null, assignee: WORKER, status: "open",
	place_kind: null, place_id: null, place_name: null, latitude: null, longitude: null, photo_hash: null,
	created_at: made, created_by: ASSIGNER, updated_at: made, updated_by: ASSIGNER, deleted: false, seq: made, ...fields,
});
const done = (of: Task, fields: Partial<CheckOff> = {}): CheckOff => ({
	id: `done-${++made}`, task_id: of.id, done_at: made, done_on: TODAY, done_by: WORKER, note: "", photo_hash: null, undone: false, seq: made, ...fields,
});
const titles = (items: Task[]) => items.map((item) => item.title);
const fields = (over: Partial<TaskFields> = {}): TaskFields => ({ title: "Mow the orchard", detail: "", kind: "once", everyDays: "", dueOn: "", assignee: WORKER, where: { kind: "none" }, ...over });

describe("the day a task is due", () => {
	it("uses the browser's own calendar day, late at night and early in the morning", () => {
		expect(localDay(new Date(2026, 10, 9, 23, 59))).toBe("2026-11-09");
		expect(localDay(new Date(2026, 10, 10, 0, 1))).toBe("2026-11-10");
		expect(localDay(new Date(2026, 0, 5, 12))).toBe("2026-01-05");
	});
	it("counts open work as due with no date, today, or earlier", () => {
		expect(isDue(task(), TODAY)).toBe(true);
		expect(isDue(task({ due_on: TODAY }), TODAY)).toBe(true);
		expect(isDue(task({ due_on: "2026-10-31" }), TODAY)).toBe(true);
		expect(isDue(task({ due_on: "2026-11-10" }), TODAY)).toBe(false);
		expect(isDue(task({ status: "done" }), TODAY)).toBe(false);
	});
	it("names the days around today and dates the rest", () => {
		expect(dueText(null, TODAY)).toBe("");
		expect(dueText(TODAY, TODAY)).toBe("Today");
		expect(dueText("2026-11-10", TODAY)).toBe("Tomorrow");
		expect(dueText("2026-11-08", TODAY)).toBe("Yesterday");
		expect(dueText("2026-11-20", TODAY, "en-US")).toBe("Nov 20");
		expect(dueText("2027-01-03", TODAY, "en-US")).toBe("Jan 3, 2027");
		expect(dueText("2026-12-01", "2026-11-30")).toBe("Tomorrow");
	});
});

describe("the task list", () => {
	it("puts reports first, then today's work with overdue ahead, then later, then routine work that isn't due", () => {
		const all = [
			task({ title: "Later", due_on: "2026-11-20" }), task({ title: "Sooner", due_on: "2026-11-12" }), task({ title: "Any time" }), task({ title: "Today", due_on: TODAY }),
			task({ title: "Overdue", due_on: "2026-11-01" }), task({ title: "Routine due", kind: "routine", every_days: 7, due_on: "2026-11-08" }),
			task({ title: "Routine waiting", kind: "routine", every_days: 14, due_on: "2026-11-15" }),
			task({ title: "Old report", status: "reported", assignee: null, created_at: 5 }), task({ title: "New report", status: "reported", assignee: null, created_at: 50 }),
			task({ title: "Dismissed", status: "dismissed", assignee: null }), task({ title: "Deleted", deleted: true }),
		];
		const groups = groupTasks(all, [], asAssigner, TODAY);
		expect(titles(groups.reports)).toEqual(["New report", "Old report"]);
		expect(titles(groups.due)).toEqual(["Overdue", "Routine due", "Today", "Any time"]);
		expect(titles(groups.later)).toEqual(["Sooner", "Later"]);
		expect(titles(groups.routine)).toEqual(["Routine waiting"]);
		expect(groups.done).toEqual([]);
	});
	it("lists what was done newest first, and keeps older check-offs back", () => {
		const birch = task({ title: "Birch", status: "done" }), mow = task({ title: "Mow", kind: "routine", every_days: 7, due_on: "2026-11-16" });
		const old = task({ title: "Old", status: "done" });
		const checks = [done(birch, { done_at: 30 }), done(mow, { done_at: 40 }), done(mow, { done_at: 20, done_on: "2026-11-02" }), done(old, { done_at: 10, done_on: "2026-10-01" })];
		const groups = groupTasks([birch, mow, old], checks, asAssigner, TODAY);
		expect(groups.done.map((row) => [row.task.title, row.done.done_at])).toEqual([["Mow", 40], ["Birch", 30], ["Mow", 20]]);
		expect(groups.earlier.map((row) => row.task.title)).toEqual(["Old"]);
		expect(titles(groups.routine)).toEqual(["Mow"]);
	});
	it("leaves out a check-off that was taken back, a reopened task, and a second check-off of one task", () => {
		const reopened = task({ title: "Reopened" }), twice = task({ title: "Twice", status: "done" }), undone = task({ title: "Undone" }), gone = task({ title: "Gone", status: "done", deleted: true });
		const checks = [done(reopened), done(twice, { done_at: 5 }), done(twice, { done_at: 9 }), done(undone, { undone: true }), done(gone)];
		const groups = groupTasks([reopened, twice, undone, gone], checks, asAssigner, TODAY);
		expect(groups.done.map((row) => [row.task.title, row.done.done_at])).toEqual([["Twice", 9]]);
		expect(titles(groups.due)).toEqual(["Reopened", "Undone"]);
	});
	it("shows a worker only what's theirs to do, with their own reports", () => {
		const mine = task({ title: "Mine" }), theirs = task({ title: "Someone else's", assignee: HELPER, created_by: WORKER }), nobody = task({ title: "Unassigned", assignee: null, created_by: WORKER });
		const report = task({ title: "My report", status: "reported", assignee: null, created_by: WORKER });
		const groups = groupTasks([mine, theirs, nobody, report], [], asWorker, TODAY);
		expect(titles(groups.due)).toEqual(["Mine"]);
		expect(titles(groups.reports)).toEqual(["My report"]);
		expect(titles(groupTasks([mine, theirs, nobody, report], [], asAssigner, TODAY).due)).toEqual(["Mine", "Someone else's", "Unassigned"]);
	});
	it("describes a row by who, where, how often and when", () => {
		const mow = task({ kind: "routine", every_days: 14, due_on: "2026-11-10", place_kind: "zone", place_id: "4", place_name: "Zone 4" });
		expect(taskMeta(mow, people, asAssigner, TODAY)).toBe("Sam · Zone 4 · Every 14 days · Tomorrow");
		expect(taskMeta(mow, people, asWorker, TODAY)).toBe("Zone 4 · Every 14 days · Tomorrow");
		expect(taskMeta(task({ assignee: null, latitude: 36.75, longitude: -92.14, place_kind: "point" }), people, asAssigner, TODAY)).toBe("Unassigned · On map");
		expect(taskMeta(task({ assignee: "left@example.com", kind: "routine", every_days: 1 }), people, asAssigner, TODAY)).toBe("left · Every day");
	});
	it("gives new work to the worker when there's only one", () => {
		expect(defaultAssignee(people)).toBe(WORKER);
		expect(defaultAssignee([...people, { email: HELPER, name: "Helper", role: "worker" }])).toBe("");
		expect(defaultAssignee(people.slice(0, 1))).toBe("");
	});
});

describe("what the form sends", () => {
	const ID = "00000000-0000-4000-8000-abcdef003301";
	const nowhere = { place_kind: null, place_id: null, place_name: null, latitude: null, longitude: null };

	it("sends a one-off task with no place", () => {
		expect(saveChange(ID, fields({ title: "  Mow the orchard ", detail: " Both sides. ", dueOn: "2026-11-12", everyDays: "9" }), null)).toEqual({
			op: "save", id: ID, title: "Mow the orchard", detail: "Both sides.", kind: "once", every_days: null, due_on: "2026-11-12", assignee: WORKER, ...nowhere, photo_hash: null,
		});
	});
	it("sends a routine task with its interval, and nobody when it's unassigned", () => {
		expect(saveChange(ID, fields({ kind: "routine", everyDays: "14", assignee: "" }), null)).toMatchObject({ kind: "routine", every_days: 14, due_on: null, assignee: null });
	});
	it("refuses what the server would", () => {
		expect(saveChange(ID, fields({ title: "   " }), null)).toBeNull();
		expect(saveChange(ID, fields({ title: "x".repeat(201) }), null)).toBeNull();
		expect(saveChange(ID, fields({ detail: "x".repeat(2001) }), null)).toBeNull();
		for (const everyDays of ["", "0", "1.5", "731", "soon"]) expect(saveChange(ID, fields({ kind: "routine", everyDays }), null)).toBeNull();
		expect(saveChange(ID, fields({ dueOn: "11/12/2026" }), null)).toBeNull();
		expect(saveChange(ID, fields({ kind: "routine", everyDays: "730" }), null)?.every_days).toBe(730);
	});
	it("keeps the photo a task already has", () => {
		expect(saveChange(ID, fields(), "a".repeat(64))?.photo_hash).toBe("a".repeat(64));
	});
	it("sends each kind of place", () => {
		const places: [Where, object][] = [
			[{ kind: "named", name: " House " }, { ...nowhere, place_name: "House" }],
			[{ kind: "named", name: "  " }, nowhere],
			[{ kind: "trail", id: "network-0123", name: "Armadillo Path", at: [-92.1420004, 36.7560006] }, { place_kind: "trail", place_id: "network-0123", place_name: "Armadillo Path", latitude: 36.756001, longitude: -92.142 }],
			[{ kind: "zone", id: "4", name: "Zone 4", at: null }, { place_kind: "zone", place_id: "4", place_name: "Zone 4", latitude: null, longitude: null }],
			[{ kind: "point", name: null, at: [-92.14, 36.75] }, { place_kind: "point", place_id: null, place_name: null, latitude: 36.75, longitude: -92.14 }],
		];
		for (const [where, sent] of places) expect(placeFields(where)).toEqual(sent);
	});
	it("reads a task's place back as the form holds it", () => {
		const places: Where[] = [
			{ kind: "none" }, { kind: "named", name: "House" }, { kind: "trail", id: "network-0123", name: "Armadillo Path", at: [-92.142, 36.756] },
			{ kind: "zone", id: "4", name: "Zone 4", at: null }, { kind: "point", name: null, at: [-92.14, 36.75] }, { kind: "point", name: "By the gate", at: [-92.14, 36.75] },
		];
		for (const where of places) expect(whereOf(placeFields(where))).toEqual(where);
	});
	it("files a report with only its text and place", () => {
		expect(reportChange(ID, fields({ title: "Culvert blocked", detail: "Leaves.", where: { kind: "point", name: null, at: [-92.14, 36.75] } }))).toEqual({
			op: "report", id: ID, title: "Culvert blocked", detail: "Leaves.", place_kind: "point", place_id: null, place_name: null, latitude: 36.75, longitude: -92.14, photo_hash: null,
		});
		expect(reportChange(ID, fields({ title: "" }))).toBeNull();
	});
	it("checks off with the browser's own day", () => {
		const late = new Date(2026, 10, 9, 23, 30);
		expect(completeChange(ID, "task-1", " Took the saw. ", late)).toEqual({ op: "complete", id: ID, task_id: "task-1", done_at: late.getTime(), done_on: "2026-11-09", note: "Took the saw.", photo_hash: null });
	});
	it("puts a deleted task back as it was", () => {
		const deleted = task({ kind: "routine", every_days: 7, due_on: "2026-11-12", place_name: "House", photo_hash: "b".repeat(64), deleted: true });
		expect(restoreChange(deleted)).toEqual({
			op: "save", id: deleted.id, title: deleted.title, detail: "", kind: "routine", every_days: 7, due_on: "2026-11-12", assignee: WORKER, ...nowhere, place_name: "House", photo_hash: "b".repeat(64),
		});
	});
});
