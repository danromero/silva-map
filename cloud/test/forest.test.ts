import { describe, expect, it } from "vitest";
import { COVERS, markerText, standText, type StandProperties } from "../src/client/forest.ts";

const stand = (overrides: Partial<StandProperties> = {}): StandProperties => ({
	id: "sample-stand-g-1", name: "Stand G", stand_id: "G", stand_piece: null, stand_cover: "hardwood", cover_name: "Hardwood",
	mapped_acres: 18.2, plan_acres: 18, area_acres: 18, land_use: "Forest, Hardwood", management_priorities: "Timber",
	size_class: "Pole sawlog", basal_area: 88, trees_per_acre: 210, mean_stand_diameter_in: 8, volume_mbf_per_acre: 2,
	species: [{ species: "White oak", basal_area: 45, percent: 51 }, { species: "Hickory", basal_area: 19, percent: 22 }],
	treatments: [
		{ year: 2031, type: "Upkeep", subtype: "Weeding", acres: 18, description: "Pull the thistles." },
		{ year: 2032, type: "Opening", subtype: "Wildlife opening", acres: null, description: "Clear 1 small opening." },
	],
	stand_summary: "A made-up stand.", label_coordinates: [-92.138, 36.753], ...overrides,
});

describe("the forest stands", () => {
	it("labels each stand with its cover and size", () => {
		expect(markerText(stand())).toBe("Hardwood · 18.2 ac");
		expect(markerText(stand({ mapped_acres: 50 }))).toBe("Hardwood · 50 ac");
	});
	it("gives the plan's figures and what's next", () => {
		const text = standText(stand(), 2031);
		expect(text.title).toBe("Stand G · Hardwood");
		expect(text.size).toBe("18.2 ac on the map, 18 ac in the plan. Forest, Hardwood.");
		expect(text.facts).toBe("Pole sawlog, 88 sq ft basal area, 210 trees an acre, 8.0 in mean diameter, 2 MBF sawlog an acre.");
		expect(text.species).toBe("White oak 51%, hickory 22% of basal area.");
		expect(text.treatments).toEqual(["2031: Weeding, 18 ac. Pull the thistles.", "2032: Wildlife opening. Clear 1 small opening."]);
	});
	it("drops treatments whose year has passed, unless all have", () => {
		expect(standText(stand(), 2032).treatments).toHaveLength(1);
		expect(standText(stand(), 2035).treatments).toHaveLength(2);
	});
	it("says a stand in two pieces shares the plan's figures", () => {
		const text = standText(stand({ stand_id: "H", stand_piece: "west side", cover_name: "White pine", stand_cover: "white_pine", mapped_acres: 9, area_acres: 24 }), 2031);
		expect(text.title).toBe("Stand H · White pine (west side)");
		expect(text.size).toMatch(/^9 ac on the map\. The plan's Area H is 24 ac in two pieces/);
	});
	it("leaves out timber figures for fields and house lots", () => {
		const text = standText(stand({ stand_id: "K", stand_cover: "field", cover_name: "Fields", basal_area: null, species: [], treatments: [] }), 2031);
		expect(text.facts).toBeNull();
		expect(text.species).toBeNull();
		expect(text.treatments).toEqual(["No treatments recommended."]);
		expect(Object.keys(COVERS)).toContain("field");
	});
	it("credits the plan with the stands file's source, and with none, says nothing", () => {
		expect(standText(stand({ source: "From the county forester's 2025 stand map." }), 2031).note).toBe("From the county forester's 2025 stand map.");
		expect(standText(stand(), 2031).note).toBeNull();
		expect(standText(stand({ source: "" }), 2031).note).toBeNull();
	});
});
