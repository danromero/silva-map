import { readGrid, type HeightInfo } from "../heights.ts";
import { decodeGeneric, decodeMeasured, lngLat, toMercator, type TreesIndex } from "../trees3d.ts";
import { clamp, hash, mix, noise, rad, rgb, sunlight, type Point, type Style } from "./style.ts";

export interface Feature {
	geometry: { type: string; coordinates: Point | Point[] | Point[][] | Point[][][] };
	properties: Record<string, string | number | boolean>;
}
export const layers = [
	"roads",
	"site",
	"fields",
	"structures",
	"water",
	"forest",
	"boundary",
	"stone_walls",
	"landmarks",
	"crossings",
	"contours",
	"trails",
];
interface Place {
	name: string;
	anchor: Point;
	owner?: Point;
}
export interface Source {
	places: Place[];
	urls: Record<string, string>;
	trails?: { features: Feature[] };
}
interface Tree {
	x: number;
	y: number;
	height: number;
	radius: number;
	kind?: boolean;
	id: number;
}
export function paths({ geometry: g }: Feature): Point[][] {
	switch (g.type) {
		case "Point":
			return [[g.coordinates as Point]];
		case "LineString":
			return [g.coordinates as Point[]];
		case "MultiPolygon":
			return (g.coordinates as Point[][][]).flat();
		default:
			return g.coordinates as Point[][];
	}
}

async function get(url: string) {
	const r = await fetch(url);
	if (!r.ok) throw Error(`Map file unavailable (${r.status})`);
	return r;
}
export async function load({ urls, trails, places }: Source) {
	const bytes = async (url: string) => (await get(url)).arrayBuffer();
	const json = async (url: string) => (await get(url)).json();
	const features: Record<string, Feature[]> = {};
	const [info, dem, cover, canopy, trees] = await Promise.all([
		json(urls["elevation.json"]),
		bytes(urls["elevation.bin"]),
		json("/terrain/canopy.json").catch(() => null),
		bytes("/terrain/canopy.bin").catch(() => null),
		(async () => {
			const index: TreesIndex = await json("/trees3d/index.json");
			const [generic, measured, roofs] = await Promise.all(
				[index.generic, index.measured, index.roofs].map((t) => bytes("/trees3d/" + t.file)),
			);
			return { index, generic, measured, roofs };
		})().catch(() => null),
		Promise.all(
			layers.map(async (name) => {
				if (name === "trails" && trails) features[name] = trails.features;
				else
					features[name] = (
						await json(urls[name + ".geojson"]).catch((error) => {
							if (["contours", "forest", "site", "stone_walls", "crossings", "landmarks"].includes(name)) return { features: [] };
							throw error;
						})
					).features;
			}),
		),
	]);
	const land = new Land(info, readGrid(info, dem).meters, features);
	land.places = places;
	if (cover && canopy && canopy.byteLength === cover.rows * cover.cols) land.cover(cover, new Uint8Array(canopy));
	if (trees) {
		const { index, generic, measured, roofs } = trees;
		const local = (e: number, n: number) => land.xy(lngLat(...toMercator(index, e, n)));
		land.mesh = { index, roofs, local };
		for (const t of decodeGeneric(generic, index.generic.span_m)) land.add(local(t.east, t.north), t.height, t.crown);
		for (const t of decodeMeasured(measured, index.generic.span_m)) {
			const radius = Math.max(1, ...t.lumps.map((l) => Math.hypot(l.east - t.east, l.north - t.north) + l.rx));
			land.add(local(t.east, t.north), t.height, Math.min(radius, t.height * 0.46), t.conifer);
		}
	}
	if (!land.chunks.size) land.scatter();
	return land;
}

// North-west origin. The same local tangent plane is used for every layer of a property.
export class Land {
	places: Place[] = [];
	width: number;
	height: number;
	dx: number;
	dy: number;
	vegetation: Float32Array;
	mask: Uint8ClampedArray;
	chunks = new Map<number, Tree[]>();
	mesh?: { index: TreesIndex; roofs: ArrayBuffer; local: (e: number, n: number) => Point };
	light: Float32Array;
	slope: Float32Array;
	color: Float32Array;
	private cache = "";
	constructor(
		public info: HeightInfo,
		public z: Float32Array,
		public features: Record<string, Feature[]>,
	) {
		this.width = (info.east - info.west) * 111320 * Math.cos(((info.north + info.south) * rad) / 2);
		this.height = (info.north - info.south) * 111320;
		this.dx = this.width / info.cols;
		this.dy = this.height / info.rows;
		this.vegetation = new Float32Array(z.length).fill(-1);
		this.light = new Float32Array(z.length);
		this.slope = new Float32Array(z.length);
		this.color = new Float32Array(z.length * 3);
		const mask = new OffscreenCanvas(info.cols * 2, info.rows * 2).getContext("2d")!;
		mask.scale(2 / this.dx, 2 / this.dy);
		for (const layer of ["forest", "fields", "structures", "site", "roads"])
			for (const f of features[layer]) {
				const { kind, stand_cover: stand } = f.properties;
				if (layer === "site" && !["pond", "driveway", "detail"].includes(String(kind))) continue;
				const ink =
					layer === "forest"
						? stand === "hardwood"
							? "#002000"
							: stand === "hemlock" || stand === "white_pine"
								? "#00ff00"
								: "#000000"
						: "#ff0000";
				mask.beginPath();
				for (const line of paths(f)) line.forEach((p, i) => (i ? mask.lineTo(...this.xy(p)) : mask.moveTo(...this.xy(p))));
				mask.fillStyle = mask.strokeStyle = ink;
				mask.lineWidth = 5;
				if (layer === "roads") mask.stroke();
				else mask.fill("evenodd");
			}
		this.mask = mask.getImageData(0, 0, info.cols * 2, info.rows * 2).data;
	}
	xy([lon, lat]: Point): Point {
		const i = this.info;
		return [((lon - i.west) * this.width) / (i.east - i.west), (i.north - lat) * 111320];
	}
	maskAt(x: number, y: number) {
		return 4 * (Math.floor((x * 2) / this.dx) + this.info.cols * 2 * Math.floor((y * 2) / this.dy));
	}
	sample(data: Float32Array, x: number, y: number) {
		const { cols, rows } = this.info;
		const u = clamp(x / this.dx - 0.5, 0, cols - 1.00001),
			v = clamp(y / this.dy - 0.5, 0, rows - 1.00001);
		const i = (u | 0) + (v | 0) * cols,
			a = u % 1,
			b = v % 1;
		return mix(mix(data[i], data[i + 1], a), mix(data[i + cols], data[i + cols + 1], a), b);
	}
	cover(c: HeightInfo & { step_m: number }, cells: Uint8Array) {
		const [left, top] = this.xy([c.west, c.north]),
			[right, bottom] = this.xy([c.east, c.south]);
		for (let i = 0; i < this.z.length; i++) {
			const col = Math.floor(((((i % this.info.cols) + 0.5) * this.dx - left) * c.cols) / (right - left));
			const row = Math.floor((((Math.floor(i / this.info.cols) + 0.5) * this.dy - top) * c.rows) / (bottom - top));
			if (col >= 0 && row >= 0 && col < c.cols && row < c.rows) this.vegetation[i] = cells[row * c.cols + col] * c.step_m;
		}
	}
	add([x, y]: Point, height: number, radius: number, kind?: boolean) {
		if (x < 0 || y < 0 || x >= this.width || y >= this.height || this.mask[this.maskAt(x, y)] > 120 || height < 1) return;
		const key = Math.floor(x / 100) + 65536 * Math.floor(y / 100);
		if (!this.chunks.has(key)) this.chunks.set(key, []);
		this.chunks.get(key)!.push({ x, y, height, radius, kind, id: Math.floor(hash(x * 100, y * 100, 11) * 1e9) });
	}
	scatter() {
		// Jitter within cells, thinning by canopy height. With no survey, use mapped stands only.
		for (let i = 0; i < this.z.length; i++) {
			const x = ((i % this.info.cols) + 0.15 + hash(i, 3, 8) * 0.7) * this.dx;
			const y = (Math.floor(i / this.info.cols) + 0.15 + hash(i, 4, 8) * 0.7) * this.dy;
			const h = this.vegetation[i] < 0 && this.mask[this.maskAt(x, y) + 1] ? 12 + noise(x / 55, y / 55, 3) * 10 : this.vegetation[i];
			if (h > 1.8 && hash(i, 1, 8) < clamp(h / 26, 0.3, 0.85)) this.add([x, y], h, 1 + h * 0.21);
		}
	}
	shade(s: Style) {
		const [lx, ly] = sunlight(s),
			alt = s.altitude * rad;
		const key = JSON.stringify([lx, ly, alt, s.season, s.palette, s.ambient, s.shadows, s.exaggeration, s.pigment, s.seed, s.detail]);
		if (key === this.cache) return;
		const [meadow, floor] = s.palette[s.season].map(rgb);
		const { rows, cols } = this.info;
		for (let i = 0; i < this.z.length; i++) {
			const u = i % cols,
				v = Math.floor(i / cols),
				x = (u + 0.5) * this.dx,
				y = (v + 0.5) * this.dy;
			const at = (a: number, b: number) => this.z[clamp(u + a, 0, cols - 1) + cols * clamp(v + b, 0, rows - 1)];
			let gx = 0,
				gy = 0,
				bend = 0,
				occlusion = 0;
			for (const d of [1, 4, 14]) {
				const w = d === 1 ? 0.3 * s.detail : d === 4 ? 0.4 : 0.3;
				const east = at(d, 0),
					west = at(-d, 0),
					north = at(0, -d),
					south = at(0, d);
				gx += (w * (east - west)) / (2 * d * this.dx);
				gy += (w * (south - north)) / (2 * d * this.dy);
				bend += (w * (this.z[i] - (east + west + north + south) / 4)) / (d * this.dx);
				for (const h of [east, west, north, south]) occlusion += (w * Math.max(0, h - this.z[i])) / (4 * d * this.dx);
			}
			const slope = Math.hypot(gx, gy);
			// The overlay reports the raw DEM gradient, independent of the rendering filters.
			this.slope[i] = Math.hypot((at(1, 0) - at(-1, 0)) / (2 * this.dx), (at(0, 1) - at(0, -1)) / (2 * this.dy));
			const inv = 1 / Math.hypot(1, slope * s.exaggeration);
			const facing = -(gx * lx + gy * ly) * s.exaggeration * Math.cos(alt);
			const diffuse = (a: number) => Math.max(0, (Math.sin(alt) + a) * inv);
			const side = (gy * lx - gx * ly) * s.exaggeration * Math.cos(alt);
			const sun = 0.72 * diffuse(facing) + 0.14 * (diffuse(facing * 0.6 + side * 0.8) + diffuse(facing * 0.6 - side * 0.8));
			let horizon = 0;
			for (const range of [10, 22, 46, 92, 180, 360]) {
				const dh = at(Math.round((lx * range) / this.dx), Math.round((ly * range) / this.dy)) - this.z[i];
				horizon = Math.max(horizon, (dh * s.exaggeration) / range);
			}
			const cast = clamp((horizon - Math.tan(alt) + 0.18) / 0.36);
			const light = (this.light[i] = clamp(
				1 - 0.38 * s.shadows * cast + (1 - s.ambient) * (sun - Math.sin(alt)) * 3.6 + bend * 1.6 - s.shadows * occlusion * 0.8,
				0.27,
				1.85,
			));
			const mottling =
				(noise(x / 88, y / 88, s.seed) * 0.24 + noise(x / 21, y / 21, s.seed) * 0.15 + hash(u, v, s.seed) * 0.06 - 0.225) * s.pigment;
			const m = this.maskAt(x, y),
				h = this.vegetation[i];
			const woods = (1 - this.mask[m] / 255) * clamp(h < 0 ? (this.mask[m + 1] ? 1 : 0) : h / 10);
			const ledge = clamp((slope - (s.season === "winter" ? 0.89 : 0.68)) * 2) * (1 - woods);
			const moisture = clamp(-bend * 6 + noise(x / 42, y / 42, s.seed + 1) * 0.36);
			const snow = s.season === "winter";
			for (let k = 0; k < 3; k++) {
				const grass = meadow[k] + (snow ? 0 : (k === 0 ? -34 : k === 1 ? -12 : 6) * moisture);
				const base = mix(mix(grass, floor[k], woods), [161, 154, 137][k], ledge);
				// Approximate gamma 2.2. Illuminate in linear space before cooling the shade.
				const shade = base * Math.pow(Math.max(0.12, (snow ? 0.38 + 0.62 * light : light) + mottling), 1 / 2.2);
				this.color[3 * i + k] = shade + (k === 2 ? 20 : -6) * (1 - light) + (k === 2 ? -26 : 16) * bend;
			}
		}
		this.cache = key;
	}
}
