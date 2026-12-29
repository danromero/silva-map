/**
 * Edits to the map itself, queued here until the publisher applies them, since only its Python can build a new map revision.
 * The publisher is scripts/map_edit_worker.py, run by GitHub Actions when this asks (.github/workflows/map-publisher.yml), or
 * by a computer's own schedule while GITHUB_DISPATCH_TOKEN isn't set. See plans/cloud-publisher-plan.md.
 */

import { MAX_BODY_BYTES, type SyncEnv } from "./sync.ts";
import { DEPLOY, isEditor } from "./deploy.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const FEATURE_ID = /^[A-Za-z0-9:_.-]{1,100}$/;
const REVISION = /^v\d{4}$/;
/** As `PARCEL_NAME_LIMIT` in scripts/import_publication.py. */
export const PARCEL_NAME_LIMIT = 60;
const RECENT = 7 * 24 * 60 * 60_000;
/** The repository's map publisher workflow, [deploy] github_repo's; none when it's empty, so edits wait for another publisher. */
const WORKFLOW = DEPLOY.github_repo ? `https://api.github.com/repos/${DEPLOY.github_repo}/actions/workflows/map-publisher.yml/dispatches` : null;
/** An edit still queued this long after it was queued or retried gets the publisher started again, until it's an hour old. */
export const NUDGE_AFTER = 3 * 60_000;
export const NUDGE_UNTIL = 60 * 60_000;
/** Longer than the workflow's 20-minute limit, so only a run that stopped leaves an edit applying this long. */
export const STUCK_AFTER = 30 * 60_000;

/** A secret holding a GitHub token that can only start this repository's workflows. Unset, nothing is started. */
export type PublisherEnv = SyncEnv & { GITHUB_DISPATCH_TOKEN?: string };
/** Work to finish after the response, which ctx.waitUntil allows in the Worker. */
export type Defer = (work: Promise<unknown>) => void;
const inline: Defer = (work) => void work;

interface Row { id: string; owner: string; kind: string; payload: string; status: string; detail: string | null; revision: string | null; created_at: number; updated_at: number }

/** Only the editor sees these. The payload is theirs, and lets the page draw an edit before it's published. */
const publicEdit = (row: Row) => ({
	id: row.id, kind: row.kind, status: row.status, detail: row.detail, revision: row.revision, created_at: row.created_at, updated_at: row.updated_at,
	payload: JSON.parse(row.payload) as Record<string, unknown>,
});
const isFeature = (value: unknown): value is string => typeof value === "string" && FEATURE_ID.test(value);
const isTrailName = (value: unknown) => typeof value === "string" && value.trim().length >= 1 && value.trim().length <= 100;
const isPoint = (value: unknown) => Array.isArray(value) && value.length === 2 && value.every((n) => typeof n === "number" && Number.isFinite(n)) && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 85;
const featureList = (value: unknown, least: number, most: number) => Array.isArray(value) && value.length >= least && value.length <= most && value.every(isFeature) && new Set(value).size === value.length;

function validPayload(kind: unknown, payload: Record<string, unknown>): boolean {
	switch (kind) {
		case "labels": {
			const positions = payload.positions;
			if (typeof positions !== "object" || positions === null || Array.isArray(positions)) return false;
			const entries = Object.entries(positions);
			return entries.length >= 1 && entries.length <= 200 && entries.every(([id, at]) =>
				isFeature(id) && Array.isArray(at) && at.length === 2 && at.every((value) => typeof value === "number" && Number.isFinite(value)) && Math.abs(at[0]) <= 180 && Math.abs(at[1]) <= 85);
		}
		case "remove": return featureList(payload.feature_ids, 1, 200);
		case "combine": return featureList(payload.feature_ids, 2, 20) && (payload.name === undefined || isTrailName(payload.name));
		case "split": return isFeature(payload.feature_id);
		case "split_all": return true;
		case "cut": {
			// Points along one trail, in order from its start; the piece at `keep` keeps its name and ID, and each piece has a name.
			const { cuts, keep, names } = payload;
			return isFeature(payload.feature_id) && Array.isArray(cuts) && cuts.length >= 1 && cuts.length <= 20 && cuts.every(isPoint)
				&& Number.isInteger(keep) && (keep as number) >= 0 && (keep as number) <= cuts.length
				&& Array.isArray(names) && names.length === cuts.length + 1 && names.every(isTrailName);
		}
		case "cleared": return isFeature(payload.feature_id);
		// Dan's name for a neighbor, on their parcel. Empty shows none. The publisher refuses anything but a neighbor's parcel.
		case "parcel_name": return isFeature(payload.feature_id) && typeof payload.name === "string" && payload.name.trim().length <= PARCEL_NAME_LIMIT;
		case "undo": return typeof payload.revision === "string" && REVISION.test(payload.revision);
		default: return false;
	}
}

/**
 * Asks GitHub to run the publisher: `publish` for queued edits, `nightly` to build live trails now. It answers 204 when it has,
 * and a failure is logged, since the safety net below tries again.
 */
export async function startPublisher(env: PublisherEnv, send: typeof fetch = fetch, mode: "publish" | "nightly" = "publish"): Promise<boolean> {
	if (!env.GITHUB_DISPATCH_TOKEN || !WORKFLOW) return false;
	try {
		const response = await send(WORKFLOW, {
			method: "POST",
			headers: {
				authorization: `Bearer ${env.GITHUB_DISPATCH_TOKEN}`, accept: "application/vnd.github+json",
				"x-github-api-version": "2022-11-28", "user-agent": DEPLOY.user_agent, "content-type": "application/json",
			},
			body: JSON.stringify({ ref: "main", inputs: { mode } }),
		});
		if (response.ok) return true;
		console.error(`Couldn't start the map publisher: GitHub answered ${response.status}`);
	} catch (error) {
		console.error(`Couldn't start the map publisher: ${error}`);
	}
	return false;
}

/**
 * Every five minutes: fails edits a stopped run left applying, and starts the publisher again for edits it should have taken by
 * now, such as when GitHub didn't answer. After an hour it stops trying, so a broken publisher can't run all day; Retry starts it.
 */
export async function nudgePublisher(env: PublisherEnv, now = Date.now(), send: typeof fetch = fetch): Promise<boolean> {
	await env.DB.prepare("UPDATE map_edits SET status = 'failed', detail = 'Publishing was interrupted.', updated_at = ?1 WHERE status = 'applying' AND updated_at < ?2")
		.bind(now, now - STUCK_AFTER).run();
	const waiting = await env.DB.prepare("SELECT COUNT(*) AS count FROM map_edits WHERE status = 'queued' AND updated_at <= ?1 AND updated_at > ?2")
		.bind(now - NUDGE_AFTER, now - NUDGE_UNTIL).first<{ count: number }>();
	return waiting?.count ? startPublisher(env, send) : false;
}

export async function listMapEdits(env: SyncEnv, email: string, now = Date.now()): Promise<Response> {
	if (!isEditor(email)) return Response.json({ can_edit: false, edits: [] });
	try {
		const rows = await env.DB.prepare(
			"SELECT * FROM map_edits WHERE status IN ('queued', 'applying', 'failed') OR (status = 'published' AND updated_at > ?) ORDER BY created_at DESC LIMIT 20",
		).bind(now - RECENT).all<Row>();
		return Response.json({ can_edit: true, edits: rows.results.map(publicEdit) });
	} catch (error) {
		// Until its migration runs, the page just offers no editing.
		if (String(error).includes("no such table")) return Response.json({ can_edit: false, edits: [] });
		throw error;
	}
}

/** Queues one edit. Sending the same ID again changes nothing, so a retried request can't apply twice. */
export async function createMapEdit(request: Request, env: PublisherEnv, email: string, defer: Defer = inline, now = Date.now()): Promise<Response> {
	if (!isEditor(email)) return new Response("Forbidden", { status: 403 });
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const body = await request.json<{ id?: unknown; kind?: unknown; payload?: unknown }>().catch(() => null);
	if (typeof body?.id !== "string" || !UUID.test(body.id) || typeof body.payload !== "object" || body.payload === null) return new Response("Bad edit", { status: 400 });
	if (!validPayload(body.kind, body.payload as Record<string, unknown>)) return new Response("Bad edit", { status: 400 });
	const inserted = await env.DB.prepare(
		"INSERT INTO map_edits (id, owner, kind, payload, status, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, 'queued', ?5, ?5) ON CONFLICT (id) DO NOTHING",
	).bind(body.id, email, body.kind, JSON.stringify(body.payload), now).run();
	if (inserted.meta.changes) defer(startPublisher(env));
	const row = await env.DB.prepare("SELECT * FROM map_edits WHERE id = ?").bind(body.id).first<Row>();
	return Response.json({ edit: publicEdit(row!) });
}

/** Sends a failed edit around again, or puts a finished one away. */
export async function updateMapEdit(env: PublisherEnv, id: string, action: string, email: string, defer: Defer = inline, now = Date.now()): Promise<Response> {
	if (!isEditor(email)) return new Response("Forbidden", { status: 403 });
	if (!UUID.test(id)) return new Response("Bad ID", { status: 400 });
	const change = action === "retry"
		? env.DB.prepare("UPDATE map_edits SET status = 'queued', detail = NULL, updated_at = ?1 WHERE id = ?2 AND status = 'failed'")
		: env.DB.prepare("UPDATE map_edits SET status = 'dismissed', updated_at = ?1 WHERE id = ?2 AND status IN ('failed', 'published')");
	const result = await change.bind(now, id).run();
	if (!result.meta.changes) return new Response("Not found", { status: 404 });
	if (action === "retry") defer(startPublisher(env));
	return new Response(null, { status: 204 });
}
