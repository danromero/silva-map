/**
 * Finished hikes. Details are here in D1, and each track is one gzip file in R2, stored through /api/files like a photo.
 * Separate from /api/sync, so a phone that predates hike sync keeps seeing only waypoints. See "Sync" in plans/cloud-sync-plan.md.
 *
 * A track file is gzip-compressed JSON: {"format": 1, "segments": [[fix, ...], ...]}. A fix has coordinate {latitude, longitude},
 * timestamp in Unix seconds and accuracy in meters, plus altitude, verticalAccuracy and speed where the phone saved them.
 * Segments are never joined: a gap between them is time the phone wasn't recording.
 */

import { fileKey, HASH, MAX_BODY_BYTES, MAX_CHANGES, NAME_LIMIT, PURGE_AFTER, type SyncEnv, UUID } from "./sync.ts";

const PAGE = 100;
/** Any short word, so a kind added by a later phone doesn't refuse the whole upload. Readers treat one they don't know as a hike. */
const ACTIVITY = /^[a-z]{1,20}$/;
const REVISION_LIMIT = 40;

interface Change {
	id: string;
	name: string;
	activity: string;
	map_revision: string;
	started_at: number;
	ended_at: number;
	distance_m: number;
	active_seconds: number;
	point_count: number;
	segment_count: number;
	track_hash: string | null;
	deleted: boolean;
	base_seq: number;
}

interface Row {
	id: string; owner: string; name: string; activity: string; map_revision: string; started_at: number; ended_at: number;
	distance_m: number; active_seconds: number; point_count: number; segment_count: number; track_hash: string | null;
	created_at: number; created_by: string; updated_at: number; updated_by: string; deleted_at: number | null; seq: number;
}

function parseChange(value: unknown): Change | null {
	if (typeof value !== "object" || value === null) return null;
	const v = value as Record<string, unknown>;
	const amount = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x) && x >= 0;
	const count = (x: unknown): x is number => Number.isSafeInteger(x) && (x as number) >= 0;
	if (typeof v.id !== "string" || !UUID.test(v.id)) return null;
	if (typeof v.name !== "string" || v.name.length === 0 || v.name.length > NAME_LIMIT) return null;
	// Hikes saved before the kind existed read as hikes.
	const activity = v.activity ?? "hike";
	if (typeof activity !== "string" || !ACTIVITY.test(activity)) return null;
	if (typeof v.map_revision !== "string" || v.map_revision.length === 0 || v.map_revision.length > REVISION_LIMIT) return null;
	if (!amount(v.started_at) || !amount(v.ended_at) || v.ended_at < v.started_at) return null;
	if (!amount(v.distance_m) || !amount(v.active_seconds)) return null;
	if (!count(v.point_count) || !count(v.segment_count) || !count(v.base_seq)) return null;
	if (v.deleted !== undefined && typeof v.deleted !== "boolean") return null;
	const deleted = v.deleted === true;
	// A hike deleted before its track ever went up has nothing to name.
	if (v.track_hash === null || v.track_hash === undefined) {
		if (!deleted) return null;
	} else if (typeof v.track_hash !== "string" || !HASH.test(v.track_hash)) return null;
	return {
		id: v.id, name: v.name, activity, map_revision: v.map_revision, started_at: v.started_at, ended_at: v.ended_at,
		distance_m: v.distance_m, active_seconds: v.active_seconds, point_count: v.point_count, segment_count: v.segment_count,
		track_hash: (v.track_hash as string | null | undefined) ?? null, deleted, base_seq: v.base_seq,
	};
}

type Result = { id: string; seq: number; status: "applied" | "overwrote" | "unchanged" | "kept" | "exists" | "missing_file" | "forbidden" };

async function applyChange(env: SyncEnv, change: Change, email: string, now: number): Promise<Result> {
	for (let attempt = 0; ; attempt++) {
		const current = await env.DB.prepare("SELECT * FROM hikes WHERE id = ?").bind(change.id).first<Row>();
		// IDs are chosen by devices, so one can't be used to overwrite or discover another person's record.
		if (current && current.owner !== email) return { id: change.id, seq: 0, status: "forbidden" };
		// Deleted before it was ever uploaded, so there's nothing here to mark.
		if (!current && change.deleted) return { id: change.id, seq: 0, status: "unchanged" };
		// A record is only accepted once its track is stored. A track already recorded here stays, since tracks are fixed once finished.
		const track = current?.track_hash ?? change.track_hash;
		if (!change.deleted && track === change.track_hash && !(await env.FILES.head(await fileKey(email, change.track_hash!)))) {
			return { id: change.id, seq: 0, status: "missing_file" };
		}
		if (current && change.name === current.name && change.activity === current.activity && change.deleted === (current.deleted_at !== null)) {
			return { id: change.id, seq: current.seq, status: "unchanged" };
		}
		// A delete made without seeing a later edit doesn't remove that edit, since losing an edit is worse.
		if (current && change.deleted && current.deleted_at === null && change.base_seq < current.seq) {
			return { id: change.id, seq: current.seq, status: "kept" };
		}
		// A device that has never heard of this record is offering its first copy, such as a second phone holding the same hike.
		// That isn't an edit, so it doesn't undo a rename made since. The device takes the current details when it next pulls.
		if (current && change.base_seq === 0) return { id: change.id, seq: current.seq, status: "exists" };
		const expected = current?.seq ?? -1;
		const results = await env.DB.batch<{ seq: number }>([
			env.DB.prepare("UPDATE sync_sequence SET value = value + 1 WHERE id = 1"),
			env.DB.prepare(
				`INSERT INTO hike_history (hike_id, owner, name, activity, updated_at, updated_by, deleted_at, seq, replaced_at, replaced_by)
				 SELECT id, owner, name, activity, updated_at, updated_by, deleted_at, seq, ?, ? FROM hikes WHERE id = ? AND seq = ? AND owner = ?`,
			).bind(now, email, change.id, expected, email),
			env.DB.prepare(
				`INSERT INTO hikes (id, owner, name, activity, map_revision, started_at, ended_at, distance_m, active_seconds, point_count, segment_count, track_hash,
					created_at, created_by, updated_at, updated_by, deleted_at, seq)
				 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?2, ?13, ?2, ?14, (SELECT value FROM sync_sequence WHERE id = 1))
				 ON CONFLICT (id) DO UPDATE SET
					name = excluded.name, activity = excluded.activity, track_hash = COALESCE(hikes.track_hash, excluded.track_hash),
					updated_at = excluded.updated_at, updated_by = excluded.updated_by, deleted_at = excluded.deleted_at, seq = excluded.seq
				 WHERE hikes.seq = ?15 AND hikes.owner = ?2
				 RETURNING seq`,
			).bind(change.id, email, change.name, change.activity, change.map_revision, change.started_at, change.ended_at, change.distance_m, change.active_seconds,
				change.point_count, change.segment_count, change.track_hash, now, change.deleted ? now : null, expected),
		]);
		const seq = results[2]?.results?.[0]?.seq;
		if (seq !== undefined) return { id: change.id, seq, status: current && change.base_seq < current.seq ? "overwrote" : "applied" };
		// Another write got there between reading and writing, so decide again.
		if (attempt >= 4) throw new Error("hike write kept losing");
	}
}

function publicRow(row: Row) {
	return {
		id: row.id, name: row.name, activity: row.activity, map_revision: row.map_revision, started_at: row.started_at, ended_at: row.ended_at,
		distance_m: row.distance_m, active_seconds: row.active_seconds, point_count: row.point_count, segment_count: row.segment_count,
		track_hash: row.track_hash, created_at: row.created_at, created_by: row.created_by, updated_at: row.updated_at, updated_by: row.updated_by,
		deleted: row.deleted_at !== null, seq: row.seq,
	};
}

/** Everything after a position, in pages, including deletions. Starting from 0 lists every hike; a track comes from /api/files/<track_hash>. */
export async function pullHikes(env: SyncEnv, url: URL, email: string): Promise<Response> {
	const since = Number(url.searchParams.get("since") ?? "0");
	if (!Number.isSafeInteger(since) || since < 0) return new Response("Bad cursor", { status: 400 });
	const rows = await env.DB.prepare("SELECT * FROM hikes WHERE owner = ? AND seq > ? ORDER BY seq LIMIT ?").bind(email, since, PAGE + 1).all<Row>();
	const page = rows.results.slice(0, PAGE);
	return Response.json({ changes: page.map(publicRow), cursor: page.at(-1)?.seq ?? since, more: rows.results.length > PAGE });
}

export async function pushHikes(request: Request, env: SyncEnv, email: string, now = Date.now()): Promise<Response> {
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const body = await request.json<{ changes?: unknown }>().catch(() => null);
	if (!body || !Array.isArray(body.changes) || body.changes.length > MAX_CHANGES) return new Response("Bad request", { status: 400 });
	const changes = body.changes.map(parseChange);
	if (changes.some((change) => change === null)) return new Response("Bad change", { status: 400 });
	const results: Result[] = [];
	for (const change of changes as Change[]) results.push(await applyChange(env, change, email, now));
	return Response.json({ results });
}

/** Removes tracks and history 30 days after deletion. The deletion mark stays for other devices. */
export async function purgeDeletedHikes(env: SyncEnv, now = Date.now()): Promise<void> {
	const expired = await env.DB.prepare(
		"SELECT id, owner, track_hash FROM hikes WHERE deleted_at <= ? AND (track_hash IS NOT NULL OR id IN (SELECT hike_id FROM hike_history)) LIMIT 100",
	).bind(now - PURGE_AFTER).all<{ id: string; owner: string; track_hash: string | null }>();
	for (const row of expired.results) {
		await env.DB.batch([
			env.DB.prepare("DELETE FROM hike_history WHERE hike_id = ?").bind(row.id),
			env.DB.prepare("UPDATE hikes SET track_hash = NULL WHERE id = ?").bind(row.id),
		]);
		if (!row.track_hash) continue;
		const used = await env.DB.prepare("SELECT 1 FROM hikes WHERE owner = ? AND track_hash = ? LIMIT 1").bind(row.owner, row.track_hash).first();
		if (!used) await env.FILES.delete(await fileKey(row.owner, row.track_hash));
	}
}
