import { describe, expect, it } from "vitest";
import layout from "#package/layout.json";
import { createLabelPlanner, hits, rectAt, segmentsNear, unit, type LabelLayout } from "../src/client/labels.ts";
import fixture from "./label-placement/sample.json";
import { placementTests } from "./labels-suite.ts";

const typed = layout as unknown as LabelLayout & { fit: number[] };
const measure = (text: string, size: number) => ({ width: Math.ceil(text.length * size * 0.56) + 8, height: Math.ceil(size * 1.2) + 2 });

/** The view the hosted map opens on: the trail network fitted with 40 px of padding. */
function opening(width: number, height: number) {
	const [west, south, east, north] = typed.fit;
	const a = unit([west, north]), b = unit([east, south]);
	const zoom = Math.log2(Math.min((width - 80) / ((b.x - a.x) * 512), (height - 80) / ((b.y - a.y) * 512)));
	return { zoom, center: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } };
}

function view(zoom: number, center: { x: number; y: number }, width: number, height: number) {
	const world = 512 * 2 ** zoom;
	const left = center.x * world - width / 2, top = center.y * world - height / 2;
	return { world, visible: { x0: left + 4, y0: top + 4, x1: left + width - 4, y1: top + height - 4 } };
}

placementTests("the sample map", fixture);

describe("label placement", () => {
	for (const [width, height] of [[390, 844], [1280, 800]]) {
		it(`opens without names and places them clear of trails once closer, at ${width}×${height}`, () => {
			const planner = createLabelPlanner(typed, measure);
			const start = opening(width, height);
			const first = view(start.zoom, start.center, width, height);
			expect(planner.plan(start.zoom, start.zoom, first.world, first.visible)).toEqual([]);

			let shown = 0, distances = 0, inView = 0;
			for (let zoom = start.zoom + 0.35; zoom <= 18.5; zoom += 0.25) {
				const { world, visible } = view(zoom, start.center, width, height);
				const project = (c: number[]) => { const u = unit(c); return { x: u.x * world, y: u.y * world }; };
				const trails = typed.trails.map((line) => line.map(project));
				const places = new Map([...typed.places, ...typed.distances.map((d) => ({ ...d, name: d.text }))].map((p) => [p.id, p]));
				const boxes = planner.plan(zoom, start.zoom, world, visible).map((placement) => {
					const place = places.get(placement.id)!;
					const anchor = project(place.anchor);
					const box = rectAt({ x: anchor.x + placement.offset.x, y: anchor.y + placement.offset.y }, measure(place.name, typed.labelStyle.size));
					expect(hits(box, segmentsNear(trails, box)), `${place.name} on a trail at zoom ${zoom.toFixed(2)}`).toBe(false);
					expect(box.x0 >= visible.x0 && box.x1 <= visible.x1 && box.y0 >= visible.y0 && box.y1 <= visible.y1, `${place.name} off screen`).toBe(true);
					// A name with a leader is never more than the allowed gap from its feature.
					const gap = Math.hypot(Math.max(box.x0 - anchor.x, 0, anchor.x - box.x1), Math.max(box.y0 - anchor.y, 0, anchor.y - box.y1));
					if (placement.leaderEnd) expect(gap).toBeLessThanOrEqual(typed.labelStyle.max_gap + 0.01);
					return box;
				});
				for (const [i, a] of boxes.entries()) {
					for (const b of boxes.slice(i + 1)) expect(a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0, "two names overlap").toBe(false);
				}
				shown += boxes.length;
				const placed = planner.plan(zoom, start.zoom, world, visible).filter((p) => p.id.startsWith("distance:")).length;
				if (zoom < typed.distanceZoom) expect(placed).toBe(0);
				else {
					distances += placed;
					inView += typed.distances.filter((d) => { const a = project(d.anchor); return a.x >= visible.x0 && a.x < visible.x1 && a.y >= visible.y0 && a.y < visible.y1; }).length;
				}
			}
			expect(shown).toBeGreaterThan(0);
			if (inView) expect(distances, "distances from their zoom").toBeGreaterThan(0);
		});
	}
});
