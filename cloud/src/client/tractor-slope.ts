import { Marker, type Map as MapView, type RasterLayerSpecification } from "maplibre-gl";
import { mapUrl } from "./map-files.ts";

/** What scripts/tractor_slope.py writes to native/tractor_slope.json. The phone reads the same file. */
export interface SlopeInfo {
	west: number;
	south: number;
	east: number;
	north: number;
	rows: number;
	cols: number;
	cell_m: number;
	scale: number;
	none: number;
	tiers: { from: number; text: string; color: string | null }[];
}

export interface SlopeGrid {
	info: SlopeInfo;
	/** Rows from the north, two bytes a cell: slope in 1/scale degrees or `none`, then the downhill bearing in 256ths of a turn. */
	cells: Uint8Array;
}

export interface SlopeCheck {
	/** Degrees at the spot, and the compass bearing the ground falls toward. */
	slope: number;
	downhill: number;
	/** The steepest ground within the radius, which sets the tier, so a check errs steep. */
	steepest: { slope: number; distance: number; bearing: number };
	tier: number;
}

const FEET = 3.28084;
const LAYER = "tractor-slope";
/** A spot picked on the map is exact, so only the cells touching it count. A location also covers how far off GPS can be. */
export const PICKED_RADIUS_M = 3;
export const gpsRadius = (accuracy: number | null | undefined): number => Math.min(15, Math.max(5, accuracy ?? 15));

const metersPerDegree = (latitude: number) => ({ y: 110574, x: 111320 * Math.cos((latitude * Math.PI) / 180) });

/** The cell under a point and the steepest one near it. Null where there's no reading: off the grid or off the property. */
export function checkSlope(grid: SlopeGrid, longitude: number, latitude: number, radius: number): SlopeCheck | null {
	const { info, cells } = grid;
	const per = metersPerDegree((info.south + info.north) / 2);
	const cellX = ((info.east - info.west) / info.cols) * per.x, cellY = ((info.north - info.south) / info.rows) * per.y;
	const x = ((longitude - info.west) / (info.east - info.west)) * info.cols, y = ((info.north - latitude) / (info.north - info.south)) * info.rows;
	const col = Math.floor(x), row = Math.floor(y);
	const read = (r: number, c: number) => (r < 0 || c < 0 || r >= info.rows || c >= info.cols ? info.none : cells[(r * info.cols + c) * 2]);
	const here = read(row, col);
	if (here === info.none) return null;
	let best = { value: here, distance: 0, bearing: 0 };
	const reachX = Math.ceil(radius / cellX), reachY = Math.ceil(radius / cellY);
	for (let r = row - reachY; r <= row + reachY; r++) {
		for (let c = col - reachX; c <= col + reachX; c++) {
			const value = read(r, c);
			if (value === info.none || value < best.value) continue;
			const east = (c + 0.5 - x) * cellX, north = (y - (r + 0.5)) * cellY;
			const distance = r === row && c === col ? 0 : Math.hypot(east, north);
			if (distance > radius || (value === best.value && distance >= best.distance)) continue;
			best = { value, distance, bearing: ((Math.atan2(east, north) * 180) / Math.PI + 360) % 360 };
		}
	}
	const degrees = (value: number) => value / info.scale;
	const steepest = { slope: degrees(best.value), distance: best.distance, bearing: best.bearing };
	let tier = 0;
	info.tiers.forEach((t, i) => { if (steepest.slope >= t.from) tier = i; });
	return { slope: degrees(here), downhill: (cells[(row * info.cols + col) * 2 + 1] * 360) / 256, steepest, tier };
}

export function compass(bearing: number): string {
	return ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][Math.round(bearing / 45) % 8];
}

/** The wording the phone uses too: the tier's advice, the slope here and which way it falls, and anything steeper nearby. */
export function slopeText(check: SlopeCheck | null, info: SlopeInfo): { headline: string; here: string; nearby: string | null; color: string | null } {
	if (!check) return { headline: "No slope data here", here: "It covers the property only.", nearby: null, color: null };
	const tier = info.tiers[check.tier];
	const here = `${Math.round(check.slope)}° here, downhill ${compass(check.downhill)}`;
	const steeper = Math.round(check.steepest.slope) > Math.round(check.slope) && check.steepest.distance > 0;
	const feet = Math.max(5, Math.round((check.steepest.distance * FEET) / 5) * 5);
	return {
		headline: tier.text,
		here,
		nearby: steeper ? `${Math.round(check.steepest.slope)}° ${feet} ft ${compass(check.steepest.bearing)}` : null,
		color: tier.color,
	};
}

export interface TractorHost {
	map: MapView;
	say: (text: string) => void;
}

/** The Tractor Slopes switch: the tiers drawn over the map, and a card for a spot picked on the map or where you are. */
export function createTractorSlope({ map, say }: TractorHost) {
	let grid: SlopeGrid | null = null;
	let loading: Promise<void> | null = null;
	let wanted = false;
	let you: Marker | null = null;
	const card = document.getElementById("slope") as HTMLElement;
	const swatch = card.querySelector<HTMLElement>(".slope-swatch")!;
	const headline = document.getElementById("slope-headline")!;
	const here = document.getElementById("slope-here")!;
	const nearby = document.getElementById("slope-nearby")!;
	const locate = document.getElementById("slope-locate") as HTMLButtonElement;

	function load(): Promise<void> {
		loading ??= (async () => {
			const [info, bytes] = await Promise.all([
				fetch(mapUrl("native/tractor_slope.json")).then((r) => (r.ok ? (r.json() as Promise<SlopeInfo>) : Promise.reject(new Error(`tractor_slope.json: ${r.status}`)))),
				fetch(mapUrl("native/tractor_slope.bin")).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error(`tractor_slope.bin: ${r.status}`)))),
			]);
			if (bytes.byteLength !== info.rows * info.cols * 2) throw new Error("tractor_slope.bin is the wrong size.");
			grid = { info, cells: new Uint8Array(bytes) };
		})().catch((error: unknown) => {
			// A dropped connection shouldn't leave the layer broken until a reload: the next use fetches again.
			loading = null;
			throw error;
		});
		return loading;
	}

	function draw(): void {
		if (!grid) return;
		const { west, south, east, north } = grid.info;
		if (!map.getSource(LAYER)) map.addSource(LAYER, { type: "image", url: mapUrl("native/tractor_slope.png"), coordinates: [[west, north], [east, north], [east, south], [west, south]] });
		// Over the meadows' solid color, under walls, water, buildings and trails.
		const before = map.getLayer("boundary") ? "boundary" : undefined;
		if (!map.getLayer(LAYER)) map.addLayer({ id: LAYER, type: "raster", source: LAYER, paint: { "raster-opacity": 1, "raster-fade-duration": 0 } } as RasterLayerSpecification, before);
		map.setLayoutProperty(LAYER, "visibility", "visible");
	}

	function close(): void {
		card.hidden = true;
		you?.remove();
		you = null;
	}

	function show(longitude: number, latitude: number, radius: number): void {
		if (!grid) return;
		const text = slopeText(checkSlope(grid, longitude, latitude, radius), grid.info);
		headline.textContent = text.headline;
		here.textContent = text.here;
		nearby.textContent = text.nearby ?? "";
		nearby.hidden = !text.nearby;
		swatch.style.background = text.color ?? "transparent";
		swatch.hidden = !text.color;
		card.hidden = false;
	}

	document.getElementById("slope-close")!.onclick = close;
	locate.onclick = () => {
		if (!("geolocation" in navigator)) return say("This browser can't find your location.");
		locate.disabled = true;
		navigator.geolocation.getCurrentPosition((position) => {
			locate.disabled = false;
			const { longitude, latitude, accuracy } = position.coords;
			const node = document.createElement("div");
			node.className = "slope-you";
			you?.remove();
			you = new Marker({ element: node }).setLngLat([longitude, latitude]).addTo(map);
			map.easeTo({ center: [longitude, latitude], zoom: Math.max(map.getZoom(), 17) });
			void load().then(() => show(longitude, latitude, gpsRadius(accuracy)));
		}, (error) => {
			locate.disabled = false;
			say(error.code === error.PERMISSION_DENIED ? "Location is off for this site." : "Couldn't find your location.");
		}, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
	};

	return {
		/** Loads the grid the first time it's wanted. A copy of the site without it says so. */
		show(on: boolean): void {
			wanted = on;
			locate.hidden = !on;
			if (!on) {
				close();
				if (map.getLayer(LAYER)) map.setLayoutProperty(LAYER, "visibility", "none");
				return;
			}
			if (grid) return draw();
			void load().then(() => { if (wanted) draw(); }).catch(() => say("Tractor slopes aren't in this map yet."));
		},
		on: () => wanted,
		/** A click on the map that didn't choose a trail or a pin. */
		check(longitude: number, latitude: number): void {
			if (!wanted || !grid) return;
			you?.remove();
			you = null;
			show(longitude, latitude, PICKED_RADIUS_M);
		},
	};
}

export type TractorSlope = ReturnType<typeof createTractorSlope>;
