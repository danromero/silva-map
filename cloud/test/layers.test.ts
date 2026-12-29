import type { StyleSpecification } from "maplibre-gl";
import { describe, expect, it } from "vitest";
import shippedLayout from "#package/layout.json?raw";
import shippedStyle from "#package/style-light.json?raw";
import shippedDark from "#package/style-dark.json?raw";
import { BANDS } from "../src/client/tractor-trails.ts";
import { FALL_COLORS } from "../src/client/fall-line.ts";
import { COVERS } from "../src/client/forest.ts";
import {
	chooseBackground, DEFAULTS, fieldOpacity, flipped, groups, isOn, restored, saved, showsLabel, styleVisibility, switchOn, switchTable, trimStyle,
	type Overlay, type Switch,
} from "../src/client/layers.ts";

/** The shipped package's own lists and style, so a change to any is caught here. */
const SHIPPED = JSON.parse(shippedLayout) as { overlays: Overlay[]; switches: Switch[] };
const OVERLAYS = SHIPPED.overlays;
const STYLE = JSON.parse(shippedStyle) as StyleSpecification;

describe("the table of switches", () => {
	// Which switches there are is the package's to say (SWITCHES in scripts/build_ios_map.py), so these read it rather than list it.
	it("is the package's, in its groups, with Details last", () => {
		const table = switchTable(SHIPPED);
		expect(table).toEqual(SHIPPED.switches);
		const grouped = groups(table);
		expect(grouped.map(({ name }) => name)).toEqual(["Terrain", "Plans", "Details"]);
		expect(grouped.flatMap(({ switches }) => switches)).toEqual(table);
	});
	it("puts this page's own switches in the same places for a package from before the table", () => {
		// Such a package had no phone-only switches, which this page's table leaves out.
		const before = OVERLAYS.filter((overlay) => SHIPPED.switches.some((item) => item.key === overlay.key));
		expect(switchTable({ overlays: before })).toEqual(SHIPPED.switches);
		expect(switchTable({}).map((item) => item.key)).toEqual(["tractor", "potential", "names", "distances"]);
	});
	it("leaves out a switch neither the style nor this page can draw", () => {
		const phoneOnly = { key: "compass", title: "Compass", group: "Details", on: true };
		expect(switchTable({ overlays: OVERLAYS, switches: [...SHIPPED.switches, phoneOnly] })).toEqual(SHIPPED.switches);
	});
	it("reads and changes either kind of switch", () => {
		const potential = SHIPPED.switches.find((item) => item.key === "potential")!;
		const water = SHIPPED.switches.find((item) => item.key === "water")!;
		expect([switchOn(DEFAULTS, potential), switchOn(DEFAULTS, water)]).toEqual([false, true]);
		const changed = flipped(flipped(DEFAULTS, potential, true), water, false);
		expect(changed).toMatchObject({ potential: true, overlays: { water: false } });
		expect(styleVisibility(changed, OVERLAYS)).toMatchObject({ potential: true, water: false });
	});
	it("keeps the Potential trails choice saved under its old key until the new one is saved", () => {
		expect(restored(null, true).potential).toBe(true);
		expect(restored({ names: false }, true)).toMatchObject({ names: false, potential: true });
		expect(restored({ potential: false }, true).potential).toBe(false);
		expect(restored(saved({ ...DEFAULTS, potential: true })).potential).toBe(true);
	});
});

describe("the map's layers", () => {
	it("starts as the package's switches say", () => {
		expect(styleVisibility(DEFAULTS, OVERLAYS)).toEqual({
			terrain: true, potential: false,
			...Object.fromEntries(OVERLAYS.flatMap((overlay) => overlay.layers.map((layer) => [layer, overlay.on]))),
		});
	});
	it("lets the scenery step back for a photo, a printed map, Tractor slopes or a wash, and come back after", () => {
		const scenery = (state: typeof DEFAULTS) => Object.entries(styleVisibility(state, OVERLAYS)).filter(([id]) => id.startsWith("scenery-")).map(([, on]) => on);
		const on = (key: string) => flipped(DEFAULTS, SHIPPED.switches.find((item) => item.key === key)!, true);
		expect(scenery(DEFAULTS).every(Boolean)).toBe(true);
		for (const state of [chooseBackground(DEFAULTS, "imagery"), chooseBackground(DEFAULTS, "topo"), on("tractor"), on("slope"), on("treetops"), on("forest")]) {
			expect(scenery(state).some(Boolean)).toBe(false);
		}
		expect(scenery(chooseBackground(chooseBackground(DEFAULTS, "imagery"), "terrain")).every(Boolean)).toBe(true);
		// The painted ground is the terrain image, so it stays.
		expect(styleVisibility(on("forest"), OVERLAYS).terrain).toBe(true);
	});
	it("takes contours away with the terrain and gives them back", () => {
		const aerial = chooseBackground(DEFAULTS, "imagery");
		expect(styleVisibility(aerial, OVERLAYS)).toMatchObject({ terrain: false, "contours-index": false });
		expect(styleVisibility(chooseBackground(aerial, "terrain"), OVERLAYS)).toMatchObject({ terrain: true, "contours-index": true });
	});
	it("still lets contours be turned on over another background", () => {
		const none = chooseBackground(DEFAULTS, "none");
		expect(styleVisibility({ ...none, overlays: { ...none.overlays, contours: true } }, OVERLAYS)["contours-detail"]).toBe(true);
	});
	it("lets a photo show through the fields", () => {
		expect(fieldOpacity(DEFAULTS)).toBe(1);
		expect(fieldOpacity(chooseBackground(DEFAULTS, "imagery"))).toBeLessThan(0.5);
	});
	it("keeps names and distances apart", () => {
		const state = { ...DEFAULTS, distances: false };
		expect(showsLabel(state, "distance")).toBe(false);
		expect(showsLabel(state, "meadow")).toBe(true);
		expect(showsLabel({ ...DEFAULTS, names: false }, "crossing")).toBe(false);
	});
	it("repairs a damaged saved choice", () => {
		expect(restored(null)).toEqual(DEFAULTS);
		expect(restored({ background: "lava", water: "yes", slope: true })).toEqual({ ...DEFAULTS, overlays: { slope: true } });
	});
	it("still reads a choice saved before the package listed its switches", () => {
		const before = { background: "none", names: true, distances: false, water: false, contours: true, walls: true, hillshade: true, slope: false, fallLine: true, tractor: false, tractorTrails: false };
		const state = restored(before);
		expect(state).toMatchObject({ background: "none", distances: false, overlays: { fallLine: true } });
		// What was saved holds; a switch the package added since starts as the package says.
		const choice = before as Record<string, unknown>;
		expect(OVERLAYS.filter((overlay) => isOn(state, overlay)).map((overlay) => overlay.key))
			.toEqual(OVERLAYS.filter((overlay) => (typeof choice[overlay.key] === "boolean" ? choice[overlay.key] : overlay.on)).map((overlay) => overlay.key));
		expect(restored(saved(state))).toEqual(state);
	});
	it("leaves a switched-off layer and its image out until it's wanted", () => {
		const trimmed = trimStyle(STYLE, OVERLAYS, DEFAULTS);
		const ids = trimmed.layers.map((layer) => layer.id);
		expect(ids).not.toContain("hillshade");
		expect(ids).not.toContain("slope");
		expect(ids).not.toContain("treetops");
		expect(Object.keys(trimmed.sources)).not.toContain("hillshade");
		expect(Object.keys(trimmed.sources)).not.toContain("treetops");
		// The phone's own canopy washes, which this page has no switch for, are never fetched.
		for (const phoneOnly of ["tree-height", "openings"]) {
			expect(ids).not.toContain(phoneOnly);
			expect(Object.keys(trimmed.sources)).not.toContain(phoneOnly);
		}
		expect(ids).toContain("water");
		expect(ids.length).toBe(STYLE.layers.length - 13);
		expect(Object.keys(trimmed.sources)).not.toContain("tractor_trails");
		// Potential trails start hidden too, but have their own switch and stay in the style.
		expect(ids).toContain("potential");
		const water = trimStyle(STYLE, OVERLAYS, { ...DEFAULTS, overlays: { water: false } });
		expect(water.layers.map((layer) => layer.id)).not.toContain("water");
		expect(Object.keys(water.sources)).not.toContain("water");
		expect(Object.keys(water.sources)).toContain("site");
	});
	it("draws the package's plans and stands in the colors the page keys them by", () => {
		for (const [theme, text] of [["light", shippedStyle], ["dark", shippedDark]] as const) {
			const layers = (JSON.parse(text) as StyleSpecification).layers as { id: string; paint?: Record<string, unknown> }[];
			const paint = (id: string, key: string) => layers.find((layer) => layer.id === id)?.paint?.[key];
			expect(paint("fall-line", "line-color")).toBe(FALL_COLORS[theme]);
			expect(paint("tractor-trails", "line-color")).toEqual(["match", ["get", "band"], ...BANDS.flatMap((band, i) => [i, band.color]), BANDS[0].color]);
			expect(paint("forest-fill", "fill-color")).toEqual(["match", ["get", "stand_cover"], ...Object.entries(COVERS).flat(), COVERS.house_lot]);
		}
	});
	it("keeps a source another layer still draws from", () => {
		const walls = trimStyle(STYLE, [{ key: "walls", title: "Walls", group: "Details", layers: ["site-walls"], on: false }], DEFAULTS);
		expect(Object.keys(walls.sources)).toContain("site");
	});
	// The phone app's sample draws no scenery, so this one needs a package that does.
	it.skipIf(!OVERLAYS.some((overlay) => overlay.key === "scenery"))("leaves out the painted ground and the scenery when the map opens without them", () => {
		const scenery = OVERLAYS.find((overlay) => overlay.key === "scenery")!.layers;
		const ids = (state: typeof DEFAULTS) => trimStyle(STYLE, OVERLAYS, state).layers.map((layer) => layer.id);
		const sources = (state: typeof DEFAULTS) => Object.keys(trimStyle(STYLE, OVERLAYS, state).sources);
		// On a plain visit both draw.
		expect(ids(DEFAULTS)).toEqual(expect.arrayContaining(["terrain", ...scenery]));
		// On the aerial photo neither does, and neither is downloaded; the fields under the scenery's grass still draw.
		const aerial = chooseBackground(DEFAULTS, "imagery");
		for (const id of ["terrain", ...scenery]) expect(ids(aerial)).not.toContain(id);
		expect(sources(aerial)).not.toContain("terrain");
		expect(sources(aerial)).not.toContain("scenery");
		expect(sources(aerial)).toContain("fields");
		// Under Tractor slopes or a wash, the ground stays and the scenery steps back.
		for (const state of [{ ...DEFAULTS, tractor: true }, flipped(DEFAULTS, OVERLAYS.find((overlay) => overlay.key === "slope")!, true)]) {
			expect(ids(state)).toContain("terrain");
			for (const id of scenery) expect(ids(state)).not.toContain(id);
		}
		// Whatever the trimmed style leaves out is exactly what Layers hides.
		for (const state of [DEFAULTS, aerial, { ...DEFAULTS, tractor: true }]) {
			const visible = styleVisibility(state, OVERLAYS);
			const hidden = Object.keys(visible).filter((id) => !visible[id] && id !== "potential");
			expect(ids(state).filter((id) => hidden.includes(id))).toEqual([]);
			expect(STYLE.layers.length - ids(state).length).toBe(hidden.filter((id) => STYLE.layers.some((layer) => layer.id === id)).length);
		}
	});
});
