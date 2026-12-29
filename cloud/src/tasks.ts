/**
 * Work on the property: tasks someone assigns, problems a worker reports, and each time a task was done.
 *
 * Three roles, kept on allowed_emails. An assigner sees and changes everything. A worker sees tasks assigned to them and their own
 * reports, checks tasks off, and files reports. A guest gets none of it.
 *
 * Phones work offline, so every change is an operation with an ID the phone chose, and sending one twice changes nothing. A photo
 * is uploaded separately through /api/files and may arrive after the record that names it, so a record never waits for its photo.
 */

import { HASH, MAX_BODY_BYTES, MAX_CHANGES, type SyncEnv, UUID, fileKey } from "./sync.ts";
import { afterCheckOff, afterUndo, assigns, canSee, type ChangeStatus, mayUndo, reportBlocked, type Role, savedStatus, statusAfter } from "./task-rules.ts";

export type { Role };

const PAGE = 200;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const TITLE_LIMIT = 200;
const TEXT_LIMIT = 2000;
const PLACE_LIMIT = 120;
const PLACE_KINDS = new Set(["zone", "trail", "point"]);

interface TaskRow {
	id: string; title: string; detail: string; kind: "once" | "routine"; every_days: number | null; due_on: string | null;
	assignee: string | null; status: "open" | "done" | "reported" | "dismissed";
	place_kind: string | null; place_id: string | null; place_name: string | null; latitude: number | null; longitude: number | null;
	photo_hash: string | null; photo_by: string | null;
	created_at: number; created_by: string; updated_at: number; updated_by: string; deleted_at: number | null; seq: number;
}

interface DoneRow {
	id: string; task_id: string; done_at: number; done_on: string; done_by: string; note: string; photo_hash: string | null;
	was_due_on: string | null; undone_at: number | null; seq: number;
}

type Status = ChangeStatus;
type Result = { id: string; status: Status };

/** A database from before roles reads as everyone being a guest, so the rest of the site keeps working until the migration is applied. */
export async function roleOf(env: Pick<SyncEnv, "DB">, email: string): Promise<Role> {
	try {
		const row = await env.DB.prepare("SELECT role FROM allowed_emails WHERE email = ?").bind(email).first<{ role: string }>();
		return row?.role === "assigner" || row?.role === "worker" ? row.role : "guest";
	} catch {
		return "guest";
	}
}

const text = (value: unknown, limit: number, least = 0): value is string => typeof value === "string" && value.length >= least && value.length <= limit;
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const optional = <T>(value: unknown, check: (v: unknown) => v is T): value is T | null | undefined => value === null || value === undefined || check(value);
// A day that exists: Date.parse rolls February 30 over into March, so the day has to read back the same. The phone checks the same way.
const date = (value: unknown): value is string => {
	if (typeof value !== "string" || !DATE.test(value)) return false;
	const time = Date.parse(`${value}T00:00:00Z`);
	return !Number.isNaN(time) && new Date(time).toISOString().slice(0, 10) === value;
};
const hash = (value: unknown): value is string => typeof value === "string" && HASH.test(value);
const id = (value: unknown): value is string => typeof value === "string" && UUID.test(value);

function validPlace(v: Record<string, unknown>): boolean {
	if (!optional(v.place_kind, (x): x is string => typeof x === "string" && PLACE_KINDS.has(x))) return false;
	if (!optional(v.place_id, (x): x is string => text(x, PLACE_LIMIT, 1)) || !optional(v.place_name, (x): x is string => text(x, PLACE_LIMIT, 1))) return false;
	const hasLatitude = v.latitude !== null && v.latitude !== undefined, hasLongitude = v.longitude !== null && v.longitude !== undefined;
	if (hasLatitude !== hasLongitude) return false;
	return !hasLatitude || (finite(v.latitude) && Math.abs(v.latitude) <= 90 && finite(v.longitude) && Math.abs(v.longitude) <= 180);
}

/** Whether an operation is well formed. Who may do it is decided when it's applied. */
function valid(v: Record<string, unknown>): boolean {
	if (!id(v.id)) return false;
	switch (v.op) {
		case "save":
			if (v.deleted === true) return true;
			if (!text(v.title, TITLE_LIMIT, 1) || !optional(v.detail, (x): x is string => text(x, TEXT_LIMIT))) return false;
			if (v.kind !== "once" && v.kind !== "routine") return false;
			if (v.kind === "routine" && !(Number.isInteger(v.every_days) && (v.every_days as number) >= 1 && (v.every_days as number) <= 730)) return false;
			if (!optional(v.due_on, date) || !optional(v.assignee, (x): x is string => text(x, 320, 3)) || !optional(v.photo_hash, hash)) return false;
			return validPlace(v);
		case "report":
			if (v.deleted === true) return true;
			return text(v.title, TITLE_LIMIT, 1) && optional(v.detail, (x): x is string => text(x, TEXT_LIMIT)) && optional(v.photo_hash, hash) && validPlace(v);
		case "complete":
			return id(v.task_id) && finite(v.done_at) && date(v.done_on) && optional(v.note, (x): x is string => text(x, TEXT_LIMIT)) && optional(v.photo_hash, hash);
		case "undo": case "dismiss": case "reopen":
			return true;
		default:
			return false;
	}
}

/** Takes the next number in the shared sequence for one statement. Two tables never share a number, so a page can end between any two changes. */
function numbered(env: SyncEnv, statement: D1PreparedStatement): D1PreparedStatement[] {
	return [env.DB.prepare("UPDATE sync_sequence SET value = value + 1 WHERE id = 1"), statement];
}
const SEQ = "(SELECT value FROM sync_sequence WHERE id = 1)";

// Who may do what, and what a change does to a task, are in task-rules.ts, shared with the page and the browser checks' stand-in.
// This file applies them to D1.

async function save(env: SyncEnv, v: Record<string, unknown>, email: string, role: Role, now: number): Promise<Status> {
	if (!assigns(role)) return "forbidden";
	const current = await env.DB.prepare("SELECT * FROM tasks WHERE id = ?").bind(v.id).first<TaskRow>();
	if (v.deleted === true) {
		if (!current || current.deleted_at !== null) return current ? "unchanged" : "missing";
		await env.DB.batch(numbered(env, env.DB.prepare(`UPDATE tasks SET deleted_at = ?, updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(now, now, email, v.id)));
		return "applied";
	}
	const assignee = (v.assignee as string | null | undefined)?.toLowerCase() ?? null;
	if (assignee && (await roleOf(env, assignee)) === "guest") return "forbidden";
	const photo = (v.photo_hash as string | null | undefined) ?? null;
	const status = savedStatus(current);
	await env.DB.batch(numbered(env, env.DB.prepare(
		`INSERT INTO tasks (id, title, detail, kind, every_days, due_on, assignee, status, place_kind, place_id, place_name, latitude, longitude, photo_hash, photo_by,
			created_at, created_by, updated_at, updated_by, deleted_at, seq)
		 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?16, ?17, NULL, ${SEQ})
		 ON CONFLICT (id) DO UPDATE SET title = excluded.title, detail = excluded.detail, kind = excluded.kind, every_days = excluded.every_days, due_on = excluded.due_on,
			assignee = excluded.assignee, status = excluded.status, place_kind = excluded.place_kind, place_id = excluded.place_id, place_name = excluded.place_name,
			latitude = excluded.latitude, longitude = excluded.longitude, photo_hash = excluded.photo_hash, photo_by = excluded.photo_by,
			updated_at = excluded.updated_at, updated_by = excluded.updated_by, deleted_at = NULL, seq = excluded.seq`,
	).bind(v.id, v.title, v.detail ?? "", v.kind, v.kind === "routine" ? v.every_days : null, v.due_on ?? null, assignee, status,
		v.place_kind ?? null, v.place_id ?? null, v.place_name ?? null, v.latitude ?? null, v.longitude ?? null,
		// A photo that came with a report stays its reporter's file.
		photo, photo === null ? null : photo === current?.photo_hash ? current.photo_by : email, now, email)));
	return "applied";
}

async function report(env: SyncEnv, v: Record<string, unknown>, email: string, role: Role, now: number): Promise<Status> {
	if (role === "guest") return "forbidden";
	const current = await env.DB.prepare("SELECT * FROM tasks WHERE id = ?").bind(v.id).first<TaskRow>();
	const blocked = reportBlocked(current, email, role);
	if (blocked) return blocked;
	if (v.deleted === true) {
		if (!current || current.deleted_at !== null) return current ? "unchanged" : "missing";
		await env.DB.batch(numbered(env, env.DB.prepare(`UPDATE tasks SET deleted_at = ?, updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(now, now, email, v.id)));
		return "applied";
	}
	const photo = (v.photo_hash as string | null | undefined) ?? null;
	await env.DB.batch(numbered(env, env.DB.prepare(
		`INSERT INTO tasks (id, title, detail, kind, every_days, due_on, assignee, status, place_kind, place_id, place_name, latitude, longitude, photo_hash, photo_by,
			created_at, created_by, updated_at, updated_by, deleted_at, seq)
		 VALUES (?1, ?2, ?3, 'once', NULL, NULL, NULL, 'reported', ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?11, ?12, NULL, ${SEQ})
		 ON CONFLICT (id) DO UPDATE SET title = excluded.title, detail = excluded.detail, place_kind = excluded.place_kind, place_id = excluded.place_id,
			place_name = excluded.place_name, latitude = excluded.latitude, longitude = excluded.longitude, photo_hash = excluded.photo_hash, photo_by = excluded.photo_by,
			updated_at = excluded.updated_at, updated_by = excluded.updated_by, seq = excluded.seq`,
	).bind(v.id, v.title, v.detail ?? "", v.place_kind ?? null, v.place_id ?? null, v.place_name ?? null, v.latitude ?? null, v.longitude ?? null,
		photo, photo === null ? null : email, now, email)));
	return "applied";
}

async function complete(env: SyncEnv, v: Record<string, unknown>, email: string, role: Role): Promise<Status> {
	const task = await env.DB.prepare("SELECT * FROM tasks WHERE id = ?").bind(v.task_id).first<TaskRow>();
	if (!task) return "missing";
	// Work that was done stays recorded even if the task was deleted or handed to someone else while the phone was offline.
	if (!canSee(task, email, role)) return "forbidden";
	const existing = await env.DB.prepare("SELECT * FROM task_completions WHERE id = ?").bind(v.id).first<DoneRow>();
	if (existing) return existing.done_by === email ? "unchanged" : "forbidden";
	const statements = numbered(env, env.DB.prepare(
		`INSERT INTO task_completions (id, task_id, done_at, done_on, done_by, note, photo_hash, was_due_on, undone_at, seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ${SEQ})`,
	).bind(v.id, task.id, v.done_at, v.done_on, email, v.note ?? "", v.photo_hash ?? null, task.due_on));
	const effect = afterCheckOff(task, v.done_on as string);
	if (effect) statements.push(...numbered(env, "due_on" in effect
		? env.DB.prepare(`UPDATE tasks SET due_on = ?, updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(effect.due_on, v.done_at, email, task.id)
		: env.DB.prepare(`UPDATE tasks SET status = 'done', updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(v.done_at, email, task.id)));
	await env.DB.batch(statements);
	return "applied";
}

async function undo(env: SyncEnv, v: Record<string, unknown>, email: string, role: Role, now: number): Promise<Status> {
	const done = await env.DB.prepare("SELECT * FROM task_completions WHERE id = ?").bind(v.id).first<DoneRow>();
	if (!done) return "missing";
	if (!mayUndo(done, email, role)) return "forbidden";
	if (done.undone_at !== null) return "unchanged";
	const task = await env.DB.prepare("SELECT * FROM tasks WHERE id = ?").bind(done.task_id).first<TaskRow>();
	const statements = numbered(env, env.DB.prepare(`UPDATE task_completions SET undone_at = ?, seq = ${SEQ} WHERE id = ?`).bind(now, done.id));
	const others = task ? await env.DB.prepare("SELECT 1 FROM task_completions WHERE task_id = ? AND undone_at IS NULL AND id != ?").bind(task.id, done.id).first() : null;
	const effect = task ? afterUndo(task, done.was_due_on, others !== null) : null;
	if (task && effect) {
		statements.push(...numbered(env, "due_on" in effect
			? env.DB.prepare(`UPDATE tasks SET due_on = ?, updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(effect.due_on, now, email, task.id)
			: env.DB.prepare(`UPDATE tasks SET status = 'open', updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(now, email, task.id)));
	}
	await env.DB.batch(statements);
	return "applied";
}

/** Dismiss turns down a report. Reopen puts a finished or dismissed task back on the list. */
async function setStatus(env: SyncEnv, v: Record<string, unknown>, email: string, role: Role, now: number): Promise<Status> {
	if (!assigns(role)) return "forbidden";
	const task = await env.DB.prepare("SELECT * FROM tasks WHERE id = ?").bind(v.id).first<TaskRow>();
	if (!task) return "missing";
	const next = statusAfter(v.op as "dismiss" | "reopen", task.status);
	if (!next) return "unchanged";
	await env.DB.batch(numbered(env, env.DB.prepare(`UPDATE tasks SET status = ?, updated_at = ?, updated_by = ?, seq = ${SEQ} WHERE id = ?`).bind(next, now, email, task.id)));
	return "applied";
}

export async function pushTasks(request: Request, env: SyncEnv, email: string, now = Date.now()): Promise<Response> {
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const body = await request.json<{ changes?: unknown }>().catch(() => null);
	if (!body || !Array.isArray(body.changes) || body.changes.length > MAX_CHANGES) return new Response("Bad request", { status: 400 });
	const changes = body.changes as Record<string, unknown>[];
	if (changes.some((change) => typeof change !== "object" || change === null || !valid(change))) return new Response("Bad change", { status: 400 });
	const role = await roleOf(env, email);
	if (role === "guest") return new Response("Forbidden", { status: 403 });
	const results: Result[] = [];
	for (const change of changes) {
		const apply = { save, report, complete: (e: SyncEnv, v: Record<string, unknown>, who: string, r: Role) => complete(e, v, who, r), undo, dismiss: setStatus, reopen: setStatus }[change.op as string]!;
		results.push({ id: change.id as string, status: await apply(env, change, email, role, now) });
	}
	return Response.json({ results });
}

function publicTask(row: TaskRow) {
	return {
		id: row.id, title: row.title, detail: row.detail, kind: row.kind, every_days: row.every_days, due_on: row.due_on, assignee: row.assignee, status: row.status,
		place_kind: row.place_kind, place_id: row.place_id, place_name: row.place_name, latitude: row.latitude, longitude: row.longitude, photo_hash: row.photo_hash,
		created_at: row.created_at, created_by: row.created_by, updated_at: row.updated_at, updated_by: row.updated_by, deleted: row.deleted_at !== null, seq: row.seq,
	};
}

function publicDone(row: DoneRow) {
	// With the due date the task had, so a page taking it back can show that date before the Worker answers.
	return {
		id: row.id, task_id: row.task_id, done_at: row.done_at, done_on: row.done_on, done_by: row.done_by, note: row.note, photo_hash: row.photo_hash,
		was_due_on: row.was_due_on, undone: row.undone_at !== null, seq: row.seq,
	};
}

/**
 * Everything after a position, oldest first. A task a worker can no longer see comes back as `gone`, so a phone drops one that was
 * handed to someone else. Starting from 0 lists everything the person may see.
 */
export async function pullTasks(env: SyncEnv, url: URL, email: string): Promise<Response> {
	const since = Number(url.searchParams.get("since") ?? "0");
	if (!Number.isSafeInteger(since) || since < 0) return new Response("Bad cursor", { status: 400 });
	const role = await roleOf(env, email);
	if (role === "guest") return Response.json({ role, email, people: [], tasks: [], completions: [], cursor: since, more: false });
	const [taskRows, doneRows, people] = await Promise.all([
		env.DB.prepare("SELECT * FROM tasks WHERE seq > ? ORDER BY seq LIMIT ?").bind(since, PAGE + 1).all<TaskRow>(),
		env.DB.prepare(
			"SELECT c.*, t.assignee AS task_assignee, t.created_by AS task_created_by FROM task_completions c JOIN tasks t ON t.id = c.task_id WHERE c.seq > ? ORDER BY c.seq LIMIT ?",
		).bind(since, PAGE + 1).all<DoneRow & { task_assignee: string | null; task_created_by: string }>(),
		env.DB.prepare("SELECT email, name, role FROM allowed_emails WHERE role != 'guest' ORDER BY COALESCE(name, email) COLLATE NOCASE").all<{ email: string; name: string | null; role: Role }>(),
	]);
	const merged = [...taskRows.results.map((row) => ({ seq: row.seq, task: row })), ...doneRows.results.map((row) => ({ seq: row.seq, done: row }))].sort((a, b) => a.seq - b.seq);
	const page = merged.slice(0, PAGE);
	const tasks: unknown[] = [], completions: unknown[] = [];
	for (const item of page) {
		if ("task" in item) tasks.push(canSee(item.task, email, role) ? publicTask(item.task) : { id: item.task.id, gone: true, seq: item.task.seq });
		else if (role === "assigner" || item.done.task_assignee === email || item.done.task_created_by === email || item.done.done_by === email) completions.push(publicDone(item.done));
	}
	return Response.json({
		role, email, people: people.results.map((p) => ({ email: p.email, name: p.name ?? p.email.split("@")[0], role: p.role })),
		tasks, completions, cursor: page.at(-1)?.seq ?? since, more: merged.length > PAGE,
	});
}

/** A task's or a check-off's photo, for anyone who may see that task. It's read from the folder of whoever uploaded it. */
export async function getTaskFile(env: SyncEnv, name: string, email: string): Promise<Response> {
	if (!HASH.test(name)) return new Response("Bad name", { status: 400 });
	const role = await roleOf(env, email);
	if (role === "guest") return new Response("Not found", { status: 404 });
	const owners = await env.DB.prepare(
		`SELECT t.photo_by AS uploader, t.assignee, t.created_by FROM tasks t WHERE t.photo_hash = ?1 AND t.photo_by IS NOT NULL
		 UNION ALL SELECT c.done_by AS uploader, t.assignee, t.created_by FROM task_completions c JOIN tasks t ON t.id = c.task_id WHERE c.photo_hash = ?1`,
	).bind(name).all<{ uploader: string; assignee: string | null; created_by: string }>();
	for (const row of owners.results) {
		if (role !== "assigner" && row.assignee !== email && row.created_by !== email && row.uploader !== email) continue;
		const file = await env.FILES.get(await fileKey(row.uploader, name));
		if (file) return new Response(file.body, { headers: { "content-type": file.httpMetadata?.contentType ?? "image/jpeg", "content-length": String(file.size) } });
	}
	return new Response("Not found", { status: 404 });
}
