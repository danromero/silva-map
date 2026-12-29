import { type AccessClaims, type AccessConfig, type CertificateSource, verifyAccessAssertion } from "./access.ts";
import { CHECK_HOST, type CheckEnv, handleCheck } from "./check.ts";
import { CALLBACK, completeConnect, connectPage } from "./connect.ts";
import { LANDING_HOST, handleLanding } from "./landing.ts";
import { pullHikes, purgeDeletedHikes, pushHikes } from "./hikes.ts";
import { type Defer, type PublisherEnv, createMapEdit, listMapEdits, nudgePublisher, updateMapEdit } from "./map-edits.ts";
import type { MapManifest } from "./map-manifest.ts";
import { listNotes, putNote } from "./notes.ts";
import { listRoutes, purgeDeletedRoutes, putRoute } from "./routes.ts";
import { type SyncEnv, getFile, pull, purgeDeleted, push, putFile } from "./sync.ts";
import { getTaskFile, pullTasks, pushTasks, roleOf } from "./tasks.ts";
import { buildTrails, getTrails, seedFromAssets } from "./trails.ts";
import { getZones, putZones } from "./zones.ts";

type PageEnv = SyncEnv & PublisherEnv & { ASSETS: Fetcher };
const DAILY = "0 8 * * *";
export type AppEnv = PageEnv & AccessConfig & CheckEnv;

// The Topographic and Aerial backgrounds, loaded only once someone chooses one.
const TILE_HOSTS = "https://basemap.nationalmap.gov https://server.arcgisonline.com";
const CONTENT_POLICY = [
	"default-src 'none'", "script-src 'self'", "worker-src 'self'", `connect-src 'self' ${TILE_HOSTS}`, `img-src 'self' data: blob: ${TILE_HOSTS}`,
	"style-src 'self' 'unsafe-inline'", "form-action 'self'", "base-uri 'none'", "frame-ancestors 'none'",
].join("; ");

/**
 * How long a browser may keep a response. Only ever private, so nothing is held by a shared cache. Data and pages are never
 * stored. A 304 keeps the copy the browser already has, so it carries the same rule.
 */
export function cachePolicy(request: Request, response: Response, lasting = false): string {
	const path = new URL(request.url).pathname;
	if (!(response.ok || response.status === 304) || (request.method !== "GET" && request.method !== "HEAD")) return "no-store";
	// Named by their content: Vite's bundles, and map files whose address carries the hash this version's manifest gives them.
	if (lasting || path.startsWith("/assets/")) return "private, max-age=31536000, immutable";
	// Photos, named by the hash R2 checks on upload. An hour, so a deleted photo or a removed person's access doesn't linger.
	if (/^\/api\/(tasks\/)?files\/[^/]+$/.test(path)) return "private, max-age=3600";
	// Files without a hash in their address, such as the manifest itself, a phone's downloads and the PDF's sheets: kept, but
	// checked with the server before each use. Until December 1 map files were kept an hour unchecked, so a deploy that changed
	// a style without a new revision showed the old one for that hour.
	if (/^\/(map|terrain|print)\//.test(path)) return "private, no-cache";
	return "no-store";
}

function secured(response: Response, request: Request, lasting = false): Response {
	const result = new Response(response.body, response);
	// Only this page may send a form on to the app's callback address.
	const policy = new URL(request.url).pathname === "/connect" ? CONTENT_POLICY.replace("form-action 'self'", `form-action 'self' ${new URL(CALLBACK).protocol}`) : CONTENT_POLICY;
	result.headers.set("content-security-policy", policy);
	result.headers.set("referrer-policy", "same-origin");
	result.headers.set("cache-control", cachePolicy(request, response, lasting));
	result.headers.set("x-content-type-options", "nosniff");
	result.headers.set("strict-transport-security", "max-age=31536000; includeSubDomains");
	return result;
}

// This version's manifest, read once from its own assets. A Worker version only ever serves its own assets, so a hash checked
// against it can't name another version's file, even while a deploy is rolling out.
let ownManifest: Promise<MapManifest> | null = null;

function manifestOf(assets: Fetcher, origin: string): Promise<MapManifest> {
	ownManifest ??= assets.fetch(new Request(`${origin}/map/manifest.json`)).then(async (response) => {
		if (!response.ok) throw new Error(`manifest.json: ${response.status}`);
		return response.json<MapManifest>();
	});
	ownManifest.catch(() => { ownManifest = null; }); // Asked again next time.
	return ownManifest;
}

/**
 * The page with this version's manifest written into it, so its first map files are asked for without waiting on a request
 * for the manifest (src/client/map-files.ts). A data block, which the content policy doesn't count as a script. The page as
 * it is when the manifest can't be read.
 */
export async function pageWithManifest(page: Response, assets: Fetcher, origin: string): Promise<Response> {
	if (!page.ok || !page.headers.get("content-type")?.startsWith("text/html")) return page;
	let text: string;
	try {
		text = JSON.stringify(await manifestOf(assets, origin)).replaceAll("<", "\\u003c");
	} catch {
		return page;
	}
	return new HTMLRewriter().on("head", {
		element: (head) => { head.append(`<script type="application/json" id="map-manifest">${text}</script>`, { html: true }); },
	}).transform(page);
}

/**
 * Whether a map file's address carries the hash (at least 16 characters of it) this version's manifest gives that file, so
 * the browser may keep it for good. The page asks for map files that way, from the manifest it reads first
 * (src/client/map-files.ts).
 */
export async function hashedMapFile(request: Request, assets: Fetcher): Promise<boolean> {
	const url = new URL(request.url);
	const hash = url.searchParams.get("h");
	if (!hash || hash.length < 16 || !url.pathname.startsWith("/map/") || url.pathname === "/map/manifest.json") return false;
	try {
		const files = (await manifestOf(assets, url.origin)).files;
		return files[decodeURIComponent(url.pathname.slice("/map/".length))]?.sha256.startsWith(hash) ?? false;
	} catch {
		return false; // Until the manifest can be read, the file is only checked before each use.
	}
}

export function resetManifestCacheForTests(): void {
	ownManifest = null;
}

export interface Identity {
	email: string;
	/** A person who logged in, rather than a device using a service token. */
	person: boolean;
}

/**
 * Approvals D1 gave, kept a minute, so the two dozen files a page loads don't each wait on a query. Only approvals are kept:
 * someone just added isn't held up, and a removal takes effect within the minute. Access's own session lasts far longer.
 */
const IDENTITY_KEPT_MS = 60_000;
let identities = new Map<string, { identity: Identity; until: number }>();

export function forgetIdentities(): void {
	identities = new Map();
}

/** Who a verified proof stands for: an approved person, or an approved person's device. */
export async function resolveIdentity(env: Pick<SyncEnv, "DB">, claims: AccessClaims, now = Date.now()): Promise<Identity | null> {
	const key = claims.email ? `person ${claims.email.toLowerCase()}` : claims.common_name ? `device ${claims.common_name}` : null;
	if (!key) return null;
	const kept = identities.get(key);
	if (kept && kept.until > now) return kept.identity;
	identities.delete(key);
	const identity = await lookUpIdentity(env, claims);
	if (identity) identities.set(key, { identity, until: now + IDENTITY_KEPT_MS });
	return identity;
}

async function lookUpIdentity(env: Pick<SyncEnv, "DB">, claims: AccessClaims): Promise<Identity | null> {
	if (claims.email) {
		const row = await env.DB.prepare("SELECT email FROM allowed_emails WHERE email = ?").bind(claims.email.toLowerCase()).first<{ email: string }>();
		return row ? { email: row.email, person: true } : null;
	}
	if (claims.common_name) {
		const row = await env.DB.prepare(
			"SELECT allowed_emails.email FROM device_tokens JOIN allowed_emails ON allowed_emails.email = device_tokens.email WHERE client_id = ?",
		).bind(claims.common_name).first<{ email: string }>();
		return row ? { email: row.email, person: false } : null;
	}
	return null;
}

/** The checks every request passes before anything else runs. */
export async function authorize(request: Request, env: AppEnv, source?: CertificateSource): Promise<Identity | null> {
	const claims = await verifyAccessAssertion(request.headers.get("cf-access-jwt-assertion"), env, source);
	return claims ? resolveIdentity(env, claims) : null;
}

export async function handle(request: Request, env: PageEnv, identity: Identity, defer: Defer = (work) => void work): Promise<Response> {
	const { email } = identity;
	const url = new URL(request.url);
	const route = `${request.method} ${url.pathname}`;

	// The zone also forces this. It's repeated so a settings change can't expose anything.
	if (url.protocol !== "https:") {
		url.protocol = "https:";
		return Response.redirect(url.toString(), 308);
	}
	if (request.method !== "GET" && request.method !== "HEAD") {
		const origin = request.headers.get("origin");
		if (origin && origin !== url.origin) return new Response("Forbidden", { status: 403 });
	}
	if (url.pathname === "/connect") {
		// A device already has a token, and handing one out takes a person who just logged in.
		if (!identity.person) return new Response("Forbidden", { status: 403 });
		if (request.method === "GET") return connectPage(email);
		if (request.method === "POST") return completeConnect(env, email);
		return new Response("Not found", { status: 404 });
	}
	const file = /^\/api\/files\/([^/]+)$/.exec(url.pathname)?.[1];
	if (file && request.method === "PUT") return putFile(request, env, file, email);
	if (file && request.method === "GET") return getFile(env, file, email);
	const taskFile = /^\/api\/tasks\/files\/([^/]+)$/.exec(url.pathname)?.[1];
	if (taskFile && request.method === "GET") return getTaskFile(env, taskFile, email);
	const routeId = /^\/api\/routes\/([^/]+)$/.exec(url.pathname)?.[1];
	if (routeId && request.method === "PUT") return putRoute(request, env, routeId, email);
	const noteId = /^\/api\/notes\/([^/]+)$/.exec(url.pathname)?.[1];
	if (noteId && request.method === "PUT") {
		let featureId: string;
		try {
			featureId = decodeURIComponent(noteId);
		} catch {
			return new Response("Bad ID", { status: 400 }); // A stray "%" isn't an ID, and shouldn't be a 500.
		}
		return putNote(request, env, featureId, email);
	}
	const editAction = /^\/api\/map-edits\/([^/]+)\/(retry|dismiss)$/.exec(url.pathname);
	if (editAction && request.method === "POST") return updateMapEdit(env, editAction[1], editAction[2], email, defer);
	switch (route) {
		case "GET /api/me": return Response.json({ email, role: await roleOf(env, email) });
		case "GET /api/tasks": return pullTasks(env, url, email);
		case "POST /api/tasks": return pushTasks(request, env, email);
		case "GET /api/sync": return pull(env, url, email);
		case "POST /api/sync": return push(request, env, email);
		case "GET /api/hikes": return pullHikes(env, url, email);
		case "POST /api/hikes": return pushHikes(request, env, email);
		case "GET /api/routes": return listRoutes(env, email);
		case "GET /api/notes": return listNotes(env, email);
		case "GET /api/map-edits": return listMapEdits(env, email);
		case "POST /api/map-edits": return createMapEdit(request, env, email, defer);
		case "GET /api/zones": return getZones(env, email);
		case "GET /api/trails": return getTrails(env, url, seedFromAssets(env.ASSETS, url.origin));
		case "POST /api/trails/build": return buildTrails(env, email);
		case "PUT /api/zones": return putZones(request, env, email);
	}
	if (url.pathname.startsWith("/api/")) return new Response("Not found", { status: 404 });
	if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) return pageWithManifest(await env.ASSETS.fetch(request), env.ASSETS, url.origin);
	if (request.method === "GET" || request.method === "HEAD") return env.ASSETS.fetch(request);
	return new Response("Not found", { status: 404 });
}

export const worker = {
	async fetch(request, env, ctx) {
		const { hostname } = new URL(request.url);
		// These hostnames have no Access gate, and nothing past these lines is reachable from them.
		if (hostname === LANDING_HOST) return handleLanding(request);
		if (hostname === CHECK_HOST) return secured(await handleCheck(request, env), request);
		// Access stops strangers before this runs. Checked again so removing it by mistake fails closed.
		const identity = await authorize(request, env);
		if (!identity) return secured(new Response("Forbidden", { status: 403 }), request);
		const [response, lasting] = await Promise.all([handle(request, env, identity, (work) => ctx.waitUntil(work)), hashedMapFile(request, env.ASSETS)]);
		return secured(response, request, lasting);
	},
	async scheduled(controller, env) {
		if (controller.cron === DAILY) {
			await purgeDeleted(env);
			await purgeDeletedRoutes(env);
			await purgeDeletedHikes(env);
		}
		await nudgePublisher(env);
	},
} satisfies ExportedHandler<AppEnv>;

export default worker;
