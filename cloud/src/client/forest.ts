import { Marker, type Map as MapView } from "maplibre-gl";
import { layerFile } from "./map-files.ts";

/** What scripts/build_ios_map.py writes to native/forest.geojson: the forest plan's stands, a `forest` reference layer
 *  in the revision since v0043. Traced from the plan's printed Forest Type Map, so the lines are a rough cut. */
export interface Treatment {
	year: number;
	type: string;
	subtype: string;
	acres: number | null;
	description: string;
}

export interface StandProperties {
	id: string;
	name: string;
	stand_id: string;
	stand_piece: string | null;
	/** Who made the stands and how good the lines are, from the stands file. Optional. */
	source?: string | null;
	stand_cover: Cover;
	cover_name: string;
	mapped_acres: number;
	plan_acres: number;
	area_acres: number;
	land_use: string;
	management_priorities: string | null;
	size_class: string | null;
	basal_area: number | null;
	trees_per_acre: number | null;
	mean_stand_diameter_in: number | null;
	volume_mbf_per_acre: number | null;
	species: { species: string; basal_area: number; percent: number }[];
	treatments: Treatment[];
	stand_summary: string;
	label_coordinates: [number, number];
}

export type Cover = "hardwood" | "hemlock" | "white_pine" | "field" | "house_lot";

interface StandFeature {
	type: "Feature";
	geometry: { type: "Polygon"; coordinates: [number, number][][] };
	properties: StandProperties;
}

export interface ForestData {
	type: "FeatureCollection";
	features: StandFeature[];
}

export const FOREST_FILE = "native/forest.geojson";

/** One color per cover, the same in light and dark: they're washes over the map, not ink. The package's style washes the
 *  stands in the same, from FOREST_COVERS in scripts/build_ios_map.py. */
export const COVERS: Record<Cover, string> = {
	hardwood: "#c98a2b",
	hemlock: "#1f6b5c",
	white_pine: "#4f9a6b",
	field: "#d9c34a",
	house_lot: "#8c8c8c",
};

const acres = (value: number) => `${value % 1 === 0 ? value : value.toFixed(1)} ac`;

/** The marker's short line under the letter. */
export function markerText(p: StandProperties): string {
	return `${p.cover_name} · ${acres(p.mapped_acres)}`;
}

/** The card's words. A stand in two pieces says the plan's figures cover both. */
export function standText(p: StandProperties, year = new Date().getFullYear()): {
	title: string; size: string; facts: string | null; species: string | null; summary: string; treatments: string[]; note: string | null;
} {
	const piece = p.stand_piece ? ` (${p.stand_piece})` : "";
	const size = p.stand_piece
		? `${acres(p.mapped_acres)} on the map. The plan's Area ${p.stand_id} is ${acres(p.area_acres)} in two pieces, and its figures cover both.`
		: `${acres(p.mapped_acres)} on the map, ${acres(p.plan_acres)} in the plan. ${p.land_use}.`;
	const facts = p.basal_area === null ? null : [
		p.size_class,
		`${p.basal_area} sq ft basal area`,
		p.trees_per_acre === null ? null : `${Math.round(p.trees_per_acre)} trees an acre`,
		p.mean_stand_diameter_in === null ? null : `${p.mean_stand_diameter_in.toFixed(1)} in mean diameter`,
		p.volume_mbf_per_acre === null ? null : `${p.volume_mbf_per_acre} MBF sawlog an acre`,
	].filter(Boolean).join(", ") + ".";
	const species = p.species.length ? p.species.map((s, i) => `${i ? s.species.toLowerCase() : s.species} ${s.percent}%`).join(", ") + " of basal area." : null;
	const upcoming = p.treatments.filter((t) => t.year >= year);
	const treatments = (upcoming.length ? upcoming : p.treatments).map((t) =>
		`${t.year}: ${t.subtype}${t.acres ? `, ${t.acres} ac` : ""}. ${t.description}`);
	return {
		title: `Stand ${p.stand_id} · ${p.cover_name}${piece}`,
		size,
		facts,
		species,
		summary: p.stand_summary,
		treatments: treatments.length ? treatments : ["No treatments recommended."],
		// Who made the stands, and how good the lines are: the stands file's own `source`. A file without one credits no one.
		note: p.source || null,
	};
}

/** The Forest stands switch's letters and cards. The washes and outlines are the package style's own layers, which Layers shows and hides. */
export function createForest(map: MapView) {
	let data: ForestData | null = null;
	// A revision from before v0043 has no stands, so the switch draws nothing until a map that has them.
	const file = layerFile<ForestData>(FOREST_FILE, { follow: true });
	let on = false;
	let markers: Marker[] = [];
	const card = document.getElementById("stand") as HTMLElement;

	function openCard(p: StandProperties): void {
		const text = standText(p);
		document.getElementById("stand-title")!.textContent = text.title;
		document.getElementById("stand-size")!.textContent = text.size;
		const facts = document.getElementById("stand-facts")!;
		facts.textContent = text.facts ?? "";
		facts.hidden = !text.facts;
		const species = document.getElementById("stand-species")!;
		species.textContent = text.species ?? "";
		species.hidden = !text.species;
		document.getElementById("stand-summary")!.textContent = text.summary;
		document.getElementById("stand-treatments")!.replaceChildren(...text.treatments.map((line) => {
			const item = document.createElement("li");
			item.textContent = line;
			return item;
		}));
		const note = document.getElementById("stand-note")!;
		note.textContent = text.note ?? "";
		note.hidden = !text.note;
		card.hidden = false;
	}
	document.getElementById("stand-close")!.onclick = () => { card.hidden = true; };

	function placeMarker(p: StandProperties): Marker {
		const button = document.createElement("button");
		button.type = "button";
		button.className = "stand-marker";
		button.setAttribute("aria-label", `Stand ${p.stand_id}, ${p.cover_name}`);
		const letter = document.createElement("span");
		letter.className = "stand-letter";
		letter.style.borderColor = COVERS[p.stand_cover];
		letter.textContent = p.stand_id;
		const line = document.createElement("span");
		line.textContent = markerText(p);
		button.append(letter, line);
		button.addEventListener("click", (event) => { event.stopPropagation(); openCard(p); });
		return new Marker({ element: button }).setLngLat(p.label_coordinates);
	}

	function draw(): void {
		if (!data) return;
		if (!markers.length) markers = data.features.map((f) => placeMarker(f.properties));
		for (const marker of markers) marker.addTo(map);
	}

	function hide(): void {
		for (const marker of markers) marker.remove();
		card.hidden = true;
	}

	function apply(): void {
		if (!on) return hide();
		void file().then((loaded) => {
			// A newer revision can reshape the stands, so its file replaces the one drawn.
			if (loaded !== data) {
				hide();
				markers = [];
				data = loaded;
			}
			if (on && data) draw();
		});
	}

	return {
		/** The Forest stands switch. Also called after a new style. */
		show(visible: boolean): void {
			on = visible;
			apply();
		},
		/** Whether a click landed on a stand's marker, which opens its own card instead of acting on the map. */
		owns(target: EventTarget | null): boolean {
			return target instanceof Element && target.closest(".stand-marker") !== null;
		},
	};
}

export type Forest = ReturnType<typeof createForest>;
