import { describe, expect, it } from "vitest";
import { along, endNames, junctions, longest, nearestAlong, numberedNames, pieceNames, piecesOf, pointAt, refusal, slice, type LngLat } from "../src/client/trail-cut.ts";

// About 89 m west to east, with a bend: two 0.0005° steps of longitude at 36.78°.
const LINE: LngLat[] = [[-92.13, 36.78], [-92.1295, 36.78], [-92.129, 36.78]];
const TOTAL = along(LINE).at(-1)!;

describe("splitting a trail on the page", () => {
	it("measures the line in meters", () => {
		expect(TOTAL).toBeCloseTo(89.1, 0);
		expect(along(LINE)[1]).toBeCloseTo(TOTAL / 2, 6);
	});
	it("finds a spot by its distance along the line, and the line between two spots", () => {
		const distances = along(LINE);
		expect(pointAt(LINE, distances, 0)).toEqual(LINE[0]);
		expect(pointAt(LINE, distances, TOTAL)).toEqual(LINE[2]);
		const quarter = pointAt(LINE, distances, TOTAL / 4);
		expect(quarter[0]).toBeCloseTo(-92.12975, 8);
		expect(slice(LINE, distances, TOTAL / 4, (3 * TOTAL) / 4)).toEqual([quarter, LINE[1], pointAt(LINE, distances, (3 * TOTAL) / 4)]);
	});
	it("finds the closest spot on a drawn line", () => {
		const points = [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }];
		const distances = [0, 100, 200];
		expect(nearestAlong(points, distances, { x: 40, y: 7 })).toEqual({ at: 40, away: 7 });
		expect(nearestAlong(points, distances, { x: 110, y: 150 }).at).toBe(200);
	});
	it("knows where other trails end on this one, but not at its own ends", () => {
		const side: LngLat[] = [[-92.1295, 36.78], [-92.1295, 36.781]];
		const far: LngLat[] = [[-92.12, 36.79], [-92.119, 36.79]];
		const atEnd: LngLat[] = [[-92.129, 36.78], [-92.129, 36.781]];
		expect(junctions(LINE, [side, far, atEnd]).map((at) => Math.round(at))).toEqual([45]);
		expect(endNames(LINE, [{ name: "Side", coordinates: side }, { name: "East", coordinates: atEnd }])).toEqual([[], ["East"]]);
	});
	it("refuses pieces that are too short", () => {
		expect(refusal(TOTAL, [], 3)).toMatch(/end of the trail/);
		expect(refusal(TOTAL, [], TOTAL - 3)).toMatch(/end of the trail/);
		expect(refusal(TOTAL, [40], 45)).toMatch(/another split/);
		expect(refusal(TOTAL, [40], 45, 0)).toBeNull();
		expect(refusal(TOTAL, [40], 20)).toBeNull();
	});
	it("gives the longest piece the trail's name and numbers the others from the start", () => {
		const pieces = piecesOf(100, [20, 70]);
		expect(pieces).toEqual([[0, 20], [20, 70], [70, 100]]);
		expect(longest(pieces)).toBe(1);
		expect(longest(piecesOf(100, [50]))).toBe(0);
		expect(pieceNames("Fox Path", 3, 1, new Set())).toEqual(["Fox Path 2", "Fox Path", "Fox Path 3"]);
	});
	it("names new pieces as the Mac does", () => {
		expect(numberedNames("Fox Path", 2, new Set())).toEqual(["Fox Path 2", "Fox Path 3"]);
		expect(numberedNames("Fox Path 2", 1, new Set(["Fox Path 3"]))).toEqual(["Fox Path 4"]);
		expect(numberedNames("Trail segment 17 · 01", 1, new Set())).toEqual(["Trail segment 17 · 01 2"]);
	});
});
