import type { LayerSpecification, Map as MapView, RasterLayerSpecification, RasterSourceSpecification, StyleSpecification } from "maplibre-gl";
import { createCanopy } from "./canopy.ts";
import { createFallLine } from "./fall-line.ts";
import { createForest } from "./forest.ts";
import { site, type Site } from "./site.ts";
import { createTractorSlope } from "./tractor-slope.ts";
import { createTractorTrails } from "./tractor-trails.ts";

export type Background = "terrain" | "topo" | "imagery" | "none";

/**
 * One switch in Layers, from the package's table in `layout.json` (`SWITCHES` in scripts/build_ios_map.py). One with `layers`
 * shows and hides those layers of the package's own style; one without is drawn by this page's code.
 */
export interface Switch {
	key: string;
	title: string;
	group: string;
	/** The style's layer IDs it shows and hides. */
	layers?: string[];
	/** How a map first opens. */
	on: boolean;
}

/** A switch for layers the package's style draws, from `layout.json`'s `overlays`. Phone builds before December 2 build their switches from that list; Silva Dev reads `switches` too. */
export interface Overlay extends Switch {
	layers: string[];
}

export interface LayerState {
	background: Background;
	names: boolean;
	distances: boolean;
	tractor: boolean;
	potential: boolean;
	/** The package's switches as chosen, by key. One never touched isn't here, and takes its overlay's own `on`. */
	overlays: Record<string, boolean>;
}

export const DEFAULTS: LayerState = { background: "terrain", names: true, distances: true, tractor: false, potential: false, overlays: {} };

type Own = Exclude<keyof LayerState, "background" | "overlays">;
/** The switches this page's code draws. Fall line, tractor trails and forest stands were too until November 10, and a choice
 *  saved then still applies, since the package's switches use the same keys. */
const OWN: Own[] = ["names", "distances", "tractor", "potential"];
const BACKGROUNDS: Background[] = ["terrain", "topo", "imagery", "none"];
/** Groups that open closed, as the UI plan has Details: things nobody switches often. */
const CLOSED = new Set(["Details"]);
const STORAGE_KEY = "map-layers";
/** Where the Potential trails switch kept its choice until November 11. */
const POTENTIAL_KEY = "show-potential-trails";

/**
 * Tile backgrounds load from these hosts only once chosen, so a plain visit asks nothing of anyone else. Aerial is the
 * package's `site.imagery`: USGS's public-domain imagery, or Esri's where its terms suit ([basemaps] imagery).
 */
const TILES: Record<"topo" | Site["imagery"], RasterSourceSpecification> = {
	topo: {
		type: "raster", tileSize: 256, maxzoom: 16, attribution: "USGS Topo",
		tiles: ["https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}"],
	},
	usgs: {
		type: "raster", tileSize: 256, maxzoom: 16, attribution: "USGS The National Map: Orthoimagery",
		tiles: ["https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}"],
	},
	esri: {
		type: "raster", tileSize: 256, maxzoom: 19, attribution: "Esri, Vantor, Earthstar, GIS community",
		tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
	},
};

/** This page's four as the package's table has them, for a package from before the table. */
const OWN_SWITCHES: Switch[] = [
	{ key: "tractor", title: "Tractor slopes", group: "Terrain", on: false },
	{ key: "potential", title: "Potential trails", group: "Plans", on: false },
	{ key: "names", title: "Place names", group: "Details", on: true },
	{ key: "distances", title: "Distances", group: "Details", on: true },
];

/**
 * The switches Layers shows, in order. A package from before November 11 lists only its style's layers, so this page's own
 * four go where the newer table puts them. A switch neither the style nor this page can draw, such as one only a phone has,
 * is left out.
 */
export function switchTable(layout: { overlays?: Overlay[]; switches?: Switch[] }): Switch[] {
	const own = (key: Own) => OWN_SWITCHES.find((item) => item.key === key)!;
	const overlays = layout.overlays ?? [];
	const group = (name: string) => overlays.filter((overlay) => overlay.group === name);
	const table = layout.switches?.length ? layout.switches
		: [...group("Terrain"), own("tractor"), ...group("Plans"), own("potential"), own("names"), own("distances"), ...group("Details"),
			...overlays.filter((overlay) => !["Terrain", "Plans", "Details"].includes(overlay.group))];
	return table.filter((item) => item.layers?.length || (OWN as string[]).includes(item.key));
}

/** The groups in the order the table first names them, each with its switches in table order. */
export function groups(table: Switch[]): { name: string; switches: Switch[] }[] {
	const names = [...new Set(table.map((item) => item.group))];
	return names.map((name) => ({ name, switches: table.filter((item) => item.group === name) }));
}

export function isOn(state: LayerState, overlay: Overlay): boolean {
	return state.overlays[overlay.key] ?? overlay.on;
}

/** Whether a switch from the table is on, whichever kind it is. */
export function switchOn(state: LayerState, item: Switch): boolean {
	return (OWN as string[]).includes(item.key) ? state[item.key as Own] : state.overlays[item.key] ?? item.on;
}

/** The state with one switch from the table changed. */
export function flipped(state: LayerState, item: Switch, on: boolean): LayerState {
	return (OWN as string[]).includes(item.key) ? { ...state, [item.key]: on } : { ...state, overlays: { ...state.overlays, [item.key]: on } };
}

/**
 * A saved choice with anything missing or unrecognized put back to its default. Saved flat, as before the package
 * listed its switches, so a choice made then still holds: any other true or false is a package switch.
 */
export function restored(saved: unknown, potentialBefore = false): LayerState {
	const value = (saved && typeof saved === "object" ? saved : {}) as Record<string, unknown>;
	const state: LayerState = { ...DEFAULTS, overlays: {} };
	if (BACKGROUNDS.includes(value.background as Background)) state.background = value.background as Background;
	// Potential trails had a choice of their own until November 11, which holds until this one is saved with them.
	if (typeof value.potential !== "boolean") state.potential = potentialBefore;
	for (const [key, choice] of Object.entries(value)) {
		if (typeof choice !== "boolean") continue;
		if ((OWN as string[]).includes(key)) state[key as Own] = choice;
		else state.overlays[key] = choice;
	}
	return state;
}

/** What `restored` reads back. */
export function saved(state: LayerState): Record<string, unknown> {
	const { overlays, ...rest } = state;
	return { ...overlays, ...rest };
}

/** Washes that need plain ground under them, so the scenery's trees and tiles step back while one is on. */
const QUIETS_SCENERY = ["slope", "treetops", "forest"];

/** Which of the style's own layers show. Layers this module adds are handled where they're added. */
export function styleVisibility(state: LayerState, overlays: Overlay[]): Record<string, boolean> {
	const visible: Record<string, boolean> = { terrain: state.background === "terrain", potential: state.potential };
	for (const overlay of overlays) for (const layer of overlay.layers) visible[layer] = isOn(state, overlay);
	// Scenery is ground: it gives way to a photo or printed map, to Tractor slopes, and to a wash. The painted ground stays.
	const quiet = state.background !== "terrain" || state.tractor || overlays.some((overlay) => QUIETS_SCENERY.includes(overlay.key) && isOn(state, overlay));
	if (quiet) for (const overlay of overlays) if (overlay.key === "scenery") for (const layer of overlay.layers) visible[layer] = false;
	return visible;
}

/** Whether any of the scenery's drawn layers (trees, small things, tiles) is visible in this state. */
export function showsScenery(state: LayerState, overlays: Overlay[]): boolean {
	const visible = styleVisibility(state, overlays);
	return overlays.some((overlay) => overlay.key === "scenery" && overlay.layers.some((id) => visible[id]));
}

/** Contours belong to the terrain background. Topographic maps draw their own, and they clutter an aerial photo. */
export function chooseBackground(state: LayerState, background: Background): LayerState {
	return { ...state, background, overlays: { ...state.overlays, contours: background === "terrain" } };
}

/**
 * The style without the layers that start hidden, nor any source only they draw from, so a plain visit doesn't download the
 * hillshade or slope images, and a map opened on another background, with Tractor slopes or under a wash doesn't download
 * the painted ground and the scenery only to hide them (a large download and a larger texture). `apply` puts each back
 * from the whole style when it shows. Potential trails stay, since the page sets their lines itself.
 */
export function trimStyle(style: StyleSpecification, overlays: Overlay[], state: LayerState): StyleSpecification {
	const visible = styleVisibility(state, overlays);
	const off = new Set(Object.keys(visible).filter((id) => !visible[id] && id !== "potential"));
	const layers = style.layers.filter((layer) => !off.has(layer.id));
	const used = new Set(layers.map((layer) => ("source" in layer ? layer.source : undefined)));
	return { ...style, layers, sources: Object.fromEntries(Object.entries(style.sources).filter(([name]) => used.has(name))) };
}

/** The solid field color would hide a photo or a printed map underneath it. */
export function fieldOpacity(state: LayerState): number {
	return state.background === "topo" || state.background === "imagery" ? 0.2 : 1;
}

export function showsLabel(state: LayerState, kind: string): boolean {
	return kind === "distance" ? state.distances : state.names;
}

/** The choice this browser saved, for drawing the first style before the switches exist. */
export function savedState(): LayerState {
	try {
		return restored(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null"), localStorage.getItem(POTENTIAL_KEY) === "1");
	} catch {
		return restored(null);
	}
}

export interface LayersHost {
	map: MapView;
	/** The package's switches for its style's layers. */
	overlays: () => Overlay[];
	/** Every switch, in order, from the package's table. */
	switches: () => Switch[];
	/** The whole style the map was last given, before `trimStyle`, to put a switched-on layer back from. */
	style: () => StyleSpecification;
	labelsChanged: () => void;
	/** Potential trails are also listed in Find while they show. */
	potentialChanged: () => void;
	/** Ensures the scenery's sprite images are loaded onto the map before its layers are restored. Returns true if already ready. */
	ensureScenery?: () => boolean | Promise<void>;
	/** After any switch or background changes. */
	changed?: () => void;
	say: (text: string) => void;
}

export function createLayers(host: LayersHost) {
	const { map } = host;
	const fallLine = createFallLine(map);
	const tractor = createTractorSlope({ map, say: host.say });
	const tractorTrails = createTractorTrails(map);
	const forest = createForest(map);
	const canopy = createCanopy({ map, say: host.say, tractorOn: () => state.tractor });
	const field = (key: string) => document.getElementById(`layer-${key}`) as HTMLInputElement | null;
	const background = (value: Background) => document.getElementById(`layer-background-${value}`) as HTMLInputElement;
	let state = savedState();

	/** What a switch brings along under it: Tractor slopes' Check Where I Am, and the tractor trails' key. */
	const extras: Record<string, HTMLElement | null> = {
		tractor: document.getElementById("slope-locate"),
		tractorTrails: document.getElementById("tractor-trails-key"),
	};

	/** One group for each in the table, after Background, each switch in table order with what it brings along. */
	function build(): void {
		const holder = document.getElementById("layer-groups") as HTMLElement;
		holder.replaceChildren(...groups(host.switches()).map(({ name, switches }) => {
			const box = document.createElement(CLOSED.has(name) ? "details" : "section");
			box.className = "layer-group";
			box.dataset.group = name;
			const heading = document.createElement(CLOSED.has(name) ? "summary" : "h2");
			heading.textContent = name;
			box.append(heading);
			for (const item of switches) {
				const label = document.createElement("label");
				const input = document.createElement("input");
				input.id = `layer-${item.key}`;
				input.type = "checkbox";
				input.setAttribute("role", "switch");
				input.onchange = () => change(flipped(state, item, input.checked));
				label.append(input, item.title);
				box.append(label);
				const extra = extras[item.key];
				if (extra) box.append(extra);
			}
			return box;
		}));
	}

	function showFields(): void {
		background(state.background).checked = true;
		for (const item of host.switches()) {
			const input = field(item.key);
			if (input) input.checked = switchOn(state, item);
		}
	}

	function keep(): void {
		try { localStorage.setItem(STORAGE_KEY, JSON.stringify(saved(state))); } catch { /* It still applies until the page closes. */ }
	}

	function showLayer(id: string, visible: boolean): void {
		if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
	}

	/** The layer a layer of the whole style goes under on the map: the first one after it there that the map has. */
	function placeOf(id: string): string | undefined {
		const layers = host.style().layers;
		return layers.slice(layers.findIndex((layer) => layer.id === id) + 1).find((next) => map.getLayer(next.id))?.id;
	}

	/** A layer `trimStyle` left out, with its source, in its place in the whole style. */
	function restore(id: string): void {
		const layer = host.style().layers.find((each) => each.id === id) as LayerSpecification | undefined;
		if (!layer) return;
		const source = "source" in layer ? layer.source : undefined;
		if (typeof source === "string" && !map.getSource(source)) {
			const spec = host.style().sources[source];
			if (!spec) return;
			map.addSource(source, spec);
		}
		map.addLayer(layer, placeOf(id));
	}

	/** Added the first time it's needed, and again after a new style clears it. */
	function apply(): void {
		const visible = styleVisibility(state, host.overlays());
		const sceneryLayers = new Set(host.overlays().filter((o) => o.key === "scenery").flatMap((o) => o.layers));
		let sceneryReady = true;
		if (Object.entries(visible).some(([id, shows]) => shows && sceneryLayers.has(id) && !map.getLayer(id))) {
			const ready = host.ensureScenery?.();
			if (ready instanceof Promise) {
				sceneryReady = false;
				void ready.then(() => apply());
			}
		}
		for (const [id, shows] of Object.entries(visible)) {
			if (shows && !map.getLayer(id) && (sceneryReady || !sceneryLayers.has(id))) restore(id);
		}
		for (const [id, shows] of Object.entries(visible)) showLayer(id, shows);
		if (map.getLayer("fields")) map.setPaintProperty("fields", "fill-opacity", fieldOpacity(state));
		for (const name of ["topo", "imagery"] as const) {
			const wanted = state.background === name;
			if (wanted && !map.getSource(name)) map.addSource(name, TILES[name === "topo" ? name : site().imagery]);
			// Under the painted ground, or where it would be when it's left out.
			if (wanted && !map.getLayer(name)) map.addLayer({ id: name, type: "raster", source: name } as RasterLayerSpecification, map.getLayer("terrain") ? "terrain" : placeOf("terrain"));
			showLayer(name, wanted);
		}
		// The labels, key, markers and cards that go with three of the package's switches.
		const on = (key: string) => host.overlays().some((overlay) => overlay.key === key && isOn(state, overlay));
		fallLine.show(on("fallLine"));
		tractor.show(state.tractor);
		tractorTrails.show(on("tractorTrails"));
		// The tractor study's brook crossing is a place to go and look, so it comes with potential trails, on a map that has the study.
		tractorTrails.potential(state.potential && host.overlays().some(({ key }) => key === "tractorTrails"));
		forest.show(on("forest"));
		// Treetops' image is the style's; its card is this page's.
		canopy.show(on("treetops"));
	}

	function change(next: LayerState): void {
		const potentialBefore = state.potential;
		state = next;
		keep();
		showFields();
		apply();
		host.labelsChanged();
		if (state.potential !== potentialBefore) host.potentialChanged();
		host.changed?.();
	}

	build();
	showFields();
	for (const value of BACKGROUNDS) background(value).onchange = () => change(chooseBackground(state, value));

	return {
		apply, tractor, tractorTrails, forest, canopy,
		/** Builds the switches again, for a published map whose table differs. */
		rebuild: () => { build(); showFields(); },
		showsLabel: (kind: string) => showsLabel(state, kind),
		showsPotential: () => state.potential,
		/** Whether a package switch is on as chosen, whatever the background quiets. */
		switchOn: (key: string) => host.overlays().some((overlay) => overlay.key === key && isOn(state, overlay)),
		background: () => state.background,
	};
}

export type Layers = ReturnType<typeof createLayers>;
