/**
 * The hosted map's server, inside the page, for the public demo (scripts/build_demo_site.cjs). The site is only files: there's no
 * Worker, database, sign-in or secret behind it, and nothing a visitor does is sent anywhere. The page's own requests to /api are
 * answered here by the Worker's real handlers (src/index.ts), over SQLite in the tab's memory, so its rules and roles hold.
 */

import initSqlJs, { type Database } from "sql.js";
import { handle } from "../src/index.ts";
import { EditRefused } from "../src/trail-edits.ts";
import { clientView } from "../src/trail-document.ts";
import { layoutFor, type MapState, type Package, parcelsFor, publish, withDistances } from "./publish.ts";
import { type Records, seedRecords } from "./seed.ts";
import { d1, r2 } from "./sqlite.ts";

export interface DemoData {
	/** Changes with the map, its records or the database's shape, so a tab's copy from an earlier build isn't read by this one. */
	build: string;
	/** Every migration's statements, in order. */
	statements: string[];
	records: Records;
}

export interface DemoOptions {
	data: DemoData;
	/** Where sql.js's WebAssembly is. */
	wasm: string;
	/** The page's real fetch, for the site's own files. */
	fetch: typeof fetch;
	/** The tab's copy, base64, or null to start from the pack's records. */
	saved: string | null;
	/** Keeps the tab's copy after a change. */
	keep: (bytes: Uint8Array) => void;
}

/** The address the handlers see. They only want HTTPS and one origin, so the site works at any address, a local one included. */
const ORIGIN = "https://demo.example";
/** Undo needs the map before the newest. A few more cost little; all of them would fill the tab's storage. */
const STATES_KEPT = 4;

export async function createDemoServer({ data, wasm, fetch, saved, keep }: DemoOptions) {
	const json = async <T>(path: string): Promise<T> => {
		const response = await fetch(path);
		if (!response.ok) throw new Error(`${path}: ${response.status}`);
		return response.json() as Promise<T>;
	};
	const [sql, manifest, trails, layout, parcels] = await Promise.all([
		initSqlJs({ locateFile: () => wasm }),
		json<{ revision: string }>("/map/manifest.json"),
		json<Package["document"]>("/trails/seed.json"),
		json<Package["layout"]>("/map/native/layout.json"),
		json<Package["parcels"]>("/map/native/parcels.geojson").catch(() => ({ features: [] })),
	]);
	const document = withDistances(trails, layout);
	const from: Package = { document, layout, parcels };

	let db: Database, env: Parameters<typeof handle>[1], states: MapState[];

	function open(bytes?: Uint8Array): void {
		db = new sql.Database(bytes);
		env = { DB: d1(db), FILES: r2(db) } as unknown as typeof env;
	}

	/** The Worker's answer to one request. A plain object stands in for Request, which won't let a page name a body's length. */
	async function call(who: string, method: string, path: string, body?: string | Uint8Array, type?: string): Promise<Response> {
		const bytes = typeof body === "string" ? new TextEncoder().encode(body) : body;
		const headers = new Headers({ ...(type ? { "content-type": type } : {}), ...(bytes ? { "content-length": String(bytes.length) } : {}) });
		const request = { method, url: `${ORIGIN}${path}`, headers, body: bytes, json: async () => JSON.parse(new TextDecoder().decode(bytes)) as unknown };
		return handle(request as unknown as Parameters<typeof handle>[0], env, { email: who, person: true });
	}

	function saveStates(): void {
		states = states.slice(-STATES_KEPT);
		db.run("INSERT OR REPLACE INTO demo_map (id, states) VALUES (1, ?)", [JSON.stringify(states)]);
	}

	async function fresh(): Promise<void> {
		open();
		for (const statement of data.statements) db.run(statement);
		db.run("CREATE TABLE demo_map (id INTEGER PRIMARY KEY, states TEXT NOT NULL)");
		for (const { email, name, role } of data.records.people ?? []) db.run("INSERT INTO allowed_emails (email, name, role, added_at) VALUES (?, ?, ?, ?)", [email, name, role, Date.now()]);
		states = [{ revision: manifest.revision, document, places: {}, parcels: {} }];
		saveStates();
		await seedRecords(data.records, clientView(document).trails.features, manifest.revision, call);
	}

	let restored = false;
	if (saved) {
		try {
			open(Uint8Array.from(atob(saved), (c) => c.charCodeAt(0)));
			states = JSON.parse(String(db!.exec("SELECT states FROM demo_map WHERE id = 1")[0].values[0][0])) as MapState[];
			restored = true;
		} catch (error) {
			console.warn("This tab's copy of the demo couldn't be read, so it starts again.", error);
		}
	}
	if (!restored) await fresh();

	/** Every queued edit made into a revision, oldest first. */
	function publishQueued(): void {
		for (const [id, kind, payload] of db.exec("SELECT id, kind, payload FROM map_edits WHERE status = 'queued' ORDER BY created_at")[0]?.values ?? []) {
			const mark = (status: string, detail: string | null, revision: string | null) =>
				db.run("UPDATE map_edits SET status = ?, detail = ?, revision = ?, updated_at = ? WHERE id = ?", [status, detail, revision, Date.now(), id]);
			try {
				states.push(publish(states, { kind: String(kind), payload: JSON.parse(String(payload)) as Record<string, unknown> }, from));
				saveStates();
				mark("published", null, states.at(-1)!.revision);
			} catch (error) {
				if (!(error instanceof EditRefused)) console.error(error);
				mark("failed", error instanceof EditRefused ? error.message : "The demo couldn't make that edit.", null);
			}
		}
	}

	/** The files an edit made here changes, or null for the site's own copy. */
	function mapFile(path: string): Response | null {
		const state = states.at(-1)!;
		if (state.revision === manifest.revision) return null;
		if (path === "/map/manifest.json") return Response.json({ ...manifest, revision: state.revision });
		if (path === "/map/native/layout.json") return Response.json(layoutFor(state, from));
		if (path === "/map/native/parcels.geojson") return Response.json(parcelsFor(state, from));
		return null;
	}

	async function api(who: string, method: string, path: string, body?: string, type?: string): Promise<Response> {
		const { pathname } = new URL(path, ORIGIN);
		if (method === "GET" && pathname === "/api/trails") {
			const state = states.at(-1)!;
			return Response.json({ tag: state.revision, version: 0, revision: state.revision, live: true, ...clientView(state.document) });
		}
		let answer = await call(who, method, path, body, type);
		if (method === "GET") return answer;
		if (answer.ok && pathname.startsWith("/api/map-edits")) {
			publishQueued();
			// The edit as it now stands, so the page needn't wait to be told it's published.
			if (pathname === "/api/map-edits") answer = await call(who, method, path, body, type);
		}
		keep(db.export());
		return answer;
	}

	return { api, mapFile, people: (data.records.people ?? []) as { email: string; name: string; role: string }[] };
}
