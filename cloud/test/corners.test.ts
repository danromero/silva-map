import { describe, expect, it } from "vitest";
import { onMap, scaleFor } from "../src/client/corners.ts";

describe("the map's corners", () => {
	it("gives a round scale in feet, then miles, no wider than its room", () => {
		// Close in, at 0.9: 80 px is 236 ft.
		expect(scaleFor(0.9)).toEqual({ text: "200 ft", width: 68 });
		expect(scaleFor(0.03)).toEqual({ text: "5 ft", width: 51 });
		// Farther out, at 4.6: 80 px is 0.23 mi.
		expect(scaleFor(4.6)).toEqual({ text: "0.2 mi", width: 70 });
		expect(scaleFor(40)).toEqual({ text: "1 mi", width: 40 });
		for (const meters of [0.01, 0.3, 1, 3.8, 9, 100]) {
			const { text, width } = scaleFor(meters);
			expect(width).toBeLessThanOrEqual(80);
			expect(width).toBeGreaterThan(30);
			expect(text).toMatch(/^(1|2|5|10|20|50|100|200|500|0\.[125]|0\.0[125])\s(ft|mi)$/);
		}
	});
	it("knows when a spot is off the map", () => {
		const terrain: [number, number, number, number] = [-92.16, 36.74, -92.13, 36.77];
		expect(onMap(terrain, -92.146, 36.7537)).toBe(true);
		expect(onMap(terrain, -92.18, 36.78)).toBe(false);
	});
});
