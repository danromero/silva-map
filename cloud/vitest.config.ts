import { cloudflareTest } from "@cloudflare/vitest-plugin";
import { readdirSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig, type ViteUserConfig } from "vitest/config";
import { deployConfig, FIXTURE, zonesSeed, ZONES_FIXTURE } from "./deploy-config.ts";

const at = (path: string) => resolve(import.meta.dirname, path);
const LAND = "test/**/*.land.test.ts";
/** Checks of what a map package holds. They run on the phone app's made-up sample, and on this repository's own land when it's here. */
const PACKAGE = ["canopy", "fall-line", "labels", "layers", "print", "relief", "tractor-slope", "trees3d"].map((name) => `test/${name}.test.ts`);

/** One run of tests: which files, and which map they read. Hosts and editors are always made up: test/deploy.fixture.json. */
function run(name: string, files: { include: string[]; exclude?: string[] }, zones: string, map: Record<string, string>) {
	return {
		plugins: [
			deployConfig(FIXTURE),
			zonesSeed(zones),
			cloudflareTest({
				main: "./src/index.ts",
				miniflare: {
					compatibilityDate: "2026-11-04",
					d1Databases: ["DB"],
					r2Buckets: ["FILES"],
				},
			}),
		],
		resolve: { alias: map },
		test: { name, ...files },
	} satisfies ViteUserConfig;
}

const projects = [
	run("engine", { include: ["test/**/*.test.ts"], exclude: [LAND] }, ZONES_FIXTURE, {
		"#package": at("../ios/Silva/Resources/Sample/native"),
		"#sheets": at("test/fixtures/hosted-sheets.json"),
		"#hosted": at("test/fixtures"),
	}),
];
// `*.land.test.ts` files check one property's own map, so they stay with its data and out of the public repository.
if (readdirSync(at("test")).some((file) => file.endsWith(".land.test.ts"))) {
	projects.push(run("land", { include: [LAND, ...PACKAGE] }, at("../data/zones-seed.json"), {
		"#package": at("../ios/HomeMap/native"),
		"#sheets": at("../output/pdf/hosted-sheets.json"),
		"#hosted": at("public"),
	}));
}

export default defineConfig({ test: { projects } });
