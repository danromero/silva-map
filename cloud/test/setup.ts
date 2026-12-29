import { env as workerEnv } from "cloudflare:workers";
import type { SyncEnv } from "../src/sync.ts";
import signIn from "../migrations/0001_sign_in.sql?raw";
import sync from "../migrations/0002_sync.sql?raw";
import identity from "../migrations/0003_access_identity.sql?raw";
import perUser from "../migrations/0004_per_user.sql?raw";
import routes from "../migrations/0005_routes.sql?raw";
import hikes from "../migrations/0006_hikes.sql?raw";
import zones from "../migrations/0007_zones.sql?raw";
import notes from "../migrations/0008_notes.sql?raw";
import mapEdits from "../migrations/0009_map_edits.sql?raw";
import tasks from "../migrations/0010_tasks.sql?raw";

const bindings = workerEnv as unknown as SyncEnv;

/** The property's owner, who assigns work. The migrations add nobody. */
export const OWNER = "landowner@example.com";

/** Applies the real migrations in order, so tests can't drift from them. */
export async function resetDatabase() {
	const tables = ["sessions", "login_requests", "rate_limits", "allowed_emails", "device_tokens", "waypoints", "waypoint_history", "sync_sequence", "routes", "hikes", "hike_history", "zones", "zones_history", "notes", "map_edits", "tasks", "task_completions"];
	for (const table of tables) await bindings.DB.prepare(`DROP TABLE IF EXISTS ${table}`).run();
	for (const schema of [signIn, sync, identity, perUser, routes, hikes, zones, notes, mapEdits, tasks]) {
		const statements = schema.replace(/--.*$/gm, "").split(/;\s*(?=CREATE|INSERT|DROP|ALTER|UPDATE)/).map((s) => s.trim().replace(/;$/, "")).filter(Boolean);
		for (const statement of statements) await bindings.DB.prepare(statement).run();
	}
	await bindings.DB.prepare("INSERT INTO allowed_emails (email, added_at, role, name) VALUES (?, 0, 'assigner', 'Dan')").bind(OWNER).run();
	const files = await bindings.FILES.list();
	for (const file of files.objects) await bindings.FILES.delete(file.key);
}

export const testEnv = () => ({ DB: bindings.DB, FILES: bindings.FILES, CHECK_LIMIT: { limit: async () => ({ success: true }) }, ASSETS: { fetch: async () => new Response("file") } as unknown as Fetcher });
