/**
 * The property this map package was built for: `site` in native/layout.json, from the pack's property.toml
 * (scripts/build_ios_map.py). Its name titles the PDF and GPX files, its imagery picks the aerial background, and its latitude
 * scales the zones' meters. Set by main.ts once the layout is in, as map-files.ts keeps the revision.
 */

import { setLatitude } from "../zone-model.ts";

export interface Site {
	name: string;
	units: "imperial" | "metric";
	utm_zone: number | null;
	center_lat: number;
	credits: string[];
	lidar_label: string;
	/** The Treetops card's last line, such as "Lidar, fall 2018", and the elevation model's year. Not in a package from before December 27, 2026. */
	lidar_source?: string;
	elevation_year?: number | null;
	brand: { app_name: string; color: string };
	/** The Aerial background: USGS's public-domain imagery, or Esri's where its terms suit. */
	imagery: "usgs" | "esri";
	modules: string[];
}

/** For a package from before `site` (December 20, 2026): no name, and the engine's defaults. */
const UNNAMED: Site = {
	name: "", units: "imperial", utm_zone: null, center_lat: 0, credits: [], lidar_label: "", brand: { app_name: "Silva", color: "#004225" },
	imagery: "usgs", modules: [],
};

let current: Site = UNNAMED;

/** Takes the package's `site`; a package without one is measured at the middle of its `fit`, [west, south, east, north]. */
export function useSite(site: Site | undefined, fit: [number, number, number, number]): void {
	current = site ?? { ...UNNAMED, center_lat: (fit[1] + fit[3]) / 2 };
	setLatitude(current.center_lat);
}

export const site = (): Site => current;

/** File names from the property's name, as property_config.slugify makes [property] slug's default. */
export function slugOf(name: string): string {
	return name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "property";
}
