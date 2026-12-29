import { Marker, type Map as MapView, type PositionAnchor } from "maplibre-gl";
import { layerFile } from "./map-files.ts";

/** What scripts/fall_line.py writes: the line from the highest ground on the property to the lowest, then each end. */
export interface FallLineData {
	type: "FeatureCollection";
	features: [
		{ type: "Feature"; geometry: { type: "LineString"; coordinates: [number, number][] }; properties: { high_ft: number; low_ft: number; drop_ft: number; length_m: number; grade_pct: number } },
		...{ type: "Feature"; geometry: { type: "Point"; coordinates: [number, number] }; properties: { end: "high" | "low"; elevation_ft: number } }[],
	];
}

/** Its own color, since in ink it would read as a trail. Not the chosen-trail blue, the water or the hike track's red-orange.
 *  The package's style draws the line in the same, from FALL_COLORS in scripts/build_ios_map.py. */
export const FALL_COLORS = { light: "#b0306a", dark: "#f28ab4" };
const feet = (value: number) => `${value.toLocaleString("en-US")} ft`;
/** As the route card writes miles. Not imported from routes.ts, which needs a browser to load. */
const miles = (meters: number) => `${(meters / 1609.344).toFixed(2)} mi`;

export function fallLineText(data: FallLineData): { high: string; low: string; summary: string } {
	const line = data.features[0].properties;
	return {
		high: `High point · ${feet(line.high_ft)}`,
		low: `Low point · ${feet(line.low_ft)}`,
		summary: `${feet(line.drop_ft)} drop · ${miles(line.length_m)} · ${Math.round(line.grade_pct)}% grade`,
	};
}

/** The corner of a label that touches its point, so the label sits off that point in the screen direction (dx, dy). */
export function anchorToward(dx: number, dy: number): PositionAnchor {
	const sides: PositionAnchor[] = ["left", "top-left", "top", "top-right", "right", "bottom-right", "bottom", "bottom-left"];
	const eighth = Math.round(Math.atan2(dy, dx) / (Math.PI / 4));
	return sides[(eighth + 8) % 8];
}

/** Degrees to turn text so it runs along a line in the screen direction (dx, dy) and still reads left to right. */
export function uprightAngle(dx: number, dy: number): number {
	const degrees = (Math.atan2(dy, dx) * 180) / Math.PI;
	return degrees > 90 ? degrees - 180 : degrees < -90 ? degrees + 180 : degrees;
}

const GAP = 7;

/** An end's label goes beyond its end of the line, in the screen direction (dx, dy), if it fits across the view.
 *  Otherwise it goes straight above or below the point, and failing that, to the other side. */
export function endPlacement(x: number, dx: number, dy: number, width: number, view: number): { anchor: PositionAnchor; offset: [number, number] } {
	const options = [[dx, dy], [0, dy < 0 ? -1 : 1], [-dx, dy]].map(([ox, oy]) => ({ anchor: anchorToward(ox, oy), offset: [ox * GAP, oy * GAP] as [number, number] }));
	const fits = ({ anchor, offset }: (typeof options)[number]) => {
		const at = x + offset[0];
		const left = anchor.endsWith("left") ? at : anchor.endsWith("right") ? at - width : at - width / 2;
		return left >= 4 && left + width <= view - 4;
	};
	return options.find(fits) ?? options[0];
}

/** The Fall line switch's labels. The line and its ends are the package style's own layers, which Layers shows and hides.
 *  The labels are ordinary text, like the map's names. */
export function createFallLine(map: MapView) {
	let data: FallLineData | null = null;
	// For the revision the page opened with. The ends move only if the property line does, so a swapped-in map keeps them.
	const file = layerFile<FallLineData>("native/fall_line.geojson");
	let wanted = false;
	type Key = "high" | "low" | "summary";
	const label = (key: Key) => {
		const node = document.createElement("div");
		node.className = "fall-label";
		node.dataset.end = key;
		return node;
	};
	const nodes: Record<Key, HTMLElement> = { high: label("high"), low: label("low"), summary: label("summary") };
	const markers: Partial<Record<Key, Marker>> = {};
	/** How each marker was last placed, so a move that changes nothing leaves it alone. */
	const placed: Partial<Record<Key, string>> = {};

	const theme = () => (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
	/** The map's own paper, which the trails' halo already uses. */
	const paper = () => {
		const halo = map.getLayer("trail-halo") ? map.getPaintProperty("trail-halo", "line-color") : null;
		return typeof halo === "string" ? halo : theme() === "dark" ? "#30372b" : "#fffef9";
	};
	/** The line's ends, and its direction from top to bottom on screen, which no zoom or pan changes since the map doesn't turn. */
	function ends() {
		const [high, low] = data!.features[0].geometry.coordinates;
		const [a, b] = [map.project(high), map.project(low)];
		const length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
		return { high, low, a, b, length, ux: (b.x - a.x) / length, uy: (b.y - a.y) / length };
	}

	function put(key: Key, at: [number, number], options: { anchor?: PositionAnchor; offset: [number, number]; rotation?: number }): void {
		const placement = `${options.anchor ?? "center"} ${options.offset} ${options.rotation ?? 0}`;
		if (markers[key] && placed[key] === placement) return;
		markers[key]?.remove();
		markers[key] = new Marker({ element: nodes[key], ...options }).setLngLat(at).addTo(map);
		placed[key] = placement;
	}

	/** After each move: the ends' labels kept on screen, and the summary only where the line is long enough to carry it. */
	function fit(): void {
		if (!data || !wanted) return;
		const { high, low, a, b, length, ux, uy } = ends();
		const view = map.getContainer().clientWidth;
		put("high", high, endPlacement(a.x, -ux, -uy, nodes.high.offsetWidth, view));
		put("low", low, endPlacement(b.x, ux, uy, nodes.low.offsetWidth, view));
		nodes.summary.style.visibility = length > nodes.summary.offsetWidth + 48 ? "" : "hidden";
	}

	function draw(): void {
		if (!data) return;
		const color = FALL_COLORS[theme()], halo = paper();
		const text = fallLineText(data);
		for (const key of ["high", "low", "summary"] as const) {
			nodes[key].textContent = text[key];
			nodes[key].style.color = color;
			nodes[key].style.textShadow = `0 0 3px ${halo}, 0 0 3px ${halo}, 0 0 2px ${halo}`;
		}
		// The summary rides just above the middle of the line, along it.
		const { high, low, ux, uy } = ends();
		const angle = uprightAngle(ux, uy), up = (angle * Math.PI) / 180;
		put("summary", [(high[0] + low[0]) / 2, (high[1] + low[1]) / 2], { rotation: angle, offset: [Math.sin(up) * 10, -Math.cos(up) * 10] });
		// On the page first, so fit() can measure them.
		if (!markers.high) put("high", high, { offset: [0, 0] });
		if (!markers.low) put("low", low, { offset: [0, 0] });
		fit();
	}

	function hide(): void {
		for (const key of Object.keys(markers) as Key[]) {
			markers[key]!.remove();
			delete markers[key];
		}
	}

	map.on("moveend", fit);
	map.on("resize", fit);

	return {
		/** Loads the line the first time it's wanted. A copy of the site without it just draws nothing. */
		show(on: boolean): void {
			wanted = on;
			if (!on) return hide();
			void file().then((loaded) => {
				data = loaded;
				if (wanted && data) draw();
			});
		},
	};
}
