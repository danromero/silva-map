// Rebuilds the label placement fixtures, which labels.test.ts and ios/SilvaTests check, so the hosted map's labels.ts and
// the phone's LabelPlanner.swift can't drift apart.
//
//   cd cloud && node test/build-label-fixture.ts [sample|land] [--recrop]
//
// `sample` (the default) writes label-placement/sample.json from the sample map; `land` writes label-placement/land.json
// from the map of a repository that has a label-scenes-land.ts. The inputs are a frozen crop of the map package, so a new
// map revision doesn't change the test: a rebuild reuses the fixture's own crop unless given --recrop, which takes it again
// from the package. Made-up scenes for rules the crop never reaches are added to it each time. The expected placements come
// from labels.ts. Regenerate only when the label rules or cases change on purpose, in both languages, and check the diff:
// if the Swift test then fails, the two copies disagree.
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { createLabelPlanner, unit, type LabelLayout, type Point } from "../src/client/labels.ts";

interface View { zoom: number; overview?: number; screen?: number[]; center?: number[]; controls?: number[][] }
/** Each case is one planner taken through its steps in order, because a placement depends on the ones before it. */
interface Case { name: string; screen: number[]; center: number[]; overview?: number; views: View[] }
/** Which part of which map a fixture is cut from, where its cases look, and where its made-up scenes go: everything east
 * of `scenesEastOf` is one, well clear of the crop. */
export interface LabelScenes { source: string; crop: number[][]; scenesEastOf: number; foreign: number[]; structure: number[]; thinning: number[]; cases: Case[] }

const which = process.argv.includes("land") ? "land" : "sample";
const scenes = ((await import(`./label-scenes-${which}.ts`)) as { default: LabelScenes }).default;
const target = new URL(`./label-placement/${which}.json`, import.meta.url);
const recrop = process.argv.includes("--recrop") || !existsSync(target);
const previous = recrop ? null : JSON.parse(readFileSync(target, "utf8"));
const full = recrop ? JSON.parse(readFileSync(new URL(`../../${scenes.source}`, import.meta.url), "utf8")) : null;
const size: number = (full ?? previous.layout).labelStyle.size;

const CROP = scenes.crop;
const rounded = (value: number, places: number) => Number(value.toFixed(places));
const coordinate = (c: number[]) => c.map((value) => rounded(value, 7));
const within = (c: number[]) => CROP.some(([west, south, east, north]) => c[0] >= west && c[0] <= east && c[1] >= south && c[1] <= north);
const overlapsCrop = (box: number[]) => CROP.some(([west, south, east, north]) => box[0] <= east && box[2] >= west && box[1] <= north && box[3] >= south);
const extent = [Math.min(...CROP.map((b) => b[0])), Math.min(...CROP.map((b) => b[1])), Math.max(...CROP.map((b) => b[2])), Math.max(...CROP.map((b) => b[3]))];

/** The stretches of a line inside the crop, each with one point past either end so edge segments survive. */
function clipped(lines: number[][][]): number[][][] {
	const out: number[][][] = [];
	for (const line of lines) {
		let start = -1;
		line.forEach((c, i) => {
			if (within(c) && start < 0) start = i;
			if (start >= 0 && (!within(c) || i === line.length - 1)) {
				const stretch = line.slice(Math.max(start - 1, 0), i + 1);
				if (stretch.length > 1) out.push(stretch.map(coordinate));
				start = -1;
			}
		});
	}
	return out;
}

/** A few vertices either side of a distance mark are all that its normal needs. */
function nearAnchor(line: number[][], anchor: number[]): number[][] {
	let nearest = 0, distance = Infinity;
	line.forEach((c, i) => {
		const d = Math.hypot(c[0] - anchor[0], c[1] - anchor[1]);
		if (d < distance) { distance = d; nearest = i; }
	});
	return line.slice(Math.max(nearest - 3, 0), nearest + 4).map(coordinate);
}

const bounds = (rings: number[][][]) => {
	const points = rings.flat();
	return [Math.min(...points.map((c) => c[0])), Math.min(...points.map((c) => c[1])), Math.max(...points.map((c) => c[0])), Math.max(...points.map((c) => c[1]))];
};

const inScene = (coordinates: number[][]) => coordinates.some((c) => c[0] > scenes.scenesEastOf);
const pairs = (box: number[]) => [[box[0], box[1]], [box[2], box[3]]];
type Layout = Record<string, unknown> & { places: { anchor: number[] }[]; distances: { anchor: number[] }[]; trails: number[][][];
	fields: { id: string; rings: number[][][] }[]; structures: number[][] };
/** The fixture's own crop, without its made-up scenes. */
function frozenCrop(layout: Layout): Layout {
	return {
		...layout,
		places: layout.places.filter((p) => !inScene([p.anchor])),
		distances: layout.distances.filter((d) => !inScene([d.anchor])),
		trails: layout.trails.filter((line) => !inScene(line)),
		fields: layout.fields.filter((f) => !inScene(f.rings.flat())),
		structures: layout.structures.filter((box) => !inScene(pairs(box))),
	};
}

// Same shape as layout.json, so the phone's MapLayout decodes it unchanged.
const layout: Layout = !full ? frozenCrop(previous.layout) : {
	fit: extent,
	terrain: extent,
	labelStyle: full.labelStyle,
	distanceZoom: full.distanceZoom,
	places: full.places.filter((p: { anchor: number[] }) => within(p.anchor)).map((p: { anchor: number[]; area: number[] | null; owner: number[] | null }) => ({
		...p, anchor: coordinate(p.anchor), area: p.area && coordinate(p.area), owner: p.owner && coordinate(p.owner),
	})),
	distances: full.distances.filter((d: { anchor: number[] }) => within(d.anchor)).map((d: { anchor: number[]; pinned: number[] | null; line: number[][] }) => ({
		...d, anchor: coordinate(d.anchor), pinned: d.pinned && coordinate(d.pinned), line: nearAnchor(d.line, d.anchor),
	})),
	trails: clipped(full.trails),
	water: clipped(full.water),
	boundary: clipped(full.boundary),
	fields: full.fields.filter((f: { rings: number[][][] }) => overlapsCrop(bounds(f.rings))).map((f: { id: string; rings: number[][][] }) => ({ id: f.id, rings: f.rings.map((ring) => ring.map(coordinate)) })),
	structures: full.structures.filter(overlapsCrop).map(coordinate),
	crossings: full.crossings.filter(within).map(coordinate),
	colors: {},
};

// Three rules the crop never reaches, in made-up scenes well east of it, where no other case looks. Each is drawn in screen
// pixels at zoom 18 around its own point. Checked to matter: with the rule taken out of labels.ts, its case fails.
const SCENE_WORLD = 512 * 2 ** 18;
const { foreign: FOREIGN, structure: STRUCTURE, thinning: THINNING } = scenes;
/** The point `dx`, `dy` pixels from `base` at zoom 18. */
function at(base: number[], dx: number, dy: number): number[] {
	const u = unit(base), x = u.x + dx / SCENE_WORLD, y = u.y + dy / SCENE_WORLD;
	return [x * 360 - 180, (Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) * 180) / Math.PI];
}
const ring = (base: number[], [x0, y0, x1, y1]: number[]) => [at(base, x0, y0), at(base, x1, y0), at(base, x1, y1), at(base, x0, y1), at(base, x0, y0)];
const box = (base: number[], [x0, y0, x1, y1]: number[]) => [...at(base, x0, y1), ...at(base, x1, y0)];
// A name on another field costs as much as crossing water: half of this meadow lies under another field's outline, so its
// name moves to the free half instead of sitting on its own point.
layout.places.push({ id: "synthetic:meadow", name: "Test Meadow", kind: "meadow", anchor: FOREIGN, area: box(FOREIGN, [-100, -30, 120, 30]), owner: null, leader: true, minZoom: 15 } as never);
layout.fields.push({ id: "synthetic:meadow", rings: [ring(FOREIGN, [-100, -30, 120, 30])] }, { id: "synthetic:other-field", rings: [ring(FOREIGN, [-130, -60, 10, 60])] });
// A distance keeps clear of buildings: one over the trail rules out the first four spots, so it takes the farthest.
layout.distances.push({ id: "distance:synthetic", text: "0.4", anchor: STRUCTURE, pinned: null, line: [at(STRUCTURE, -60, 0), at(STRUCTURE, 0, 0), at(STRUCTURE, 60, 0)] } as never);
layout.structures.push(box(STRUCTURE, [-20, -14, 20, 14]));
// Lines are thinned to vertices 1.5 px apart before names are kept off them. A bump under 1.5 px into the name's best spot,
// just above a trail, disappears, so the name stays; without thinning it would move.
layout.places.push({ id: "synthetic:thinning", name: "Spike Test", kind: "crossing", anchor: THINNING, area: null, owner: null, leader: true, minZoom: 15 } as never);
layout.trails.push([at(THINNING, -140, 4.5), at(THINNING, -40, 4.5), at(THINNING, -39.5, 3.6), at(THINNING, 60, 4.5)]);

// Text boxes are part of the input, so neither language's text measuring is under test.
const boxes: Record<string, number[]> = {};
for (const text of [...layout.places.map((p: { name: string }) => p.name), ...layout.distances.map((d: { text: string }) => d.text)]) {
	boxes[text] = [Math.ceil(text.length * size * 0.56) + 8, Math.ceil(size * 1.2) + 2];
}

const PHONE = [390, 844];
const cases: Case[] = [
	...scenes.cases,
	{ name: "Made up: a meadow's name kept off another field", screen: PHONE, center: FOREIGN, views: [{ zoom: 18 }] },
	{ name: "Made up: a distance kept off a building", screen: PHONE, center: STRUCTURE, views: [{ zoom: 18 }] },
	{ name: "Made up: a bump under 1.5 px thinned away", screen: PHONE, center: THINNING, views: [{ zoom: 18 }] },
];

const measure = (text: string) => ({ width: boxes[text][0], height: boxes[text][1] });
const pair = (p: Point) => [rounded(p.x, 3), rounded(p.y, 3)];
const output = cases.map((test) => {
	const planner = createLabelPlanner(layout as unknown as LabelLayout, measure);
	const steps = test.views.map((view) => {
		const zoom = view.zoom, overviewZoom = view.overview ?? test.overview ?? 14;
		const [width, height] = view.screen ?? test.screen;
		const center = unit(view.center ?? test.center);
		const worldSize = rounded(512 * 2 ** zoom, 3);
		const left = rounded(center.x * worldSize - width / 2, 3), top = rounded(center.y * worldSize - height / 2, 3);
		const visible = [left + 4, top + 4, width - 8, height - 8].map((value) => rounded(value, 3));
		const controls = (view.controls ?? []).map(([x, y, w, h]) => [rounded(left + x, 3), rounded(top + y, 3), w, h]);
		const rect = ([x, y, w, h]: number[]) => ({ x0: x, y0: y, x1: x + w, y1: y + h });
		const expected = planner.plan(zoom, overviewZoom, worldSize, rect(visible), controls.map(rect)).map((placement) => ({
			id: placement.id, offset: pair(placement.offset), leaderEnd: placement.leaderEnd && pair(placement.leaderEnd),
		}));
		return { zoom, overviewZoom, worldSize, visible, controls, expected };
	});
	return { name: test.name, steps };
});

// One line per layout key and per step, so a change in the rules reads as a short diff.
const object = (entries: [string, unknown][]) => entries.map(([key, value]) => `${JSON.stringify(key)}:${JSON.stringify(value)}`).join(",\n");
const text = `{\n${object([["note", "Generated by cloud/test/build-label-fixture.ts. Checked by cloud/test/labels.test.ts and ios/SilvaTests/LayoutTests.swift."], ["boxes", boxes]])},\n"layout":{\n${object(Object.entries(layout))}\n},\n"cases":[\n${output.map((test) => `{"name":${JSON.stringify(test.name)},"steps":[\n${test.steps.map((step) => JSON.stringify(step)).join(",\n")}\n]}`).join(",\n")}\n]\n}\n`;
writeFileSync(target, text);

const names = (step: { expected: { id: string }[] }) => step.expected.filter((p) => !p.id.startsWith("distance:")).length;
for (const test of output) console.log(`${test.name}: ${test.steps.map((s) => `z${s.zoom} ${names(s)}n/${s.expected.filter((p) => p.leaderEnd).length}l/${s.expected.length - names(s)}d`).join("  ")}`);
console.log(`${text.length} bytes, ${layout.places.length} places, ${layout.distances.length} distances, ${layout.crossings.length} crossings, ${layout.trails.length} trail pieces`);
