import { cloudflare } from "@cloudflare/vite-plugin";
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig, type Plugin } from "vite";
import { deployConfig, zonesSeed } from "./deploy-config.ts";
import { mapManifest } from "./src/map-manifest.ts";
import { canonical, clientView, documentFrom } from "./src/trail-document.ts";

/** Copies the generated map package in, so the web and phone maps have one source. Not kept in Git. */
function phoneMap(): Plugin {
	return {
		name: "phone-map",
		async buildStart() {
			const from = resolve(__dirname, "../ios/HomeMap");
			const to = resolve(__dirname, "public/map");
			if (!existsSync(`${from}/native/style-light.json`)) throw new Error("The map package is missing. Run scripts/build_ios_map.py.");
			mkdirSync(`${to}/native`, { recursive: true });
			// Every painted ground, the seasons' included: the season styles name `woodland-<season>.png`, and until December 1, 2026
			// only the two plain grounds were copied, so the hosted map and phones drew no ground under a season style.
			// scripts/test_ios_map_style.py checks every file a style names is one of these.
			const grounds = readdirSync(from).filter((file) => /^woodland[\w-]*\.png$/.test(file));
			const names = [...grounds, "revision.txt", ...readdirSync(`${from}/native`).map((file) => `native/${file}`)];
			for (const name of names) cpSync(`${from}/${name}`, `${to}/${name}`);
			const files = Object.fromEntries(names.map((name) => [name, new Uint8Array(readFileSync(`${from}/${name}`))]));
			writeFileSync(`${to}/manifest.json`, JSON.stringify(await mapManifest(files)));
			// The pages the browser stacks into a PDF. They have to match the map being shipped.
			const sheets = resolve(__dirname, "../output/pdf");
			const printed = JSON.parse(readFileSync(`${sheets}/hosted-sheets.json`, "utf8")).revision;
			const shipped = readFileSync(`${from}/revision.txt`, "utf8").trim();
			if (printed !== shipped) throw new Error(`The PDF sheets are for ${printed} but the map is ${shipped}. Run scripts/export_pdf.py.`);
			mkdirSync(resolve(__dirname, "public/print"), { recursive: true });
			for (const name of ["hosted-sheets.pdf", "hosted-sheets.json"]) cpSync(`${sheets}/${name}`, resolve(__dirname, "public/print", name));
			writeTrailSeed(from, shipped);
		},
	};
}

/**
 * The live trails document for the shipped revision, which /api/trails serves until trails are saved in D1. It has to draw
 * exactly what the package draws, or the build stops.
 */
function writeTrailSeed(packageDir: string, revision: string): void {
	const json = (path: string) => JSON.parse(readFileSync(path, "utf8"));
	const current = json(resolve(__dirname, "../data/map-current.json")).revision;
	if (current !== revision) throw new Error(`data/map-current.json selects ${current} but the map package is ${revision}. Run scripts/rebuild_map.py.`);
	const trails = json(`${packageDir}/native/trails.geojson`), potential = json(`${packageDir}/native/potential.geojson`);
	const document = documentFrom(revision, json(resolve(__dirname, `../data/map-versions/${revision}/core.geojson`)), trails, potential);
	const view = clientView(document);
	if (canonical(view.trails) !== canonical(trails) || canonical(view.potential) !== canonical(potential)) {
		throw new Error("The live trails document doesn't draw the same trails as the map package. See src/trail-document.ts.");
	}
	mkdirSync(resolve(__dirname, "public/trails"), { recursive: true });
	writeFileSync(resolve(__dirname, "public/trails/seed.json"), JSON.stringify(document));
}

export default defineConfig({
	// deployConfig: the hosts, Access team and editors scripts/deploy_config.py writes; the build stops without them.
	plugins: [deployConfig(), zonesSeed(), phoneMap(), cloudflare()],
});
