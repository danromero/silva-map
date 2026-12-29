import { Marker, type Map as MapView } from "maplibre-gl";
import { layerFile } from "./map-files.ts";
import { site } from "./site.ts";

/** What modules/analyze_tractor_routes.py writes to reports/tractor-routes/web.geojson, packaged as native/tractor_trails.geojson.
 *  A desk study of tractor trails to each corner of the land, laid out from the terrain, with one proposed brook crossing. */
export interface CrossingProperties {
	kind: "crossing";
	id: string;
	brook: string;
	elevation_ft: number;
	/** Bank heights either side in the elevation model, in meters. */
	banks_m: number[];
	drainage_acres: number;
	/** The owner's words, from the pack's feature notes: a phrase after the place, and a paragraph of its own. */
	where?: string;
	note?: string;
}

type TrailFeature = { type: "Feature"; geometry: { type: "LineString"; coordinates: [number, number][] }; properties: { kind: "trail"; band: number } };
type LandingFeature = { type: "Feature"; geometry: { type: "Point"; coordinates: [number, number] }; properties: { kind: "landing" } };
type CrossingFeature = { type: "Feature"; geometry: { type: "Point"; coordinates: [number, number] }; properties: CrossingProperties };

export interface TractorTrailsData {
	type: "FeatureCollection";
	features: (TrailFeature | LandingFeature | CrossingFeature)[];
}

export const TRACTOR_FILE = "native/tractor_trails.geojson";

/** Running grade, as the study's map colors it. The last band appears only where a route can't help it.
 *  The package's style draws the lines in the same colors, from TRACTOR_BANDS in scripts/build_ios_map.py. */
export const BANDS = [
	{ text: "Under 8%", color: "#1a9641" },
	{ text: "8–10%", color: "#8cc850" },
	{ text: "10–12%", color: "#f39a3c" },
	{ text: "12–15%", color: "#d7191c" },
	{ text: "15% and over", color: "#78003c" },
];

/** The lines and landings belong to their own switch. The crossing also shows with potential trails, since it's a place to go and look. */
export function visibleParts(trails: boolean, potential: boolean): { lines: boolean; crossing: boolean } {
	return { lines: trails, crossing: trails || potential };
}

const feet = (value: number) => `${value.toLocaleString("en-US")} ft`;

export function crossingOf(data: TractorTrailsData): CrossingFeature | undefined {
	return data.features.find((f): f is CrossingFeature => f.properties.kind === "crossing");
}

/** The card's words, and a link that opens the spot in Maps so the phone can lead the way there. */
export function crossingText(crossing: CrossingFeature, year = site().elevation_year): { title: string; where: string; ground: string; note: string | null; coordinates: string; directions: string } {
	const p = crossing.properties;
	const [longitude, latitude] = crossing.geometry.coordinates;
	const bank = Math.max(...p.banks_m);
	return {
		title: "Potential brook crossing",
		where: `${p.brook} at ${feet(p.elevation_ft)}${p.where ? `, ${p.where}` : ""}.`,
		ground: `Banks ${bank < 1 ? "under 1 m" : `about ${Math.round(bank * 2) / 2} m`} high in the ${year ? `${year} ` : ""}elevation model. The brook drains about ${p.drainage_acres} acres here.`,
		note: p.note || null,
		coordinates: `${latitude.toFixed(5)}, ${longitude.toFixed(5)}`,
		directions: `https://maps.apple.com/?ll=${latitude.toFixed(6)},${longitude.toFixed(6)}&q=${encodeURIComponent("Potential brook crossing")}`,
	};
}

/** The Tractor trails switch's key, and the crossing it shares with Potential trails. Loaded the first time either wants it. */
export function createTractorTrails(map: MapView) {
	let data: TractorTrailsData | null = null;
	// For the revision the page opened with, as the fall line is: the study doesn't change with map edits.
	const file = layerFile<TractorTrailsData>(TRACTOR_FILE);
	let state = { trails: false, potential: false };
	let marker: Marker | null = null;
	const card = document.getElementById("crossing") as HTMLElement;
	const key = document.getElementById("tractor-trails-key") as HTMLElement;
	key.replaceChildren(...BANDS.slice(0, 4).map((band) => {
		const item = document.createElement("span");
		const swatch = document.createElement("span");
		swatch.className = "tractor-swatch";
		swatch.style.background = band.color;
		item.append(swatch, band.text);
		return item;
	}));

	function openCard(): void {
		const crossing = data && crossingOf(data);
		if (!crossing) return;
		const text = crossingText(crossing);
		document.getElementById("crossing-title")!.textContent = text.title;
		document.getElementById("crossing-where")!.textContent = text.where;
		document.getElementById("crossing-ground")!.textContent = text.ground;
		const note = document.getElementById("crossing-note")!;
		note.textContent = text.note ?? "";
		note.hidden = !text.note;
		document.getElementById("crossing-coordinates")!.textContent = text.coordinates;
		(document.getElementById("crossing-directions") as HTMLAnchorElement).href = text.directions;
		card.hidden = false;
	}
	document.getElementById("crossing-close")!.onclick = () => { card.hidden = true; };

	function placeMarker(at: [number, number]): Marker {
		const button = document.createElement("button");
		button.type = "button";
		button.className = "crossing-marker";
		button.setAttribute("aria-label", "Potential brook crossing");
		button.innerHTML = '<svg viewBox="0 0 30 22" width="30" height="22" aria-hidden="true"><path d="M3 11 15 4l12 7-12 7Z"/></svg><span>Potential crossing</span>';
		button.addEventListener("click", (event) => { event.stopPropagation(); openCard(); });
		return new Marker({ element: button, anchor: "left", offset: [-15, 0] }).setLngLat(at);
	}

	/** The crossing's marker. The lines and landings are the package style's own layers, which Layers shows and hides. */
	function draw(): void {
		if (!data) return;
		const parts = visibleParts(state.trails, state.potential);
		const crossing = crossingOf(data);
		if (parts.crossing && crossing) {
			marker ??= placeMarker(crossing.geometry.coordinates);
			marker.addTo(map);
		} else {
			marker?.remove();
			card.hidden = true;
		}
	}

	function apply(): void {
		key.hidden = !state.trails;
		const parts = visibleParts(state.trails, state.potential);
		if (!parts.crossing) {
			marker?.remove();
			card.hidden = true;
			return;
		}
		void file().then((loaded) => {
			data = loaded;
			draw();
		});
	}

	return {
		/** The Tractor trails switch. Also called after a new style. */
		show(on: boolean): void {
			state = { ...state, trails: on };
			apply();
		},
		/** The Potential trails switch, which brings the crossing along. */
		potential(on: boolean): void {
			state = { ...state, potential: on };
			apply();
		},
		/** Whether a click landed on the crossing's marker, which opens its own card instead of acting on the map. */
		owns(target: EventTarget | null): boolean {
			return target instanceof Element && target.closest(".crossing-marker") !== null;
		},
	};
}

export type TractorTrails = ReturnType<typeof createTractorTrails>;
