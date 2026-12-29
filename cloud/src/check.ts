/**
 * The one public route: whether an address is approved, so the app knows where to send someone.
 * It says only yes or no, stores and logs nothing typed into it, and is reached on its own hostname.
 * That hostname serves nothing else, so requests there never reach data, files or pages.
 */

import { DEPLOY } from "./deploy.ts";

/** [deploy] check_host; empty for none. */
export const CHECK_HOST = DEPLOY.check_host;
const MAX_BODY_BYTES = 512;

export interface CheckEnv {
	DB: D1Database;
	CHECK_LIMIT: { limit(options: { key: string }): Promise<{ success: boolean }> };
}

export async function handleCheck(request: Request, env: CheckEnv): Promise<Response> {
	const url = new URL(request.url);
	if (request.method !== "POST" || url.pathname !== "/v1/check") return new Response("Not found", { status: 404 });
	const { success } = await env.CHECK_LIMIT.limit({ key: request.headers.get("cf-connecting-ip") ?? "unknown" });
	if (!success) return new Response("Too many requests", { status: 429 });
	if (!request.headers.get("content-type")?.startsWith("application/json")) return new Response("Expected JSON", { status: 415 });
	const length = Number(request.headers.get("content-length") ?? MAX_BODY_BYTES + 1);
	if (!(length <= MAX_BODY_BYTES)) return new Response("Too large", { status: 413 });
	const body = await request.json<{ email?: unknown }>().catch(() => null);
	const email = typeof body?.email === "string" ? body.email.trim().toLowerCase() : "";
	if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return Response.json({ approved: false });
	const row = await env.DB.prepare("SELECT 1 FROM allowed_emails WHERE email = ?").bind(email).first();
	return Response.json({ approved: row !== null });
}
