import { addProtocol, type Map as MapView, type SkySpecification } from "maplibre-gl";
import type { Background } from "./layers.ts";
import { mapUrl } from "./map-files.ts";
import { EXAGGERATION, heightAt, readGrid, type HeightGrid, type HeightInfo } from "./heights.ts";

export { EXAGGERATION, heightAt, readGrid, type HeightGrid, type HeightInfo } from "./heights.ts";

/**
 * The 3D button: the map tilts onto the land's own ground, step 1 of plans/3d-property-plan.md. Dan chose on December 1 to have
 * both of the mockup's looks behind one button on the hosted map, Diorama by default: the map as it is, draped on the lidar's
 * bare earth, and with the Aerial background, True to life, the photo draped on the canopy's surface.
 *
 * No elevation tiles are stored. The page makes each one from grids it already has, through a protocol MapLibre asks: the
 * package's `native/elevation.bin` for the ground, plus `terrain/canopy.bin` (scripts/relief_canopy.py) for the canopy.
 */

export interface CanopyInfo extends HeightInfo {
	step_m: number;
}

/** The canopy's height over the ground, in meters, row by row from the north. */
export interface CanopyGrid {
	info: CanopyInfo;
	meters: Float32Array;
}

export type Surface = "ground" | "canopy";

export const TILE_SIZE = 256;
/** Past this zoom MapLibre stretches the last tiles: a few meters a pixel, finer than either grid. */
export const MAX_TILE_ZOOM = 15;
const PROTOCOL = "silva-dem";
const PITCH = 60;
const STORAGE_KEY = "map-3d";

/** The canopy file: one byte a cell, in `step_m` steps. */
export function readCanopy(info: CanopyInfo, bytes: ArrayBuffer): CanopyGrid {
	if (bytes.byteLength !== info.rows * info.cols) throw new Error(`A ${info.cols} × ${info.rows} canopy needs ${info.rows * info.cols} bytes, not ${bytes.byteLength}.`);
	return { info, meters: Float32Array.from(new Uint8Array(bytes), (step) => step * info.step_m) };
}

/** The canopy at a point, from the nearest cell; none off the grid. */
export function canopyAt(grid: CanopyGrid, longitude: number, latitude: number): number {
	const { info, meters } = grid;
	const col = Math.floor(((longitude - info.west) / (info.east - info.west)) * info.cols);
	const row = Math.floor(((info.north - latitude) / (info.north - info.south)) * info.rows);
	return row < 0 || col < 0 || row >= info.rows || col >= info.cols ? 0 : meters[row * info.cols + col];
}

/**
 * What a surface stands at, in meters before MapLibre's exaggeration. The canopy is divided by it, so the trees stand at their
 * own height on the steepened ground, as in the mockup.
 */
export function surfaceHeight(ground: HeightGrid, canopy: CanopyGrid | null): (longitude: number, latitude: number) => number {
	return canopy
		? (longitude, latitude) => heightAt(ground, longitude, latitude) + canopyAt(canopy, longitude, latitude) / EXAGGERATION
		: (longitude, latitude) => heightAt(ground, longitude, latitude);
}

/** The longitude and latitude at the center of a pixel of a Web Mercator tile. */
export function tilePixel(z: number, x: number, y: number, px: number, py: number, size = TILE_SIZE): [number, number] {
	const n = 2 ** z;
	const fx = (x + (px + 0.5) / size) / n, fy = (y + (py + 0.5) / size) / n;
	return [fx * 360 - 180, (Math.atan(Math.sinh(Math.PI * (1 - 2 * fy))) * 180) / Math.PI];
}

/** A height in Terrarium's colors, which MapLibre reads back to within 1/256 of a meter. */
export function terrarium(meters: number, out: Uint8ClampedArray, offset: number): void {
	const value = meters + 32768;
	out[offset] = Math.floor(value / 256);
	out[offset + 1] = Math.floor(value) % 256;
	out[offset + 2] = Math.floor((value - Math.floor(value)) * 256);
	out[offset + 3] = 255;
}

export function fromTerrarium(red: number, green: number, blue: number): number {
	return red * 256 + green + blue / 256 - 32768;
}

/**
 * One elevation tile's pixels, RGBA. A pixel's longitude follows its column and its latitude its row, so each is worked out once
 * a tile rather than once a pixel, which halved the time (December 1 audit) with the same bytes.
 */
export function demPixels(height: (longitude: number, latitude: number) => number, z: number, x: number, y: number, size = TILE_SIZE): Uint8ClampedArray<ArrayBuffer> {
	const pixels = new Uint8ClampedArray(size * size * 4);
	const longitudes = new Float64Array(size), latitudes = new Float64Array(size);
	for (let i = 0; i < size; i++) {
		longitudes[i] = tilePixel(z, x, y, i, 0, size)[0];
		latitudes[i] = tilePixel(z, x, y, 0, i, size)[1];
	}
	for (let py = 0; py < size; py++) for (let px = 0; px < size; px++) {
		terrarium(height(longitudes[px], latitudes[py]), pixels, (py * size + px) * 4);
	}
	return pixels;
}

/** The sky behind a tilted map: the map's paper for its own backgrounds, a day sky for the photo. */
export function skyFor(background: Background, theme: "light" | "dark"): SkySpecification {
	const [sky, horizon] = background === "imagery" ? ["#8fb6dc", "#dfe9ee"] : theme === "dark" ? ["#1c211a", "#30372b"] : ["#f3f4ec", "#e3e8d6"];
	return { "sky-color": sky, "horizon-color": horizon, "fog-color": horizon, "sky-horizon-blend": 0.6, "horizon-fog-blend": 0.6, "fog-ground-blend": 0.85, "atmosphere-blend": 0 };
}

/**
 * With Aerial the photo stands on the canopy, unless the 3D trees stand there themselves, when it lies on the ground under them, or
 * the property has no canopy, as where USGS has no lidar.
 */
export const surfaceFor = (background: Background, trees = false, canopy = true): Surface => (background === "imagery" && canopy && !trees ? "canopy" : "ground");

/**
 * Whether the 3D trees stand on the tilted map: as the Scenery switch says, or always where the package has no drawn trees (its
 * `stands` module is off) and so no such switch.
 */
export const treesStand = (overlays: { key: string }[], switchOn: (key: string) => boolean): boolean =>
	!overlays.some((overlay) => overlay.key === "scenery") || switchOn("scenery");
const sourceId = (surface: Surface) => `relief-${surface}`;

async function fetchPair<T>(infoUrl: string, binUrl: string): Promise<[T, ArrayBuffer]> {
	return Promise.all([
		fetch(infoUrl).then((r) => (r.ok ? (r.json() as Promise<T>) : Promise.reject(new Error(`${infoUrl}: ${r.status}`)))),
		fetch(binUrl).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(`${binUrl}: ${r.status}`)))),
	]);
}

export interface ReliefHost {
	map: MapView;
	background: () => Background;
	theme: () => "light" | "dark";
	say: (text: string) => void;
	/** Whether the 3D trees would stand on the map when it's tilted (trees3d.ts). */
	trees?: () => boolean;
	/** Whether the property has a canopy for the photo to stand on: its `canopy` module is on. */
	canopy?: () => boolean;
	/** After the button turns 3D on or off. */
	toggled?: () => void;
}

export function createRelief({ map, background, theme, say, trees = () => false, canopy = () => true, toggled }: ReliefHost) {
	const button = document.getElementById("three-d") as HTMLButtonElement;
	const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
	const heights: Partial<Record<Surface, Promise<(longitude: number, latitude: number) => number>>> = {};
	let ground: Promise<HeightGrid> | undefined;
	let on = false, warned = false;

	const loadGround = () => (ground ??= fetchPair<HeightInfo>(mapUrl("native/elevation.json"), mapUrl("native/elevation.bin"))
		.then(([info, bytes]) => readGrid(info, bytes)));
	const height = (surface: Surface) => (heights[surface] ??= (async () => {
		const canopy = surface === "canopy"
			? await fetchPair<CanopyInfo>("/terrain/canopy.json", "/terrain/canopy.bin").then(([info, bytes]) => readCanopy(info, bytes))
			: null;
		return surfaceHeight(await loadGround(), canopy);
	})().catch((error: unknown) => {
		delete heights[surface];
		ground = undefined;
		if (!warned) say("3D couldn't load the ground's heights. Try again in a moment.");
		warned = true;
		throw error;
	}));

	addProtocol(PROTOCOL, async ({ url }) => {
		const match = /^silva-dem:\/\/(ground|canopy)\/(\d+)\/(\d+)\/(\d+)/.exec(url);
		if (!match) throw new Error(`Not an elevation tile: ${url}`);
		const [, surface, z, x, y] = match;
		const pixels = demPixels(await height(surface as Surface), Number(z), Number(x), Number(y));
		const data = await createImageBitmap(new ImageData(pixels, TILE_SIZE, TILE_SIZE), { premultiplyAlpha: "none" });
		return { data };
	});

	/** The terrain and sky as the button and the background have them. Run again after a new style clears them. */
	function apply(): void {
		if (!on) {
			if (map.getTerrain()) map.setTerrain(null);
			return;
		}
		const surface = surfaceFor(background(), trees(), canopy()), id = sourceId(surface);
		if (!map.getSource(id)) {
			map.addSource(id, { type: "raster-dem", tiles: [`${PROTOCOL}://${surface}/{z}/{x}/{y}`], tileSize: TILE_SIZE, encoding: "terrarium", maxzoom: MAX_TILE_ZOOM });
		}
		if (map.getTerrain()?.source !== id) map.setTerrain({ source: id, exaggeration: EXAGGERATION });
		map.setSky(skyFor(background(), theme()));
	}

	function handlers(enabled: boolean): void {
		if (enabled) {
			map.dragRotate.enable();
			map.touchPitch.enable();
			map.touchZoomRotate.enableRotation();
		} else {
			map.dragRotate.disable();
			map.touchPitch.disable();
			map.touchZoomRotate.disableRotation();
		}
	}

	function set(next: boolean, { animate = true } = {}): void {
		on = next;
		button.setAttribute("aria-pressed", String(on));
		button.title = on ? "Back to a flat map" : "Tilt the map onto the land";
		// A scale bar is only true on a flat map.
		document.body.classList.toggle("tilted", on);
		try { localStorage.setItem(STORAGE_KEY, on ? "1" : "0"); } catch { /* It holds until the page closes. */ }
		handlers(on);
		const duration = animate && !reduced() ? 600 : 0;
		if (on) {
			apply();
			map.easeTo({ pitch: PITCH, bearing: map.getBearing(), duration });
		} else {
			// Flat first, then the terrain goes, so nothing jumps while the view is still tilted.
			map.easeTo({ pitch: 0, bearing: 0, duration });
			if (duration) map.once("moveend", () => { if (!on) apply(); });
			else apply();
		}
		toggled?.();
	}

	button.onclick = () => set(!on);
	let saved = false;
	try { saved = localStorage.getItem(STORAGE_KEY) === "1"; } catch { /* A first visit opens flat. */ }

	// For the browser checks: what the 3D view is doing, and the ground's height at a place.
	(window as unknown as { mapRelief: (at?: [number, number]) => unknown }).mapRelief = (at) => ({
		on, source: map.getTerrain()?.source ?? null, exaggeration: map.getTerrain()?.exaggeration ?? null, pitch: map.getPitch(), bearing: map.getBearing(),
		height: at ? map.queryTerrainElevation(at) : null,
	});

	return {
		apply,
		on: () => on,
		/** The package's ground heights, for anything that stands on the tilted map. */
		ground: loadGround,
		/** After the first style loads: a browser that left 3D on comes back to it, without the tilt animating in. */
		restore: () => { if (saved) set(true, { animate: false }); },
	};
}

export type Relief = ReturnType<typeof createRelief>;
