import { describe, expect, it } from "vitest";
import { crossingOf, crossingText, visibleParts, type TractorTrailsData } from "../src/client/tractor-trails.ts";

const data = {
	type: "FeatureCollection",
	features: [
		{ type: "Feature", properties: { kind: "trail", band: 0 }, geometry: { type: "LineString", coordinates: [[-92.14, 36.75], [-92.139, 36.751]] } },
		{ type: "Feature", geometry: { type: "Point", coordinates: [-92.138514, 36.748993] }, properties: {
			kind: "crossing", id: "C1", brook: "Mill Creek", elevation_ft: 905, banks_m: [0.3, 0.6], drainage_acres: 340,
			where: "just below the mill", note: "A made-up crossing.",
		} },
	],
} as unknown as TractorTrailsData;

describe("tractor trails", () => {
	it("shows the lines with their own switch, and the crossing with either switch", () => {
		expect(visibleParts(false, false)).toEqual({ lines: false, crossing: false });
		expect(visibleParts(true, false)).toEqual({ lines: true, crossing: true });
		expect(visibleParts(false, true)).toEqual({ lines: false, crossing: true });
		expect(visibleParts(true, true)).toEqual({ lines: true, crossing: true });
	});

	it("describes the crossing and links to it in Maps", () => {
		const crossing = crossingOf(data)!;
		const text = crossingText(crossing, 2019);
		expect(text.title).toBe("Potential brook crossing");
		expect(text.where).toBe("Mill Creek at 905 ft, just below the mill.");
		expect(text.ground).toBe("Banks under 1 m high in the 2019 elevation model. The brook drains about 340 acres here.");
		expect(text.note).toBe("A made-up crossing.");
		expect(text.coordinates).toBe("36.74899, -92.13851");
		expect(text.directions).toBe("https://maps.apple.com/?ll=36.748993,-92.138514&q=Potential%20brook%20crossing");
	});

	it("leaves out the owner's words and the year where there are none", () => {
		const { where: _where, note: _note, ...properties } = crossingOf(data)!.properties;
		const text = crossingText({ ...crossingOf(data)!, properties }, null);
		expect(text.where).toBe("Mill Creek at 905 ft.");
		expect(text.ground).toMatch(/^Banks under 1 m high in the elevation model\. /);
		expect(text.note).toBeNull();
	});

	it("rounds a taller bank to the half meter", () => {
		const crossing = { ...crossingOf(data)!, properties: { ...crossingOf(data)!.properties, banks_m: [0.5, 1.4] } };
		expect(crossingText(crossing).ground).toMatch(/^Banks about 1\.5 m high/);
	});
});
