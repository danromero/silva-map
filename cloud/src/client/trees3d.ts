import type { CustomLayerInterface, CustomRenderMethodInput, Map as MapView } from "maplibre-gl";
import { EXAGGERATION, heightAt, type HeightGrid } from "./heights.ts";

/**
 * The 3D view's trees, by Dan's direction on December 2: trees drawn as trees, pleasing first and close to the data second, and
 * fast. Where a survey's drone cloud measured them ([modules.trees_3d] measured), each crown keeps its own shape as a few soft
 * lumps; everywhere else in the terrain's box, a generic tree at each lidar treetop borrows the lumps of a real crown. Hardwoods are lumps where
 * their points cluster; conifers clean cones of tiers. Colors are the photos' made lush (grade()). Buildings are squared walls and
 * hipped roofs from their own points. The files are scripts/trees_3d.py's, in cloud/public/trees3d/.
 *
 * Drawn straight into the map's depth, with no offscreen passes: lumps are instanced spheres, shaped and roughened in the vertex
 * shader, each crown shaded as one mass and given a leafy surface up close; then trunks, buildings, and a soft shadow under each
 * tree, multiplied into the ground. The box is cut into tiles, each with its trees' big lumps first, so a far tile draws only those
 * on a coarser mesh (detailFor()), and a tile out of view draws nothing.
 */

export interface TreesIndex {
	origin_lnglat: [number, number];
	mercator: { x: [number, number, number]; y: [number, number, number]; meter: number };
	measured: { file: string; trees: number; lumps: number };
	templates: { file: string; scale: number; radius_scale: number; list: { group: string; lumps: number; majors: number; radius: number; base: number }[] };
	generic: { file: string; count: number; span_m: [number, number] };
	walls: { file: string };
	roofs: { file: string; vertex_bytes: number; vertices: number; triangles: number; buildings: { name: string; middle: [number, number]; vertices: number }[] };
}

/** Web Mercator, 0 to 1, of a point east and north of the origin in meters. */
export function toMercator(index: Pick<TreesIndex, "mercator">, east: number, north: number): [number, number] {
	const { x, y } = index.mercator;
	return [x[0] + x[1] * east + x[2] * north, y[0] + y[1] * east + y[2] * north];
}

/** The meters east and north of the origin at a Web Mercator point: the affine's inverse. */
export function fromMercator(index: Pick<TreesIndex, "mercator">, mx: number, my: number): [number, number] {
	const { x, y } = index.mercator, det = x[1] * y[2] - x[2] * y[1], dx = mx - x[0], dy = my - y[0];
	return [(dx * y[2] - x[2] * dy) / det, (x[1] * dy - dx * y[1]) / det];
}

export function lngLat(mx: number, my: number): [number, number] {
	return [mx * 360 - 180, (Math.atan(Math.sinh(Math.PI * (1 - 2 * my))) * 180) / Math.PI];
}

/** a × b, 4 × 4, column-major, in doubles. */
export function multiply(a: ArrayLike<number>, b: ArrayLike<number>): Float64Array {
	const out = new Float64Array(16);
	for (let col = 0; col < 4; col++) for (let row = 0; row < 4; row++) {
		let sum = 0;
		for (let k = 0; k < 4; k++) sum += a[k * 4 + row] * b[col * 4 + k];
		out[col * 4 + row] = sum;
	}
	return out;
}

/** The matrix from the local frame (meters east, north and up from the origin) to Web Mercator, with heights scaled as MapLibre's. */
export function modelMatrix(index: Pick<TreesIndex, "mercator">): Float64Array {
	const { x, y, meter } = index.mercator;
	return Float64Array.from([x[1], y[1], 0, 0, x[2], y[2], 0, 0, 0, 0, meter, 0, x[0], y[0], 0, 1]);
}

/** The inverse of a 4 × 4 matrix, column-major, or null when it has none. */
export function invert(m: ArrayLike<number>): Float64Array | null {
	const inv = new Float64Array(16);
	inv[0] = m[5] * m[10] * m[15] - m[5] * m[11] * m[14] - m[9] * m[6] * m[15] + m[9] * m[7] * m[14] + m[13] * m[6] * m[11] - m[13] * m[7] * m[10];
	inv[4] = -m[4] * m[10] * m[15] + m[4] * m[11] * m[14] + m[8] * m[6] * m[15] - m[8] * m[7] * m[14] - m[12] * m[6] * m[11] + m[12] * m[7] * m[10];
	inv[8] = m[4] * m[9] * m[15] - m[4] * m[11] * m[13] - m[8] * m[5] * m[15] + m[8] * m[7] * m[13] + m[12] * m[5] * m[11] - m[12] * m[7] * m[9];
	inv[12] = -m[4] * m[9] * m[14] + m[4] * m[10] * m[13] + m[8] * m[5] * m[14] - m[8] * m[6] * m[13] - m[12] * m[5] * m[10] + m[12] * m[6] * m[9];
	inv[1] = -m[1] * m[10] * m[15] + m[1] * m[11] * m[14] + m[9] * m[2] * m[15] - m[9] * m[3] * m[14] - m[13] * m[2] * m[11] + m[13] * m[3] * m[10];
	inv[5] = m[0] * m[10] * m[15] - m[0] * m[11] * m[14] - m[8] * m[2] * m[15] + m[8] * m[3] * m[14] + m[12] * m[2] * m[11] - m[12] * m[3] * m[10];
	inv[9] = -m[0] * m[9] * m[15] + m[0] * m[11] * m[13] + m[8] * m[1] * m[15] - m[8] * m[3] * m[13] - m[12] * m[1] * m[11] + m[12] * m[3] * m[9];
	inv[13] = m[0] * m[9] * m[14] - m[0] * m[10] * m[13] - m[8] * m[1] * m[14] + m[8] * m[2] * m[13] + m[12] * m[1] * m[10] - m[12] * m[2] * m[9];
	inv[2] = m[1] * m[6] * m[15] - m[1] * m[7] * m[14] - m[5] * m[2] * m[15] + m[5] * m[3] * m[14] + m[13] * m[2] * m[7] - m[13] * m[3] * m[6];
	inv[6] = -m[0] * m[6] * m[15] + m[0] * m[7] * m[14] + m[4] * m[2] * m[15] - m[4] * m[3] * m[14] - m[12] * m[2] * m[7] + m[12] * m[3] * m[6];
	inv[10] = m[0] * m[5] * m[15] - m[0] * m[7] * m[13] - m[4] * m[1] * m[15] + m[4] * m[3] * m[13] + m[12] * m[1] * m[7] - m[12] * m[3] * m[5];
	inv[14] = -m[0] * m[5] * m[14] + m[0] * m[6] * m[13] + m[4] * m[1] * m[14] - m[4] * m[2] * m[13] - m[12] * m[1] * m[6] + m[12] * m[2] * m[5];
	inv[3] = -m[1] * m[6] * m[11] + m[1] * m[7] * m[10] + m[5] * m[2] * m[11] - m[5] * m[3] * m[10] - m[9] * m[2] * m[7] + m[9] * m[3] * m[6];
	inv[7] = m[0] * m[6] * m[11] - m[0] * m[7] * m[10] - m[4] * m[2] * m[11] + m[4] * m[3] * m[10] + m[8] * m[2] * m[7] - m[8] * m[3] * m[6];
	inv[11] = -m[0] * m[5] * m[11] + m[0] * m[7] * m[9] + m[4] * m[1] * m[11] - m[4] * m[3] * m[9] - m[8] * m[1] * m[7] + m[8] * m[3] * m[5];
	inv[15] = m[0] * m[5] * m[10] - m[0] * m[6] * m[9] - m[4] * m[1] * m[10] + m[4] * m[2] * m[9] + m[8] * m[1] * m[6] - m[8] * m[2] * m[5];
	const det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
	if (!det) return null;
	for (let i = 0; i < 16; i++) inv[i] /= det;
	return inv;
}

/** The camera's place in a frame whose clip matrix is `m`: the point with clip x, y and w all zero. */
export function cameraIn(m: ArrayLike<number>): [number, number, number] | null {
	const inv = invert(m);
	if (!inv) return null;
	const w = inv[11];
	return w ? [inv[8] / w, inv[9] / w, inv[10] / w] : null;
}

/** One lump: its middle (east, north and up in meters), radii east, north and up in meters, turn, color, kind and height in its crown. */
export interface Lump { east: number; north: number; up: number; rx: number; ry: number; rz: number; turn: number; rgb: [number, number, number]; kind: number; ao: number }
export interface MeasuredTree { east: number; north: number; height: number; trunkTop: number; trunkRadius: number; conifer: boolean; majors: number; lumps: Lump[] }

/** Lump kinds, as the files have them. */
export const KIND = { hardwood: 0, tier: 1, tip: 2 } as const;

/** The measured trees: a 16-byte header each, then its lumps, 16 bytes each, their middles' heights over the lidar's ground. */
export function decodeMeasured(bytes: ArrayBuffer, span: [number, number]): MeasuredTree[] {
	const v = new DataView(bytes), trees: MeasuredTree[] = [];
	for (let o = 0; o + 16 <= bytes.byteLength;) {
		const count = v.getUint8(o + 9), tree: MeasuredTree = {
			east: (v.getUint16(o, true) / 65535) * span[0], north: (v.getUint16(o + 2, true) / 65535) * span[1], height: v.getUint16(o + 4, true) / 100,
			trunkTop: v.getUint16(o + 6, true) / 100, trunkRadius: v.getUint8(o + 8) / 100, majors: v.getUint8(o + 10), conifer: v.getUint8(o + 11) === 1, lumps: [],
		};
		o += 16;
		for (let i = 0; i < count; i++, o += 16) {
			tree.lumps.push({
				east: (v.getUint16(o, true) / 65535) * span[0], north: (v.getUint16(o + 2, true) / 65535) * span[1], up: v.getUint16(o + 4, true) / 100,
				rx: v.getUint8(o + 6) * 0.05, ry: v.getUint8(o + 7) * 0.05, rz: v.getUint8(o + 8) * 0.05, turn: (v.getUint8(o + 9) / 256) * Math.PI * 2,
				rgb: [v.getUint8(o + 10), v.getUint8(o + 11), v.getUint8(o + 12)], kind: v.getUint8(o + 13), ao: v.getUint8(o + 14) / 255,
			});
		}
		trees.push(tree);
	}
	return trees;
}

/** The real crowns the generic trees borrow, each its lumps relative to its treetop over its height (east, up over the ground, north). */
export function decodeTemplates(bytes: ArrayBuffer, index: Pick<TreesIndex, "templates">): Lump[][] {
	const v = new DataView(bytes), { scale, radius_scale: rs, list } = index.templates, out: Lump[][] = [];
	let o = 0;
	for (const t of list) {
		const lumps: Lump[] = [];
		for (let i = 0; i < t.lumps; i++, o += 16) {
			lumps.push({
				east: v.getInt16(o, true) / scale, up: v.getInt16(o + 2, true) / scale, north: -v.getInt16(o + 4, true) / scale,
				rx: v.getUint8(o + 6) / rs, ry: v.getUint8(o + 7) / rs, rz: v.getUint8(o + 8) / rs, turn: (v.getUint8(o + 9) / 256) * Math.PI * 2,
				rgb: [v.getUint8(o + 10), v.getUint8(o + 11), v.getUint8(o + 12)], kind: v.getUint8(o + 13), ao: v.getUint8(o + 14) / 255,
			});
		}
		out.push(lumps);
	}
	return out;
}

export interface GenericTree { east: number; north: number; height: number; crown: number; template: number; turn: number; tint: number }

/** The generic trees: east and north in the box, height, crown radius, template, turn and tint. */
export function decodeGeneric(bytes: ArrayBuffer, span: [number, number]): GenericTree[] {
	const v = new DataView(bytes), trees: GenericTree[] = [];
	for (let o = 0; o + 9 <= bytes.byteLength; o += 9) {
		trees.push({
			east: (v.getUint16(o, true) / 65535) * span[0], north: (v.getUint16(o + 2, true) / 65535) * span[1],
			height: v.getUint8(o + 4) / 4, crown: v.getUint8(o + 5) / 10, template: v.getUint8(o + 6),
			turn: (v.getUint8(o + 7) / 256) * Math.PI * 2, tint: 0.94 + (v.getUint8(o + 8) / 255) * 0.12,
		});
	}
	return trees;
}

/** How wide a generic tree's borrowed crown is drawn, over the crown's own: its spacing-based radius against the template's, within bounds. */
export function crownScale(tree: Pick<GenericTree, "crown" | "height">, templateRadius: number): number {
	return Math.min(1.8, Math.max(0.6, tree.crown / (Math.max(templateRadius, 0.15) * tree.height)));
}

/** A generic tree's lumps in the local frame: the template turned, widened by its crown and raised by its height, colored by its tint. */
export function placeTemplate(tree: GenericTree, template: Lump[], templateRadius: number, ground: number): Lump[] {
	const w = crownScale(tree, templateRadius) * tree.height, h = tree.height, c = Math.cos(tree.turn), s = Math.sin(tree.turn);
	return template.map((l) => {
		const e = l.east * w, n = l.north * w;
		return {
			east: tree.east + c * e - s * n, north: tree.north + s * e + c * n, up: ground + l.up * h, rx: l.rx * w, ry: l.ry * w, rz: l.rz * h,
			turn: l.turn + tree.turn, rgb: l.rgb.map((v) => Math.min(255, v * tree.tint)) as [number, number, number], kind: l.kind, ao: l.ao,
		};
	});
}

const smoothstep = (a: number, b: number, x: number) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

/** Red, green and blue, 0 to 1, as hue, saturation and value, 0 to 1. */
export function toHsv([r, g, b]: [number, number, number]): [number, number, number] {
	const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
	const h = d === 0 ? 0 : max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
	return [h / 6, max === 0 ? 0 : d / max, max];
}

export function fromHsv([h, s, v]: [number, number, number]): [number, number, number] {
	const f = (n: number) => { const k = (n + h * 6) % 6; return v - v * s * Math.max(0, Math.min(k, 4 - k, 1)); };
	return [f(5), f(3), f(1)];
}

/**
 * A lump's color made lush, pleasing before exact, by Dan's direction on December 2: the photos' greens moved to a summer green with
 * a little variety, their autumn oranges and reds kept as accents, greys and browns taken back to green, conifers a deeper
 * blue-green. Red, green and blue 0 to 255 in and out; `seed`, 0 to 1, picks the variety.
 */
export function grade(rgb: [number, number, number], kind: number, seed: number): [number, number, number] {
	const [h, s, v] = toHsv(rgb.map((c) => c / 255) as [number, number, number]);
	const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));
	let out: [number, number, number];
	if (kind > 0.5) out = [0.36 + (seed - 0.5) * 0.03, 0.42, 0.46 * (0.85 + 0.3 * v)];
	else {
		const warm = clamp((1 - smoothstep(0.075, 0.12, h) + smoothstep(0.88, 0.95, h)) * smoothstep(0.25, 0.45, s), 0, 1);
		const green: [number, number, number] = [h + (0.24 + 0.07 * seed - h) * 0.8, clamp(s * 1.2 + 0.15, 0.42, 0.68), clamp(0.22 + v * 0.62, 0.28, 0.66)];
		const accent: [number, number, number] = [h, clamp(s * 1.2, 0.55, 0.85), clamp(v * 1.1, 0.45, 0.82)];
		out = [green[0] + (accent[0] - green[0]) * warm, green[1] + (accent[1] - green[1]) * warm, green[2] + (accent[2] - green[2]) * warm];
	}
	return fromHsv([((out[0] % 1) + 1) % 1, out[1], out[2]]).map((c) => Math.round(c * 255)) as [number, number, number];
}

/** How much bigger than the data each lump is drawn, so a crown's lumps close up. */
export const SWELL = 1.12;

/** Tiles' side in meters, and the lump and trunk records the GPU reads, in bytes. */
export const TILE_M = 160, LUMP_BYTES = 28, TRUNK_BYTES = 20;

/** A tile's share of the lump and trunk buffers, its big lumps first, and its bounds for culling. */
export interface TileRange { lumpStart: number; majors: number; lumps: number; trunkStart: number; trunks: number; min: [number, number, number]; max: [number, number, number] }

/**
 * Every tree's lumps and trunk, sorted into tiles for the GPU. `ground` gives the drawn ground's height at a place in the local frame.
 * A trunk record also carries its crown's reach and the ground's slope there, for the soft shadow drawn on the ground under it.
 */
export function buildInstances(
	span: [number, number], measured: MeasuredTree[], generic: GenericTree[], templates: Lump[][], info: { radius: number; base: number; majors: number }[],
	ground: (east: number, north: number) => number,
): { lumps: ArrayBuffer; trunks: ArrayBuffer; tiles: TileRange[]; columns: number } {
	const columns = Math.ceil(span[0] / TILE_M), rows = Math.ceil(span[1] / TILE_M);
	const tileOf = (east: number, north: number) => Math.min(rows - 1, Math.max(0, Math.floor(north / TILE_M))) * columns + Math.min(columns - 1, Math.max(0, Math.floor(east / TILE_M)));
	interface Tree { tile: number; lumps: Lump[]; majors: number; base: [number, number, number]; trunk: number; radius: number; reach?: number }
	const trees: Tree[] = [];
	for (const t of measured) {
		const lumps = t.lumps.map((l) => ({ ...l, up: ground(l.east, l.north) + l.up }));
		trees.push({ tile: tileOf(t.east, t.north), lumps, majors: t.majors, base: [t.east, t.north, ground(t.east, t.north)], trunk: t.trunkTop, radius: t.trunkRadius });
	}
	for (const t of generic) {
		const template = templates[t.template], g = ground(t.east, t.north), base = info[t.template].base * t.height;
		trees.push({
			tile: tileOf(t.east, t.north), lumps: placeTemplate(t, template, info[t.template].radius, g), majors: Math.min(template.length, info[t.template].majors), base: [t.east, t.north, g],
			trunk: base + 0.25 * (t.height - base), radius: Math.min(0.4, Math.max(0.1, 0.012 * t.height + 0.06)),
		});
	}
	const tiles: TileRange[] = Array.from({ length: columns * rows }, () => ({ lumpStart: 0, majors: 0, lumps: 0, trunkStart: 0, trunks: 0, min: [Infinity, Infinity, Infinity], max: [-Infinity, -Infinity, -Infinity] }));
	for (const t of trees) { const tile = tiles[t.tile]; tile.majors += t.majors; tile.lumps += t.lumps.length; tile.trunks++; }
	let lumpAt = 0, trunkAt = 0;
	for (const tile of tiles) { tile.lumpStart = lumpAt; tile.trunkStart = trunkAt; lumpAt += tile.lumps; trunkAt += tile.trunks; }
	const lumps = new ArrayBuffer(lumpAt * LUMP_BYTES), lf = new Float32Array(lumps), lb = new Uint8Array(lumps);
	const trunks = new ArrayBuffer(trunkAt * TRUNK_BYTES), tf = new Float32Array(trunks), tb = new Uint8Array(trunks);
	const majorCursor = tiles.map((t) => t.lumpStart), minorCursor = tiles.map((t) => t.lumpStart + t.majors), trunkCursor = tiles.map((t) => t.trunkStart);
	const byte = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
	// Generic trees share their templates' colors, so each color, kind and one of eight varieties is graded once.
	const graded = new Map<number, [number, number, number]>();
	const gradeOnce = (rgb: [number, number, number], kind: number, seed: number) => {
		const variety = Math.min(7, Math.floor(seed * 8)), key = ((byte(rgb[0]) * 256 + byte(rgb[1])) * 256 + byte(rgb[2])) * 32 + kind * 8 + variety;
		let out = graded.get(key);
		if (!out) graded.set(key, (out = grade(rgb, kind, (variety + 0.5) / 8)));
		return out;
	};
	trees.forEach((t, n) => {
		const tile = tiles[t.tile];
		// The crown's middle, its lumps' centers weighed by their size, for shading the crown as one.
		let volume = 0, mx = 0, my = 0, mz = 0;
		for (const l of t.lumps) { const w = l.rx * l.ry * l.rz; volume += w; mx += l.east * w; my += l.north * w; mz += l.up * w; }
		mx /= volume || 1; my /= volume || 1; mz /= volume || 1;
		t.lumps.forEach((l, k) => {
			const i = k < t.majors ? majorCursor[t.tile]++ : minorCursor[t.tile]++, f = i * (LUMP_BYTES / 4), b = i * LUMP_BYTES;
			lf[f] = l.east; lf[f + 1] = l.north; lf[f + 2] = l.up;
			lb[b + 12] = Math.max(1, byte((l.rx * SWELL) / 0.05)); lb[b + 13] = Math.max(1, byte((l.ry * SWELL) / 0.05)); lb[b + 14] = Math.max(1, byte((l.rz * SWELL) / 0.05));
			lb[b + 15] = byte(((l.turn / (Math.PI * 2)) % 1 + 1) % 1 * 256) % 256;
			const seed = (n * 37 + k * 101) & 255, [r, gg, bb] = gradeOnce(l.rgb, l.kind, (((seed * 0.0137 + l.east * 0.031) % 1) + 1) % 1);
			lb[b + 16] = r; lb[b + 17] = gg; lb[b + 18] = bb; lb[b + 19] = l.kind;
			lb[b + 20] = byte(l.ao * 255); lb[b + 21] = seed;
			const signed = (v: number) => (Math.max(-127, Math.min(127, Math.round(v / 0.25))) + 256) & 255;
			lb[b + 24] = signed(l.east - mx); lb[b + 25] = signed(l.north - my); lb[b + 26] = signed(l.up - mz);
			const reach = Math.max(l.rx, l.ry, l.rz) * SWELL;
			for (let a = 0; a < 3; a++) {
				const c = a === 0 ? l.east : a === 1 ? l.north : l.up;
				// Room for the far view's swelling and the roughening.
				tile.min[a] = Math.min(tile.min[a], c - reach * 1.45); tile.max[a] = Math.max(tile.max[a], c + reach * 1.45);
			}
		});
		const i = trunkCursor[t.tile]++, f = i * (TRUNK_BYTES / 4), b = i * TRUNK_BYTES, [e, nn, z] = t.base;
		let reach = 0;
		for (const l of t.lumps) reach = Math.max(reach, Math.hypot(l.east - e, l.north - nn) + Math.max(l.rx, l.ry));
		tf[f] = e; tf[f + 1] = nn; tf[f + 2] = z;
		tb[b + 12] = byte(t.radius * 100); tb[b + 13] = byte((t.trunk + 0.5) / 0.25); tb[b + 14] = byte(reach / 0.1);
		// The ground's fall over two meters east and north, in hundredths, signed.
		tb[b + 16] = (Math.max(-127, Math.min(127, Math.round((ground(e + 2, nn) - z) * 50))) + 256) & 255;
		tb[b + 17] = (Math.max(-127, Math.min(127, Math.round((ground(e, nn + 2) - z) * 50))) + 256) & 255;
	});
	return { lumps, trunks, tiles, columns };
}

/**
 * How a tile is drawn, from how many pixels a typical 1.8 m lump would cover at its nearest: every lump, on a fine sphere with
 * trunks, a coarse one with trunks, or the coarsest; then only its trees' big lumps, swollen a little to fill in, on the coarsest
 * sphere and then an octahedron. A lump a few pixels across looks as round with 20 sides as with 80, and one a pixel across as
 * round with 8. Shadows go with the octahedra, where they'd be a pixel wide. `strict` asks for more pixels before each step up, for
 * a phone. `mesh` is 0 to 3: the octahedron, then icospheres subdivided 0, 1 and 2 times.
 */
export const DETAIL_PX: [number, number, number, number] = [40, 8, 4, 2];
export interface Detail { mesh: 0 | 1 | 2 | 3; all: boolean; trunks: boolean; shadows: boolean }
export function detailFor(pixels: number, strict = 1, steps: [number, number, number, number] = DETAIL_PX): Detail {
	if (pixels > steps[0] * strict) return { mesh: 3, all: true, trunks: true, shadows: true };
	if (pixels > steps[1] * strict) return { mesh: 2, all: true, trunks: true, shadows: true };
	if (pixels > steps[2] * strict) return { mesh: 1, all: true, trunks: false, shadows: true };
	if (pixels > steps[3] * strict) return { mesh: 1, all: false, trunks: false, shadows: true };
	return { mesh: 0, all: false, trunks: false, shadows: false };
}

/** An octahedron's unit directions and triangles: 6 vertices, 8 triangles, for lumps a pixel or two across. */
export function octahedron(): { positions: Float32Array; indices: Uint16Array } {
	return {
		positions: Float32Array.from([1, 0, 0, -1, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 1, 0, 0, -1]),
		indices: Uint16Array.from([0, 2, 4, 2, 1, 4, 1, 3, 4, 3, 0, 4, 2, 0, 5, 1, 2, 5, 3, 1, 5, 0, 3, 5]),
	};
}

/** An icosphere's unit directions and triangles, `level` times subdivided: 12, 42 and 162 vertices. */
export function icosphere(level: number): { positions: Float32Array; indices: Uint16Array } {
	const t = (1 + Math.sqrt(5)) / 2, verts: number[][] = [[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]]
		.map((v) => { const l = Math.hypot(v[0], v[1], v[2]); return v.map((c) => c / l); });
	let faces = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]];
	for (let k = 0; k < level; k++) {
		const cache = new Map<string, number>(), mid = (a: number, b: number) => {
			const key = a < b ? `${a},${b}` : `${b},${a}`;
			let i = cache.get(key);
			if (i === undefined) {
				const v = [0, 1, 2].map((c) => verts[a][c] + verts[b][c]), l = Math.hypot(v[0], v[1], v[2]);
				i = verts.push(v.map((c) => c / l)) - 1;
				cache.set(key, i);
			}
			return i;
		};
		faces = faces.flatMap(([a, b, c]) => { const ab = mid(a, b), bc = mid(b, c), ca = mid(c, a); return [[a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]]; });
	}
	return { positions: Float32Array.from(verts.flat()), indices: Uint16Array.from(faces.flat()) };
}

/** An open, tapering trunk: 7 sides, directions around it and 0 at the foot to 1 at the top. */
function cylinder(): { positions: Float32Array; indices: Uint16Array } {
	const sides = 7, positions: number[] = [], indices: number[] = [];
	for (let i = 0; i < sides; i++) {
		const a = (i / sides) * Math.PI * 2;
		positions.push(Math.cos(a), Math.sin(a), 0, Math.cos(a), Math.sin(a), 1);
		const j = (i + 1) % sides;
		indices.push(i * 2, j * 2, j * 2 + 1, i * 2, j * 2 + 1, i * 2 + 1);
	}
	return { positions: Float32Array.from(positions), indices: Uint16Array.from(indices) };
}

/** The sun, from the west-northwest and 42° up, close to the map's own shading: east, north and up. */
export const SUN: [number, number, number] = (() => {
	const azimuth = (290 * Math.PI) / 180, altitude = (42 * Math.PI) / 180;
	return [Math.sin(azimuth) * Math.cos(altitude), Math.cos(azimuth) * Math.cos(altitude), Math.sin(altitude)];
})();

const NOISE = `
float hash(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float vnoise(vec3 x) {
	vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
	return mix(mix(mix(hash(i), hash(i + vec3(1, 0, 0)), f.x), mix(hash(i + vec3(0, 1, 0)), hash(i + vec3(1, 1, 0)), f.x), f.y),
		mix(mix(hash(i + vec3(0, 0, 1)), hash(i + vec3(1, 0, 1)), f.x), mix(hash(i + vec3(0, 1, 1)), hash(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}`;

const VERTEX = `#version 300 es
in vec3 a_pos; in vec3 i_center; in vec4 i_shape; in vec4 i_color; in vec4 i_extra; in vec3 a_normal; in vec3 a_color; in vec3 i_crown;
uniform mat4 u_matrix; uniform float u_inflate; uniform vec3 u_sun;
out vec3 v_normal; out vec3 v_world; out vec3 v_color; out float v_ao; out float v_kind;
void main() {
#if defined(TRUNK)
	// A trunk: radius in centimeters, height in quarter meters, from half a meter under the ground; darker toward its foot.
	float r = i_shape.x * 0.01, height = i_shape.y * 0.25;
	vec3 world = i_center + vec3(a_pos.xy * r * mix(1.0, 0.55, a_pos.z), a_pos.z * height - 0.5);
	v_normal = vec3(a_pos.xy, 0.2);
	v_color = vec3(0.089, 0.063, 0.043);
	v_ao = mix(0.5, 0.9, a_pos.z);
	v_kind = 3.0;
#elif defined(SHADOW)
	// A soft shadow on the ground under a crown, a little away from the sun, lying on the ground's slope there.
	float reach = max(i_shape.z * 0.1, 1.0);
	vec2 away = -normalize(u_sun.xy) * reach * 0.3, at = away + a_pos.xy * reach * 1.3;
	vec3 world = i_center + vec3(at, dot(at, i_extra.xy * 0.005) + 0.35);
	v_normal = vec3(a_pos.xy, 0.0);
	v_color = vec3(1.0);
	v_ao = 1.0;
	v_kind = 5.0;
#elif defined(ROOF)
	vec3 world = a_pos;
	v_normal = a_normal;
	v_color = pow(a_color, vec3(2.2));
	v_ao = 1.0;
	v_kind = 4.0;
#else
	// A lump: a sphere roughened so no two are alike. A conifer's tier is a skirt, flat below and narrowing up; its tip a spire.
	vec3 radii = i_shape.xyz * 0.05 * u_inflate, d = a_pos, s = d;
	float kind = i_color.w, seed = i_extra.y * 0.0246;
	if (kind > 1.5) { s.xy *= 1.0 - 0.8 * max(d.z, 0.0); s.z = d.z > 0.0 ? d.z * 1.25 : d.z * 0.35; }
	else if (kind > 0.5) { s.xy *= 1.0 - 0.6 * max(d.z, 0.0); s.z = d.z > 0.0 ? d.z : d.z * 0.28; }
	// Two crossed waves over the sphere, turned by the lump's seed: as lumpy as noise, for a fraction of the work.
	s *= 1.0 + sin(dot(d, vec3(4.1, 2.7, 3.3)) + seed) * sin(dot(d, vec3(-2.3, 3.9, 1.7)) + seed * 1.7) * (kind > 0.5 ? 0.1 : 0.19);
	float turn = i_shape.w * 0.02454369, c = cos(turn), sn = sin(turn);
	vec3 local = s * radii;
	local.xy = vec2(c * local.x - sn * local.y, sn * local.x + c * local.y);
	vec3 n = d / max(radii, vec3(0.2));
	if (kind > 0.5) n.z = d.z > 0.0 ? n.z * 0.7 + length(n.xy) * 0.5 : n.z * 2.0;
	n = normalize(vec3(c * n.x - sn * n.y, sn * n.x + c * n.y, n.z));
	// Shaded as one crown: each lump's normal bent toward the way out from the crown's middle, so neighbors don't show dark slivers
	// between them. Conifers less, to keep their tiers.
	vec3 out_ = normalize(i_crown * 0.25 + local + vec3(0.0, 0.0, 0.001));
	v_normal = normalize(mix(n, out_, kind > 0.5 ? 0.3 : 0.6));
	vec3 world = i_center + local;
	// Colors arrive graded (grade() below); light is worked in linear terms.
	v_color = pow(i_color.rgb / 255.0, vec3(2.2));
	// Hollows: a crown's underside, and a little each lump's.
	v_ao = mix(0.62, 1.0, smoothstep(-0.85, 0.65, out_.z)) * mix(0.85, 1.0, smoothstep(-1.0, 0.75, d.z));
	v_kind = kind;
#endif
	v_world = world;
	gl_Position = u_matrix * vec4(world, 1.0);
}`;

const FRAGMENT = `#version 300 es
precision highp float;
in vec3 v_normal; in vec3 v_world; in vec3 v_color; in float v_ao; in float v_kind;
uniform vec3 u_sun; uniform vec3 u_camera; uniform vec3 u_fog; uniform vec2 u_fog_range;
out vec4 o;
${NOISE}
void main() {
	// A shadow, multiplied into the ground by the blend.
	if (v_kind > 4.5) { o = vec4(vec3(1.0 - 0.32 * (1.0 - smoothstep(0.15, 1.0, length(v_normal.xy)))), 1.0); return; }
	vec3 n = normalize(v_normal), base = v_color;
	// A building: flat facets, facing the way its vertices say is out.
	if (v_kind > 3.5) { vec3 f = normalize(cross(dFdx(v_world), dFdy(v_world))); n = dot(f, v_normal) < 0.0 ? -f : f; }
	float leaf = 1.0;
	// Foliage close enough for its leaves to show: the surface bumped by noise a meter and a third of a meter across, darker in
	// its hollows. Farther, where a pixel covers more than a few centimeters, the bumps would only shimmer, so they fade out.
	vec3 dx = dFdx(v_world), dy = dFdy(v_world);
	float near = 1.0 - smoothstep(0.06, 0.15, max(length(dx), length(dy)));
	if (v_kind < 2.5 && near > 0.0) {
		float h = vnoise(v_world * 1.25) * 0.62 + vnoise(v_world * 3.3) * 0.38;
		vec3 r1 = cross(dy, n), r2 = cross(n, dx);
		float det = dot(dx, r1);
		n = normalize(abs(det) * n - near * 0.35 * sign(det) * (dFdx(h) * r1 + dFdy(h) * r2));
		leaf = mix(1.0, mix(0.7, 1.12, h), near);
	}
	float sun = clamp((dot(n, u_sun) + 0.35) / 1.35, 0.0, 1.0);
	vec3 sky = mix(vec3(0.36, 0.34, 0.28), vec3(0.78, 0.86, 1.0), n.z * 0.5 + 0.5);
	vec3 color = base * (sky * 0.7 + vec3(1.0, 0.94, 0.82) * sun * 0.85) * v_ao * leaf;
	// Light through the leaves at a crown's rim.
	if (v_kind < 2.5) color += base * pow(1.0 - max(dot(n, normalize(u_camera - v_world)), 0.0), 3.0) * 0.3;
	color = pow(color, vec3(1.0 / 2.2));
	float haze = smoothstep(u_fog_range.x, u_fog_range.y, distance(u_camera, v_world));
	o = vec4(mix(color, u_fog, haze * 0.6), 1.0);
}`;

interface Program { program: WebGLProgram; uniforms: Record<string, WebGLUniformLocation | null> }
const ATTRIBUTES = ["a_pos", "i_center", "i_shape", "i_color", "i_extra", "a_normal", "a_color", "i_crown"];

function compile(gl: WebGL2RenderingContext, define: string): Program {
	const shader = (type: number, source: string) => {
		const s = gl.createShader(type)!;
		gl.shaderSource(s, define ? source.replace("\n", `\n#define ${define}\n`) : source);
		gl.compileShader(s);
		if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(`3D trees shader: ${gl.getShaderInfoLog(s)}`);
		return s;
	};
	const program = gl.createProgram()!;
	gl.attachShader(program, shader(gl.VERTEX_SHADER, VERTEX));
	gl.attachShader(program, shader(gl.FRAGMENT_SHADER, FRAGMENT));
	ATTRIBUTES.forEach((name, slot) => gl.bindAttribLocation(program, slot, name));
	gl.linkProgram(program);
	if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(`3D trees program: ${gl.getProgramInfoLog(program)}`);
	const uniforms: Record<string, WebGLUniformLocation | null> = {};
	for (const name of ["u_matrix", "u_inflate", "u_sun", "u_camera", "u_fog", "u_fog_range"]) uniforms[name] = gl.getUniformLocation(program, name);
	return { program, uniforms };
}

export interface TreesHost {
	map: MapView;
	ground: () => Promise<HeightGrid>;
	say: (text: string) => void;
	/** The trails as drawn now, each a line of longitude and latitude, for the woods to stand back from. */
	trails?: () => number[][][];
}

export const LAYER_ID = "trees-3d";
/** The scenery's flat tree drawings, which the 3D trees stand in for. */
export const FLAT_TREES = ["scenery-trees", "scenery-crowns", "scenery-shadows"];

/** A CSS hex color as 0 to 1 red, green and blue. */
export function hexColor(hex: string | undefined, fallback: [number, number, number]): [number, number, number] {
	const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex ?? "");
	return m ? [1, 2, 3].map((i) => parseInt(m[i], 16) / 255) as [number, number, number] : fallback;
}

/**
 * How far the woods stand back each side of a trail in 3D, in meters: look B of the trails-and-labels mockup, Dan's pick on
 * December 2 (prototypes/trails-labels), so a trail shows as a lane from above. It takes about 1 tree in 50.
 */
export const TRAIL_CLEARING_M = 6;

/** Trails the woods stand back from in 3D: lines in longitude and latitude, and how far each side of a line, in meters. */
export interface Clearing { lines: [number, number][][]; width: number }

/** A place in the local frame from longitude and latitude. */
export function localOf(index: Pick<TreesIndex, "mercator">, longitude: number, latitude: number): [number, number] {
	const sin = Math.sin((latitude * Math.PI) / 180);
	return fromMercator(index, (longitude + 180) / 360, 0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI));
}

/** Each place's distance in meters to the nearest of some lines in the local frame, or Infinity past `reach`. */
export function nearLines(lines: [number, number][][], reach: number): (east: number, north: number) => number {
	const CELL = 20, cells = new Map<number, number[]>(), segments: number[] = [];
	const key = (cx: number, cy: number) => cx * 100003 + cy;
	for (const line of lines) for (let i = 1; i < line.length; i++) {
		const [x0, y0] = line[i - 1], [x1, y1] = line[i], at = segments.length / 4;
		segments.push(x0, y0, x1, y1);
		for (let cx = Math.floor((Math.min(x0, x1) - reach) / CELL); cx <= Math.floor((Math.max(x0, x1) + reach) / CELL); cx++) {
			for (let cy = Math.floor((Math.min(y0, y1) - reach) / CELL); cy <= Math.floor((Math.max(y0, y1) + reach) / CELL); cy++) {
				const k = key(cx, cy), list = cells.get(k);
				if (list) list.push(at);
				else cells.set(k, [at]);
			}
		}
	}
	return (east, north) => {
		let best = Infinity;
		for (const at of cells.get(key(Math.floor(east / CELL), Math.floor(north / CELL))) ?? []) {
			const x0 = segments[at * 4], y0 = segments[at * 4 + 1], dx = segments[at * 4 + 2] - x0, dy = segments[at * 4 + 3] - y0;
			const t = Math.min(1, Math.max(0, ((east - x0) * dx + (north - y0) * dy) / (dx * dx + dy * dy || 1)));
			best = Math.min(best, Math.hypot(east - x0 - t * dx, north - y0 - t * dy));
		}
		return best <= reach ? best : Infinity;
	};
}

/**
 * The trees with the woods stood back from the trails, so a trail shows from above: a measured crown loses each lump whose
 * middle is within `width` plus a third of its spread, and the whole tree when its trunk is within `width`; a generic tree goes
 * when its trunk is within `width` plus half its crown.
 */
export function clearTrails(measured: MeasuredTree[], generic: GenericTree[], near: (east: number, north: number) => number, width: number): { measured: MeasuredTree[]; generic: GenericTree[] } {
	const keptMeasured: MeasuredTree[] = [];
	for (const tree of measured) {
		const keep = tree.lumps.map((l) => near(l.east, l.north) >= width + Math.max(l.rx, l.ry) / 3);
		const lumps = tree.lumps.filter((_, i) => keep[i]);
		if (!lumps.length || near(tree.east, tree.north) < width) continue;
		keptMeasured.push({ ...tree, lumps, majors: keep.slice(0, tree.majors).filter(Boolean).length });
	}
	return { measured: keptMeasured, generic: generic.filter((tree) => near(tree.east, tree.north) >= width + tree.crown / 2) };
}

/** The four files a build reads. */
export interface TreesFiles { measured: ArrayBuffer; templates: ArrayBuffer; generic: ArrayBuffer; roofs: ArrayBuffer }

/** What a build makes, ready for the GPU, and what it counted. */
export interface TreesBuilt {
	lumps: ArrayBuffer;
	trunks: ArrayBuffer;
	tiles: TileRange[];
	roofs: { vertices: ArrayBuffer; indices: Uint32Array };
	counts: { measured: number; generic: number; lumps: number };
	buildMs: number;
}

export async function fetchTreeFiles(base: string, index: Pick<TreesIndex, "measured" | "templates" | "generic" | "roofs">): Promise<TreesFiles> {
	const get = (file: string) => fetch(base + file).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(`${file}: ${r.status}`))));
	const [measured, templates, generic, roofs] = await Promise.all([index.measured.file, index.templates.file, index.generic.file, index.roofs.file].map(get));
	return { measured, templates, generic, roofs };
}

/** Height over sea level of the ground at a place in the local frame, steepened as MapLibre's. */
export function drawnHeight(index: Pick<TreesIndex, "mercator">, grid: HeightGrid, east: number, north: number): number {
	const [mx, my] = toMercator(index, east, north), [lng, lat] = lngLat(mx, my);
	return heightAt(grid, lng, lat) * EXAGGERATION;
}

/** The buildings' vertices, each raised to the drawn ground at its building's middle. */
export function roofMesh(bytes: ArrayBuffer, idx: Pick<TreesIndex, "roofs">, ground: (east: number, north: number) => number): { vertices: ArrayBuffer; indices: Uint32Array } {
	const { vertex_bytes: size, vertices: count, triangles } = idx.roofs, vertices = bytes.slice(0, count * size), f = new Float32Array(vertices);
	let at = 0;
	for (const b of idx.roofs.buildings) {
		const lift = ground(b.middle[0], b.middle[1]);
		for (let i = 0; i < b.vertices; i++, at++) f[at * (size / 4) + 2] += lift;
	}
	return { vertices, indices: new Uint32Array(bytes.slice(count * size, count * size + triangles * 12)) };
}

/** Everything the trees need from their files before the GPU: run in trees3d-worker.ts, so it doesn't stall the page. */
export function buildTrees(index: TreesIndex, grid: HeightGrid, files: TreesFiles, clearing: Clearing | null = null): TreesBuilt {
	const started = performance.now(), span = index.generic.span_m, ground = (east: number, north: number) => drawnHeight(index, grid, east, north);
	let measured = decodeMeasured(files.measured, span), generic = decodeGeneric(files.generic, span);
	const templates = decodeTemplates(files.templates, index);
	if (clearing && clearing.width > 0 && clearing.lines.length) {
		// Reach past the width by the widest crown's half, so every tree that could touch a lane is measured.
		const lines = clearing.lines.map((line) => line.map(([lng, lat]) => localOf(index, lng, lat)));
		({ measured, generic } = clearTrails(measured, generic, nearLines(lines, clearing.width + 14), clearing.width));
	}
	const { lumps, trunks, tiles } = buildInstances(span, measured, generic, templates, index.templates.list, ground);
	return {
		lumps, trunks, tiles, roofs: roofMesh(files.roofs, index, ground),
		counts: { measured: measured.length, generic: generic.length, lumps: lumps.byteLength / LUMP_BYTES },
		buildMs: Math.round(performance.now() - started),
	};
}

export function createTrees3d({ map, ground, say, trails = () => [] }: TreesHost) {
	const base = "/trees3d/";
	let index: TreesIndex | null = null, grid: HeightGrid | null = null;
	let loading: Promise<void> | null = null, failed = false;
	let gl: WebGL2RenderingContext | null = null;
	let lumpProgram: Program, trunkProgram: Program, roofProgram: Program, shadowProgram: Program;
	// Built on arrival and put on the GPU at the start of the next prerender: MapLibre caches GL state and resets it only around its
	// calls to this layer, so touching GL anywhere else would leave its cache wrong.
	let pending: TreesBuilt | null = null;
	let tiles: (TileRange & { vaos: WebGLVertexArrayObject[]; trunkVao: WebGLVertexArrayObject | null; shadowVao: WebGLVertexArrayObject | null })[] = [];
	let meshCounts: number[] = [], trunkMesh = { count: 0 }, quadMesh = { count: 0 }, roof: { vao: WebGLVertexArrayObject; count: number } | null = null;
	let counts = { measured: 0, generic: 0, lumps: 0 };
	// The trails the built trees stand back from, so a change to them builds the trees again, and what the last upload made.
	let clearedFor = "";
	let owned: { buffers: WebGLBuffer[]; vaos: WebGLVertexArrayObject[] } = { buffers: [], vaos: [] };
	let fog: [number, number, number] = [0.89, 0.91, 0.84];
	const debug = { frames: 0, tilesDrawn: 0, lumpsDrawn: 0, trianglesDrawn: 0, buildMs: 0 };
	const strict = matchMedia("(pointer: coarse)").matches ? 1.6 : 1;

	/** Height over sea level of the ground at a place in the local frame, steepened as MapLibre's. */
	const drawnAt = (east: number, north: number) => drawnHeight(index!, grid!, east, north);

	async function load(): Promise<void> {
		[index, grid] = await Promise.all([fetch(base + "index.json").then((r) => (r.ok ? r.json() as Promise<TreesIndex> : Promise.reject(new Error(`index: ${r.status}`)))), ground()]);
		await build(index, grid);
	}

	/** The trails now, as the build takes them, and a key that changes when they do. */
	function clearing(): { clear: Clearing | null; key: string } {
		const lines = trails() as [number, number][][];
		const key = lines.map((line) => `${line.length}:${line[0]}:${line[line.length - 1]}`).join("|");
		return { clear: lines.length ? { lines, width: TRAIL_CLEARING_M } : null, key };
	}

	async function build(idx: TreesIndex, g: HeightGrid): Promise<void> {
		const { clear, key } = clearing();
		// Off the page's thread, so turning 3D on doesn't stall it; here only where a worker can't start.
		const built = await buildInWorker(idx, g, clear).catch(async () => buildTrees(idx, g, await fetchTreeFiles(base, idx), clear));
		clearedFor = key;
		pending = built;
		counts = built.counts;
		debug.buildMs = built.buildMs;
		map.triggerRepaint();
	}

	/** After the trails change: the trees built again around them, once any build under way is done. Before 3D first comes on, nothing. */
	function trailsChanged(): void {
		if (!loading || failed) return;
		loading = loading.then(() => (index && grid && clearing().key !== clearedFor ? build(index, grid) : undefined)).catch((error: unknown) => console.warn(error));
	}

	function buildInWorker(idx: TreesIndex, g: HeightGrid, clear: Clearing | null): Promise<TreesBuilt> {
		return new Promise((resolve, reject) => {
			const worker = new Worker(new URL("./trees3d-worker.ts", import.meta.url), { type: "module" });
			worker.onmessage = ({ data }: MessageEvent<{ built?: TreesBuilt; error?: string }>) => {
				worker.terminate();
				if (data.built) resolve(data.built);
				else reject(new Error(data.error));
			};
			worker.onerror = (event) => {
				worker.terminate();
				reject(new Error(event.message));
			};
			worker.postMessage({ base, index: idx, grid: g, clearing: clear });
		});
	}

	function upload(): void {
		const g = gl!, p = pending!;
		pending = null;
		// A build for changed trails replaces the last one's buffers.
		for (const b of owned.buffers) g.deleteBuffer(b);
		for (const v of owned.vaos) g.deleteVertexArray(v);
		owned = { buffers: [], vaos: [] };
		const buffer = (data: ArrayBufferView | ArrayBuffer, target: number = g.ARRAY_BUFFER) => { const b = g.createBuffer()!; owned.buffers.push(b); g.bindBuffer(target, b); g.bufferData(target, data as BufferSource, g.STATIC_DRAW); return b; };
		const meshes = [octahedron(), icosphere(0), icosphere(1), icosphere(2)].map((m) => ({ positions: buffer(m.positions), indices: buffer(m.indices, g.ELEMENT_ARRAY_BUFFER), count: m.indices.length }));
		const trunk = cylinder(), trunkPositions = buffer(trunk.positions), trunkIndices = buffer(trunk.indices, g.ELEMENT_ARRAY_BUFFER);
		const quadPositions = buffer(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0])), quadIndices = buffer(new Uint16Array([0, 1, 2, 0, 2, 3]), g.ELEMENT_ARRAY_BUFFER);
		quadMesh = { count: 6 };
		const lumpBuffer = buffer(p.lumps), trunkBuffer = buffer(p.trunks);
		meshCounts = meshes.map((m) => m.count);
		trunkMesh = { count: trunk.indices.length };
		const vao = (positions: WebGLBuffer, indices: WebGLBuffer, instances: WebGLBuffer, offset: number, layout: [number, number, number, number][], stride: number) => {
			const v = g.createVertexArray()!;
			owned.vaos.push(v);
			g.bindVertexArray(v);
			g.bindBuffer(g.ARRAY_BUFFER, positions);
			g.enableVertexAttribArray(0);
			g.vertexAttribPointer(0, 3, g.FLOAT, false, 0, 0);
			g.bindBuffer(g.ARRAY_BUFFER, instances);
			for (const [slot, size, at, type] of layout) {
				g.enableVertexAttribArray(slot);
				g.vertexAttribPointer(slot, size, type, false, stride, offset + at);
				g.vertexAttribDivisor(slot, 1);
			}
			g.bindBuffer(g.ELEMENT_ARRAY_BUFFER, indices);
			g.bindVertexArray(null);
			return v;
		};
		const F = g.FLOAT, U = g.UNSIGNED_BYTE;
		const lumpLayout: [number, number, number, number][] = [[1, 3, 0, F], [2, 4, 12, U], [3, 4, 16, U], [4, 4, 20, U], [7, 3, 24, g.BYTE]];
		const trunkLayout: [number, number, number, number][] = [[1, 3, 0, F], [2, 4, 12, U], [4, 2, 16, g.BYTE]];
		tiles = p.tiles.map((t) => ({
			...t,
			vaos: t.lumps ? meshes.map((m) => vao(m.positions, m.indices, lumpBuffer, t.lumpStart * LUMP_BYTES, lumpLayout, LUMP_BYTES)) : [],
			trunkVao: t.trunks ? vao(trunkPositions, trunkIndices, trunkBuffer, t.trunkStart * TRUNK_BYTES, trunkLayout, TRUNK_BYTES) : null,
			shadowVao: t.trunks ? vao(quadPositions, quadIndices, trunkBuffer, t.trunkStart * TRUNK_BYTES, trunkLayout, TRUNK_BYTES) : null,
		}));
		// The roofs: position, normal and color per vertex.
		const r = g.createVertexArray()!;
		owned.vaos.push(r);
		g.bindVertexArray(r);
		g.bindBuffer(g.ARRAY_BUFFER, buffer(p.roofs.vertices));
		g.enableVertexAttribArray(0);
		g.vertexAttribPointer(0, 3, g.FLOAT, false, 20, 0);
		g.enableVertexAttribArray(5);
		g.vertexAttribPointer(5, 3, g.BYTE, true, 20, 12);
		g.enableVertexAttribArray(6);
		g.vertexAttribPointer(6, 3, g.UNSIGNED_BYTE, true, 20, 16);
		g.bindBuffer(g.ELEMENT_ARRAY_BUFFER, buffer(p.roofs.indices, g.ELEMENT_ARRAY_BUFFER));
		g.bindVertexArray(null);
		roof = { vao: r, count: p.roofs.indices.length };
	}

	function mercatorCenter(): [number, number] {
		const c = map.getCenter(), x = (c.lng + 180) / 360;
		const y = (180 - (180 / Math.PI) * Math.log(Math.tan(Math.PI / 4 + (c.lat * Math.PI) / 360))) / 360;
		return [x, y];
	}

	/** This frame's matrix in the local frame, the camera there, and how many pixels a meter covers one meter from the camera. */
	function view(options: CustomRenderMethodInput) {
		// MapLibre's matrix for Web Mercator 0 to 1 (`modelViewProjectionMatrix` is in world pixels instead).
		const matrix = multiply(options.defaultProjectionData.mainMatrix as unknown as ArrayLike<number>, modelMatrix(index!));
		const camera = (cameraIn(matrix) ?? [0, 0, 0]) as [number, number, number];
		// Measured at the map's center: a meter there in pixels, times its distance from the camera.
		const [cx, cy] = fromMercator(index!, ...mercatorCenter()), cz = drawnAt(cx, cy);
		const w = matrix[3] * cx + matrix[7] * cy + matrix[11] * cz + matrix[15];
		const k = (Math.hypot(matrix[0], matrix[1]) * gl!.drawingBufferWidth / 2 / Math.max(w, 1e-9)) * Math.hypot(cx - camera[0], cy - camera[1], cz - camera[2]);
		return { matrix, camera, k };
	}

	/** Whether a box in the local frame is in view: all eight corners outside one side of the clip volume means it isn't. */
	function inView(m: Float64Array, min: number[], max: number[]): boolean {
		let left = 0, right = 0, below = 0, above = 0, behind = 0;
		for (let i = 0; i < 8; i++) {
			const x = i & 1 ? max[0] : min[0], y = i & 2 ? max[1] : min[1], z = i & 4 ? max[2] : min[2];
			const cx = m[0] * x + m[4] * y + m[8] * z + m[12], cy = m[1] * x + m[5] * y + m[9] * z + m[13], cw = m[3] * x + m[7] * y + m[11] * z + m[15];
			if (cx < -cw) left++; if (cx > cw) right++; if (cy < -cw) below++; if (cy > cw) above++; if (cw <= 0) behind++;
		}
		return left < 8 && right < 8 && below < 8 && above < 8 && behind < 8;
	}

	function draw(options: CustomRenderMethodInput): void {
		const g = gl!, { matrix, camera, k } = view(options), m32 = Float32Array.from(matrix);
		// Nearest tiles first, so the depth test spares the hidden ones' shading.
		const visible: { tile: (typeof tiles)[number]; distance: number }[] = [];
		for (const tile of tiles) {
			if (!tile.lumps || !inView(matrix, tile.min, tile.max)) continue;
			const dx = Math.max(tile.min[0] - camera[0], 0, camera[0] - tile.max[0]), dy = Math.max(tile.min[1] - camera[1], 0, camera[1] - tile.max[1]);
			const dz = Math.max(tile.min[2] - camera[2], 0, camera[2] - tile.max[2]);
			visible.push({ tile, distance: Math.max(1, Math.hypot(dx, dy, dz)) });
		}
		visible.sort((a, b) => a.distance - b.distance);
		g.disable(g.BLEND);
		g.enable(g.DEPTH_TEST);
		g.depthFunc(g.LEQUAL);
		g.depthMask(true);
		g.enable(g.CULL_FACE);
		g.cullFace(g.BACK);
		g.frontFace(g.CW);
		const setup = (p: Program) => {
			g.useProgram(p.program);
			g.uniformMatrix4fv(p.uniforms.u_matrix, false, m32);
			g.uniform3fv(p.uniforms.u_sun, SUN);
			g.uniform3fv(p.uniforms.u_camera, camera);
			g.uniform3fv(p.uniforms.u_fog, fog);
			g.uniform2f(p.uniforms.u_fog_range, 900, 7000);
			g.uniform1f(p.uniforms.u_inflate, 1);
		};
		let lumps = 0, triangles = 0;
		setup(lumpProgram);
		let inflate = 1;
		const plans = visible.map(({ tile, distance }) => ({ tile, detail: detailFor((1.8 * k) / distance, strict) }));
		for (const { tile, detail } of plans) {
			const want = detail.all ? 1 : 1.22;
			if (want !== inflate) { g.uniform1f(lumpProgram.uniforms.u_inflate, want); inflate = want; }
			const n = detail.all ? tile.lumps : tile.majors;
			if (!n) continue;
			g.bindVertexArray(tile.vaos[detail.mesh]);
			g.drawElementsInstanced(g.TRIANGLES, meshCounts[detail.mesh], g.UNSIGNED_SHORT, 0, n);
			lumps += n;
			triangles += n * meshCounts[detail.mesh] / 3;
		}
		setup(trunkProgram);
		for (const { tile, detail } of plans) {
			if (!detail.trunks || !tile.trunkVao) continue;
			g.bindVertexArray(tile.trunkVao);
			g.drawElementsInstanced(g.TRIANGLES, trunkMesh.count, g.UNSIGNED_SHORT, 0, tile.trunks);
			triangles += tile.trunks * trunkMesh.count / 3;
		}
		// The buildings: walls and roofs in one mesh, both sides of each face.
		if (roof) {
			setup(roofProgram);
			g.disable(g.CULL_FACE);
			g.bindVertexArray(roof.vao);
			g.drawElements(g.TRIANGLES, roof.count, g.UNSIGNED_INT, 0);
			triangles += roof.count / 3;
		}
		// The shadows last, so the depth test spares the ground hidden behind crowns and buildings. Multiplied into the ground; nothing
		// written to depth.
		setup(shadowProgram);
		g.enable(g.BLEND);
		g.blendFunc(g.DST_COLOR, g.ZERO);
		g.depthMask(false);
		g.disable(g.CULL_FACE);
		for (const { tile, detail } of plans) {
			if (!tile.shadowVao || !detail.shadows) continue;
			g.bindVertexArray(tile.shadowVao);
			g.drawElementsInstanced(g.TRIANGLES, quadMesh.count, g.UNSIGNED_SHORT, 0, tile.trunks);
			triangles += tile.trunks * 2;
		}
		g.disable(g.BLEND);
		g.depthMask(true);
		g.bindVertexArray(null);
		Object.assign(debug, { frames: debug.frames + 1, tilesDrawn: visible.length, lumpsDrawn: lumps, trianglesDrawn: Math.round(triangles) });
	}

	map.on("styledata", () => {
		const sky = map.getSky() as { "fog-color"?: string } | undefined;
		fog = hexColor(typeof sky?.["fog-color"] === "string" ? sky["fog-color"] : undefined, fog);
	});

	const layer: CustomLayerInterface = {
		id: LAYER_ID,
		type: "custom",
		renderingMode: "3d",
		onAdd(_map, context) {
			const fresh = gl !== context;
			gl = context as WebGL2RenderingContext;
			if (fresh) {
				lumpProgram = compile(gl, "");
				trunkProgram = compile(gl, "TRUNK");
				roofProgram = compile(gl, "ROOF");
				shadowProgram = compile(gl, "SHADOW");
				tiles = [];
				roof = null;
				loading = null;
				owned = { buffers: [], vaos: [] };
			}
			if (!loading && !failed) loading = load().catch((error: unknown) => {
				failed = true;
				console.error(error);
				say("3D trees couldn't load. The 3D view works without them.");
			});
		},
		prerender() {
			if (pending && gl) upload();
		},
		render(_context, options) {
			if (!index || !grid || !gl || !tiles.length) return;
			draw(options);
		},
		onRemove() { /* Buffers stay for the next time 3D comes on; the map's context outlives the layer. */ },
	};

	/** Shown or not, after a new style or a change of switch, background or 3D. */
	function apply(shown: boolean): void {
		if (!shown) {
			if (map.getLayer(LAYER_ID)) map.removeLayer(LAYER_ID);
			return;
		}
		// Under the names and symbols, over everything drawn on the ground.
		const before = map.getStyle().layers?.find((l) => l.type === "symbol")?.id;
		if (!map.getLayer(LAYER_ID)) map.addLayer(layer, before);
		for (const id of FLAT_TREES) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "none");
	}

	// For the browser checks.
	(window as unknown as { mapTrees3d: () => unknown }).mapTrees3d = () => ({
		shown: !!map.getLayer(LAYER_ID), walls: !!map.getLayer(LAYER_ID) && !!roof, loaded: !!index && tiles.length > 0, ...counts,
		templates: index?.templates.list.length ?? 0, roofs: roof ? roof.count / 3 : 0, drawn: debug.lumpsDrawn, failed, debug,
		flat: FLAT_TREES.filter((id) => map.getLayer(id) && map.getLayoutProperty(id, "visibility") !== "none").length,
	});

	return { apply, trailsChanged };
}

export type Trees3d = ReturnType<typeof createTrees3d>;
