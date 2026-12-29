import { beforeAll, beforeEach, describe, expect, it } from "vitest";
import { type CertificateSource, resetAccessCacheForTests, verifyAccessAssertion } from "../src/access.ts";
import { authorize, cachePolicy, forgetIdentities, handle, hashedMapFile, pageWithManifest, resetManifestCacheForTests, resolveIdentity, worker, type AppEnv } from "../src/index.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";
import { DEPLOY } from "../src/deploy.ts";

const TEAM = "https://team.example.com";
const config = { ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: "app-aud" };
let keys: CryptoKeyPair;
let other: CryptoKeyPair;
let source: CertificateSource;
const generate = () => crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]) as Promise<CryptoKeyPair>;
const b64 = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
const json = (value: unknown) => b64(new TextEncoder().encode(JSON.stringify(value)));

async function token(claims: Record<string, unknown> = {}, header: Record<string, unknown> = {}, signer = keys.privateKey) {
	const head = json({ alg: "RS256", kid: "k1", ...header });
	const body = json({ iss: TEAM, aud: ["app-aud"], exp: Date.now() / 1000 + 60, ...claims });
	const signature = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", signer, new TextEncoder().encode(`${head}.${body}`));
	return `${head}.${body}.${b64(new Uint8Array(signature))}`;
}

beforeAll(async () => {
	keys = await generate();
	other = await generate();
	const jwk = await crypto.subtle.exportKey("jwk", keys.publicKey) as JsonWebKey;
	source = async () => [{ kid: "k1", key: jwk }];
});
beforeEach(resetAccessCacheForTests);

describe("the Access proof", () => {
	it("accepts a valid token and returns its identity", async () => {
		expect(await verifyAccessAssertion(await token({ email: "a@example.com" }), config, source)).toMatchObject({ email: "a@example.com" });
	});
	it.each([
		["missing", async () => null],
		["garbage", async () => "abc"],
		["expired", () => token({ exp: Date.now() / 1000 - 1 })],
		["without an expiry", () => token({ exp: undefined })],
		["not yet valid", () => token({ nbf: Date.now() / 1000 + 60 })],
		["for another application", () => token({ aud: ["other"] })],
		["from another team", () => token({ iss: "https://evil.example.com" })],
		["signed by another key", () => token({}, {}, other.privateKey)],
		["with an unknown key", () => token({}, { kid: "k2" })],
		["claiming no algorithm", () => token({}, { alg: "none" })],
		["claiming another algorithm", () => token({}, { alg: "HS256" })],
	])("refuses a token that's %s", async (_name, make) => {
		expect(await verifyAccessAssertion(await make(), config, source)).toBeNull();
	});
	it("accepts a session from before the team's rename, signed by its keys, until the last such session has ended", async () => {
		const old = await token({ iss: DEPLOY.access_retired_issuers[0], email: "a@example.com", exp: Date.UTC(2030, 6, 1) / 1000 });
		expect(await verifyAccessAssertion(old, config, source, Date.UTC(2030, 4, 2))).toMatchObject({ email: "a@example.com" });
		expect(await verifyAccessAssertion(old, config, source, Date.UTC(2030, 5, 1))).toBeNull();
		const forged = await token({ iss: DEPLOY.access_retired_issuers[0] }, {}, other.privateKey);
		expect(await verifyAccessAssertion(forged, config, source, Date.UTC(2030, 4, 2))).toBeNull();
	});
	it("refuses a token with an altered payload", async () => {
		const [head, , signature] = (await token()).split(".");
		const forged = `${head}.${json({ iss: TEAM, aud: ["app-aud"], exp: Date.now() / 1000 + 9999, email: "evil@example.com" })}.${signature}`;
		expect(await verifyAccessAssertion(forged, config, source)).toBeNull();
	});
	it("fails closed when the signing keys can't be fetched", async () => {
		const down: CertificateSource = async () => { throw new Error("down"); };
		expect(await verifyAccessAssertion(await token(), config, down)).toBeNull();
	});
	it("blocks the whole Worker without a proof, even for the sign-in page", async () => {
		const env = { ...testEnv(), ...config };
		for (const path of ["/", "/api/me", "/api/sync", "/anything"]) {
			const response = await worker.fetch(new Request(`https://map.example.com${path}`), env);
			expect(response.status).toBe(403);
			expect(response.headers.get("cache-control")).toBe("no-store");
		}
	});
});

describe("who a proof stands for", () => {
	const person = { email: OWNER, person: true };
	const device = { email: OWNER, person: false };
	const env = () => ({ ...testEnv(), ...config }) as AppEnv;
	const request = (assertion: string) => new Request("https://map.example.com/api/me", { headers: { "cf-access-jwt-assertion": assertion } });
	beforeEach(async () => {
		forgetIdentities();
		await resetDatabase();
	});

	it("accepts an approved person, in any case", async () => {
		expect(await authorize(request(await token({ email: "LandOwner@Example.com" })), env(), source)).toEqual({ email: OWNER, person: true });
	});

	it("refuses a valid proof for an address that isn't approved, as if Access were misconfigured", async () => {
		expect(await authorize(request(await token({ email: "someone@example.com" })), env(), source)).toBeNull();
	});

	it("refuses a valid proof with no identity at all", async () => {
		expect(await authorize(request(await token()), env(), source)).toBeNull();
	});

	it("refuses a service token that isn't registered as a device", async () => {
		expect(await authorize(request(await token({ common_name: "unknown.access" })), env(), source)).toBeNull();
	});

	it("maps a registered device to its person, and ends when that person is removed", async () => {
		const db = env().DB;
		await db.prepare("INSERT INTO device_tokens (client_id, email, name, added_at) VALUES ('phone.access', ?, 'iPhone', 0)").bind(OWNER).run();
		const proof = request(await token({ common_name: "phone.access" }));
		expect(await authorize(proof, env(), source)).toEqual({ email: OWNER, person: false });
		await db.prepare("DELETE FROM allowed_emails WHERE email = ?").bind(OWNER).run();
		forgetIdentities(); // As a minute later.
		expect(await authorize(proof, env(), source)).toBeNull();
		expect((await db.prepare("SELECT COUNT(*) AS n FROM device_tokens").first<{ n: number }>())!.n).toBe(0);
	});

	it("keeps an approval a minute, and asks again after", async () => {
		const db = env().DB;
		let asked = 0;
		const counting = { ...env(), DB: { prepare: (sql: string) => { asked++; return db.prepare(sql); } } } as unknown as AppEnv;
		const claims = { email: OWNER };
		expect(await resolveIdentity(counting, claims, 1_000)).toEqual(person);
		expect(await resolveIdentity(counting, { email: OWNER.toUpperCase() }, 30_000)).toEqual(person);
		expect(asked).toBe(1);
		await db.prepare("DELETE FROM allowed_emails WHERE email = ?").bind(OWNER).run();
		expect(await resolveIdentity(counting, claims, 61_001)).toBeNull();
		expect(asked).toBe(2);
		// A refusal isn't kept, so someone just added gets in at once.
		await db.prepare("INSERT INTO allowed_emails (email, added_at) VALUES (?, 0)").bind(OWNER).run();
		expect(await resolveIdentity(counting, claims, 61_002)).toEqual(person);
	});

	it("sets safe headers on every response", async () => {
		const response = await worker.fetch(new Request("https://map.example.com/"), env());
		expect(response.headers.get("referrer-policy")).toBe("same-origin");
		expect(response.headers.get("content-security-policy")).toContain("default-src 'none'");
		expect(response.headers.get("cache-control")).toBe("no-store");
	});

	it("serves files only after the identity check, and never for an API path", async () => {
		const seen: string[] = [];
		const assets = { fetch: async (r: Request) => { seen.push(new URL(r.url).pathname); return new Response("file"); } } as unknown as Fetcher;
		const withAssets = { ...env(), ASSETS: assets };
		for (const path of ["/", "/map/native/trails.geojson", "/map/woodland.png", "/assets/x.js"]) {
			expect((await worker.fetch(new Request(`https://map.example.com${path}`), withAssets)).status).toBe(403);
		}
		expect(seen).toEqual([]);
		expect((await handle(new Request("https://map.example.com/map/woodland.png"), withAssets, person)).status).toBe(200);
		expect((await handle(new Request("https://map.example.com/api/unknown"), withAssets, person)).status).toBe(404);
		expect(seen).toEqual(["/map/woodland.png"]);
	});

	it("redirects plain HTTP, and checks the origin on every method that changes things", async () => {
		const plain = await handle(new Request("http://map.example.com/api/me"), env(), person);
		expect(plain.status).toBe(308);
		expect(plain.headers.get("location")).toBe("https://map.example.com/api/me");
		for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
			const response = await handle(new Request("https://map.example.com/api/me", { method, headers: { origin: "https://evil.example" } }), env(), person);
			expect(response.status).toBe(403);
		}
		const nullOrigin = await handle(new Request("https://map.example.com/api/sync", { method: "POST", headers: { origin: "null" } }), env(), person);
		expect(nullOrigin.status).toBe(403);
	});

	describe("connecting a phone", () => {
		const url = "https://map.example.com/connect";
		const secretName = async (email: string) => {
			const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(email));
			return `DEVICE_TOKEN_${[...new Uint8Array(digest)].slice(0, 8).map((b) => b.toString(16).padStart(2, "0")).join("")}`;
		};
		const withToken = async () => ({ ...env(), [await secretName(OWNER)]: JSON.stringify({ client_id: "phone.access", client_secret: "s3cret/+=" }) }) as AppEnv;

		it("asks first, and opening the page hands out nothing", async () => {
			const response = await handle(new Request(url), await withToken(), person);
			const text = await response.text();
			expect(response.status).toBe(200);
			expect(text).toContain("Connect this iPhone?");
			expect(text).not.toContain("s3cret");
			expect(response.headers.get("location")).toBeNull();
		});

		it("returns the person's token to the app's callback, in the fragment, on Continue", async () => {
			const response = await handle(new Request(url, { method: "POST", headers: { origin: "https://map.example.com" } }), await withToken(), person);
			expect(response.status).toBe(303);
			const location = new URL(response.headers.get("location")!);
			expect(location.protocol).toBe(`${DEPLOY.connect_scheme}:`);
			expect(location.search).toBe("");
			const fragment = new URLSearchParams(location.hash.slice(1));
			expect(fragment.get("id")).toBe("phone.access");
			expect(fragment.get("secret")).toBe("s3cret/+=");
		});

		it("refuses another site, a device, and a person with no token", async () => {
			const fromElsewhere = await handle(new Request(url, { method: "POST", headers: { origin: "https://evil.example" } }), await withToken(), person);
			expect(fromElsewhere.status).toBe(403);
			for (const method of ["GET", "POST"]) expect((await handle(new Request(url, { method }), await withToken(), device)).status).toBe(403);
			const none = await handle(new Request(url, { method: "POST" }), env(), person);
			expect(none.status).toBe(404);
			expect(none.headers.get("location")).toBeNull();
		});

		it("refuses without an Access proof, and only this page may post to the callback", async () => {
			const stopped = await worker.fetch(new Request(url, { method: "POST" }), await withToken());
			expect(stopped.status).toBe(403);
			expect(stopped.headers.get("location")).toBeNull();
			expect(stopped.headers.get("content-security-policy")).toContain(`${DEPLOY.connect_scheme}:`);
			const other = await worker.fetch(new Request("https://map.example.com/"), env());
			expect(other.headers.get("content-security-policy")).not.toContain(`${DEPLOY.connect_scheme}:`);
		});
	});
});

describe("what a browser may keep", () => {
	const at = (path: string, method = "GET") => new Request(`https://map.example.com${path}`, { method });
	const ok = new Response("x"), notModified = new Response(null, { status: 304 }), missing = new Response("x", { status: 404 });
	const SHA = "0123456789abcdef".repeat(4);
	const assets = (manifest: unknown, seen: string[] = []) => ({
		fetch: async (request: Request) => { seen.push(new URL(request.url).pathname); return Response.json(manifest); },
	}) as unknown as Fetcher;
	beforeEach(resetManifestCacheForTests);

	it("keeps Vite's bundles and hashed map files for good, and a 304 the same way", () => {
		expect(cachePolicy(at("/assets/index-abc.js"), ok)).toBe("private, max-age=31536000, immutable");
		expect(cachePolicy(at(`/map/native/trails.geojson?h=${SHA.slice(0, 16)}`), ok, true)).toBe("private, max-age=31536000, immutable");
		expect(cachePolicy(at(`/map/native/trails.geojson?h=${SHA.slice(0, 16)}`), notModified, true)).toBe("private, max-age=31536000, immutable");
	});
	it("checks other files with the server before each use, and never keeps pages, data or failures", () => {
		for (const path of ["/map/manifest.json", "/map/native/trails.geojson?v=v0062", "/terrain/canopy.bin", "/print/hosted-sheets.pdf"]) {
			expect(cachePolicy(at(path), ok)).toBe("private, no-cache");
		}
		for (const path of ["/", "/api/me", "/api/sync", "/connect"]) expect(cachePolicy(at(path), ok)).toBe("no-store");
		expect(cachePolicy(at("/map/native/trails.geojson"), missing)).toBe("no-store");
		expect(cachePolicy(at("/assets/index-abc.js"), missing)).toBe("no-store");
	});
	it("keeps a photo an hour, only as a download", () => {
		for (const path of [`/api/files/${SHA}`, `/api/tasks/files/${SHA}`]) {
			expect(cachePolicy(at(path), ok)).toBe("private, max-age=3600");
			expect(cachePolicy(at(path), missing)).toBe("no-store");
		}
		expect(cachePolicy(at(`/api/files/${SHA}`, "PUT"), ok)).toBe("no-store");
	});
	it("calls a map file hashed only when its hash is this version's", async () => {
		const seen: string[] = [];
		const files = assets({ revision: "v0062", format: 1, files: { "native/trails.geojson": { sha256: SHA, size: 1 } } }, seen);
		expect(await hashedMapFile(at(`/map/native/trails.geojson?h=${SHA.slice(0, 16)}`), files)).toBe(true);
		expect(await hashedMapFile(at(`/map/native/trails.geojson?h=${"f".repeat(16)}`), files)).toBe(false);
		expect(await hashedMapFile(at(`/map/native/trails.geojson?h=${SHA.slice(0, 8)}`), files)).toBe(false);
		expect(await hashedMapFile(at(`/map/native/roads.geojson?h=${SHA.slice(0, 16)}`), files)).toBe(false);
		expect(await hashedMapFile(at("/map/native/trails.geojson?v=v0062"), files)).toBe(false);
		expect(await hashedMapFile(at(`/assets/x.js?h=${SHA.slice(0, 16)}`), files)).toBe(false);
		// The manifest is read once per Worker version.
		expect(seen).toEqual(["/map/manifest.json"]);
	});
	it("treats every map file as unhashed while the manifest can't be read, and tries again", async () => {
		const broken = { fetch: async () => new Response("no", { status: 404 }) } as unknown as Fetcher;
		expect(await hashedMapFile(at(`/map/native/trails.geojson?h=${SHA.slice(0, 16)}`), broken)).toBe(false);
		const files = assets({ revision: "v0062", format: 1, files: { "native/trails.geojson": { sha256: SHA, size: 1 } } });
		expect(await hashedMapFile(at(`/map/native/trails.geojson?h=${SHA.slice(0, 16)}`), files)).toBe(true);
	});
});

describe("the page the Worker serves", () => {
	const manifest = { revision: "v0062", format: 1, files: { "native/trails.geojson": { sha256: "a".repeat(64), size: 1 }, "native/x<y": { sha256: "b".repeat(64), size: 1 } } };
	const html = () => new Response("<!doctype html><html><head><title>Map</title></head><body></body></html>", { headers: { "content-type": "text/html; charset=utf-8" } });
	beforeEach(resetManifestCacheForTests);

	it("carries this version's manifest, so the map needn't ask for it first", async () => {
		const assets = { fetch: async () => Response.json(manifest) } as unknown as Fetcher;
		const text = await (await pageWithManifest(html(), assets, "https://map.example.com")).text();
		const block = /<script type="application\/json" id="map-manifest">(.*?)<\/script><\/head>/.exec(text);
		expect(block).not.toBeNull();
		expect(block![1]).not.toContain("<");
		expect(JSON.parse(block![1])).toEqual(manifest);
	});
	it("is served as it is when the manifest can't be read, or isn't a page", async () => {
		const broken = { fetch: async () => new Response("no", { status: 404 }) } as unknown as Fetcher;
		expect(await (await pageWithManifest(html(), broken, "https://map.example.com")).text()).not.toContain("map-manifest");
		const assets = { fetch: async () => Response.json(manifest) } as unknown as Fetcher;
		const file = new Response("body", { headers: { "content-type": "text/plain" } });
		expect(await (await pageWithManifest(file, assets, "https://map.example.com")).text()).toBe("body");
	});
	it("writes it only into the page, through handle", async () => {
		const seen: string[] = [];
		const assets = { fetch: async (request: Request) => {
			const path = new URL(request.url).pathname;
			seen.push(path);
			return path === "/map/manifest.json" ? Response.json(manifest) : html();
		} } as unknown as Fetcher;
		const env = { ...testEnv(), ...config, ASSETS: assets } as unknown as AppEnv;
		const person = { email: "a@example.com", person: true };
		expect(await (await handle(new Request("https://map.example.com/"), env, person)).text()).toContain('id="map-manifest"');
		expect(await (await handle(new Request("https://map.example.com/favicon.svg"), env, person)).text()).not.toContain("map-manifest");
	});
});
