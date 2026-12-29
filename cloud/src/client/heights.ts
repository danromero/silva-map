/**
 * The ground's height grid, read and sampled: shared by the 3D button (relief.ts) and the 3D trees, which build in a Web Worker
 * (trees3d-worker.ts), so this file imports nothing from MapLibre.
 */

/** A grid's box and size, as native/elevation.json and terrain/canopy.json give them. Rows run from the north. */
export interface HeightInfo {
	west: number;
	south: number;
	east: number;
	north: number;
	rows: number;
	cols: number;
}

export interface HeightGrid {
	info: HeightInfo;
	/** Meters, row by row from the north. */
	meters: Float32Array;
	/** The mean of the edge cells, where the ground beyond the grid settles. */
	rim: number;
}

/** The mockup's steepness: gentle relief reads flat at true scale. */
export const EXAGGERATION = 1.5;
/** How far past the grid's edge, in meters, the ground takes to settle to its rim height. */
const APRON_M = 400;
const NONE = 65535;
const METERS_PER_DEGREE = 111320;

/** The grid in a height file: little-endian 16-bit tenths of a meter, 65535 for none, which takes the grid's lowest height. */
export function readGrid(info: HeightInfo, bytes: ArrayBuffer): HeightGrid {
	const count = info.rows * info.cols;
	if (bytes.byteLength !== count * 2) throw new Error(`A ${info.cols} × ${info.rows} grid needs ${count * 2} bytes, not ${bytes.byteLength}.`);
	const view = new DataView(bytes), meters = new Float32Array(count);
	let lowest = Infinity;
	for (let i = 0; i < count; i++) {
		const value = view.getUint16(i * 2, true);
		meters[i] = value === NONE ? Number.NaN : value / 10;
		if (value !== NONE && meters[i] < lowest) lowest = meters[i];
	}
	if (lowest === Infinity) throw new Error("The grid has no heights.");
	for (let i = 0; i < count; i++) if (Number.isNaN(meters[i])) meters[i] = lowest;
	let sum = 0, edges = 0;
	for (let row = 0; row < info.rows; row++) for (let col = 0; col < info.cols; col++) {
		if (row !== 0 && col !== 0 && row !== info.rows - 1 && col !== info.cols - 1) continue;
		sum += meters[row * info.cols + col];
		edges++;
	}
	return { info, meters, rim: sum / edges };
}

/**
 * Meters at a point, between the four nearest cell centers. Past the grid's edge the edge's height eases toward the rim's
 * over `APRON_M`, so the land doesn't end at a cliff or run on in stripes to the horizon.
 */
export function heightAt(grid: HeightGrid, longitude: number, latitude: number): number {
	const { info, meters, rim } = grid;
	const fx = ((longitude - info.west) / (info.east - info.west)) * info.cols - 0.5;
	const fy = ((info.north - latitude) / (info.north - info.south)) * info.rows - 0.5;
	const x = Math.min(Math.max(fx, 0), info.cols - 1), y = Math.min(Math.max(fy, 0), info.rows - 1);
	const x0 = Math.floor(x), y0 = Math.floor(y), x1 = Math.min(x0 + 1, info.cols - 1), y1 = Math.min(y0 + 1, info.rows - 1);
	const tx = x - x0, ty = y - y0;
	const at = (col: number, row: number) => meters[row * info.cols + col];
	const height = (at(x0, y0) * (1 - tx) + at(x1, y0) * tx) * (1 - ty) + (at(x0, y1) * (1 - tx) + at(x1, y1) * tx) * ty;
	if (x === fx && y === fy) return height;
	const cellX = ((info.east - info.west) / info.cols) * METERS_PER_DEGREE * Math.cos((latitude * Math.PI) / 180);
	const cellY = ((info.north - info.south) / info.rows) * METERS_PER_DEGREE;
	const beyond = Math.hypot((fx - x) * cellX, (fy - y) * cellY);
	return rim + (height - rim) * Math.exp(-beyond / APRON_M);
}
