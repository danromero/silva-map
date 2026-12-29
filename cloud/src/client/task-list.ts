import { addDays } from "../task-rules.ts";
import type { CheckOff, CompleteChange, Person, PlaceFields, ReportChange, Role, SaveChange, Task } from "./api.ts";

/** What the Tasks panel lists and sends, kept apart from the page so it can be tested. The limits are the server's. */

export const TITLE_LIMIT = 200;
export const DETAIL_LIMIT = 2000;
export const PLACE_LIMIT = 120;
export const MAX_EVERY_DAYS = 730;
/** How far back Done goes before the rest waits behind Earlier. */
export const RECENT_DAYS = 14;

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The calendar day where the browser is, which is how a due date is meant. */
export function localDay(date: Date): string {
	const two = (n: number) => String(n).padStart(2, "0");
	return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}

export { addDays };

/** Open work with no date, or due today or earlier, is on today's list. */
export const isDue = (task: Task, today: string) => task.status === "open" && (task.due_on === null || task.due_on <= today);

export function dueText(due: string | null, today: string, locale?: string): string {
	if (!due) return "";
	if (due === today) return "Today";
	if (due === addDays(today, 1)) return "Tomorrow";
	if (due === addDays(today, -1)) return "Yesterday";
	const year = due.slice(0, 4) === today.slice(0, 4) ? {} : { year: "numeric" as const };
	return new Date(`${due}T12:00:00`).toLocaleDateString(locale, { month: "short", day: "numeric", ...year });
}

export interface Viewer { email: string; role: Role }
export interface DoneRow { task: Task; done: CheckOff }
export interface TaskGroups { reports: Task[]; due: Task[]; later: Task[]; routine: Task[]; done: DoneRow[]; earlier: DoneRow[] }

/**
 * The panel's sections. Reports are those still waiting. Due is today's list, overdue first. Routine holds routine work that
 * isn't due yet. Done is each check-off that still stands, newest first: a one-off task once, a routine task each time.
 */
export function groupTasks(tasks: Iterable<Task>, checkOffs: Iterable<CheckOff>, viewer: Viewer, today: string): TaskGroups {
	const live = [...tasks].filter((task) => !task.deleted);
	const byId = new Map(live.map((task) => [task.id, task]));
	// A worker also sees a report of theirs that became someone else's task. That isn't theirs to do.
	const open = live.filter((task) => task.status === "open" && (viewer.role === "assigner" || task.assignee === viewer.email));
	const byDue = (a: Task, b: Task) => (a.due_on ?? "9999").localeCompare(b.due_on ?? "9999") || a.created_at - b.created_at;
	const waiting = open.filter((task) => !isDue(task, today));
	const rows: DoneRow[] = [];
	const counted = new Set<string>();
	for (const done of [...checkOffs].filter((item) => !item.undone).sort((a, b) => b.done_at - a.done_at)) {
		const task = byId.get(done.task_id);
		if (!task || task.status === "reported" || task.status === "dismissed") continue;
		if (task.kind === "once" || task.status === "done") {
			// Reopened work is back on the list, and two phones checking one task off still finished it once.
			if (task.status !== "done" || counted.has(task.id)) continue;
			counted.add(task.id);
		}
		rows.push({ task, done });
	}
	const cutoff = addDays(today, -RECENT_DAYS);
	return {
		reports: live.filter((task) => task.status === "reported").sort((a, b) => b.created_at - a.created_at),
		due: open.filter((task) => isDue(task, today)).sort(byDue),
		later: waiting.filter((task) => task.kind === "once").sort(byDue),
		routine: waiting.filter((task) => task.kind === "routine").sort(byDue),
		done: rows.filter((row) => row.done.done_on >= cutoff),
		earlier: rows.filter((row) => row.done.done_on < cutoff),
	};
}

/** Where a task is, as the form holds it. `at` is longitude then latitude. */
export type Where =
	| { kind: "none" }
	| { kind: "named"; name: string }
	| { kind: "trail" | "zone"; id: string; name: string; at: [number, number] | null }
	| { kind: "point"; name: string | null; at: [number, number] };

const rounded = (value: number) => Math.round(value * 1e6) / 1e6;

export function placeFields(where: Where): PlaceFields {
	const nowhere = { place_kind: null, place_id: null, place_name: null, latitude: null, longitude: null };
	if (where.kind === "none") return nowhere;
	if (where.kind === "named") return { ...nowhere, place_name: where.name.trim().slice(0, PLACE_LIMIT) || null };
	const spot = where.at ? { latitude: rounded(where.at[1]), longitude: rounded(where.at[0]) } : { latitude: null, longitude: null };
	if (where.kind === "point") return { place_kind: "point", place_id: null, place_name: where.name || null, ...spot };
	return { place_kind: where.kind, place_id: where.id, place_name: where.name.slice(0, PLACE_LIMIT), ...spot };
}

export function whereOf(task: PlaceFields): Where {
	const at: [number, number] | null = task.latitude !== null && task.longitude !== null ? [task.longitude, task.latitude] : null;
	if ((task.place_kind === "trail" || task.place_kind === "zone") && task.place_id) return { kind: task.place_kind, id: task.place_id, name: task.place_name ?? task.place_id, at };
	if (at) return { kind: "point", name: task.place_name, at };
	return task.place_name ? { kind: "named", name: task.place_name } : { kind: "none" };
}

/** A place's name as written, or a word for a bare spot. */
export const placeText = (task: PlaceFields) => task.place_name ?? (task.latitude === null ? "" : "On map");

export interface TaskFields { title: string; detail: string; kind: "once" | "routine"; everyDays: string; dueOn: string; assignee: string; where: Where }

const validText = (title: string, detail: string) => title.length >= 1 && title.length <= TITLE_LIMIT && detail.length <= DETAIL_LIMIT;

/** What Save sends, or null while the form can't be saved. A save replaces every field, so it carries the photo the task already has. */
export function saveChange(id: string, fields: TaskFields, photoHash: string | null): SaveChange | null {
	const title = fields.title.trim(), detail = fields.detail.trim();
	const every = Number(fields.everyDays);
	if (!validText(title, detail)) return null;
	if (fields.kind === "routine" && !(Number.isInteger(every) && every >= 1 && every <= MAX_EVERY_DAYS)) return null;
	if (fields.dueOn && !(DAY.test(fields.dueOn) && !Number.isNaN(Date.parse(`${fields.dueOn}T00:00:00Z`)))) return null;
	return {
		op: "save", id, title, detail, kind: fields.kind, every_days: fields.kind === "routine" ? every : null, due_on: fields.dueOn || null,
		assignee: fields.assignee || null, ...placeFields(fields.where), photo_hash: photoHash,
	};
}

export function reportChange(id: string, fields: Pick<TaskFields, "title" | "detail" | "where">): ReportChange | null {
	const title = fields.title.trim(), detail = fields.detail.trim();
	return validText(title, detail) ? { op: "report", id, title, detail, ...placeFields(fields.where), photo_hash: null } : null;
}

/** The save that puts a task back as it was, for undoing a delete. */
export function restoreChange(task: Task): SaveChange {
	return {
		op: "save", id: task.id, title: task.title, detail: task.detail, kind: task.kind, every_days: task.every_days, due_on: task.due_on, assignee: task.assignee,
		place_kind: task.place_kind, place_id: task.place_id, place_name: task.place_name, latitude: task.latitude, longitude: task.longitude, photo_hash: task.photo_hash,
	};
}

/** A check-off made now. The day is the browser's own, so work done late in the evening counts for that day. */
export function completeChange(id: string, taskId: string, note: string, now: Date): CompleteChange {
	return { op: "complete", id, task_id: taskId, done_at: now.getTime(), done_on: localDay(now), note: note.trim().slice(0, DETAIL_LIMIT), photo_hash: null };
}

export const nameOf = (email: string | null, people: Person[]) => (email === null ? "" : people.find((person) => person.email === email)?.name ?? email.split("@")[0]);

/** New work goes to the worker when there's only one. */
export function defaultAssignee(people: Person[]): string {
	const workers = people.filter((person) => person.role === "worker");
	return workers.length === 1 ? workers[0].email : "";
}

export const everyText = (task: Task) => (task.kind !== "routine" || !task.every_days ? "" : task.every_days === 1 ? "Every day" : `Every ${task.every_days} days`);

/** The gray line under a task's title: who it's for, where, how often and when. Someone looking at their own list doesn't need their name. */
export function taskMeta(task: Task, people: Person[], viewer: Viewer, today: string, locale?: string): string {
	const who = viewer.role === "assigner" ? nameOf(task.assignee, people) || "Unassigned" : "";
	return [who, placeText(task), everyText(task), dueText(task.due_on, today, locale)].filter(Boolean).join(" · ");
}
