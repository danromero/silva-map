/** The maintenance zones: one record everyone signed in can see and only the editors ([deploy] editors) can change. */

import { DEPLOY, isEditor } from "./deploy.ts";
import { MAX_BODY_BYTES, type SyncEnv } from "./sync.ts";
import { layoutProblem, problemWith, setLatitude, type Zone, type ZoneDocument, type ZoneLine } from "./zone-model.ts";
// The pack's draft zones, which stand in until the first save.
import SEED from "virtual:zones-seed";

setLatitude(DEPLOY.center_lat);

interface Row { document: string; version: number }
type Stored = { document: ZoneDocument; version: number; ready: boolean };

/** Before anything is saved the draft stands in. Before the table exists it does too, and nothing can be saved. */
async function current(env: SyncEnv): Promise<Stored> {
	try {
		const row = await env.DB.prepare("SELECT document, version FROM zones WHERE id = 1").first<Row>();
		return row ? { document: JSON.parse(row.document) as ZoneDocument, version: row.version, ready: true } : { document: SEED, version: 0, ready: true };
	} catch (error) {
		if (String(error).includes("no such table")) return { document: SEED, version: 0, ready: false };
		throw error;
	}
}

const answer = (stored: Stored, email: string, status = 200) => Response.json(
	{ document: stored.document, version: stored.version, can_edit: isEditor(email) && stored.ready, ready: stored.ready }, { status },
);

export async function getZones(env: SyncEnv, email: string): Promise<Response> {
	return answer(await current(env), email);
}

/**
 * Replaces the lines and, if they came too, the zones: their list can change, but they still have to cover the land
 * exactly. A merge can take out a parcel line between two zones, and is checked against the draft, so that stays true
 * for every later save. A save with lines alone, from an older page, leaves the zones as they are.
 * A save made from an older version gets the current one back instead.
 */
export async function putZones(request: Request, env: SyncEnv, email: string, now = Date.now()): Promise<Response> {
	if (!isEditor(email)) return new Response("Forbidden", { status: 403 });
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const body = await request.json<{ base_version?: unknown; lines?: unknown; zones?: unknown }>().catch(() => null);
	const base = body?.base_version;
	if (typeof base !== "number" || !Number.isSafeInteger(base) || base < 0) return new Response("Bad version", { status: 400 });
	const stored = await current(env);
	if (!stored.ready) return new Response("Not ready", { status: 503 });
	if (base !== stored.version) return answer(stored, email, 409);
	const withZones = body?.zones !== undefined;
	const problem = withZones ? layoutProblem({ lines: body?.lines, zones: body?.zones }, SEED) : problemWith(body?.lines, stored.document, SEED);
	if (problem) return new Response(problem, { status: 400 });
	const lines = withZones
		? (body!.lines as ZoneLine[]).map(({ coords, locked }) => ({ coords, locked }))
		: (body!.lines as { coords: [number, number][] }[]).map((line, i) => ({ coords: line.coords, locked: stored.document.lines[i].locked }));
	const zones = withZones ? (body!.zones as Zone[]).map(({ id, name, ring }) => ({ id, name, ring })) : stored.document.zones;
	const text = JSON.stringify({ ...stored.document, lines, zones });
	const write = base === 0
		? env.DB.prepare("INSERT INTO zones (id, document, version, updated_at, updated_by) VALUES (1, ?1, 1, ?2, ?3) ON CONFLICT (id) DO NOTHING RETURNING version").bind(text, now, email)
		: env.DB.prepare("UPDATE zones SET document = ?1, version = version + 1, updated_at = ?2, updated_by = ?3 WHERE id = 1 AND version = ?4 RETURNING version").bind(text, now, email, base);
	const results = await env.DB.batch<{ version: number }>([
		env.DB.prepare("INSERT INTO zones_history (version, document, updated_at, updated_by) SELECT version, document, updated_at, updated_by FROM zones WHERE id = 1 AND version = ?").bind(base),
		write,
	]);
	if (!results[1].results.length) return answer(await current(env), email, 409);
	return answer(await current(env), email);
}
