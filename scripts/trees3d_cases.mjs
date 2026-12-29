// What the hosted map's code builds from the 3D trees' files, for Silva Dev's port of it to match: the counts, each tile's
// share and a few sums over the buffers the GPU reads. Written to cloud/test/shared/trees3d-build-land.json, which
// ios/SilvaTests/Land3DDataTests.swift checks ios/Silva/Land3DData.swift against, and scripts/test_trees_3d.py checks
// is current.
//     node scripts/trees3d_cases.mjs            # write the file, after scripts/trees_3d.py or cloud/src/client/trees3d.ts changes
//     node scripts/trees3d_cases.mjs --check    # fail if the file is out of date
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildTrees, LUMP_BYTES, TRAIL_CLEARING_M, TRUNK_BYTES } from "../cloud/src/client/trees3d.ts";
import { readGrid } from "../cloud/src/client/heights.ts";

const root = resolve(dirname(fileURLToPath(import.meta.url)), ".."), native = resolve(root, "ios/HomeMap/native"), out = resolve(root, "cloud/test/shared/trees3d-build-land.json");
const bytes = (path) => { const b = readFileSync(path); return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength); };
const json = (path) => JSON.parse(readFileSync(path, "utf8"));

const index = json(resolve(native, "trees3d-index.json"));
const grid = readGrid(json(resolve(native, "elevation.json")), bytes(resolve(native, "elevation.bin")));
const files = Object.fromEntries(["measured", "templates", "generic", "roofs"].map((name) => [name, bytes(resolve(native, `trees3d-${index[name].file}`))]));
// The trails the app reads: each plain line with an ID and a name (TrailCatalog in ios/Silva/MapTrails.swift).
const lines = json(resolve(native, "trails.geojson")).features
	.filter((f) => f.properties?.id && f.properties?.name && Array.isArray(f.geometry?.coordinates) && f.geometry.coordinates.length > 1 && f.geometry.coordinates.every((c) => Array.isArray(c) && c.length >= 2))
	.map((f) => f.geometry.coordinates.map((c) => [c[0], c[1]]));

/** Sums over a buffer's records: the three floats each starts with, then every byte after them by its place in the record. */
function sums(buffer, size) {
	const f = new Float32Array(buffer), b = new Uint8Array(buffer), count = buffer.byteLength / size;
	const floats = [0, 0, 0], perByte = new Array(size - 12).fill(0);
	for (let i = 0; i < count; i++) {
		for (let k = 0; k < 3; k++) floats[k] += f[i * (size / 4) + k];
		for (let k = 12; k < size; k++) perByte[k - 12] += b[i * size + k];
	}
	return { floats: floats.map((v) => Math.round(v * 1000) / 1000), bytes: perByte };
}

function summary(clearing) {
	const built = buildTrees(index, grid, files, clearing);
	const roofs = new Float32Array(built.roofs.vertices);
	let roofUp = 0;
	for (let i = 0; i < index.roofs.vertices; i++) roofUp += roofs[i * (index.roofs.vertex_bytes / 4) + 2];
	return {
		counts: built.counts,
		tiles: built.tiles.map((t) => [t.lumps, t.majors, t.trunks]),
		lumps: sums(built.lumps, LUMP_BYTES),
		trunks: sums(built.trunks, TRUNK_BYTES),
		roofs: { vertices: index.roofs.vertices, indices: built.roofs.indices.length, up: Math.round(roofUp * 1000) / 1000 },
	};
}

const cases = {
	about: "What cloud/src/client/trees3d.ts builds from the package's trees. Written by scripts/trees3d_cases.mjs; don't edit.",
	revision: readFileSync(resolve(root, "ios/HomeMap/revision.txt"), "utf8").trim(),
	trails: lines.length,
	clearing_m: TRAIL_CLEARING_M,
	whole: summary(null),
	cleared: summary({ lines, width: TRAIL_CLEARING_M }),
};
const text = JSON.stringify(cases) + "\n";
if (process.argv.includes("--check")) {
	if (readFileSync(out, "utf8") !== text) {
		console.error("cloud/test/shared/trees3d-build-land.json is out of date. Run: node scripts/trees3d_cases.mjs");
		process.exit(1);
	}
	console.log("trees3d-build-land.json is current.");
} else {
	writeFileSync(out, text);
	console.log(`Wrote ${out}: ${cases.cleared.counts.lumps} lumps with the trails cleared, ${cases.whole.counts.lumps} without.`);
}
