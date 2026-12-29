import { describe, expect, it } from "vitest";
import type { LineString, LiveFeature, TrailDocument } from "../src/trail-document.ts";
import { applyEdit, EditRefused } from "../src/trail-edits.ts";
import { utm, utmZoneOf } from "../src/utm.ts";

// scripts/test_trail_edit_parity.py compares these rules with the publisher's on real revisions. These cover what only the
// live side does: carrying the smoothed lines along, and leaving the document it was given alone.

const { toMeters, toDegrees } = utm(utmZoneOf(-92.144));
const ORIGIN = toMeters(-92.144, 36.752);
const at = (east: number, north: number) => toDegrees(ORIGIN[0] + east, ORIGIN[1] + north);
const line = (...points: number[][]): LineString => ({ type: "LineString", coordinates: points.map(([e, n]) => at(e, n)) });

function trail(id: string, name: string, core: LineString, display: LineString): LiveFeature {
	return { id, kind: "trail", properties: { name, category: "existing", source_ids: [`${id}.gpx`] }, core, display };
}

/** Two trails meeting end to end at (100, 0), each with a smoothed line that bows a meter off it. */
function sample(): TrailDocument {
	return {
		revision: "v0051",
		features: [
			trail("west", "Marten Path", line([0, 0], [50, 0], [100, 0]), line([0, 0], [25, 1], [50, 1], [75, 1], [100, 0])),
			trail("east", "Bison Way", line([100, 0], [150, 0], [200, 0]), line([100, 0], [125, -1], [175, -1], [200, 0])),
		],
	};
}

const ends = (l: LineString) => [l.coordinates[0], l.coordinates[l.coordinates.length - 1]];

describe("live trail edits", () => {
	it("slices the smoothed line where a cut falls, ending each piece exactly on the maintained line", () => {
		const document = sample();
		const before = structuredClone(document);
		const { document: after, names, removed } = applyEdit(document, { kind: "cut", feature_id: "west", cuts: [at(30, 3)] });
		expect(document).toEqual(before);
		expect(removed).toEqual(["west"]);
		expect(names).toEqual(["Marten Path", "Marten Path 2"]);
		const pieces = after.features.filter((f) => f.properties.split_from_id === "west" || f.id === "west");
		expect(pieces).toHaveLength(2);
		for (const piece of pieces) expect(ends(piece.display)).toEqual(ends(piece.core));
		expect(pieces[0].core.coordinates.at(-1)).toEqual(pieces[1].core.coordinates[0]);
		// The smoothed vertices on each side of the cut stay with their piece.
		expect(pieces[0].display.coordinates).toContainEqual(at(25, 1));
		expect(pieces[1].display.coordinates).toContainEqual(at(75, 1));
		expect(pieces.map((f) => f.length_m)).toEqual([30, 70]);
	});

	it("joins the smoothed lines when trails are combined, and a break gives them back exactly", () => {
		const document = sample();
		const combined = applyEdit(document, { kind: "combine", feature_ids: ["east", "west"] }).document;
		expect(combined.features).toHaveLength(1);
		const [joined] = combined.features;
		expect(joined.display.coordinates).toHaveLength(8);
		expect(ends(joined.display)).toEqual(ends(joined.core));
		expect((joined.properties.parts as { id: string }[]).map((part) => part.id)).toEqual(["east", "west"]); // The chain starts from the first trail chosen.
		const broken = applyEdit(combined, { kind: "split", feature_id: joined.id }).document;
		const byId = new Map(broken.features.map((f) => [f.id, f]));
		for (const original of document.features) {
			expect(byId.get(original.id)?.core).toEqual(original.core);
			expect(byId.get(original.id)?.display).toEqual(original.display);
			expect(byId.get(original.id)?.properties).toEqual(original.properties);
		}
	});

	it("turns down what the publisher turns down, changing nothing", () => {
		const document = sample();
		const before = structuredClone(document);
		expect(() => applyEdit(document, { kind: "remove", feature_ids: ["west", "east"] })).toThrow(new EditRefused("Keep at least one trail segment on the map."));
		expect(() => applyEdit(document, { kind: "cut", feature_id: "west", cuts: [at(2, 0)] })).toThrow(EditRefused);
		expect(() => applyEdit(document, { kind: "nonsense" } as never)).toThrow(EditRefused);
		expect(document).toEqual(before);
	});
});
