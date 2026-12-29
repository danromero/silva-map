import { describe, expect, it } from "vitest";
import packagedInfo from "#package/canopy_height.json?raw";
import { canopyText, heightAt, standAt, type CanopyGrid, type CanopyInfo, type StandFeature } from "../src/client/canopy.ts";

/** A 2 x 2 grid, a degree on a side: open ground, 18 m, off the land, 0.5 m. */
const GRID: CanopyGrid = {
	info: { west: 0, south: 0, east: 2, north: 2, rows: 2, cols: 2, cell_m: 2, step_m: 0.5, none: 255, source: "" },
	cells: new Uint8Array([0, 36, 255, 1]),
};

describe("a spot's canopy", () => {
	it("reads the cell under it, in meters, rows from the north", () => {
		expect([heightAt(GRID, 0.5, 1.5), heightAt(GRID, 1.5, 1.5), heightAt(GRID, 0.5, 0.5), heightAt(GRID, 1.5, 0.5)]).toEqual([0, 18, null, 0.5]);
	});
	it("has nothing off the grid", () => {
		expect([heightAt(GRID, -0.1, 1), heightAt(GRID, 1, 2.1)]).toEqual([null, null]);
	});
	it("says it in feet, rounded to 5 above 10 ft, open under 6 ft", () => {
		expect(canopyText(18, null)).toEqual({ headline: "Trees about 60 ft", stand: null });
		expect(canopyText(2.5, null).headline).toBe("Trees about 8 ft");
		expect(canopyText(1.5, null).headline).toBe("Open ground");
		expect(canopyText(null, null)).toEqual({ headline: "No canopy data here", stand: "It covers the property only." });
	});
	it("names the forest plan's stand", () => {
		expect(canopyText(21, { name: "Stand K", cover_name: "White oak", size_class: "Pole" }).stand).toBe("Stand K · White oak · Pole");
		expect(canopyText(0, { name: "Stand L", cover_name: "Fields", size_class: null }).stand).toBe("Stand L · Fields");
	});
});

describe("the stand under a spot", () => {
	const square = (name: string, x: number): StandFeature => ({ type: "Feature", properties: { name }, geometry: { type: "Polygon", coordinates: [[[x, 0], [x + 1, 0], [x + 1, 1], [x, 1], [x, 0]]] } }) as unknown as StandFeature;
	it("is the one whose outline holds it, or none", () => {
		const stands = [square("Stand A", 0), square("Stand B", 1)];
		expect(standAt(stands, 1.5, 0.5)?.name).toBe("Stand B");
		expect(standAt(stands, 5, 5)).toBeNull();
	});
});

describe("the shipped files", () => {
	// The heights themselves are checked in scripts/test_ios_map_style.py, which can read the binary grid.
	it("describe a grid of half meters", () => {
		const info = JSON.parse(packagedInfo) as CanopyInfo;
		expect([info.step_m, info.none]).toEqual([0.5, 255]);
		expect(info.rows * info.cols).toBeGreaterThan(0);
	});
});
