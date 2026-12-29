import { describe, expect, it } from "vitest";
import indexText from "#hosted/trees3d/index.json?raw";
import {
	buildInstances, cameraIn, clearTrails, crownScale, decodeGeneric, decodeMeasured, decodeTemplates, detailFor, fromHsv, fromMercator, grade, hexColor, icosphere, invert,
	LUMP_BYTES, lngLat, localOf, modelMatrix, multiply, nearLines, octahedron, placeTemplate, roofMesh, SWELL, TILE_M, toHsv, toMercator, TRUNK_BYTES, type GenericTree, type Lump, type MeasuredTree,
	type TreesIndex,
} from "../src/client/trees3d.ts";

const INDEX = JSON.parse(indexText) as TreesIndex & { corners_lnglat: { northeast: [number, number] }; generic: { span_m: [number, number] } };

/** Little-endian bytes from a list of [kind, value] fields. */
function pack(fields: ["u8" | "u16" | "i16", number][]): ArrayBuffer {
	const size = fields.reduce((sum, [kind]) => sum + (kind === "u8" ? 1 : 2), 0), buffer = new ArrayBuffer(size), view = new DataView(buffer);
	let o = 0;
	for (const [kind, value] of fields) {
		if (kind === "u8") view.setUint8(o++, value);
		else { if (kind === "u16") view.setUint16(o, value, true); else view.setInt16(o, value, true); o += 2; }
	}
	return buffer;
}

/** A 4-vector through a column-major 4 × 4 matrix. */
const apply = (m: ArrayLike<number>, v: number[]) => [0, 1, 2, 3].map((row) => v.reduce((sum, value, col) => sum + m[col * 4 + row] * value, 0));

const lump = (east: number, north: number, up: number, r: number, rgb: [number, number, number] = [90, 120, 60], kind = 0): Lump => ({ east, north, up, rx: r, ry: r, rz: r, turn: 0, rgb, kind, ao: 1 });

describe("the trees' frame", () => {
	const meters = (a: [number, number], b: [number, number]) => Math.hypot(a[0] - b[0], a[1] - b[1]) / INDEX.mercator.meter;

	it("puts the box's corners within half a meter of where the index has them", () => {
		const mercator = ([lng, lat]: [number, number]): [number, number] => [(lng + 180) / 360, (1 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / Math.PI) / 2];
		const [east, north] = INDEX.generic.span_m;
		expect(meters(toMercator(INDEX, 0, 0), mercator(INDEX.origin_lnglat))).toBeLessThan(0.5);
		expect(meters(toMercator(INDEX, east, north), mercator(INDEX.corners_lnglat.northeast))).toBeLessThan(0.5);
		const [lng, lat] = lngLat(...mercator(INDEX.origin_lnglat));
		expect(lng).toBeCloseTo(INDEX.origin_lnglat[0], 9);
		expect(lat).toBeCloseTo(INDEX.origin_lnglat[1], 9);
	});
	it("turns back from Web Mercator to the same meters", () => {
		for (const [east, north] of [[0, 0], [1200.5, 30], [1920, 1960], [-40, 4000]]) {
			const [e, n] = fromMercator(INDEX, ...toMercator(INDEX, east, north));
			expect(e).toBeCloseTo(east, 4);
			expect(n).toBeCloseTo(north, 4);
		}
	});
	it("carries a point and its height through the model matrix as MapLibre scales them", () => {
		const m = modelMatrix(INDEX), [x, y, z, w] = apply(m, [500, 700, 30, 1]), [mx, my] = toMercator(INDEX, 500, 700);
		expect([x, y, w]).toEqual([mx, my, 1].map((value) => expect.closeTo(value, 12)));
		expect(z / INDEX.mercator.meter).toBeCloseTo(30, 9);
	});
	it("inverts a matrix, and refuses one with no inverse", () => {
		const m = modelMatrix(INDEX), identity = multiply(invert(m)!, m);
		identity.forEach((value, i) => expect(value).toBeCloseTo(i % 5 === 0 ? 1 : 0, 6));
		expect(invert(new Float64Array(16))).toBeNull();
	});
	it("finds the camera in a perspective view", () => {
		const f = 1 / Math.tan(0.6), near = 1, far = 1000, camera = [12, -7, 40];
		const projection = [f / 1.5, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, (2 * far * near) / (near - far), 0];
		const view = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -camera[0], -camera[1], -camera[2], 1];
		cameraIn(multiply(projection, view))!.forEach((value, i) => expect(value).toBeCloseTo(camera[i], 6));
		expect(cameraIn(modelMatrix(INDEX))).toBeNull();
	});
});

describe("the trees' files", () => {
	it("read a measured tree: its header, then each lump's place, height, radii, turn, color, kind and height in the crown", () => {
		const head: ["u8" | "u16", number][] = [["u16", 65535], ["u16", 0], ["u16", 2150], ["u16", 400], ["u8", 30], ["u8", 1], ["u8", 1], ["u8", 1], ["u8", 0], ["u8", 0], ["u8", 0], ["u8", 0]];
		const one: ["u8" | "u16", number][] = [["u16", 32768], ["u16", 65535], ["u16", 1234], ["u8", 40], ["u8", 20], ["u8", 10], ["u8", 64], ["u8", 10], ["u8", 200], ["u8", 30], ["u8", 1], ["u8", 255], ["u8", 0]];
		const [tree] = decodeMeasured(pack([...head, ...one]), [1920, 1960]);
		expect(tree).toMatchObject({ east: 1920, north: 0, height: 21.5, trunkTop: 4, trunkRadius: 0.3, majors: 1, conifer: true });
		expect(tree.lumps).toHaveLength(1);
		expect(tree.lumps[0]).toEqual({
			east: expect.closeTo(960.01, 1), north: 1960, up: 12.34, rx: expect.closeTo(2, 9), ry: expect.closeTo(1, 9), rz: expect.closeTo(0.5, 9),
			turn: expect.closeTo(Math.PI / 2, 9), rgb: [10, 200, 30], kind: 1, ao: 1,
		});
	});
	it("read the template crowns one after another, each its own number of lumps, north flipped from the file's south", () => {
		const index = { templates: { file: "", scale: 10000, radius_scale: 500, list: [{ group: "conifer", lumps: 1, majors: 1, radius: 0.3, base: 0.2 }, { group: "red", lumps: 1, majors: 1, radius: 0.4, base: 0.1 }] } };
		const record = (e: number, u: number, s: number): ["u8" | "i16", number][] => [["i16", e], ["i16", u], ["i16", s], ["u8", 50], ["u8", 100], ["u8", 25], ["u8", 0], ["u8", 1], ["u8", 2], ["u8", 3], ["u8", 0], ["u8", 128], ["u8", 0]];
		const [[a], [b]] = decodeTemplates(pack([...record(-5000, 10000, 2500), ...record(0, 0, -10000)]), index);
		expect([a.east, a.up, a.north]).toEqual([-0.5, 1, -0.25]);
		expect([a.rx, a.ry, a.rz]).toEqual([0.1, 0.2, 0.05]);
		expect(a.rgb).toEqual([1, 2, 3]);
		expect(b.north).toBe(1);
	});
	it("read a generic tree: place in the box, height, crown, template, turn and tint", () => {
		const [tree] = decodeGeneric(pack([["u16", 65535], ["u16", 0], ["u8", 100], ["u8", 35], ["u8", 7], ["u8", 128], ["u8", 255]]), [1920, 1960]);
		expect(tree).toEqual({ east: 1920, north: 0, height: 25, crown: 3.5, template: 7, turn: expect.closeTo(Math.PI, 9), tint: expect.closeTo(1.06, 9) });
	});
});

describe("a generic tree's borrowed crown", () => {
	const tree: GenericTree = { east: 100, north: 200, height: 20, crown: 4, template: 0, turn: Math.PI / 2, tint: 1.1 };

	it("is widened toward the tree's own crown, within bounds", () => {
		expect(crownScale(tree, 0.2)).toBeCloseTo(1, 9);
		expect(crownScale({ crown: 40, height: 20 }, 0.2)).toBe(1.8);
		expect(crownScale({ crown: 0.1, height: 20 }, 0.2)).toBe(0.6);
	});
	it("is turned, widened, raised from the ground and tinted", () => {
		const [placed] = placeTemplate(tree, [lump(0.1, 0, 0.5, 0.05, [100, 200, 250])], 0.2, 50);
		expect(placed.east).toBeCloseTo(100, 9);
		expect(placed.north).toBeCloseTo(202, 9);
		expect(placed.up).toBe(60);
		expect([placed.rx, placed.rz]).toEqual([expect.closeTo(1, 9), expect.closeTo(1, 9)]);
		expect(placed.turn).toBeCloseTo(Math.PI / 2, 9);
		expect(placed.rgb.map(Math.round)).toEqual([110, 220, 255]);
	});
});

describe("the colors", () => {
	const hue = (rgb: [number, number, number]) => toHsv(rgb.map((c) => c / 255) as [number, number, number]);

	it("turn to hue, saturation and value and back", () => {
		for (const rgb of [[0.2, 0.5, 0.1], [0.9, 0.3, 0.1], [0.5, 0.5, 0.5], [0.1, 0.2, 0.8]] as [number, number, number][]) {
			fromHsv(toHsv(rgb)).forEach((c, i) => expect(c).toBeCloseTo(rgb[i], 9));
		}
	});
	it("make the photos' olive and grey greens a lush green", () => {
		for (const photo of [[110, 112, 70], [128, 128, 126], [70, 80, 40]] as [number, number, number][]) {
			const [h, s] = hue(grade(photo, 0, 0.5));
			expect(h).toBeGreaterThan(0.22);
			expect(h).toBeLessThan(0.33);
			expect(s).toBeGreaterThanOrEqual(0.41);
		}
	});
	it("keep autumn's oranges and reds as accents", () => {
		const [h, s] = hue(grade([200, 90, 30], 0, 0.5));
		expect(h).toBeLessThan(0.1);
		expect(s).toBeGreaterThan(0.55);
	});
	it("draw every conifer a deeper blue-green", () => {
		const [h, s, v] = hue(grade([150, 140, 60], 1, 0.5));
		expect(h).toBeCloseTo(0.36, 2);
		expect(s).toBeCloseTo(0.42, 1);
		expect(v).toBeLessThan(0.6);
	});
	it("read the map's fog color, or keep the last", () => {
		expect(hexColor("#ff8000", [0, 0, 0])).toEqual([1, 128 / 255, 0]);
		expect(hexColor("rgba(1,2,3,1)", [0.5, 0.5, 0.5])).toEqual([0.5, 0.5, 0.5]);
	});
});

describe("the instances the GPU draws", () => {
	const ground = (east: number) => east * 0.1;
	const measured: MeasuredTree[] = [
		{ east: 10, north: 10, height: 12, trunkTop: 3, trunkRadius: 0.2, conifer: false, majors: 1, lumps: [lump(10, 10, 9, 3), lump(12, 10, 8, 1.5), lump(9, 11, 7, 1)] },
		{ east: 200, north: 10, height: 15, trunkTop: 4, trunkRadius: 0.25, conifer: true, majors: 2, lumps: [lump(200, 10, 6, 2, [90, 100, 50], 1), lump(200, 10, 14, 0.5, [90, 100, 50], 2)] },
	];
	const generic: GenericTree[] = [{ east: 15, north: 20, height: 10, crown: 2, template: 0, turn: 0, tint: 1 }];
	const templates = [[lump(0, 0, 0.8, 0.1), lump(0.05, 0, 0.6, 0.08)]];
	const built = buildInstances([320, 160], measured, generic, templates, [{ radius: 0.2, base: 0.3, majors: 1 }], ground);
	const f = new Float32Array(built.lumps), b = new Uint8Array(built.lumps), i8 = new Int8Array(built.lumps);

	it("sorts the trees into 160 m tiles, each tile's big lumps first", () => {
		expect(built.columns).toBe(2);
		expect(built.tiles).toHaveLength(2);
		const [west, east] = built.tiles;
		expect([west.lumps, west.majors, west.trunks]).toEqual([5, 2, 2]);
		expect([east.lumps, east.majors, east.trunks, east.lumpStart]).toEqual([2, 2, 1, 5]);
		// The west tile's two majors are the measured tree's body and the generic tree's first lump, then the rest.
		const radii = [0, 1, 2, 3, 4].map((i) => b[i * LUMP_BYTES + 12] * 0.05);
		expect(radii[0]).toBeCloseTo(3 * SWELL, 1);
		expect(f[(LUMP_BYTES / 4) * 1]).toBe(15);
		expect(radii.slice(2).every((r) => r < 3)).toBe(true);
	});
	it("stands each lump on the ground, graded, with its offset from its crown's middle", () => {
		expect(f[2]).toBeCloseTo(ground(10) + 9, 4);
		const rgb = [b[16], b[17], b[18]] as [number, number, number];
		expect(toHsv(rgb.map((c) => c / 255) as [number, number, number])[0]).toBeGreaterThan(0.22);
		// The body is the biggest lump, so the crown's middle sits near it: a small offset.
		expect(Math.abs(i8[24]) * 0.25).toBeLessThan(1);
		expect(i8[26] * 0.25).toBeGreaterThan(0);
	});
	it("bounds each tile around its lumps with room for swelling", () => {
		const [west] = built.tiles;
		expect(west.min[0]).toBeLessThan(10 - 3 * SWELL);
		expect(west.max[2]).toBeGreaterThan(ground(10) + 9 + 3 * SWELL);
	});
	it("gives each trunk its crown's reach and the ground's slope, for its shadow", () => {
		const t = new Uint8Array(built.trunks), tf = new Float32Array(built.trunks), s8 = new Int8Array(built.trunks);
		expect(built.trunks.byteLength).toBe(3 * TRUNK_BYTES);
		expect(tf[2]).toBeCloseTo(ground(10), 5);
		expect(t[12]).toBe(20);
		expect(t[14] * 0.1).toBeGreaterThan(3);
		// The ground rises 0.1 m a meter to the east: 0.2 m over two meters, in hundredths.
		expect(s8[16]).toBe(10);
		expect(s8[17]).toBe(0);
	});
});

describe("how much to draw", () => {
	it("steps from fine spheres near to big lumps on octahedra far", () => {
		expect(detailFor(100)).toEqual({ mesh: 3, all: true, trunks: true, shadows: true });
		expect(detailFor(20)).toEqual({ mesh: 2, all: true, trunks: true, shadows: true });
		expect(detailFor(5)).toEqual({ mesh: 1, all: true, trunks: false, shadows: true });
		expect(detailFor(3)).toEqual({ mesh: 1, all: false, trunks: false, shadows: true });
		expect(detailFor(1)).toEqual({ mesh: 0, all: false, trunks: false, shadows: false });
	});
	it("asks a phone for more pixels before each step", () => {
		expect(detailFor(50, 1.6).mesh).toBe(2);
		expect(detailFor(5, 1.6).all).toBe(false);
	});
	it("builds the meshes with their faces out, the same way round", () => {
		const meshes = [octahedron(), icosphere(0), icosphere(1), icosphere(2)];
		expect(meshes.map((m) => [m.positions.length / 3, m.indices.length / 3])).toEqual([[6, 8], [12, 20], [42, 80], [162, 320]]);
		for (const { positions: p, indices } of meshes) {
			for (let i = 0; i < indices.length; i += 3) {
				const [a, b, c] = [indices[i], indices[i + 1], indices[i + 2]].map((k) => [p[k * 3], p[k * 3 + 1], p[k * 3 + 2]]);
				const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]], v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
				const n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
				expect(n[0] * (a[0] + b[0] + c[0]) + n[1] * (a[1] + b[1] + c[1]) + n[2] * (a[2] + b[2] + c[2])).toBeGreaterThan(0);
			}
		}
	});
	it("keeps tiles 160 m on a side", () => expect(TILE_M).toBe(160));
});

describe("roofMesh", () => {
	it("raises each building's vertices to the ground at its middle and keeps the triangles", () => {
		const size = INDEX.roofs.vertex_bytes, floats = size / 4;
		const bytes = new ArrayBuffer(3 * size + 12), f = new Float32Array(bytes, 0, 3 * floats);
		for (let i = 0; i < 3; i++) f[i * floats + 2] = i;
		new Uint32Array(bytes, 3 * size, 3).set([0, 1, 2]);
		const idx = { roofs: { ...INDEX.roofs, vertices: 3, triangles: 1, buildings: [{ ...INDEX.roofs.buildings[0], middle: [10, 0], vertices: 1 }, { ...INDEX.roofs.buildings[0], middle: [20, 0], vertices: 2 }] } };
		const { vertices, indices } = roofMesh(bytes, idx, (east) => east * 10);
		const up = new Float32Array(vertices);
		expect([up[2], up[floats + 2], up[2 * floats + 2]]).toEqual([100, 201, 202]);
		expect([...indices]).toEqual([0, 1, 2]);
	});
});

describe("the woods along a trail", () => {
	const lump = (east: number, north: number): Lump => ({ east, north, up: 10, rx: 3, ry: 3, rz: 3, turn: 0, rgb: [0.2, 0.4, 0.2], kind: 0, ao: 1 });
	const generic = (east: number, crown: number): GenericTree => ({ east, north: 0, height: 20, crown, template: 0, turn: 0, tint: 0 });

	it("measures each place's distance to the nearest line, and nothing past the reach", () => {
		const near = nearLines([[[0, -50], [0, 50]], [[100, 0], [200, 0]]], 20);
		expect(near(5, 0)).toBeCloseTo(5);
		expect(near(150, 12)).toBeCloseTo(12);
		expect(near(50, 0)).toBe(Infinity);
	});

	it("stands back from the trail: lumps near it go, a tree on it goes, and a far tree stays whole", () => {
		const near = nearLines([[[0, -50], [0, 50]]], 30);
		const measured: MeasuredTree[] = [
			{ east: 9, north: 0, height: 20, trunkTop: 4, trunkRadius: 0.3, conifer: false, majors: 2, lumps: [lump(4, 0), lump(12, 0), lump(9, 3)] },
			{ east: 2, north: 10, height: 20, trunkTop: 4, trunkRadius: 0.3, conifer: false, majors: 1, lumps: [lump(9, 10)] },
			{ east: 25, north: 0, height: 20, trunkTop: 4, trunkRadius: 0.3, conifer: true, majors: 1, lumps: [lump(25, 0)] },
		];
		const cleared = clearTrails(measured, [generic(8, 6), generic(10, 6)], near, 6);
		expect(cleared.measured.map((tree) => tree.lumps.map((l) => l.east))).toEqual([[12, 9], [25]]);
		expect(cleared.measured[0].majors).toBe(1);
		expect(cleared.generic.map((tree) => tree.east)).toEqual([10]);
	});

	it("puts a trail's longitude and latitude in the trees' meters", () => {
		const [lng, lat] = INDEX.corners_lnglat.northeast, [east, north] = localOf(INDEX, lng, lat);
		const [span] = INDEX.generic.span_m;
		expect(Math.abs(east - span)).toBeLessThan(1);
		expect(north).toBeGreaterThan(0);
	});
});
