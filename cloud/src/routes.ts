/** Routes built on the hosted map: a named list of trail segments, private to the person who saved it. */

import { MAX_BODY_BYTES, type SyncEnv } from "./sync.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const FEATURE_ID = /^[A-Za-z0-9:_.-]{1,100}$/;
const REVISION = /^v\d{4}$/;
const NAME_LIMIT = 120;
const MAX_SEGMENTS = 200;
const MAX_POINTS = 50_000;
const PURGE_AFTER = 30 * 24 * 60 * 60_000;

interface Segment {
	feature_id: string;
	name: string;
	traversals: 1 | 2;
	length_m: number;
	geometry: { type: "LineString"; coordinates: [number, number][] };
}

interface RouteInput {
	name: string;
	map_revision: string;
	segments: Segment[];
	deleted: boolean;
	base_version: number;
}

interface Row {
	id: string; owner: string; name: string; map_revision: string; segments: string;
	created_at: number; updated_at: number; deleted_at: number | null; version: number;
}

const finite = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);

function parseSegment(value: unknown): Segment | null {
	if (typeof value !== "object" || value === null) return null;
	const v = value as Record<string, unknown>;
	if (typeof v.feature_id !== "string" || !FEATURE_ID.test(v.feature_id)) return null;
	if (typeof v.name !== "string" || v.name.length === 0 || v.name.length > NAME_LIMIT) return null;
	if (v.traversals !== 1 && v.traversals !== 2) return null;
	if (!finite(v.length_m) || v.length_m < 0 || v.length_m > 100_000) return null;
	const geometry = v.geometry as Record<string, unknown> | null;
	if (typeof geometry !== "object" || geometry === null || geometry.type !== "LineString" || !Array.isArray(geometry.coordinates)) return null;
	const points = geometry.coordinates as unknown[];
	if (points.length < 2 || points.length > MAX_POINTS) return null;
	const coordinates: [number, number][] = [];
	for (const point of points) {
		if (!Array.isArray(point) || point.length < 2) return null;
		const [longitude, latitude] = point;
		if (!finite(longitude) || Math.abs(longitude) > 180 || !finite(latitude) || Math.abs(latitude) > 90) return null;
		coordinates.push([longitude, latitude]);
	}
	return { feature_id: v.feature_id, name: v.name, traversals: v.traversals, length_m: v.length_m, geometry: { type: "LineString", coordinates } };
}

function parseRoute(value: unknown): RouteInput | null {
	if (typeof value !== "object" || value === null) return null;
	const v = value as Record<string, unknown>;
	if (typeof v.name !== "string" || v.name.trim().length === 0 || v.name.length > NAME_LIMIT) return null;
	if (typeof v.map_revision !== "string" || !REVISION.test(v.map_revision)) return null;
	if (!Array.isArray(v.segments) || v.segments.length === 0 || v.segments.length > MAX_SEGMENTS) return null;
	if (v.deleted !== undefined && typeof v.deleted !== "boolean") return null;
	if (!Number.isSafeInteger(v.base_version) || (v.base_version as number) < 0) return null;
	const segments = v.segments.map(parseSegment);
	if (segments.some((segment) => segment === null)) return null;
	const valid = segments as Segment[];
	// A trail appears once; walking it again is its traversal count.
	if (new Set(valid.map((segment) => segment.feature_id)).size !== valid.length) return null;
	if (valid.reduce((sum, segment) => sum + segment.geometry.coordinates.length, 0) > MAX_POINTS) return null;
	return { name: v.name.trim(), map_revision: v.map_revision, segments: valid, deleted: v.deleted === true, base_version: v.base_version as number };
}

function publicRoute(row: Row) {
	return {
		id: row.id, name: row.name, map_revision: row.map_revision, segments: JSON.parse(row.segments) as Segment[],
		created_at: row.created_at, updated_at: row.updated_at, deleted: row.deleted_at !== null, version: row.version,
	};
}

export async function listRoutes(env: SyncEnv, email: string): Promise<Response> {
	const rows = await env.DB.prepare("SELECT * FROM routes WHERE owner = ? AND deleted_at IS NULL ORDER BY name COLLATE NOCASE").bind(email).all<Row>();
	return Response.json({ routes: rows.results.map(publicRoute) });
}

/** Creates, edits, deletes or restores one route. A write based on an older version gets the current one back instead. */
export async function putRoute(request: Request, env: SyncEnv, id: string, email: string, now = Date.now()): Promise<Response> {
	if (!UUID.test(id)) return new Response("Bad ID", { status: 400 });
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const route = parseRoute(await request.json().catch(() => null));
	if (!route) return new Response("Bad route", { status: 400 });
	const segments = JSON.stringify(route.segments);
	const deletedAt = route.deleted ? now : null;
	const written = route.base_version === 0
		? await env.DB.prepare(
			`INSERT INTO routes (id, owner, name, map_revision, segments, created_at, updated_at, deleted_at, version)
			 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?6, ?7, 1) ON CONFLICT (id) DO NOTHING RETURNING *`,
		).bind(id, email, route.name, route.map_revision, segments, now, deletedAt).first<Row>()
		: await env.DB.prepare(
			`UPDATE routes SET name = ?1, map_revision = ?2, segments = ?3, updated_at = ?4, deleted_at = ?5, version = version + 1
			 WHERE id = ?6 AND owner = ?7 AND version = ?8 RETURNING *`,
		).bind(route.name, route.map_revision, segments, now, deletedAt, id, email, route.base_version).first<Row>();
	if (written) return Response.json({ route: publicRoute(written) });
	const current = await env.DB.prepare("SELECT * FROM routes WHERE id = ? AND owner = ?").bind(id, email).first<Row>();
	// Another person's route reads the same as one that doesn't exist.
	if (!current) return new Response("Not found", { status: 404 });
	return Response.json({ route: publicRoute(current) }, { status: 409 });
}

/** Removes routes 30 days after they were deleted. */
export async function purgeDeletedRoutes(env: SyncEnv, now = Date.now()): Promise<void> {
	await env.DB.prepare("DELETE FROM routes WHERE deleted_at <= ?").bind(now - PURGE_AFTER).run();
}
