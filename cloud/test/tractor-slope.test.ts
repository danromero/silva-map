import { describe, expect, it } from "vitest";
import packaged from "#package/tractor_slope.json?raw";
import { checkSlope, compass, gpsRadius, PICKED_RADIUS_M, slopeText, type SlopeGrid, type SlopeInfo } from "../src/client/tractor-slope.ts";

const TIERS = [
	{ from: 0, text: "Gentle ground", color: null },
	{ from: 10, text: "Drive straight up or down", color: "#f0cd46" },
	{ from: 15, text: "Steep: don't cross or turn", color: "#eb8228" },
	{ from: 20, text: "Too steep: stay off", color: "#c81e1e" },
];

/** A 21 by 21 grid of 2 m cells at about 36.78°, all 8° falling east, with one 22° cell and a hole where there's no reading. */
function grid(): SlopeGrid {
	const rows = 21, cols = 21;
	const latitudeSpan = (rows * 2) / 110574, longitudeSpan = (cols * 2) / (111320 * Math.cos((36.75 * Math.PI) / 180));
	const info: SlopeInfo = { west: -92.13, south: 36.75, east: -92.13 + longitudeSpan, north: 36.75 + latitudeSpan, rows, cols, cell_m: 2, scale: 4, none: 255, tiers: TIERS };
	const cells = new Uint8Array(rows * cols * 2);
	for (let i = 0; i < rows * cols; i++) { cells[i * 2] = 8 * 4; cells[i * 2 + 1] = 64; }
	// Three cells east of the middle: 22°, falling south.
	cells[(10 * cols + 13) * 2] = 22 * 4;
	cells[(10 * cols + 13) * 2 + 1] = 128;
	cells[(0 * cols + 0) * 2] = 255;
	return { info, cells };
}

/** The middle of a cell. */
function at(g: SlopeGrid, row: number, col: number): [number, number] {
	const { info } = g;
	return [info.west + ((col + 0.5) / info.cols) * (info.east - info.west), info.north - ((row + 0.5) / info.rows) * (info.north - info.south)];
}

describe("tractor slopes", () => {
	it("reads the slope and which way the ground falls", () => {
		const g = grid();
		const check = checkSlope(g, ...at(g, 5, 5), PICKED_RADIUS_M)!;
		expect(check).toMatchObject({ slope: 8, downhill: 90, tier: 0, steepest: { slope: 8, distance: 0 } });
		expect(slopeText(check, g.info)).toEqual({ headline: "Gentle ground", here: "8° here, downhill east", nearby: null, color: null });
	});
	it("takes its advice from the steepest ground in reach, and says where that is", () => {
		const g = grid();
		// Picked on the map: 6 m away is out of reach.
		expect(checkSlope(g, ...at(g, 10, 10), PICKED_RADIUS_M)!.tier).toBe(0);
		// From GPS, which can be 8 m off: in reach, and it sets the advice.
		const check = checkSlope(g, ...at(g, 10, 10), 8)!;
		expect(check.tier).toBe(3);
		expect(check.steepest.slope).toBe(22);
		expect(check.steepest.distance).toBeCloseTo(6, 0);
		expect(compass(check.steepest.bearing)).toBe("east");
		expect(slopeText(check, g.info)).toEqual({ headline: "Too steep: stay off", here: "8° here, downhill east", nearby: "22° 20 ft east", color: "#c81e1e" });
	});
	it("standing on the steep cell, says so without pointing elsewhere", () => {
		const g = grid();
		const check = checkSlope(g, ...at(g, 10, 13), 8)!;
		expect(slopeText(check, g.info)).toEqual({ headline: "Too steep: stay off", here: "22° here, downhill south", nearby: null, color: "#c81e1e" });
	});
	it("says when there's nothing to go on", () => {
		const g = grid();
		expect(checkSlope(g, ...at(g, 0, 0), 8)).toBeNull();
		expect(checkSlope(g, g.info.west - 0.01, g.info.south, 8)).toBeNull();
		expect(slopeText(null, g.info).headline).toBe("No slope data here");
	});
	it("allows for GPS by its accuracy, within limits", () => {
		expect(gpsRadius(3)).toBe(5);
		expect(gpsRadius(9)).toBe(9);
		expect(gpsRadius(65)).toBe(15);
		expect(gpsRadius(null)).toBe(15);
	});
	it("shares its wording with the file the map package ships", () => {
		// The grid itself is checked against the Cabin Meadow report in scripts/test_ios_map_style.py, since tests here can't read files.
		const info: SlopeInfo = JSON.parse(packaged);
		expect(info.tiers).toEqual(TIERS);
		expect(info.scale).toBe(4);
		expect(info.none).toBe(255);
	});
});
