import { beforeEach, describe, expect, it } from "vitest";
import { handleCheck } from "../src/check.ts";
import { worker, type AppEnv } from "../src/index.ts";
import { DEPLOY } from "../src/deploy.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";

// The fixture's check host (test/deploy.fixture.json).
const HOST = `https://${DEPLOY.check_host}`;
let allowed = true;
let limitKeys: string[] = [];
const env = () => ({ ...testEnv(), ACCESS_TEAM_DOMAIN: "https://team.example.com", ACCESS_AUD: "aud",
	CHECK_LIMIT: { limit: async ({ key }: { key: string }) => { limitKeys.push(key); return { success: allowed }; } } }) as AppEnv;

function check(email: unknown, init: RequestInit = {}) {
	const body = JSON.stringify({ email });
	return new Request(`${HOST}/v1/check`, { method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length), "cf-connecting-ip": "203.0.113.1" }, ...init });
}

beforeEach(async () => {
	await resetDatabase();
	allowed = true;
	limitKeys = [];
});

describe("the address check", () => {
	it("answers yes for an approved address, in any case and spacing", async () => {
		for (const email of [OWNER, "  LandOwner@Example.com "]) {
			expect(await (await worker.fetch(check(email), env())).json()).toEqual({ approved: true });
		}
	});

	it("answers no for anything else, with no other detail", async () => {
		for (const email of ["someone@example.com", "not an email", "", 12, null, "' OR 1=1 --@example.com", "a@b"]) {
			const response = await worker.fetch(check(email), env());
			expect(response.status).toBe(200);
			expect(await response.text()).toBe(JSON.stringify({ approved: false }));
		}
	});

	it("stores nothing about what was typed", async () => {
		const db = env().DB;
		const count = "SELECT (SELECT COUNT(*) FROM allowed_emails) a, (SELECT COUNT(*) FROM waypoints) w";
		const before = await db.prepare(count).first();
		await worker.fetch(check("someone@example.com"), env());
		expect(await db.prepare(count).first()).toEqual(before);
	});

	it("rate limits per network, before looking anything up", async () => {
		allowed = false;
		const response = await handleCheck(check(OWNER), env());
		expect(response.status).toBe(429);
		expect(await response.text()).not.toContain("approved");
		expect(limitKeys).toEqual(["203.0.113.1"]);
	});

	it("refuses other methods, types and oversized bodies", async () => {
		expect((await worker.fetch(new Request(`${HOST}/v1/check`), env())).status).toBe(404);
		expect((await worker.fetch(check("a@example.com", { headers: { "content-type": "text/plain", "content-length": "9" } }), env())).status).toBe(415);
		expect((await worker.fetch(check("a@example.com", { headers: { "content-type": "application/json", "content-length": "99999" } }), env())).status).toBe(413);
	});

	it("serves nothing else on this hostname, whatever is asked for", async () => {
		const seen: string[] = [];
		const full = { ...env(), ASSETS: { fetch: async (r: Request) => { seen.push(r.url); return new Response("file"); } } as unknown as Fetcher };
		for (const path of ["/", "/index.html", "/map/native/trails.geojson", "/map/woodland.png", "/api/me", "/api/sync", "/connect", "/api/files/abc"]) {
			for (const method of ["GET", "POST", "PUT"]) {
				const response = await worker.fetch(new Request(HOST + path, { method, headers: { "cf-access-jwt-assertion": "x" } }), full);
				expect(response.status).toBe(404);
				expect(await response.text()).toBe("Not found");
			}
		}
		expect(seen).toEqual([]);
	});

	it("isn't available on the gated hostname without a proof", async () => {
		const response = await worker.fetch(new Request("https://map.example.com/v1/check", { method: "POST" }), env());
		expect(response.status).toBe(403);
	});

	it("sets safe headers", async () => {
		const response = await worker.fetch(check("a@example.com"), env());
		expect(response.headers.get("cache-control")).toBe("no-store");
		expect(response.headers.get("access-control-allow-origin")).toBeNull();
	});
});
