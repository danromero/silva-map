import { describe, expect, it } from "vitest";
import packaged from "#package/fall_line.geojson?raw";
import { anchorToward, endPlacement, fallLineText, uprightAngle, type FallLineData } from "../src/client/fall-line.ts";

const data: FallLineData = {
	type: "FeatureCollection",
	features: [
		{ type: "Feature", geometry: { type: "LineString", coordinates: [[-92.1402, 36.7581], [-92.133, 36.754]] }, properties: { high_ft: 1310, low_ft: 1010, drop_ft: 300, length_m: 787, grade_pct: 11.6 } },
		{ type: "Feature", geometry: { type: "Point", coordinates: [-92.1402, 36.7581] }, properties: { end: "high", elevation_ft: 1310 } },
		{ type: "Feature", geometry: { type: "Point", coordinates: [-92.133, 36.754] }, properties: { end: "low", elevation_ft: 1010 } },
	],
};

describe("the fall line", () => {
	it("labels each end and the drop between them", () => {
		expect(fallLineText(data)).toEqual({ high: "High point · 1,310 ft", low: "Low point · 1,010 ft", summary: "300 ft drop · 0.49 mi · 12% grade" });
	});
	it("sets each end's label off the line, beyond its own end", () => {
		// The line runs down and to the right on screen, so the top's label goes up and left of it, and the bottom's down and right.
		expect(anchorToward(-0.7, -0.7)).toBe("bottom-right");
		expect(anchorToward(0.7, 0.7)).toBe("top-left");
		expect(anchorToward(1, 0)).toBe("left");
		expect(anchorToward(0, -1)).toBe("bottom");
		expect(anchorToward(-1, 0.1)).toBe("right");
	});
	it("moves an end's label rather than let it run off the screen", () => {
		const [dx, dy] = [-0.6, -0.8];
		// Room on the left: beyond the end of the line, up and to the left.
		expect(endPlacement(600, dx, dy, 110, 1440).anchor).toBe("bottom-right");
		// Near the left edge of a phone: straight above the point.
		expect(endPlacement(72, dx, dy, 110, 390)).toEqual({ anchor: "bottom", offset: [0, -7] });
		// Right against the edge: up and to the right instead.
		expect(endPlacement(20, dx, dy, 110, 390).anchor).toBe("bottom-left");
	});
	it("keeps the summary reading left to right whichever way the line runs", () => {
		expect(uprightAngle(1, 1)).toBeCloseTo(45);
		expect(uprightAngle(-1, -1)).toBeCloseTo(45);
		expect(uprightAngle(-1, 1)).toBeCloseTo(-45);
		expect(uprightAngle(0, 1)).toBeCloseTo(90);
	});
	it("reads the file the map package ships", () => {
		const shipped: FallLineData = JSON.parse(packaged);
		const [line, ...ends] = shipped.features;
		expect(line.geometry.coordinates).toEqual(ends.map((end) => end.geometry.coordinates));
		expect(ends.map((end) => end.properties.end)).toEqual(["high", "low"]);
		expect(line.properties.drop_ft).toBe(line.properties.high_ft - line.properties.low_ft);
		expect(fallLineText(shipped).summary).toMatch(/^\d[\d,]* ft drop · \d\.\d\d mi · \d+% grade$/);
	});
});
