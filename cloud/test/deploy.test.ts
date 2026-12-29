import { beforeEach, describe, expect, it } from "vitest";
import { RETIRED_ISSUERS } from "../src/access.ts";
import { CHECK_HOST } from "../src/check.ts";
import { CALLBACK } from "../src/connect.ts";
import { DEPLOY, isEditor } from "../src/deploy.ts";
import { type AppEnv, handle, worker } from "../src/index.ts";
import { LANDING_HOST } from "../src/landing.ts";
import fixture from "./deploy.fixture.json";
import { resetDatabase, testEnv } from "./setup.ts";

// The Worker takes its hosts, editors and the rest from the deploy settings the build bundles: cloud/deploy.generated.json,
// written from property.toml by scripts/deploy_config.py, and here test/deploy.fixture.json in its place. Nothing of a real
// property's is left in the code: scripts/test_deploy_config.py checks the settings written for this repository's own pack.

const env = () => ({ ...testEnv(), ACCESS_TEAM_DOMAIN: DEPLOY.access_team_domain, ACCESS_AUD: DEPLOY.access_aud }) as AppEnv;
const visit = (url: string, init: RequestInit = {}) => worker.fetch!(new Request(url, init) as never, env(), {} as never) as Promise<Response>;
const signedIn = (path: string, email: string) => handle(new Request(`https://${DEPLOY.map_host}${path}`), env(), { email, person: true });

beforeEach(resetDatabase);

describe("the deploy settings", () => {
	it("are the bundled file's, whole", () => {
		expect(DEPLOY).toEqual(fixture);
	});

	it("name the public hostnames, and nothing else answers without a login", async () => {
		expect([LANDING_HOST, CHECK_HOST]).toEqual([fixture.home_host, fixture.check_host]);
		const home = await visit(`https://${fixture.home_host}/`);
		expect(home.status).toBe(200);
		expect(await home.text()).toContain(`<title>${fixture.brand.app_name}</title>`);
		const body = JSON.stringify({ email: "nobody@example.com" });
		const check = await visit(`https://${fixture.check_host}/v1/check`, {
			method: "POST", body, headers: { "content-type": "application/json", "content-length": String(body.length) },
		});
		expect(await check.json()).toEqual({ approved: false });
		// A hostname the settings don't name, such as another property's, gets the Access gate.
		for (const other of ["https://example.org/", "https://check.example.org/v1/check"]) expect((await visit(other, { method: "POST" })).status, other).toBe(403);
	});

	it("give editing to their editors only", async () => {
		const [editor] = fixture.editors;
		expect(isEditor(editor)).toBe(true);
		expect(isEditor("someone@example.com")).toBe(false);
		expect(await (await signedIn("/api/zones", editor)).json()).toMatchObject({ can_edit: true });
		expect(await (await signedIn("/api/zones", "someone@example.com")).json()).toMatchObject({ can_edit: false });
		expect(await (await signedIn("/api/map-edits", editor)).json()).toMatchObject({ can_edit: true });
		expect(await (await signedIn("/api/map-edits", "someone@example.com")).json()).toMatchObject({ can_edit: false });
	});

	it("name the phone's callback and the team's former issuer", () => {
		expect(CALLBACK).toBe(`${fixture.connect_scheme}://connected`);
		expect(RETIRED_ISSUERS.map((issuer) => issuer.iss)).toEqual(fixture.access_retired_issuers);
	});
});
