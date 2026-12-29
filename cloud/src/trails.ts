/**
 * Live trails (plans/live-trails-plan.md). Serves D1's trails document once there is one, and until then the shipped revision's,
 * bundled by the build as /trails/seed.json, as version 0 (step 1). Build Now starts the nightly build (step 3).
 */

import { type PublisherEnv, startPublisher } from "./map-edits.ts";
import type { SyncEnv } from "./sync.ts";
import { clientView, type TrailDocument } from "./trail-document.ts";
import { isEditor } from "./deploy.ts";

export type SeedLoader = () => Promise<TrailDocument>;

interface Row { document: string; version: number }

/** The seed the build wrote beside the page's files. */
export function seedFromAssets(assets: Fetcher, origin: string): SeedLoader {
	return async () => {
		const response = await assets.fetch(new Request(`${origin}/trails/seed.json`));
		if (!response.ok) throw new Error(`trails seed: ${response.status}`);
		return response.json() as Promise<TrailDocument>;
	};
}

async function current(env: SyncEnv, seed: SeedLoader): Promise<{ document: TrailDocument; version: number; live: boolean }> {
	try {
		const row = await env.DB.prepare("SELECT document, version FROM trails WHERE id = 1").first<Row>();
		if (row) return { document: JSON.parse(row.document) as TrailDocument, version: row.version, live: true };
	} catch (error) {
		if (!String(error).includes("no such table")) throw error;
	}
	return { document: await seed(), version: 0, live: false };
}

/**
 * The trails as the maps draw them. `tag` changes with every saved edit and with every deploy of a new revision, so a page
 * can send it back as `since` and get 204 when nothing changed.
 */
export async function getTrails(env: SyncEnv, url: URL, seed: SeedLoader): Promise<Response> {
	const { document, version, live } = await current(env, seed);
	const tag = `${document.revision}:${version}`;
	if (url.searchParams.get("since") === tag) return new Response(null, { status: 204 });
	return Response.json({ tag, version, revision: document.revision, live, ...clientView(document) });
}

/**
 * Build Now: the nightly build, started at once (scripts/nightly_build.py, step 3 of plans/live-trails-plan.md). It writes the
 * live trails into a map revision with its PDF, GIS and phone files, or does nothing when nothing changed. Only the editor can.
 */
export async function buildTrails(env: PublisherEnv, email: string, send: typeof fetch = fetch): Promise<Response> {
	if (!isEditor(email)) return new Response("Forbidden", { status: 403 });
	if (!env.GITHUB_DISPATCH_TOKEN) return Response.json({ started: false, error: "The build can't be started from here yet." }, { status: 503 });
	const started = await startPublisher(env, send, "nightly");
	return Response.json({ started }, { status: started ? 202 : 502 });
}
