// The hosted side of the shared cases in cloud/test/shared/, which the publisher, the hosted map checks' stand-in and the phone
// run too (scripts/test_shared_rules.py, ios/SilvaTests/SharedRulesTests.swift), so rules kept in step by hand can't drift.
import { beforeEach, describe, expect, it } from "vitest";
import shapes from "./shared/request-shapes.json";
import taskRules from "./shared/task-rules.json";
import slopes from "./shared/tractor-slope.json";
import trailEdits from "./shared/trail-edits.json";
import { chainOrder, joinPieces } from "../src/client/trail-chain.ts";
import { cutLine, numberedNames, type LngLat } from "../src/client/trail-cut.ts";
import { checkSlope, compass, slopeText, type SlopeGrid, type SlopeInfo } from "../src/client/tractor-slope.ts";
import { handle } from "../src/index.ts";
import { resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
let env: ReturnType<typeof testEnv>;

describe("combine, cut and chain, as the page previews them", () => {
	const lines = new Map(trailEdits.trails.map((t) => [t.id, t.coordinates as LngLat[]]));

	for (const c of trailEdits.combine.filter((c) => "chain" in c)) {
		it(`chains ${c.name}`, () => {
			const chosen = c.ids.map((id) => lines.get(id)!);
			const order = chainOrder(chosen);
			expect(order === null ? null : order.map((i) => c.ids[i])).toEqual(c.chain);
			if (order && "vertices" in c) expect(joinPieces(order.map((i) => chosen[i])).line).toHaveLength(c.vertices!);
		});
	}

	for (const c of trailEdits.cut.filter((c) => c.preview)) {
		it(`previews a cut ${c.name}`, () => {
			const preview = cutLine(lines.get(c.id)!, c.cuts as LngLat[]);
			if ("refused" in c) return expect(preview).toBeNull();
			expect(preview!.lengths).toHaveLength(c.pieces!.length);
			preview!.lengths.forEach((length, i) => expect(Math.abs(length - c.pieces![i].length_m)).toBeLessThanOrEqual(0.5));
		});
	}

	it("numbers new pieces' names", () => {
		for (const c of trailEdits.numbered_names) expect(numberedNames(c.name, c.count, new Set(c.taken)), c.name).toEqual(c.names);
	});
});

describe("tractor slopes, as the hosted map checks them", () => {
	const { grid: g } = slopes;
	const info: SlopeInfo = { west: g.west, south: g.south, east: g.east, north: g.north, rows: g.rows, cols: g.cols, cell_m: g.cell_m, scale: g.scale, none: g.none, tiers: g.tiers };
	const cells = new Uint8Array(g.rows * g.cols * 2);
	for (let i = 0; i < g.rows * g.cols; i++) cells.set(g.fill, i * 2);
	for (const [row, col, slope, bearing] of g.cells) cells.set([slope, bearing], (row * g.cols + col) * 2);
	const grid: SlopeGrid = { info, cells };

	for (const c of slopes.checks) {
		it(c.name, () => {
			const [row, col] = c.at;
			const check = checkSlope(grid, g.west + (col / g.cols) * (g.east - g.west), g.north - (row / g.rows) * (g.north - g.south), c.radius);
			if (c.check === null) expect(check).toBeNull();
			else {
				const want = c.check as { slope?: number; downhill?: number; tier?: number; steepest?: { slope: number; distance: number; compass?: string } };
				expect(check).not.toBeNull();
				if (want.slope !== undefined) expect(check!.slope).toBe(want.slope);
				if (want.downhill !== undefined) expect(check!.downhill).toBeCloseTo(want.downhill, 9);
				if (want.tier !== undefined) expect(check!.tier).toBe(want.tier);
				if (want.steepest) {
					expect(check!.steepest.slope).toBe(want.steepest.slope);
					expect(Math.abs(check!.steepest.distance - want.steepest.distance)).toBeLessThanOrEqual(0.5);
					if (want.steepest.compass) expect(compass(check!.steepest.bearing)).toBe(want.steepest.compass);
				}
			}
			if ("text" in c) expect(slopeText(check, info)).toMatchObject(c.text!);
		});
	}
});

async function post(who: string, path: string, changes: unknown[]) {
	const body = JSON.stringify({ changes });
	const length = String(new TextEncoder().encode(body).length);
	return handle(new Request(ORIGIN + path, { method: "POST", body, headers: { "content-type": "application/json", "content-length": length, origin: ORIGIN } }), env, { email: who, person: false });
}

type Pulled = { tasks: Record<string, unknown>[]; completions: Record<string, unknown>[] };
const pull = async (who: string) => (await handle(new Request(`${ORIGIN}/api/tasks?since=0`), env, { email: who, person: false })).json<Pulled>();
const assigner = Object.entries(taskRules.people).find(([, role]) => role === "assigner")![0];

describe("task rules, as the Worker keeps them", () => {
	beforeEach(async () => {
		await resetDatabase();
		env = testEnv();
		for (const [email, role] of Object.entries(taskRules.people)) {
			await env.DB.prepare("INSERT INTO allowed_emails (email, added_at, role) VALUES (?, 0, ?)").bind(email, role).run();
		}
	});

	for (const scenario of taskRules.scenarios) {
		it(scenario.name, async () => {
			for (const [n, step] of scenario.steps.entries()) {
				const where = `step ${n + 1}, from ${step.as}`;
				const response = await post(step.as, "/api/tasks", step.changes);
				if ("http" in step) {
					expect(response.status, where).toBe(step.http);
					continue;
				}
				expect(response.status, where).toBe(200);
				expect((await response.json<{ results: { status: string }[] }>()).results.map((r) => r.status), where).toEqual(step.statuses);
				if (!("tasks" in step) && !("completions" in step)) continue;
				const seen = await pull(assigner);
				for (const [id, want] of Object.entries((step as { tasks?: Record<string, object> }).tasks ?? {})) {
					expect(seen.tasks.find((t) => t.id === id), `${where}: task ${id}`).toMatchObject(want);
				}
				for (const [id, want] of Object.entries((step as { completions?: Record<string, object> }).completions ?? {})) {
					expect(seen.completions.find((d) => d.id === id), `${where}: check-off ${id}`).toMatchObject(want);
				}
			}
			for (const [who, want] of Object.entries((scenario as { views?: Record<string, object> }).views ?? {})) {
				const seen = await pull(who);
				const ids = (rows: Record<string, unknown>[]) => rows.map((r) => r.id as string).sort();
				expect({ tasks: ids(seen.tasks.filter((t) => !t.gone)), gone: ids(seen.tasks.filter((t) => t.gone)), completions: ids(seen.completions) }, who).toEqual(want);
			}
		});
	}
});

describe("what the phone sends, as the Worker takes it", () => {
	beforeEach(async () => {
		await resetDatabase();
		env = testEnv();
		await env.DB.prepare("INSERT INTO allowed_emails (email, added_at, role) VALUES (?, 0, 'assigner')").bind(assigner).run();
	});

	for (const [kind, path] of [["tasks", "/api/tasks"], ["waypoints", "/api/sync"], ["hikes", "/api/hikes"]] as const) {
		for (const c of shapes[kind]) {
			it(`${kind}: ${c.name}`, async () => {
				const response = await post(assigner, path, [c.wire]);
				expect(response.status, await response.clone().text()).toBe(c.valid ? 200 : 400);
			});
		}
	}
});
