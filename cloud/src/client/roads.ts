import type { FeatureCollection, Point } from "geojson";
import type { GeoJSONSource, Map as MapView } from "maplibre-gl";

export interface RoadNames {
	labels: { text: string; kind: string; at: [number, number]; angle: number; minZoom: number }[];
	colors: Record<"light" | "dark", { road: string; road_name: string; halo: string }>;
}

const SOURCE = "road-names";
const FONT = "10px -apple-system, system-ui, sans-serif";

function roadNameImage(text: string, ink: string, halo: string): ImageData {
	const canvas = document.createElement("canvas");
	const ctx = canvas.getContext("2d")!;
	ctx.font = FONT;
	canvas.width = Math.ceil(ctx.measureText(text).width + 6) * 2;
	canvas.height = 36;
	ctx.scale(2, 2);
	ctx.font = FONT;
	ctx.textAlign = "center";
	ctx.textBaseline = "middle";
	ctx.strokeStyle = halo;
	ctx.lineJoin = "round";
	ctx.lineWidth = 3;
	ctx.strokeText(text, canvas.width / 4, 9);
	ctx.fillStyle = ink;
	ctx.fillText(text, canvas.width / 4, 9);
	return ctx.getImageData(0, 0, canvas.width, canvas.height);
}

/** Use the package's road-name positions, which already avoid trails and other place labels. */
export function drawRoadNames(map: MapView, names: RoadNames, theme: "light" | "dark"): void {
	const labels = names.labels.filter((label) => label.kind === "road");
	const { road_name: ink, halo } = names.colors[theme];
	const data: FeatureCollection<Point> = { type: "FeatureCollection", features: labels.map(({ text, at, angle, minZoom }) => {
		const icon = `road-name:${text}`;
		if (!map.hasImage(icon)) map.addImage(icon, roadNameImage(text, ink, halo), { pixelRatio: 2 });
		return { type: "Feature", geometry: { type: "Point", coordinates: at }, properties: { icon, angle, minZoom } };
	}) };
	const source = map.getSource<GeoJSONSource>(SOURCE);
	if (source) source.setData(data);
	else map.addSource(SOURCE, { type: "geojson", data });
	for (const minZoom of new Set(labels.map((label) => label.minZoom))) {
		const id = `${SOURCE}-${minZoom}`;
		if (map.getLayer(id)) continue;
		map.addLayer({
			id, type: "symbol", source: SOURCE, minzoom: minZoom, filter: ["==", ["get", "minZoom"], minZoom],
			layout: { "icon-image": ["get", "icon"], "icon-rotate": ["get", "angle"], "icon-rotation-alignment": "map", "icon-allow-overlap": true },
			paint: { "icon-opacity": ["interpolate", ["linear"], ["zoom"], minZoom, 0, minZoom + 0.4, 1] },
		}, "trail-halo");
	}
}
