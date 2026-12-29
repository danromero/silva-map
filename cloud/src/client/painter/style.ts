export const pigments = {
	// Meadow, forest floor, hardwoods, needle foliage. Values are sRGB artist's swatches.
	summer: [0xb7b47b, 0x465c49, 0x687d4c, 0x526d57],
	autumn: [0xc7a26a, 0x644d39, 0xc47335, 0x415b4a],
	"late-fall": [0xb69e74, 0x79634f, 0x997658, 0x435749],
	winter: [0xeee9d9, 0xaeb8bb, 0x817779, 0x445e5a],
	spring: [0xa9ae71, 0x626d47, 0x97aa53, 0x506e55],
};
export type Season = keyof typeof pigments;
export const defaults = {
	season: "summer" as Season,
	palette: pigments,
	seed: 3761,
	sun: 308,
	altitude: 38,
	relative: false,
	shadows: 1,
	ambient: 0.49,
	exaggeration: 1.25,
	detail: 1,
	atmosphere: 0.45,
	density: 1,
	canopyDetail: 1,
	evergreen: 0.36,
	variation: 0.22,
	brush: 1,
	pigment: 1,
	trails: "enhanced",
	reflections: 0.65,
	streams: false,
	quality: 1,
	bearing: 0,
	elevation: 52,
	fov: 0,
	roof: 0x915e48,
	roofHeight: 4,
};
export type Style = typeof defaults;
export const presets: Record<string, Partial<Style>> = {
	"Classic Panoramic": {},
	"High Summer": { elevation: 65, sun: 294, altitude: 43, pigment: 1.18 },
	"Late Autumn": { season: "autumn", sun: 301, altitude: 34 },
	"Winter Landscape": { season: "winter", altitude: 29, atmosphere: 0.65 },
	"Illustrated Topographic": { elevation: 90, streams: true, exaggeration: 1 },
	"Naturalistic Woodland": { elevation: 58, pigment: 0.78, brush: 0.82, shadows: 0.85 },
};
/** The preset a style still is, or none once something in it has changed. The preview's resolution isn't part of the look. */
export function presetOf(style: Style): string | undefined {
	return Object.keys(presets).find((name) => {
		const preset: Style = { ...defaults, ...presets[name], quality: style.quality };
		return (Object.keys(preset) as (keyof Style)[]).every((key) => preset[key] === style[key]);
	});
}
export const overlays = [
	"Trail names",
	"Contours",
	"Property",
	"Elevation",
	"Places",
	"Distances",
	"Slope",
	"Coordinates",
	"Scale",
	"Compass",
];
/** The map details a picture opens with, so it can be read as the map it's of. */
export const opening = ["Trail names", "Places"];
export type Point = [number, number];
export interface View {
	center: Point;
	span: number; // ground meters across the middle
	width: number;
	height: number;
	style: Style;
	show: string[];
}
export const rad = Math.PI / 180;
export const clamp = (x: number, lo = 0, hi = 1) => Math.max(lo, Math.min(x, hi));
export const mix = (a: number, b: number, t: number) => a + (b - a) * t;
export function rgb(color: number) {
	return [color >> 16, (color >> 8) & 255, color & 255];
}
export function hash(x: number, y: number, seed: number) {
	let n = Math.imul(x, 374761393) ^ Math.imul(y, 668265263) ^ Math.imul(seed, 1597334677);
	n = Math.imul(n ^ (n >>> 13), 1274126177);
	return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}
export function noise(x: number, y: number, seed: number) {
	const i = Math.floor(x),
		j = Math.floor(y);
	let u = x - i,
		v = y - j;
	u *= u * (3 - 2 * u);
	v *= v * (3 - 2 * v);
	return mix(mix(hash(i, j, seed), hash(i + 1, j, seed), u), mix(hash(i, j + 1, seed), hash(i + 1, j + 1, seed), u), v);
}
export function sunlight(s: Style) {
	const a = (s.sun + (s.relative ? s.bearing : 0)) * rad;
	return [Math.sin(a), -Math.cos(a)];
}
