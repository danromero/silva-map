/** The shared waypoint library and its files. See "Sync" in plans/cloud-sync-plan.md. */

export interface SyncEnv {
	DB: D1Database;
	FILES: R2Bucket;
}

export const MAX_CHANGES = 100;
export const MAX_BODY_BYTES = 1_000_000;
export const MAX_FILE_BYTES = 30_000_000;
const PAGE = 100;
export const PURGE_AFTER = 30 * 24 * 60 * 60_000;
export const NAME_LIMIT = 280;
export const HASH = /^[0-9a-f]{64}$/;
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
/** Photos, and the gzip file of a hike's track. Nothing else, so nothing stored here can be served as a page. */
const FILE_TYPES = new Set(["image/jpeg", "application/gzip"]);

interface Change {
	id: string;
	name: string;
	latitude: number;
	longitude: number;
	accuracy: number | null;
	photo_hash: string | null;
	thumb_hash: string | null;
	created_at: number;
	deleted: boolean;
	base_seq: number;
}

interface Row {
	id: string; name: string; latitude: number; longitude: number; accuracy: number | null;
	photo_hash: string | null; thumb_hash: string | null; created_at: number; created_by: string;
	updated_at: number; updated_by: string; deleted_at: number | null; seq: number; owner: string;
}

function parseChange(value: unknown): Change | null {
	if (typeof value !== "object" || value === null) return null;
	const v = value as Record<string, unknown>;
	const optionalHash = (x: unknown) => x === null || x === undefined || (typeof x === "string" && HASH.test(x));
	const number = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
	if (typeof v.id !== "string" || !UUID.test(v.id)) return null;
	if (typeof v.name !== "string" || v.name.length === 0 || v.name.length > NAME_LIMIT) return null;
	if (!number(v.latitude) || Math.abs(v.latitude) > 90 || !number(v.longitude) || Math.abs(v.longitude) > 180) return null;
	if (v.accuracy !== null && v.accuracy !== undefined && (!number(v.accuracy) || v.accuracy < 0)) return null;
	if (!optionalHash(v.photo_hash) || !optionalHash(v.thumb_hash)) return null;
	if (!number(v.created_at) || !number(v.base_seq) || v.base_seq < 0) return null;
	if (v.deleted !== undefined && typeof v.deleted !== "boolean") return null;
	return {
		id: v.id, name: v.name, latitude: v.latitude, longitude: v.longitude, accuracy: (v.accuracy as number | null | undefined) ?? null,
		photo_hash: (v.photo_hash as string | null | undefined) ?? null, thumb_hash: (v.thumb_hash as string | null | undefined) ?? null,
		created_at: v.created_at, deleted: v.deleted === true, base_seq: v.base_seq,
	};
}

function sameContent(change: Change, row: Row): boolean {
	return change.name === row.name && change.latitude === row.latitude && change.longitude === row.longitude
		&& change.accuracy === row.accuracy && change.photo_hash === row.photo_hash && change.thumb_hash === row.thumb_hash
		&& change.deleted === (row.deleted_at !== null);
}

type Result = { id: string; seq: number; status: "applied" | "overwrote" | "unchanged" | "kept" | "missing_file" | "forbidden" };

async function applyChange(env: SyncEnv, change: Change, email: string, now: number): Promise<Result> {
	// A record is only accepted once the files it refers to are stored.
	if (!change.deleted) {
		for (const hash of [change.photo_hash, change.thumb_hash]) {
			if (hash && !(await env.FILES.head(await fileKey(email, hash)))) return { id: change.id, seq: 0, status: "missing_file" };
		}
	}
	for (let attempt = 0; ; attempt++) {
		const current = await env.DB.prepare("SELECT * FROM waypoints WHERE id = ?").bind(change.id).first<Row>();
		// IDs are chosen by devices, so one can't be used to overwrite or discover another person's record.
		if (current && current.owner !== email) return { id: change.id, seq: 0, status: "forbidden" };
		if (current && sameContent(change, current)) return { id: change.id, seq: current.seq, status: "unchanged" };
		// A delete made without seeing a later edit doesn't remove that edit, since losing an edit is worse.
		if (current && change.deleted && current.deleted_at === null && change.base_seq < current.seq) {
			return { id: change.id, seq: current.seq, status: "kept" };
		}
		const expected = current?.seq ?? -1;
		const results = await env.DB.batch<{ seq: number }>([
			env.DB.prepare("UPDATE sync_sequence SET value = value + 1 WHERE id = 1"),
			env.DB.prepare(
				`INSERT INTO waypoint_history (waypoint_id, name, latitude, longitude, accuracy, photo_hash, thumb_hash, updated_at, updated_by, deleted_at, seq, replaced_at, replaced_by, owner)
				 SELECT id, name, latitude, longitude, accuracy, photo_hash, thumb_hash, updated_at, updated_by, deleted_at, seq, ?, ?, owner FROM waypoints WHERE id = ? AND seq = ? AND owner = ?`,
			).bind(now, email, change.id, expected, email),
			env.DB.prepare(
				`INSERT INTO waypoints (id, name, latitude, longitude, accuracy, photo_hash, thumb_hash, created_at, created_by, updated_at, updated_by, deleted_at, seq, owner)
				 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?9, ?11, (SELECT value FROM sync_sequence WHERE id = 1), ?9)
				 ON CONFLICT (id) DO UPDATE SET
					name = excluded.name, latitude = excluded.latitude, longitude = excluded.longitude, accuracy = excluded.accuracy,
					photo_hash = excluded.photo_hash, thumb_hash = excluded.thumb_hash,
					updated_at = excluded.updated_at, updated_by = excluded.updated_by, deleted_at = excluded.deleted_at, seq = excluded.seq
				 WHERE waypoints.seq = ?12 AND waypoints.owner = ?9
				 RETURNING seq`,
			).bind(change.id, change.name, change.latitude, change.longitude, change.accuracy, change.photo_hash, change.thumb_hash,
				change.created_at, email, now, change.deleted ? now : null, expected),
		]);
		const seq = results[2]?.results?.[0]?.seq;
		if (seq !== undefined) return { id: change.id, seq, status: current && change.base_seq < current.seq ? "overwrote" : "applied" };
		// Another write got there between reading and writing, so decide again.
		if (attempt >= 4) throw new Error("sync write kept losing");
	}
}

function publicRow(row: Row) {
	return {
		id: row.id, name: row.name, latitude: row.latitude, longitude: row.longitude, accuracy: row.accuracy,
		photo_hash: row.photo_hash, thumb_hash: row.thumb_hash, created_at: row.created_at, created_by: row.created_by,
		updated_at: row.updated_at, updated_by: row.updated_by, deleted: row.deleted_at !== null, seq: row.seq,
	};
}

export async function pull(env: SyncEnv, url: URL, email: string): Promise<Response> {
	const since = Number(url.searchParams.get("since") ?? "0");
	if (!Number.isSafeInteger(since) || since < 0) return new Response("Bad cursor", { status: 400 });
	const rows = await env.DB.prepare("SELECT * FROM waypoints WHERE owner = ? AND seq > ? ORDER BY seq LIMIT ?").bind(email, since, PAGE + 1).all<Row>();
	const page = rows.results.slice(0, PAGE);
	return Response.json({ changes: page.map(publicRow), cursor: page.at(-1)?.seq ?? since, more: rows.results.length > PAGE });
}

export async function push(request: Request, env: SyncEnv, email: string, now = Date.now()): Promise<Response> {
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

/** Files live under their owner, so identical content in two accounts stays separate and unknowable. */
export async function fileKey(email: string, hash: string): Promise<string> {
	const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(email));
	const owner = [...new Uint8Array(digest)].slice(0, 16).map((b) => b.toString(16).padStart(2, "0")).join("");
	return `users/${owner}/${hash}`;
}

export async function putFile(request: Request, env: SyncEnv, hash: string, email: string): Promise<Response> {
	if (!HASH.test(hash)) return new Response("Bad name", { status: 400 });
	const type = request.headers.get("content-type");
	if (!type || !FILE_TYPES.has(type)) return new Response("Expected a JPEG or gzip file", { status: 415 });
	const length = Number(request.headers.get("content-length"));
	if (!(length > 0) || length > MAX_FILE_BYTES || !request.body) return new Response("Bad size", { status: 413 });
	try {
		// R2 checks the content against the hash and refuses a mismatch.
		await env.FILES.put(await fileKey(email, hash), request.body, { sha256: hash, httpMetadata: { contentType: type } });
	} catch {
		return new Response("Content doesn't match its name", { status: 400 });
	}
	return new Response(null, { status: 204 });
}

export async function getFile(env: SyncEnv, hash: string, email: string): Promise<Response> {
	if (!HASH.test(hash)) return new Response("Bad name", { status: 400 });
	const file = await env.FILES.get(await fileKey(email, hash));
	if (!file) return new Response("Not found", { status: 404 });
	return new Response(file.body, { headers: { "content-type": file.httpMetadata?.contentType ?? "image/jpeg", "content-length": String(file.size) } });
}

/** Removes files 30 days after deletion, keeping any the same person still uses. The deletion mark stays for other devices. */
export async function purgeDeleted(env: SyncEnv, now = Date.now()): Promise<void> {
	const expired = await env.DB.prepare(
		"SELECT id, owner, photo_hash, thumb_hash FROM waypoints WHERE deleted_at <= ? AND (photo_hash IS NOT NULL OR thumb_hash IS NOT NULL OR id IN (SELECT waypoint_id FROM waypoint_history)) LIMIT 100",
	).bind(now - PURGE_AFTER).all<{ id: string; owner: string; photo_hash: string | null; thumb_hash: string | null }>();
	for (const row of expired.results) {
		const old = await env.DB.prepare("SELECT photo_hash, thumb_hash FROM waypoint_history WHERE waypoint_id = ?").bind(row.id)
			.all<{ photo_hash: string | null; thumb_hash: string | null }>();
		const hashes = new Set([row.photo_hash, row.thumb_hash, ...old.results.flatMap((h) => [h.photo_hash, h.thumb_hash])].filter((h): h is string => h !== null));
		await env.DB.batch([
			env.DB.prepare("DELETE FROM waypoint_history WHERE waypoint_id = ?").bind(row.id),
			env.DB.prepare("UPDATE waypoints SET photo_hash = NULL, thumb_hash = NULL WHERE id = ?").bind(row.id),
		]);
		for (const hash of hashes) {
			const used = await env.DB.prepare(
				`SELECT 1 FROM waypoints WHERE owner = ?2 AND (photo_hash = ?1 OR thumb_hash = ?1)
				 UNION ALL SELECT 1 FROM waypoint_history WHERE owner = ?2 AND (photo_hash = ?1 OR thumb_hash = ?1) LIMIT 1`,
			).bind(hash, row.owner).first();
			if (!used) await env.FILES.delete(await fileKey(row.owner, hash));
		}
	}
}
