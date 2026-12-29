import { describe, expect, it } from "vitest";
import { Camera } from "../src/client/painter/render.ts";
import { Land } from "../src/client/painter/land.ts";
import { defaults, opening, overlays, presetOf, presets, sunlight, type View } from "../src/client/painter/style.ts";

// A ten-metre east-facing drop in a local coordinate frame. The DOM canvas that
// builds masks belongs to the browser check, so exercise the numeric passes alone.
function fixture() {
	const land = Object.assign(Object.create(Land.prototype) as Land, {
		info: { rows: 3, cols: 3, north: 1, south: 0, west: 0, east: 1 },
		dx: 10,
		dy: 10,
		width: 30,
		height: 30,
		mask: new Uint8ClampedArray(144),
		z: Float32Array.of(20, 15, 10, 20, 15, 10, 20, 15, 10),
		vegetation: new Float32Array(9),
		light: new Float32Array(9),
		slope: new Float32Array(9),
		color: new Float32Array(27),
	});
	const view: View = { center: [0.5, 1 - 15 / 111320], span: 100, width: 1000, height: 600, show: [], style: { ...defaults } };
	return { land, view };
}

describe("A picture's style", () => {
	it("has a preset's name until something in it changes, and again once it's put back", () => {
		for (const name of Object.keys(presets)) expect(presetOf({ ...defaults, ...presets[name] })).toBe(name);
		const style = { ...defaults, season: "winter" as const };
		expect(presetOf(style)).toBeUndefined();
		expect(presetOf({ ...style, season: defaults.season })).toBe("Classic Panoramic");
		expect(presetOf({ ...defaults, quality: 0.5 })).toBe("Classic Panoramic");
	});
	it("opens with trails and names showing", () => {
		expect(defaults.trails).toBe("enhanced");
		for (const name of opening) expect(overlays).toContain(name);
	});
});

describe("Painterly geography", () => {
	it("keeps a plan view at true scale for any exaggeration", () => {
		const { land, view } = fixture();
		view.style.elevation = 90;
		view.style.exaggeration = 2;
		const camera = new Camera(land, view);
		expect(camera.project(25, 15)[0]).toBeCloseTo(600);
		expect(camera.project(25, 15)[1]).toBeCloseTo(300);
	});
	it("lifts only the drawing and leaves the DEM and slope readout intact", () => {
		const { land, view } = fixture();
		const before = land.z.slice();
		land.shade(view.style);
		const slope = land.slope.slice();
		expect(slope[4]).toBeCloseTo(0.5);
		const low = new Camera(land, view).project(5, 15);
		view.style.exaggeration = 2;
		view.style.detail = 0;
		land.shade(view.style);
		expect(new Camera(land, view).project(5, 15)[1]).toBeLessThan(low[1]);
		expect(land.z).toEqual(before);
		expect(land.slope).toEqual(slope);
	});
	it("rotates only illustrative sunlight with the view", () => {
		const { view } = fixture();
		view.style.sun = 0;
		view.style.bearing = 90;
		expect(sunlight(view.style)[0]).toBeCloseTo(0);
		view.style.relative = true;
		expect(sunlight(view.style)[0]).toBeCloseTo(1);
	});
});
