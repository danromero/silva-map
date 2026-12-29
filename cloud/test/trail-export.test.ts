import { describe, expect, it } from "vitest";
import { gpx, gpxFileName, walkLines } from "../src/client/trail-export.ts";

const A = [0, 0], B = [1, 0], C = [2, 0], D = [3, 0], E = [1, 1], F = [1, -1], M = [0.5, 0], G = [5, 5], H = [6, 5];
const trail = (name: string, coordinates: number[][], traversals: 1 | 2 = 1) => ({ name, coordinates, traversals });
const key = (line: number[][]) => line.map(String).join(" ");
/** Whether a line runs along these points, either way. */
const runs = (line: number[][], points: number[][]) => [key(points), key([...points].reverse())].includes(key(line));

describe("one line from the chosen trails", () => {
	it("joins a path picked out of order and drawn either way into one line, end to end", () => {
		const [line, ...rest] = walkLines([trail("Two", [C, B]), trail("Three", [C, D]), trail("One", [A, B])]);
		expect(rest).toEqual([]);
		expect(runs(line, [A, B, C, D])).toBe(true);
	});
	it("walks a loop as one line from the first trail's start back to it", () => {
		const [line, ...rest] = walkLines([trail("One", [A, B]), trail("Two", [B, E]), trail("Three", [E, A])]);
		expect(rest).toEqual([]);
		expect(line[0]).toEqual(A);
		expect(line.at(-1)).toEqual(A);
		expect(line).toHaveLength(4);
	});
	it("walks a spur out and back when it's walked twice", () => {
		const [line, ...rest] = walkLines([trail("Main", [A, B, C]), trail("Spur", [B, E], 2)]);
		expect(rest).toEqual([]);
		expect(runs(line, [A, B, E, B, C])).toBe(true);
	});
	it("turns where a trail ends part way along another", () => {
		const [line, ...rest] = walkLines([trail("Long", [A, M, B]), trail("Side", [M, E], 2)]);
		expect(rest).toEqual([]);
		expect(runs(line, [A, M, E, M, B])).toBe(true);
	});
	it("joins ends that differ only in the last digits", () => {
		const near = [-92.142418, 36.754301], other = [-92.142418, 36.754301000000005];
		expect(walkLines([trail("One", [A, near]), trail("Two", [other, B])])).toHaveLength(1);
	});
	it("breaks the walk only where it must: a Y needs two lines, a gap two more", () => {
		const lines = walkLines([trail("One", [A, B]), trail("Two", [B, E]), trail("Three", [B, F]), trail("Far", [G, H])]);
		expect(lines).toHaveLength(3);
		expect(lines.flat()).toHaveLength(2 + 3 + 2);
		expect(lines.some((line) => runs(line, [G, H]))).toBe(true);
	});
	it("starts where the first chosen trail starts, when that's an end", () => {
		expect(walkLines([trail("One", [A, B]), trail("Two", [B, C])])).toEqual([[A, B, C]]);
		expect(walkLines([trail("Two", [C, B]), trail("One", [B, A])])).toEqual([[C, B, A]]);
	});
	it("leaves out a line with fewer than two points, which no app can draw", () => {
		expect(walkLines([trail("Dot", [A]), trail("One", [A, B])])).toEqual([[A, B]]);
	});
});

describe("the GPX file for onX", () => {
	const POST_OAK = trail("Post Oak Path", [[-92.1424183286, 36.7543014571], [-92.14, 36.751]]);
	const SPUR = trail("Fisher's Path & Spur", [[-92.14, 36.751], [-92.131, 36.752], [-92.132, 36.753]]);

	it("is one track named for the route, listing its trails, latitude first, to seven places", () => {
		const file = gpx("Long Loop", [POST_OAK, SPUR]);
		expect(file.startsWith('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Silva" xmlns="http://www.topografix.com/GPX/1/1">')).toBe(true);
		expect(file).toContain("<metadata><name>Long Loop</name></metadata>");
		expect(file.match(/<trk>/g)).toHaveLength(1);
		expect(file.match(/<trkseg>/g)).toHaveLength(1);
		expect(file).toContain("<name>Long Loop</name>");
		expect(file).toContain("<desc>Post Oak Path, Fisher&apos;s Path &amp; Spur</desc>");
		expect(file).toContain('<trkpt lat="36.7543015" lon="-92.1424183"/>');
		// The shared point is written once.
		expect(file.match(/<trkpt /g)).toHaveLength(4);
		expect(file.trimEnd().endsWith("</gpx>")).toBe(true);
	});
	it("leaves out the list for one trail named as the file is", () => {
		expect(gpx("Post Oak Path", [POST_OAK])).not.toContain("<desc>");
	});
	it("escapes the name so the XML stays readable", () => {
		expect(gpx("Dan's <loop>", [SPUR])).toContain("<metadata><name>Dan&apos;s &lt;loop&gt;</name></metadata>");
	});
});

describe("the file's name", () => {
	it("is the route's name", () => expect(gpxFileName("Long Loop")).toBe("Long Loop.gpx"));
	it("drops characters a file name can't have", () => expect(gpxFileName('Barn / House: "short"')).toBe("Barn House short.gpx"));
	it("falls back when nothing is left", () => expect(gpxFileName(" / ")).toBe("Trails.gpx"));
});
