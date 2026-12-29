/**
 * The rules for work on the property, in one place: who may do what, and what a change does to a task. The Worker applies them
 * to the database (tasks.ts); the page applies them to its own copy so a change shows at once (client/tasks.ts); and the
 * browser checks' stand-in Worker answers with them (scripts/hosted-map/stand-in.cjs). `test/task-rules.test.ts` runs the same
 * changes through the real Worker and through `applyTaskChange` and expects the same tasks and check-offs from both.
 *
 * Plain TypeScript with no imports, so the Worker, the page and Node can all load it.
 */

export type Role = "assigner" | "worker" | "guest";
export type TaskStatus = "open" | "done" | "reported" | "dismissed";
export type ChangeStatus = "applied" | "unchanged" | "forbidden" | "missing";

/** A task as `/api/tasks` lists it. */
export interface Task {
	id: string;
	title: string;
	detail: string;
	kind: "once" | "routine";
	every_days: number | null;
	/** A calendar day with no time, or null for any time. */
	due_on: string | null;
	assignee: string | null;
	status: TaskStatus;
	place_kind: "zone" | "trail" | "point" | null;
	/** The trail's ID or the zone's name. */
	place_id: string | null;
	place_name: string | null;
	latitude: number | null;
	longitude: number | null;
	photo_hash: string | null;
	created_at: number;
	created_by: string;
	updated_at: number;
	updated_by: string;
	deleted: boolean;
	seq: number;
}

/** One time a task was done, as `/api/tasks` lists it. `was_due_on` is the due date it had, which taking it back restores. */
export interface CheckOff {
	id: string;
	task_id: string;
	done_at: number;
	done_on: string;
	done_by: string;
	note: string;
	photo_hash: string | null;
	was_due_on: string | null;
	undone: boolean;
	seq: number;
}

export type PlaceFields = Pick<Task, "place_kind" | "place_id" | "place_name" | "latitude" | "longitude">;
export type SaveChange = { op: "save" } & Pick<Task, "id" | "title" | "detail" | "kind" | "every_days" | "due_on" | "assignee" | "photo_hash"> & PlaceFields;
export type ReportChange = { op: "report" } & Pick<Task, "id" | "title" | "detail" | "photo_hash"> & PlaceFields;
export type CompleteChange = { op: "complete"; id: string; task_id: string; done_at: number; done_on: string; note: string; photo_hash: string | null };
export type TaskChange = SaveChange | ReportChange | CompleteChange | { op: "save" | "report"; id: string; deleted: true } | { op: "undo" | "dismiss" | "reopen"; id: string };

export function addDays(day: string, days: number): string {
	return new Date(Date.parse(`${day}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);
}

/** Someone who assigns work sees all of it; a worker sees what's theirs to do and what they reported, and may check those off. */
export const canSee = (task: Pick<Task, "assignee" | "created_by">, email: string, role: Role) =>
	role === "assigner" || (role === "worker" && (task.assignee === email || task.created_by === email));

/** Adding, editing, deleting, dismissing and reopening are for someone who assigns work. */
export const assigns = (role: Role) => role === "assigner";

/** A check-off can be taken back by whoever made it, or by someone who assigns work. */
export const mayUndo = (done: Pick<CheckOff, "done_by">, email: string, role: Role) => role === "assigner" || (role === "worker" && done.done_by === email);

/**
 * Why a report can't be filed or changed, or null if it can. IDs come from phones, so one can't be used to change someone else's
 * record, or a report that's already been handled.
 */
export function reportBlocked(current: Pick<Task, "created_by" | "status"> | null, email: string, role: Role): ChangeStatus | null {
	if (role === "guest") return "forbidden";
	if (current && current.created_by !== email) return "forbidden";
	if (current && current.status !== "reported") return "unchanged";
	return null;
}

/** A report someone accepted becomes ordinary work. Saving a finished task doesn't reopen it. */
export const savedStatus = (current: Pick<Task, "status"> | null): TaskStatus => (current?.status === "done" ? "done" : "open");

/** What checking a task off changes: a routine's next due date counts from the day it was done; a one-off is finished, unless it was dismissed. */
export function afterCheckOff(task: Pick<Task, "kind" | "every_days" | "status">, doneOn: string): { due_on: string } | { status: "done" } | null {
	if (task.kind === "routine" && task.every_days !== null) return { due_on: addDays(doneOn, task.every_days) };
	return task.status === "dismissed" ? null : { status: "done" };
}

/** What taking a check-off back changes: a routine's due date goes back; a one-off opens again only if nothing else still counts as doing it. */
export function afterUndo(task: Pick<Task, "kind" | "status">, wasDueOn: string | null, otherStands: boolean): { due_on: string | null } | { status: "open" } | null {
	if (task.kind === "routine") return { due_on: wasDueOn };
	return task.status === "done" && !otherStands ? { status: "open" } : null;
}

/** Dismiss turns down a report. Reopen puts a finished or dismissed task back on the list. Null if it doesn't apply. */
export function statusAfter(op: "dismiss" | "reopen", status: TaskStatus): TaskStatus | null {
	if (op === "dismiss") return status === "reported" ? "dismissed" : null;
	return status === "done" || status === "dismissed" ? "open" : null;
}

/** Tasks and check-offs kept in memory, by ID: the page's copy, or the stand-in Worker's. */
export interface TaskStore {
	tasks: Map<string, Task>;
	checkOffs: Map<string, CheckOff>;
	/** The role of someone a task would be given to. */
	roleOf: (email: string) => Role;
}

/**
 * Applies one change as the Worker does, to records kept in memory, and says what the Worker would answer. Records are replaced,
 * never changed in place, so a copy taken before can put them back. `seq` numbers each record it writes.
 */
export function applyTaskChange(store: TaskStore, change: TaskChange, email: string, role: Role, now: number, seq: () => number): ChangeStatus {
	if (role === "guest") return "forbidden";
	const { tasks, checkOffs } = store;
	const stamp = (at = now) => ({ updated_at: at, updated_by: email, seq: seq() });
	const deleting = "deleted" in change && change.deleted === true;
	switch (change.op) {
		case "save": case "report": {
			const current = tasks.get(change.id) ?? null;
			if (change.op === "save" && !assigns(role)) return "forbidden";
			if (change.op === "report") {
				const blocked = reportBlocked(current, email, role);
				if (blocked) return blocked;
			}
			if (deleting) {
				if (!current || current.deleted) return current ? "unchanged" : "missing";
				tasks.set(current.id, { ...current, deleted: true, ...stamp() });
				return "applied";
			}
			const fields = change as SaveChange | ReportChange;
			const place = { place_kind: fields.place_kind ?? null, place_id: fields.place_id ?? null, place_name: fields.place_name ?? null, latitude: fields.latitude ?? null, longitude: fields.longitude ?? null };
			const made = { created_at: current?.created_at ?? now, created_by: current?.created_by ?? email };
			if (fields.op === "save") {
				const assignee = fields.assignee?.toLowerCase() ?? null;
				if (assignee && store.roleOf(assignee) === "guest") return "forbidden";
				tasks.set(fields.id, {
					id: fields.id, title: fields.title, detail: fields.detail ?? "", kind: fields.kind, every_days: fields.kind === "routine" ? fields.every_days : null,
					due_on: fields.due_on ?? null, assignee, status: savedStatus(current), ...place, photo_hash: fields.photo_hash ?? null, ...made, deleted: false, ...stamp(),
				});
			} else {
				// A report withdrawn and sent again stays withdrawn, as in the Worker.
				tasks.set(fields.id, {
					id: fields.id, title: fields.title, detail: fields.detail ?? "", kind: "once", every_days: null, due_on: null, assignee: null, status: "reported",
					...place, photo_hash: fields.photo_hash ?? null, ...made, deleted: current?.deleted ?? false, ...stamp(),
				});
			}
			return "applied";
		}
		case "complete": {
			const task = tasks.get(change.task_id);
			if (!task) return "missing";
			// Work that was done stays recorded even if the task was deleted or handed to someone else while the phone was offline.
			if (!canSee(task, email, role)) return "forbidden";
			const existing = checkOffs.get(change.id);
			if (existing) return existing.done_by === email ? "unchanged" : "forbidden";
			checkOffs.set(change.id, {
				id: change.id, task_id: task.id, done_at: change.done_at, done_on: change.done_on, done_by: email, note: change.note ?? "", photo_hash: change.photo_hash ?? null,
				was_due_on: task.due_on, undone: false, seq: seq(),
			});
			const effect = afterCheckOff(task, change.done_on);
			if (effect) tasks.set(task.id, { ...task, ...effect, ...stamp(change.done_at) });
			return "applied";
		}
		case "undo": {
			const done = checkOffs.get(change.id);
			if (!done) return "missing";
			if (!mayUndo(done, email, role)) return "forbidden";
			if (done.undone) return "unchanged";
			checkOffs.set(done.id, { ...done, undone: true, seq: seq() });
			const task = tasks.get(done.task_id);
			const others = [...checkOffs.values()].some((item) => item.task_id === done.task_id && item.id !== done.id && !item.undone);
			const effect = task ? afterUndo(task, done.was_due_on, others) : null;
			if (task && effect) tasks.set(task.id, { ...task, ...effect, ...stamp() });
			return "applied";
		}
		case "dismiss": case "reopen": {
			if (!assigns(role)) return "forbidden";
			const task = tasks.get(change.id);
			if (!task) return "missing";
			const next = statusAfter(change.op, task.status);
			if (!next) return "unchanged";
			tasks.set(task.id, { ...task, status: next, ...stamp() });
			return "applied";
		}
	}
}
