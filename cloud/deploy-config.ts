/**
 * The deployment's settings for the Worker's build and tests: cloud/deploy.generated.json, written from property.toml by
 * scripts/deploy_config.py, bundled as the module "virtual:deploy-config" (src/deploy.ts reads it). The tests bundle
 * test/deploy.fixture.json instead. Missing, the build stops and says how to make it, rather than build with anyone's hosts.
 *
 * And the pack's draft of its maintenance zones, data/zones-seed.json, as "virtual:zones-seed" (src/zones.ts). A pack without one
 * has no zones until its owner draws them. The tests bundle test/fixtures/zones-seed.json.
 */
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Plugin } from "vite";

export const GENERATED = resolve(import.meta.dirname, "deploy.generated.json");
export const FIXTURE = resolve(import.meta.dirname, "test/deploy.fixture.json");
export const MISSING = "cloud/deploy.generated.json is missing. Run `.venv/bin/python scripts/deploy_config.py` from the repository " +
	"root: it writes the Worker's hosts, Access team and editors from property.toml.";
export const ZONES = resolve(import.meta.dirname, "../data/zones-seed.json");
export const ZONES_FIXTURE = resolve(import.meta.dirname, "test/fixtures/zones-seed.json");

export function readDeployConfig(file = GENERATED): unknown {
	if (!existsSync(file)) throw new Error(MISSING);
	return JSON.parse(readFileSync(file, "utf8"));
}

export function readZones(file = ZONES): unknown {
	return existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : { schema: 1, map_revision: "", lines: [], zones: [] };
}

/** A module whose default export is a JSON file's value. */
function bundled(name: string, file: string, read: (file: string) => unknown): Plugin {
	const id = `virtual:${name}`;
	return {
		name,
		resolveId: (source) => (source === id ? `\0${id}` : undefined),
		load(source) {
			if (source !== `\0${id}`) return undefined;
			this.addWatchFile(file);
			return `export default ${JSON.stringify(read(file))};`;
		},
	};
}

export const deployConfig = (file = GENERATED): Plugin => bundled("deploy-config", file, readDeployConfig);
export const zonesSeed = (file = ZONES): Plugin => bundled("zones-seed", file, readZones);
