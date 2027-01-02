import { describe, expect, it } from "vitest";
import elevationInfo from "#package/elevation.json?raw";
import canopyInfo from "#hosted/terrain/canopy.json?raw";
import { canopyAt, demPixels, EXAGGERATION, fromTerrarium, heightAt, readCanopy, readGrid, skyFor, surfaceFor, surfaceHeight, terrarium, tilePixel, treesStand, type HeightInfo } from "../src/client/relief.ts";

/** A 3 x 2 grid of cells 0.0001° (about 11 m) a side, rows from the north, in tenths of a meter; one cell has none. */
function bytes(values: number[]): ArrayBuffer {
	const buffer = new ArrayBuffer(values.length * 2), view = new DataView(buffer);
	values.forEach((value, i) => view.setUint16(i * 2, value, true));
	return buffer;
}
const C = 0.0001;
const INFO: HeightInfo = { west: 0, south: 0, east: 3 * C, north: 2 * C, rows: 2, cols: 3 };
const GRID = readGrid(INFO, bytes([1000, 2000, 3000, 4000, 65535, 6000]));

describe("a height grid", () => {
	it("reads tenths of a meter, rows from the north, and gives a missing cell the lowest height", () => {
		expect([...GRID.meters]).toEqual([100, 200, 300, 400, 100, 600]);
	});
	it("refuses a file of the wrong size", () => {
		expect(() => readGrid(INFO, bytes([1, 2, 3]))).toThrow(/needs 12 bytes/);
	});
	it("is exact at a cell's center and blends between them", () => {
		expect(heightAt(GRID, 0.5 * C, 1.5 * C)).toBeCloseTo(100, 6);
		expect(heightAt(GRID, 2.5 * C, 0.5 * C)).toBeCloseTo(600, 6);
		expect(heightAt(GRID, 1 * C, 1.5 * C)).toBeCloseTo(150, 6);
		expect(heightAt(GRID, 0.5 * C, 1 * C)).toBeCloseTo(250, 6);
	});
	it("holds the edge's height just past it and settles to the rim further out, with no cliff", () => {
		// Half a meter past the edge cell's center, and then about 550 m and 55 km out.
		expect(heightAt(GRID, 0.45 * C, 1.5 * C)).toBeCloseTo(100, 0);
		const far = heightAt(GRID, -50 * C, 1.5 * C);
		expect(far).toBeGreaterThan(100);
		expect(far).toBeLessThan(GRID.rim);
		expect(heightAt(GRID, -0.5, 1.5 * C)).toBeCloseTo(GRID.rim, 3);
	});
});

describe("elevation tiles", () => {
	it("put each pixel where Web Mercator has it", () => {
		const [west, north] = tilePixel(0, 0, 0, -0.5, -0.5);
		const [east, south] = tilePixel(0, 0, 0, 255.5, 255.5);
		expect(west).toBe(-180);
		expect(east).toBe(180);
		expect(north).toBeCloseTo(85.0511, 3);
		expect(south).toBeCloseTo(-85.0511, 3);
	});
	it("store heights in Terrarium's colors to within 1/256 of a meter", () => {
		const out = new Uint8ClampedArray(4);
		for (const meters of [0, 212.6, 450.3, 1424.25, -3.5]) {
			terrarium(meters, out, 0);
			expect(Math.abs(fromTerrarium(out[0], out[1], out[2]) - meters)).toBeLessThan(1 / 256);
			expect(out[3]).toBe(255);
		}
	});
	it("draw the grid's heights", () => {
		// The zoom 22 tile over the grid's top-left cell.
		const z = 22, n = 2 ** z, x = Math.floor(((0.5 * C + 180) / 360) * n);
		const lat = (1.5 * C * Math.PI) / 180, y = Math.floor(((1 - Math.log(Math.tan(lat) + 1 / Math.cos(lat)) / Math.PI) / 2) * n);
		const pixels = demPixels(surfaceHeight(GRID, null), z, x, y, 4);
		const [longitude, latitude] = tilePixel(z, x, y, 1, 2, 4);
		const at = (2 * 4 + 1) * 4;
		expect(fromTerrarium(pixels[at], pixels[at + 1], pixels[at + 2])).toBeCloseTo(heightAt(GRID, longitude, latitude), 1);
	});
	it("ask for each pixel's height at exactly the place Web Mercator has it", () => {
		// Each row's latitude and each column's longitude are worked out once a tile; they must be the very numbers a pixel gets alone.
		for (const [z, x, y] of [[14, 3999, 6394], [15, 7999, 12788], [12, 999, 1598]]) {
			const asked: number[] = [];
			demPixels((longitude, latitude) => (asked.push(longitude, latitude), 0), z, x, y);
			expect(asked.length).toBe(256 * 256 * 2);
			for (let py = 0; py < 256; py++) for (let px = 0; px < 256; px++) {
				const [longitude, latitude] = tilePixel(z, x, y, px, py), at = (py * 256 + px) * 2;
				if (asked[at] !== longitude || asked[at + 1] !== latitude) expect([asked[at], asked[at + 1]]).toEqual([longitude, latitude]);
			}
		}
	});
});

describe("the canopy", () => {
	const CANOPY = readCanopy({ ...INFO, step_m: 0.25 }, new Uint8Array([0, 72, 4, 0, 0, 120]).buffer);
	it("reads quarter meters, rows from the north, and has none off the grid", () => {
		expect([canopyAt(CANOPY, 1.5 * C, 1.5 * C), canopyAt(CANOPY, 2.5 * C, 0.5 * C), canopyAt(CANOPY, -C, C)]).toEqual([18, 30, 0]);
	});
	it("stands on the ground at its own height once MapLibre steepens the ground", () => {
		const atop = surfaceHeight(GRID, CANOPY)(1.5 * C, 1.5 * C);
		expect(atop * EXAGGERATION).toBeCloseTo(heightAt(GRID, 1.5 * C, 1.5 * C) * EXAGGERATION + 18, 6);
	});
});

describe("the 3D view", () => {
	it("stands the photo on the canopy and everything else on the ground", () => {
		expect(["terrain", "topo", "imagery", "none"].map((background) => surfaceFor(background as "terrain"))).toEqual(["ground", "ground", "canopy", "ground"]);
	});
	it("keeps the photo on the ground while the 3D trees stand on it", () => {
		expect(surfaceFor("imagery", true)).toBe("ground");
		expect(surfaceFor("terrain", true)).toBe("ground");
		// A property without lidar has no canopy file to ask for.
		expect(surfaceFor("imagery", false, false)).toBe("ground");
	});

	it("lays the photo on the ground under 3D trees that have no Scenery switch", () => {
		const off = () => false, on = () => true, scenery = [{ key: "hillshade" }, { key: "scenery" }];
		expect(surfaceFor("imagery", treesStand([{ key: "hillshade" }], off))).toBe("ground");
		expect(surfaceFor("imagery", treesStand(scenery, on))).toBe("ground");
		expect(surfaceFor("imagery", treesStand(scenery, off))).toBe("canopy");
	});
	it("puts a day sky behind the photo and the map's paper behind the map", () => {
		expect(skyFor("imagery", "dark")["sky-color"]).toBe("#8fb6dc");
		expect(skyFor("terrain", "light")["horizon-color"]).toBe("#e3e8d6");
		expect(skyFor("terrain", "dark")["horizon-color"]).toBe("#30372b");
	});
	it("has a canopy over the same box as the package's ground", () => {
		const ground = JSON.parse(elevationInfo) as HeightInfo, canopy = JSON.parse(canopyInfo) as HeightInfo;
		expect([canopy.west, canopy.south, canopy.east, canopy.north]).toEqual([ground.west, ground.south, ground.east, ground.north]);
	});
});
