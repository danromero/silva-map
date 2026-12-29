// The rules for the maintenance zones, run on two drafts: zones.test.ts has the made-up one and zones.land.test.ts this land's.
import { env as workerEnv } from "cloudflare:workers";
import { beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import {
	zoneColors, acresOf, addBend, copyLayout, copyLines, fromMeters, hasCrossing, layoutProblem, lengthInside, lineIndex, mergeZones, moveBend, moveNode, nearestOn, nextZoneName, nodeKind, nodesOf,
	problemWith, removeBend, renameZone, ringPath, setLatitude, sharedRuns, splitZone, takeTrail, toMeters,
	type Point, type Zone, type ZoneDocument, type ZoneLayout, type ZoneLine,
} from "../src/zone-model.ts";
import { DEPLOY } from "../src/deploy.ts";
import { resetDatabase, testEnv } from "./setup.ts";

/** What the tests say about one draft that they can't work out from it. Its zones are named by number, and a few by name. */
export interface Land {
	acres: number;
	/** The latitude its meters are measured at. */
	latitude: number;
	/** A zone that is a parcel of its own, and the zones it shares its parcel lines with, sorted. */
	lot: string;
	lotNeighbors: string[];
}

const ORIGIN = "https://map.example.com";
// The fixture's editor (test/deploy.fixture.json).
const DAN = DEPLOY.editors[0];
const DB = (workerEnv as unknown as { DB: D1Database }).DB;
let env: ReturnType<typeof testEnv>;

const call = (email: string, init: RequestInit = {}) => handle(new Request(`${ORIGIN}/api/zones`, init), env, { email, person: true });
const put = (lines: unknown, base_version = 0, email = DAN) => {
	const body = JSON.stringify({ base_version, lines });
	return call(email, { method: "PUT", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } });
};

export function zoneTests(seed: ZoneDocument, land: Land) {
	setLatitude(land.latitude);
	const count = seed.zones.length;
	/** The name the next new zone gets: one past the highest number. */
	const next = String(Math.max(...seed.zones.map((zone) => Number(zone.name) || 0)) + 1);

	const totalAcres = (lines: ZoneLine[]) => seed.zones.reduce((sum, zone) => sum + acresOf(ringPath(lines, zone)), 0);
	/** A bend on a free line, in the middle of the longest such line. */
	function aBend() {
		const line = seed.lines.findIndex((l) => !l.locked && l.coords.length > 3);
		return { line, index: 1, point: seed.lines[line].coords[1] };
	}
	const nudge = (p: Point, east: number, north: number) => { const m = toMeters(p); return fromMeters([m[0] + east, m[1] + north]); };

	describe("the draft", () => {
		it("covers the land with closed zones and no crossings", () => {
						expect(problemWith(seed.lines, seed, seed)).toBeNull();
			expect(totalAcres(seed.lines)).toBeCloseTo(land.acres, 0);
		});
		it("uses every free line from both sides and an outer line from one or two", () => {
			const uses = new Map<number, number>();
			for (const zone of seed.zones) for (const ref of zone.ring) uses.set(lineIndex(ref), (uses.get(lineIndex(ref)) ?? 0) + 1);
			seed.lines.forEach((line, i) => { if (!line.locked) expect(uses.get(i)).toBe(2); });
		});
	});

	describe("coloring", () => {
		it("gives zones that share a line different colors", () => {
			const colors = zoneColors(seed.zones, 6);
			seed.zones.forEach((a, i) => seed.zones.forEach((b, j) => {
				const shared = a.ring.some((ref) => b.ring.map(lineIndex).includes(lineIndex(ref)));
				if (i !== j && shared) expect(colors[i]).not.toBe(colors[j]);
			}));
			expect(Math.max(...colors)).toBeLessThan(6);
		});
	});

	describe("moving corners", () => {
		it("keeps the total acreage when a shared bend moves", () => {
			const { line, index, point } = aBend();
			const moved = moveBend(seed.lines, line, index, nudge(point, 12, 9));
			expect(hasCrossing(moved)).toBe(false);
			expect(totalAcres(moved)).toBeCloseTo(totalAcres(seed.lines), 3);
		});
		it("moves every line ending at a free junction together", () => {
			const nodes = nodesOf(seed.lines);
			const node = [...nodes.values()].find((n) => nodeKind(seed.lines, n) === "free" && n.ends.length >= 3)!;
			const to = nudge(node.point, 6, -5);
			const moved = moveNode(seed.lines, node, to)!;
			for (const end of node.ends) expect(end.last ? moved[end.line].coords.at(-1) : moved[end.line].coords[0]).toEqual(to);
			expect(problemWith(moved, seed, seed)).toBeNull();
			expect(totalAcres(moved)).toBeCloseTo(totalAcres(seed.lines), 3);
		});
		it("slides a corner on the property line without moving the line", () => {
			const node = [...nodesOf(seed.lines).values()].find((n) => nodeKind(seed.lines, n) === "slides")!;
			const moved = moveNode(seed.lines, node, nudge(node.point, 15, 15));
			expect(moved).not.toBeNull();
			expect(problemWith(moved, seed, seed)).toBeNull();
			expect(totalAcres(moved!)).toBeCloseTo(totalAcres(seed.lines), 1);
		});
		it("adds and removes a bend", () => {
			const { line } = aBend();
			const a = seed.lines[line].coords[0], b = seed.lines[line].coords[1];
			const added = addBend(seed.lines, line, 0, [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]);
			expect(added[line].coords).toHaveLength(seed.lines[line].coords.length + 1);
			expect(removeBend(added, line, 1)[line].coords).toEqual(seed.lines[line].coords);
		});
	});

	describe("measuring", () => {
		it("counts only the part of a line inside", () => {
			const square: Point[] = [[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]];
			expect(lengthInside(square, [[-50, 50], [50, 50]])).toBeCloseTo(50, 6);
			expect(lengthInside(square, [[10, 10], [20, 10]])).toBeCloseTo(10, 6);
			expect(lengthInside(square, [[200, 200], [300, 300]])).toBe(0);
		});
	});

	describe("checking a save", () => {
		it("refuses crossed lines, a broken zone and a moved property line", () => {
			const { line, index, point } = aBend();
			const crossed = moveBend(seed.lines, line, index, nudge(point, 450, 0));
			expect(hasCrossing(crossed)).toBe(true);
			const broken = copyLines(seed.lines);
			broken[line].coords[0] = nudge(broken[line].coords[0], 5, 5);
			const shifted = copyLines(seed.lines);
			const locked = seed.lines.findIndex((l) => l.locked && l.coords.length > 2);
			shifted[locked].coords[1] = nudge(shifted[locked].coords[1], 20, 20);
			expect(problemWith(crossed, seed, seed)).toBe("lines cross");
			expect(problemWith(broken, seed, seed)).toBe("zone doesn't close");
			expect(problemWith(shifted, seed, seed)).toBe("locked line moved");
			expect(problemWith("nope", seed, seed)).toBe("wrong lines");
			expect(problemWith(seed.lines.slice(1), seed, seed)).toBe("wrong lines");
		});
	});

	const layout = (): ZoneLayout => ({ lines: copyLines(seed.lines), zones: seed.zones.map((z) => ({ ...z, ring: [...z.ring] })) });
	const named = (name: string) => seed.zones.findIndex((z) => z.name === name);
	const acresIn = (value: ZoneLayout, index: number) => acresOf(ringPath(value.lines, value.zones[index]));
	const allAcres = (value: ZoneLayout) => value.zones.reduce((sum, _, i) => sum + acresIn(value, i), 0);
	const done = (result: ZoneLayout | string): ZoneLayout => {
		if (typeof result === "string") throw new Error(result);
		return result;
	};
	const valid = (value: ZoneLayout) => expect(layoutProblem(value, seed)).toBeNull();
	/** The point halfway along a zone's ring entry. */
	function midpoint(value: ZoneLayout, ref: number): Point {
		const coords = value.lines[lineIndex(ref)].coords.map(toMeters);
		const point = nearestOn(coords, [(coords[0][0] + coords.at(-1)![0]) / 2, (coords[0][1] + coords.at(-1)![1]) / 2]).point;
		return fromMeters(point);
	}
	/** A straight cut between the middles of two free or locked lines of a zone, chosen so it stays inside. */
	function aCut(value: ZoneLayout, index: number): Point[] {
		const ring = value.zones[index].ring;
		const outline = ringPath(value.lines, value.zones[index]);
		const inside = (a: Point, b: Point) => {
			for (let t = 0.05; t < 1; t += 0.05) {
				const p: Point = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
				let hit = false;
				for (let i = 1; i < outline.length; i++) {
					const [x1, y1] = outline[i - 1], [x2, y2] = outline[i];
					if (y1 > p[1] !== y2 > p[1] && p[0] < x1 + (p[1] - y1) / (y2 - y1) * (x2 - x1)) hit = !hit;
				}
				if (!hit) return false;
			}
			return true;
		};
		for (let i = 0; i < ring.length; i++) for (let j = i + 1; j < ring.length; j++) {
			const a = midpoint(value, ring[i]), b = midpoint(value, ring[j]);
			if (inside(a, b)) return [a, b];
		}
		throw new Error("No straight cut fits in this zone.");
	}

	/** Two zones side by side in a square parcel. Meters, 0 to 400 across and up, near the property so conversions are honest. */
	function twoSquares(ringsFacing: "same" | "opposite" = "same"): { layout: ZoneLayout; reference: ZoneDocument; at: (x: number, y: number) => Point } {
		const origin = toMeters(seed.lines[0].coords[0]);
		const at = (x: number, y: number) => fromMeters([origin[0] + x, origin[1] + y]);
		const lines: ZoneLine[] = [
			{ coords: [at(200, 0), at(400, 0), at(400, 400), at(200, 400)], locked: true },
			{ coords: [at(200, 400), at(0, 400), at(0, 0), at(200, 0)], locked: true },
			{ coords: [at(200, 0), at(200, 200), at(200, 400)], locked: false },
		];
		const zones: Zone[] = [
			{ id: "left", name: "Left", ring: ringsFacing === "same" ? [1, 2] : [~2, ~1] },
			{ id: "right", name: "Right", ring: [0, ~2] },
		];
		const value = { lines, zones };
		return { layout: value, reference: { schema: 1, map_revision: "test", lines, zones }, at };
	}

	describe("merging zones", () => {
		it("merges every pair divided by a free line, keeping the first one's id, with the same land", () => {
			let merges = 0;
			seed.zones.forEach((a, first) => seed.zones.forEach((b, second) => {
				const runs = sharedRuns(seed.zones, first, second);
				if (first === second || !runs.length || runs[0].some((ref) => seed.lines[lineIndex(ref)].locked)) return;
				const merged = done(mergeZones(layout(), first, second));
				valid(merged);
				expect(merged.zones).toHaveLength(count - 1);
				expect(merged.zones.find((z) => z.id === a.id)?.name).toBe(a.name);
				expect(merged.zones.some((z) => z.id === b.id)).toBe(false);
				expect(merged.lines.length).toBeLessThan(seed.lines.length);
				expect(allAcres(merged)).toBeCloseTo(allAcres(layout()), 6);
				merges++;
			}));
			expect(merges).toBeGreaterThan(40);
		});
		it("handles zones whose rings run in opposite directions", () => {
			const { layout: square } = twoSquares("opposite");
			const merged = done(mergeZones(square, 0, 1));
			expect(merged.zones).toHaveLength(1);
			expect(merged.lines).toHaveLength(2);
			expect(acresOf(ringPath(merged.lines, merged.zones[0]))).toBeCloseTo(acresOf(ringPath(square.lines, square.zones[0])) * 2, 3);
		});
		it("refuses zones that aren't neighbors", () => {
			const far = seed.zones.findIndex((_, i) => i > 0 && !sharedRuns(seed.zones, 0, i).length);
			expect(mergeZones(layout(), 0, far)).toBe("Those zones aren't neighbors.");
		});
		it("merges a parcel of its own with each neighbor across its parcel line, and leaves the rest of the land's edge alone", () => {
			const lot = named(land.lot);
			const neighbors = seed.zones.flatMap((_, i) => (i !== lot && sharedRuns(seed.zones, lot, i).length ? [i] : []));
			expect(neighbors.map((i) => seed.zones[i].name).sort()).toEqual(land.lotNeighbors);
			for (const neighbor of neighbors) {
				const between = sharedRuns(seed.zones, lot, neighbor)[0].map(lineIndex);
				expect(between.every((line) => seed.lines[line].locked)).toBe(true);
				for (const [keep, other] of [[lot, neighbor], [neighbor, lot]]) {
					const merged = done(mergeZones(layout(), keep, other));
					valid(merged);
					expect(merged.zones).toHaveLength(count - 1);
					expect(merged.zones.find((z) => z.id === seed.zones[keep].id)?.name).toBe(seed.zones[keep].name);
					expect(merged.lines).toHaveLength(seed.lines.length - between.length);
					for (const line of between) expect(merged.lines.some((l) => JSON.stringify(l.coords) === JSON.stringify(seed.lines[line].coords))).toBe(false);
					const outer = (value: ZoneLayout) => value.lines.filter((l, i) => l.locked && value.zones.filter((z) => z.ring.map(lineIndex).includes(i)).length === 1).map((l) => JSON.stringify(l.coords)).sort();
					expect(outer(merged)).toEqual(outer(layout()));
					expect(allAcres(merged)).toBeCloseTo(allAcres(layout()), 6);
				}
			}
		});
		it("merges where the line between is part free and part locked", () => {
			const { at, layout: square } = twoSquares();
			const lines: ZoneLine[] = [square.lines[0], square.lines[1], { coords: [at(200, 0), at(200, 200)], locked: true }, { coords: [at(200, 200), at(200, 400)], locked: false }];
			const zones: Zone[] = [{ id: "left", name: "Left", ring: [1, 2, 3] }, { id: "right", name: "Right", ring: [0, ~3, ~2] }];
			const reference: ZoneDocument = { schema: 1, map_revision: "test", lines, zones };
			const merged = done(mergeZones({ lines, zones }, 0, 1));
			expect(layoutProblem(merged, reference)).toBeNull();
			expect(merged.lines).toHaveLength(2);
		});
		it("refuses zones that meet in two places, which would enclose what's between them", () => {
			const { at, layout: square } = twoSquares();
			// Move the left zone's edge so a third zone sits between the two along the middle.
			const lines: ZoneLine[] = [square.lines[0], square.lines[1],
				{ coords: [at(200, 0), at(200, 100)], locked: false },
				{ coords: [at(200, 100), at(200, 300)], locked: false },
				{ coords: [at(200, 300), at(200, 400)], locked: false },
				{ coords: [at(200, 100), at(250, 200), at(200, 300)], locked: false }];
			const zones: Zone[] = [
				{ id: "left", name: "Left", ring: [1, 2, 3, 4] },
				{ id: "right", name: "Right", ring: [0, ~4, 5, ~2] },
				{ id: "island", name: "Island", ring: [~3, ...[~5]].reverse() },
			];
			// Left and right share two lines with the island between them, so merging would leave a hole.
			const value = { lines, zones };
			expect(sharedRuns(zones, 0, 1)).toHaveLength(2);
			expect(mergeZones(value, 0, 1)).toBe("Those zones meet in more than one place.");
		});
	});

	describe("splitting zones", () => {
		it("splits a zone across, keeping exact cover, and the bigger piece keeps the id", () => {
			const index = named("3");
			const value = layout();
			const split = done(splitZone(value, index, aCut(value, index), "new-1", next));
			valid(split);
			expect(split.zones).toHaveLength(count + 1);
			expect(split.zones[index].id).toBe("3");
			expect(split.zones[count]).toMatchObject({ id: "new-1", name: next });
			expect(acresIn(split, index)).toBeGreaterThan(acresIn(split, count));
			expect(allAcres(split)).toBeCloseTo(allAcres(value), 4);
			// The neighbors keep their land: their rings changed only where a line was broken.
			for (const [i, zone] of seed.zones.entries()) if (i !== index) expect(acresIn(split, i)).toBeCloseTo(acresOf(ringPath(seed.lines, zone)), 3);
		});
		it("splits through bends", () => {
			const { layout: square, at, reference } = twoSquares();
			const split = done(splitZone(square, 1, [at(200, 100), at(280, 160), at(320, 240), at(400, 300)], "n", "15"));
			expect(layoutProblem(split, reference)).toBeNull();
			expect(split.lines.find((l) => l.coords.length === 4 && !l.locked)).toBeDefined();
			expect(split.zones).toHaveLength(3);
		});
		it("cuts from the property line, breaking the locked line without moving it", () => {
			const { layout: square, at, reference } = twoSquares();
			const split = done(splitZone(square, 1, [at(300, 0), at(300, 400)], "n", "15"));
			expect(layoutProblem(split, reference)).toBeNull();
			expect(split.lines.filter((l) => l.locked)).toHaveLength(square.lines.filter((l) => l.locked).length + 2);
			const node = [...nodesOf(split.lines).values()].find((n) => n.point[0] === at(300, 0)[0] && n.point[1] === at(300, 0)[1])!;
			expect(nodeKind(split.lines, node)).toBe("slides");
			// The new corner can still be dragged along the property line.
			const slid = moveNode(split.lines, node, at(330, 8));
			expect(slid).not.toBeNull();
			expect(layoutProblem({ lines: slid!, zones: split.zones }, reference)).toBeNull();
		});
		it("can start or end at an existing corner", () => {
			const { layout: square, at, reference } = twoSquares();
			const split = done(splitZone(square, 1, [at(200, 200), at(400, 400)], "n", "15"));
			expect(layoutProblem(split, reference)).toBeNull();
			expect(split.lines).toHaveLength(square.lines.length + 3);
		});
		it("refuses a bad split", () => {
			const { layout: square, at } = twoSquares();
			expect(splitZone(square, 1, [at(300, 0)], "n", "15")).toBe("Draw across the zone.");
			expect(splitZone(square, 1, [at(300, 0), at(300, 0)], "n", "15")).toBe("Draw across the zone.");
			expect(splitZone(square, 1, [at(300, 0), at(60, 200), at(300, 400)], "n", "15")).toBe("That line leaves the zone.");
			expect(splitZone(square, 1, [at(395, 0), at(400, 5)], "n", "15")).toBe("That piece would be too small.");
		});
		it("names new zones after the highest number", () => {
			expect(nextZoneName(seed.zones)).toBe(next);
		});
	});

	describe("renaming zones", () => {
		it("changes the name and not the id", () => {
			const renamed = done(renameZone(layout(), 0, "  North   Ridge "));
			expect(renamed.zones[0]).toMatchObject({ id: "1", name: "North Ridge" });
			valid(renamed);
		});
		it("refuses an empty, duplicate or very long name", () => {
			expect(renameZone(layout(), 0, "   ")).toBe("A zone needs a name.");
			expect(renameZone(layout(), 0, land.lot)).toBe("Another zone has that name.");
			expect(renameZone(layout(), 0, "x".repeat(41))).toBe("That name is too long.");
		});
	});

	describe("bringing in a trail", () => {
		it("moves the line around a trail on the neighbor's side, and keeps the ends", () => {
			const { layout: square, at, reference } = twoSquares();
			// A short trail in the right zone, 60 m from the shared line.
			const trail = [at(260, 150), at(260, 180), at(265, 220), at(260, 250)].map(toMeters);
			const before = square.lines[2].coords;
			const taken = done(takeTrail(square, 0, 1, trail));
			expect(layoutProblem(taken, reference)).toBeNull();
			const outline = ringPath(taken.lines, taken.zones[0]).map(toMeters);
			expect(lengthInside(outline, trail)).toBeGreaterThan(95);
			expect(taken.zones).toHaveLength(2);
			const shared = taken.lines[lineIndex(taken.zones[0].ring.find((ref) => !taken.lines[lineIndex(ref)].locked)!)].coords;
			expect(shared[0]).toEqual(before[0]);
			expect(shared.at(-1)).toEqual(before.at(-1));
			expect(acresIn(taken, 0)).toBeGreaterThan(acresIn(square, 0));
			expect(acresIn(taken, 0) + acresIn(taken, 1)).toBeCloseTo(acresIn(square, 0) + acresIn(square, 1), 4);
		});
		it("joins a stretch made of two lines into one", () => {
			const { layout: square, at, reference } = twoSquares();
			const lines: ZoneLine[] = [square.lines[0], square.lines[1], { coords: [at(200, 0), at(200, 200)], locked: false }, { coords: [at(200, 200), at(200, 400)], locked: false }];
			const zones: Zone[] = [{ id: "left", name: "Left", ring: [1, 2, 3] }, { id: "right", name: "Right", ring: [0, ~3, ~2] }];
			const taken = done(takeTrail({ lines, zones }, 0, 1, [at(260, 150), at(260, 250)].map(toMeters)));
			expect(layoutProblem(taken, reference)).toBeNull();
			expect(taken.lines).toHaveLength(3);
			expect(taken.zones.map((zone) => zone.ring.length)).toEqual([2, 2]);
		});
		it("works whichever way the rings run", () => {
			const { layout: square, at, reference } = twoSquares("opposite");
			const trail = [at(260, 150), at(260, 250)].map(toMeters);
			const taken = done(takeTrail(square, 0, 1, trail));
			expect(layoutProblem(taken, reference)).toBeNull();
			expect(lengthInside(ringPath(taken.lines, taken.zones[0]).map(toMeters), trail)).toBeGreaterThan(95);
		});
		it("takes a trail from a real pair of zones, and only those two change", () => {
			const into = named("4"), from = named("2");
			const run = sharedRuns(seed.zones, into, from)[0];
			const edge = run.flatMap((ref) => seed.lines[lineIndex(ref)].coords).map(toMeters);
			const outline = ringPath(seed.lines, seed.zones[from]).map(toMeters);
			const [a, b] = [edge[0], edge.at(-1)!];
			const across: Point = [-(b[1] - a[1]), b[0] - a[0]];
			const length = Math.hypot(...across);
			const middle: Point = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
			const off = [1, -1].map((sign) => [middle[0] + across[0] / length * 25 * sign, middle[1] + across[1] / length * 25 * sign] as Point).find((p) => {
				let hit = false;
				for (let i = 1; i < outline.length; i++) {
					const [x1, y1] = outline[i - 1], [x2, y2] = outline[i];
					if (y1 > p[1] !== y2 > p[1] && p[0] < x1 + (p[1] - y1) / (y2 - y1) * (x2 - x1)) hit = !hit;
				}
				return hit;
			})!;
			const along: Point = [(b[0] - a[0]) / length * 15, (b[1] - a[1]) / length * 15];
			const trail: Point[] = [[off[0] - along[0], off[1] - along[1]], off, [off[0] + along[0], off[1] + along[1]]];
			const taken = done(takeTrail(layout(), into, from, trail));
			valid(taken);
			for (const [i, zone] of seed.zones.entries()) if (i !== into && i !== from) expect(acresIn(taken, i)).toBeCloseTo(acresOf(ringPath(seed.lines, zone)), 6);
			expect(lengthInside(ringPath(taken.lines, taken.zones[into]).map(toMeters), trail)).toBeGreaterThan(25);
		});
		it("says when the trail is already in the zone", () => {
			const { layout: square, at } = twoSquares();
			expect(takeTrail(square, 0, 1, [at(50, 100), at(50, 200)].map(toMeters))).toBe("That trail is already in this zone.");
		});
		it("says when only a locked line divides the zones", () => {
			const { layout: square, at } = twoSquares();
			square.lines[2].locked = true;
			expect(takeTrail(square, 0, 1, [at(260, 150), at(260, 250)].map(toMeters))).toBe("That trail isn't next to this zone.");
		});
		it("refuses rather than half-doing it", () => {
			const { layout: square, at } = twoSquares();
			// The trail hugs the zone's far edge, so no line can pass behind it.
			expect(takeTrail(square, 0, 1, [at(398, 50), at(398, 350)].map(toMeters))).toBe("Can't bring that trail in from here.");
		});
	});

	describe("checking a new set of zones", () => {
		it("accepts the draft and a changed list that still covers the land", () => {
			valid(layout());
			const value = layout();
			const split = done(splitZone(value, 0, aCut(value, 0), "n", next));
			valid(split);
			valid(done(mergeZones(split, 0, 1)));
		});
		it("refuses a gap", () => {
			const value = layout();
			value.zones.splice(0, 1);
			expect(layoutProblem(value, seed)).toBe("zones leave a gap");
		});
		it("refuses a zone covered twice", () => {
			const value = layout();
			value.zones.push({ id: "again", name: "Again", ring: [...value.zones[0].ring] });
			expect(layoutProblem(value, seed)).toBe("zones overlap");
		});
		it("refuses a line nothing uses", () => {
			const { layout: square, reference } = twoSquares();
			square.lines.push({ coords: [[0, 0], [1, 1]], locked: false });
			expect(layoutProblem(square, reference)).toBe("unused line");
		});
		it("refuses a zone in two pieces", () => {
			const value = layout();
			const [first, second] = [value.zones[0], value.zones[5]];
			first.ring = [...first.ring, ...second.ring];
			value.zones.splice(5, 1);
			expect(layoutProblem(value, seed)).toBe("zone doesn't close");
			const pinched = layout();
			// A ring that doubles back over a line returns to a corner it already visited.
			const ref = pinched.zones[0].ring[0];
			pinched.zones[0].ring = [ref, ~ref, ...pinched.zones[0].ring];
			expect(layoutProblem(pinched, seed)).toBe("zone isn't one piece");
		});
		it("refuses a moved or dropped property line, and an unlocked one", () => {
			const moved = layout();
			const locked = moved.lines.findIndex((l) => l.locked && l.coords.length > 2);
			moved.lines[locked].coords[1] = nudge(moved.lines[locked].coords[1], 20, 20);
			expect(layoutProblem(moved, seed)).toBe("locked line moved");
			const unlocked = layout();
			unlocked.lines[seed.lines.findIndex((l, i) => l.locked && seed.zones.filter((z) => z.ring.map(lineIndex).includes(i)).length === 2 && l.coords.length > 2)].locked = false;
			expect(layoutProblem(unlocked, seed)).toBe("locked line moved");
		});
		describe("after a parcel line is merged away", () => {
			const lot = named(land.lot);
			const neighbor = named("3");
			const merged = () => done(mergeZones(layout(), lot, neighbor));
			const edgeIndex = (value: ZoneLayout) => value.lines.findIndex((l, i) => l.locked && l.coords.length > 2 && value.zones.filter((z) => z.ring.map(lineIndex).includes(i)).length === 1);
			it("still refuses a moved edge of the land", () => {
				const value = merged();
				const edge = edgeIndex(value);
				value.lines[edge].coords[1] = nudge(value.lines[edge].coords[1], 20, 20);
				expect(layoutProblem(value, seed)).toBe("locked line moved");
			});
			it("still refuses a gap, an overlap and a zone in two pieces", () => {
				const gap = merged();
				gap.zones.splice(0, 1);
				expect(layoutProblem(gap, seed)).toBe("zones leave a gap");
				const twice = merged();
				twice.zones.push({ id: "again", name: "Again", ring: [...twice.zones[0].ring] });
				expect(layoutProblem(twice, seed)).toBe("zones overlap");
				const pinched = merged();
				const ref = pinched.zones[0].ring[0];
				pinched.zones[0].ring = [ref, ~ref, ...pinched.zones[0].ring];
				expect(layoutProblem(pinched, seed)).toBe("zone isn't one piece");
			});
			it("still refuses unlocking the other parcel lines", () => {
				const value = merged();
				const other = value.lines.findIndex((l, i) => l.locked && value.zones.filter((z) => z.ring.map(lineIndex).includes(i)).length === 2);
				value.lines[other].locked = false;
				expect(layoutProblem(value, seed)).toBe("locked line moved");
			});
			it("allows drawing a new line where the parcel line was", () => {
				const value = merged();
				const kept = value.zones.findIndex((z) => z.id === seed.zones[lot].id);
				const line = sharedRuns(seed.zones, lot, neighbor)[0].map(lineIndex)[0];
				const split = done(splitZone(value, kept, seed.lines[line].coords, "again", next));
				valid(split);
				expect(split.lines.at(-1)).toMatchObject({ locked: false, coords: seed.lines[line].coords });
			});
			it("leaves the layout it started from whole, which is what undo puts back", () => {
				const before = layout();
				done(mergeZones(before, lot, neighbor));
				expect(before).toEqual(layout());
				valid(JSON.parse(JSON.stringify(before)) as ZoneLayout);
			});
		});
		it("lets a parcel line go piece by piece, when a neighbor was split first", () => {
			const { at, layout: square } = twoSquares();
			const lines = copyLines(square.lines);
			lines[2].locked = true;
			const start = { lines, zones: square.zones };
			const reference: ZoneDocument = { schema: 1, map_revision: "test", ...copyLayout(start) };
			const split = done(splitZone(start, 1, [at(200, 200), at(400, 200)], "lower", "15"));
			expect(layoutProblem(split, reference)).toBeNull();
			// The new piece borders Left along half of the parcel line, and Left and Right are both still there afterward.
			const piece = split.zones.findIndex((z) => z.id === "lower");
			const merged = done(mergeZones(split, 0, piece));
			expect(merged.zones.map((z) => z.id).sort()).toEqual(["left", "right"]);
			expect(layoutProblem(merged, reference)).toBeNull();
		});
		it("refuses land that went missing", () => {
			const { layout: square, reference, at } = twoSquares();
			const trimmed = copyLayout(square);
			trimmed.lines[0].coords[1] = at(380, 0);
			trimmed.lines[0].coords[2] = at(380, 400);
			trimmed.lines.forEach((l) => { l.locked = false; });
			const cheat = { lines: trimmed.lines.map((l, i) => ({ ...l, locked: i < 2 })), zones: trimmed.zones };
			expect(["locked line moved", "zones don't cover the land"]).toContain(layoutProblem(cheat, reference));
		});
		it("refuses malformed lists", () => {
			const value = layout();
			expect(layoutProblem({ lines: value.lines, zones: "nope" }, seed)).toBe("wrong zones");
			expect(layoutProblem({ lines: value.lines, zones: [] }, seed)).toBe("wrong zones");
			expect(layoutProblem({ lines: [{ coords: value.lines[0].coords }], zones: value.zones }, seed)).toBe("bad line");
			expect(layoutProblem({ lines: value.lines, zones: value.zones.map((z, i) => (i ? z : { ...z, id: "" })) }, seed)).toBe("bad zone id");
			expect(layoutProblem({ lines: value.lines, zones: value.zones.map((z, i) => (i ? z : { ...z, id: value.zones[1].id })) }, seed)).toBe("bad zone id");
			expect(layoutProblem({ lines: value.lines, zones: value.zones.map((z, i) => (i ? z : { ...z, name: value.zones[1].name })) }, seed)).toBe("bad zone name");
			expect(layoutProblem({ lines: value.lines, zones: value.zones.map((z, i) => (i ? z : { ...z, name: " x" })) }, seed)).toBe("bad zone name");
			expect(layoutProblem({ lines: value.lines, zones: value.zones.map((z, i) => (i ? z : { ...z, ring: [9999] })) }, seed)).toBe("bad ring");
			expect(layoutProblem({ lines: value.lines, zones: value.zones.map((z, i) => (i ? z : { ...z, ring: [1.5] })) }, seed)).toBe("bad ring");
		});
	});

	describe("the API", () => {
		beforeEach(async () => {
			await resetDatabase();
			env = testEnv();
		});
		const putLayout = (value: ZoneLayout, base_version = 0) => {
			const body = JSON.stringify({ base_version, lines: value.lines, zones: value.zones });
			return call(DAN, { method: "PUT", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } });
		};
		it("saves a split, a merge and a rename, keeping history and ids", async () => {
			const start = layout();
			const split = done(splitZone(start, 2, aCut(start, 2), "new-zone", next));
			const first = await putLayout(split);
			expect(first.status).toBe(200);
			const saved = await first.json<{ version: number; document: ZoneDocument }>();
			expect(saved.version).toBe(1);
			expect(saved.document.zones).toHaveLength(count + 1);
			expect(saved.document.lines).toHaveLength(split.lines.length);
			expect(saved.document.zones.find((z) => z.id === "new-zone")?.name).toBe(next);
			const merged = done(mergeZones({ lines: saved.document.lines, zones: saved.document.zones }, 0, 1));
			const renamed = done(renameZone(merged, 0, "Ridge"));
			const second = await putLayout(renamed, 1);
			expect(second.status).toBe(200);
			const now = await (await call(DAN)).json<{ version: number; document: ZoneDocument }>();
			expect(now.version).toBe(2);
			expect(now.document.zones).toHaveLength(count);
			expect(now.document.zones[0]).toMatchObject({ id: "1", name: "Ridge" });
			expect(now.document.map_revision).toBe(seed.map_revision);
			const history = await DB.prepare("SELECT version FROM zones_history ORDER BY version").all<{ version: number }>();
			expect(history.results.map((r) => r.version)).toEqual([1]);
		});
		it("still takes a save with lines alone, and leaves the zones alone", async () => {
			const start = layout();
			const split = done(splitZone(start, 2, aCut(start, 2), "new-zone", next));
			await putLayout(split);
			const line = split.lines.findIndex((l) => !l.locked && l.coords.length > 3);
			const moved = moveBend(split.lines, line, 1, nudge(split.lines[line].coords[1], 4, 4));
			const response = await put(moved, 1);
			expect(response.status).toBe(200);
			const now = await response.json<{ document: ZoneDocument }>();
			expect(now.document.zones).toEqual(split.zones);
			expect(now.document.lines[line].coords[1]).toEqual(moved[line].coords[1]);
		});
		it("saves a merge across a parcel line, then takes later saves of both kinds", async () => {
			const lot = named(land.lot);
			const merged = done(mergeZones(layout(), lot, named("3")));
			const first = await putLayout(merged);
			expect(first.status).toBe(200);
			const saved = await first.json<{ version: number; document: ZoneDocument }>();
			expect(saved.document.zones).toHaveLength(count - 1);
			expect(saved.document.lines).toHaveLength(seed.lines.length - 1);

			// An older page sends only the lines it was given.
			const line = saved.document.lines.findIndex((l) => !l.locked && l.coords.length > 3);
			const moved = moveBend(saved.document.lines, line, 1, nudge(saved.document.lines[line].coords[1], 4, 4));
			const linesOnly = await put(moved, 1);
			expect(linesOnly.status).toBe(200);
			const afterLines = await linesOnly.json<{ version: number; document: ZoneDocument }>();
			expect(afterLines.document.zones).toEqual(saved.document.zones);
			expect(afterLines.document.lines[line].coords[1]).toEqual(moved[line].coords[1]);
			expect(afterLines.document.lines.filter((l) => l.locked)).toHaveLength(seed.lines.filter((l) => l.locked).length - 1);

			// A later full save still can't touch the land's edge, and it can change the zones.
			const edge = afterLines.document.lines.findIndex((l) => l.locked && l.coords.length > 2);
			const shifted = copyLines(afterLines.document.lines);
			shifted[edge].coords[1] = nudge(shifted[edge].coords[1], 20, 20);
			const refused = await putLayout({ lines: shifted, zones: afterLines.document.zones }, 2);
			expect(refused.status).toBe(400);
			expect(await refused.text()).toBe("locked line moved");
			const current = { lines: afterLines.document.lines, zones: afterLines.document.zones };
			const split = done(splitZone(current, 3, aCut(current, 3), "later", next));
			expect((await putLayout(split, 2)).status).toBe(200);
			const history = await DB.prepare("SELECT version FROM zones_history ORDER BY version").all<{ version: number }>();
			expect(history.results.map((r) => r.version)).toEqual([1, 2]);
		});
		it("refuses unlocking a parcel line without merging", async () => {
			const value = layout();
			const between = seed.lines.findIndex((l, i) => l.locked && seed.zones.filter((z) => z.ring.map(lineIndex).includes(i)).length === 2);
			value.lines[between].locked = false;
			const response = await putLayout(value);
			expect(response.status).toBe(400);
			expect(await response.text()).toBe("locked line moved");
		});
		it("refuses a bad split: a line that isn't in any zone", async () => {
			const start = layout();
			const split = done(splitZone(start, 2, aCut(start, 2), "new-zone", next));
			split.zones[2].ring = split.zones[2].ring.filter((ref) => lineIndex(ref) !== split.lines.length - 1);
			const response = await putLayout(split);
			expect(response.status).toBe(400);
			expect(await response.text()).toBe("zone doesn't close");
		});
		it("refuses a merge of zones that aren't neighbors", async () => {
			const value = layout();
			const far = seed.zones.findIndex((_, i) => i > 0 && !sharedRuns(seed.zones, 0, i).length);
			value.zones[0].ring = [...value.zones[0].ring, ...value.zones[far].ring];
			value.zones.splice(far, 1);
			const response = await putLayout(value);
			expect(response.status).toBe(400);
		});
		it("refuses a save that would leave a gap", async () => {
			const value = layout();
			value.zones.splice(0, 1);
			const response = await putLayout(value);
			expect(response.status).toBe(400);
			expect(await response.text()).toBe("zones leave a gap");
			expect((await (await call(DAN)).json<{ version: number }>()).version).toBe(0);
		});
		it("refuses a changed list from anyone else, or from a stale copy", async () => {
			const value = layout();
			const body = JSON.stringify({ base_version: 0, lines: value.lines, zones: value.zones });
			expect((await call("robin@example.com", { method: "PUT", body, headers: { "content-type": "application/json", "content-length": String(body.length), origin: ORIGIN } })).status).toBe(403);
			const renamed = done(renameZone(value, 0, "Ridge"));
			expect((await putLayout(renamed)).status).toBe(200);
			const stale = await putLayout(renamed);
			expect(stale.status).toBe(409);
			expect(await stale.json()).toMatchObject({ version: 1 });
		});
		it("serves the draft to anyone signed in, and offers editing only to Dan", async () => {
			const mine = await (await call(DAN)).json<Record<string, unknown>>();
			const theirs = await (await call("robin@example.com")).json<Record<string, unknown>>();
			expect(mine).toMatchObject({ version: 0, can_edit: true, ready: true });
			expect(theirs).toMatchObject({ version: 0, can_edit: false, ready: true });
			expect((mine.document as ZoneDocument).zones).toHaveLength(count);
		});
		it("refuses a save from anyone else", async () => {
			expect((await put(seed.lines, 0, "robin@example.com")).status).toBe(403);
		});
		it("saves, keeps the old version and refuses a stale copy", async () => {
			const { line, index, point } = aBend();
			const first = moveBend(seed.lines, line, index, nudge(point, 8, 8));
			const saved = await put(first, 0);
			expect(saved.status).toBe(200);
			expect(await saved.json()).toMatchObject({ version: 1 });
			const second = moveBend(first, line, index, nudge(point, 4, 4));
			expect((await put(second, 1)).status).toBe(200);
			const stale = await put(seed.lines, 1);
			expect(stale.status).toBe(409);
			expect(await stale.json()).toMatchObject({ version: 2 });
			const history = await DB.prepare("SELECT version FROM zones_history").all<{ version: number }>();
			expect(history.results.map((r) => r.version)).toEqual([1]);
			const now = await (await call(DAN)).json<{ document: ZoneDocument }>();
			expect(now.document.lines[line].coords[index]).toEqual(second[line].coords[index]);
			expect(now.document.zones).toEqual(seed.zones);
		});
		it("refuses bad lines", async () => {
			expect((await put([{ coords: "nope" }])).status).toBe(400);
		});
		it("still serves the draft, read-only, before the table exists", async () => {
			for (const table of ["zones", "zones_history"]) await DB.prepare(`DROP TABLE IF EXISTS ${table}`).run();
			const response = await call(DAN);
			expect(await response.json()).toMatchObject({ version: 0, can_edit: false, ready: false });
			expect((await put(seed.lines, 0)).status).toBe(503);
		});
	});
}
