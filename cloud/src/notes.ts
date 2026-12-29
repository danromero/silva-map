/** A note on a trail or place, private to the person who wrote it. */

import { MAX_BODY_BYTES, type SyncEnv } from "./sync.ts";

const FEATURE_ID = /^[A-Za-z0-9:_.-]{1,100}$/;
export const NOTE_LIMIT = 10_000;

interface Row { owner: string; feature_id: string; text: string; updated_at: number; version: number }

const publicNote = (row: Row) => ({ feature_id: row.feature_id, text: row.text, updated_at: row.updated_at, version: row.version });

export async function listNotes(env: SyncEnv, email: string): Promise<Response> {
	const rows = await env.DB.prepare("SELECT * FROM notes WHERE owner = ?").bind(email).all<Row>();
	return Response.json({ notes: rows.results.map(publicNote) });
}

/** Writes one note. A write based on an older version gets the current one back instead. */
export async function putNote(request: Request, env: SyncEnv, featureId: string, email: string, now = Date.now()): Promise<Response> {
	if (!FEATURE_ID.test(featureId)) return new Response("Bad ID", { status: 400 });
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const body = await request.json<{ text?: unknown; base_version?: unknown }>().catch(() => null);
	const text = body?.text, base = body?.base_version;
	if (typeof text !== "string" || text.length > NOTE_LIMIT || !Number.isSafeInteger(base) || (base as number) < 0) return new Response("Bad note", { status: 400 });
	const written = base === 0
		? await env.DB.prepare(
			`INSERT INTO notes (owner, feature_id, text, updated_at, version) VALUES (?1, ?2, ?3, ?4, 1)
			 ON CONFLICT (owner, feature_id) DO NOTHING RETURNING *`,
		).bind(email, featureId, text, now).first<Row>()
		: await env.DB.prepare(
			"UPDATE notes SET text = ?1, updated_at = ?2, version = version + 1 WHERE owner = ?3 AND feature_id = ?4 AND version = ?5 RETURNING *",
		).bind(text, now, email, featureId, base).first<Row>();
	if (written) return Response.json({ note: publicNote(written) });
	const current = await env.DB.prepare("SELECT * FROM notes WHERE owner = ? AND feature_id = ?").bind(email, featureId).first<Row>();
	if (!current) return new Response("Not found", { status: 404 });
	return Response.json({ note: publicNote(current) }, { status: 409 });
}
