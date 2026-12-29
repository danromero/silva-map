import type { HeightGrid } from "./heights.ts";
import { buildTrees, fetchTreeFiles, type Clearing, type TreesIndex } from "./trees3d.ts";

/**
 * The 3D trees' build, off the page's thread (December 2): decoding the files and sorting tens of thousands of trees' lumps into tiles
 * took 0.2 to 1.3 s, a stall each time 3D first came on. Asked once by trees3d.ts with the index and the ground; it fetches the
 * files itself and hands the buffers back without copying them.
 */
addEventListener("message", async ({ data }: MessageEvent<{ base: string; index: TreesIndex; grid: HeightGrid; clearing: Clearing | null }>) => {
	try {
		const built = buildTrees(data.index, data.grid, await fetchTreeFiles(data.base, data.index), data.clearing);
		postMessage({ built }, { transfer: [built.lumps, built.trunks, built.roofs.vertices, built.roofs.indices.buffer] });
	} catch (error) {
		postMessage({ error: error instanceof Error ? error.message : String(error) });
	}
});
