import { describe, expect, it } from "vitest";
import { createLabelPlanner, type LabelLayout } from "../src/client/labels.ts";

// ios/SilvaTests/LayoutTests.swift checks the phone's planner against these same fixtures, and build-label-fixture.ts
// rebuilds them. A thousandth of a pixel only absorbs rounding: names sit on a 4 px grid, so a different rule can't hide in it.
interface Fixture {
	boxes: unknown;
	layout: unknown;
	cases: { name: string; steps: { zoom: number; overviewZoom: number; worldSize: number; visible: number[]; controls: number[][]; expected: { id: string; offset: number[]; leaderEnd: number[] | null }[] }[] }[];
}

export const placementTests = (map: string, fixture: Fixture) => describe(`label placement shared with the phone, on ${map}`, () => {
	const boxes = fixture.boxes as Record<string, number[]>;
	const rect = ([x, y, width, height]: number[]) => ({ x0: x, y0: y, x1: x + width, y1: y + height });
	const close = (actual: { x: number; y: number }, expected: number[]) => Math.abs(actual.x - expected[0]) <= 0.001 && Math.abs(actual.y - expected[1]) <= 0.001;
	for (const test of fixture.cases) {
		it(test.name, () => {
			const planner = createLabelPlanner(fixture.layout as unknown as LabelLayout, (text) => ({ width: boxes[text][0], height: boxes[text][1] }));
			test.steps.forEach((step, index) => {
				const plan = planner.plan(step.zoom, step.overviewZoom, step.worldSize, rect(step.visible), step.controls.map(rect));
				const where = `step ${index} at zoom ${step.zoom}`;
				expect(plan.map((p) => p.id), where).toEqual(step.expected.map((p) => p.id));
				plan.forEach((placement, i) => {
					const expected = step.expected[i];
					expect(close(placement.offset, expected.offset), `${where}: ${placement.id} at ${JSON.stringify(placement.offset)}, expected ${expected.offset}`).toBe(true);
					expect(placement.leaderEnd === null, `${where}: ${placement.id} leader`).toBe(expected.leaderEnd === null);
					if (placement.leaderEnd && expected.leaderEnd) expect(close(placement.leaderEnd, expected.leaderEnd), `${where}: ${placement.id} leader end`).toBe(true);
				});
			});
		});
	}
});
