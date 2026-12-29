import { bindings, defineConfig, triggers } from "cf/config";
import type { DeployConfig } from "./src/deploy.ts";
import * as entrypoint from "./src/index.ts" with { type: "cf-worker" };

// The names, hosts and Access team, from property.toml by scripts/deploy_config.py. Missing, this stops rather than guess.
const deploy: DeployConfig = await import("./deploy.generated.json", { with: { type: "json" } }).then(
	(file) => file.default,
	(error: { code?: string }) => {
		throw error?.code === "ERR_MODULE_NOT_FOUND"
			? new Error("cloud/deploy.generated.json is missing. Run `.venv/bin/python scripts/deploy_config.py` from the repository root: it writes the Worker's hosts, Access team and editors from property.toml.")
			: error;
	},
);

export default defineConfig({
	worker: {
		name: deploy.worker,
		compatibilityDate: "2026-11-04",
		entrypoint,
		domains: [deploy.map_host, deploy.check_host, deploy.home_host].filter(Boolean),
		// Every file, including the map data, goes through the identity check first.
		assets: { runWorkerFirst: true, notFoundHandling: "none" },
		workersDev: false,
		previewUrls: false,
		// Off so request details stay out of logs. Failures are logged explicitly.
		observability: { enabled: true, logs: { invocationLogs: false } },
		// Daily: the 30-day purge of deleted records. Every five minutes: the map publisher's safety net, in src/map-edits.ts.
		triggers: [triggers.scheduled({ schedule: "0 8 * * *" }), triggers.scheduled({ schedule: "*/5 * * * *" })],
		env: {
			DB: bindings.d1({ name: deploy.d1_name }),
			FILES: bindings.r2({ name: deploy.r2_bucket }),
			ASSETS: bindings.assets(),
			// Approximate and per location. Enough to stop anyone trying addresses in bulk.
			CHECK_LIMIT: bindings.rateLimit({ namespace: "1001", simple: { limit: 10, period: 60 } }),
			ACCESS_TEAM_DOMAIN: bindings.text(deploy.access_team_domain),
			ACCESS_AUD: bindings.text(deploy.access_aud),
		},
	},
});
