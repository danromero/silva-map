import { describe, expect, it } from "vitest";
import { chainOrder, joinLines, joinsEndToEnd } from "../src/client/trail-chain.ts";

const A = [0, 0], B = [1, 0], C = [2, 0], D = [3, 0], E = [1, 1];
const MIDDLE = [0.5, 0];

describe("trails that can be combined", () => {
	it("accepts two trails sharing an end, whichever way they're drawn", () => {
		expect(joinsEndToEnd([[A, B], [B, C]])).toBe(true);
		expect(joinsEndToEnd([[A, B], [C, B]])).toBe(true);
		expect(joinsEndToEnd([[B, A], [B, C]])).toBe(true);
	});
	it("accepts a chain picked out of order", () => {
		expect(joinsEndToEnd([[C, D], [A, B], [B, C]])).toBe(true);
	});
	it("accepts a closed loop", () => {
		expect(joinsEndToEnd([[A, B], [B, C], [C, A]])).toBe(true);
	});
	it("refuses trails that don't touch", () => {
		expect(joinsEndToEnd([[A, B], [C, D]])).toBe(false);
	});
	it("refuses a trail that ends part way along another", () => {
		expect(joinsEndToEnd([[A, MIDDLE, B], [MIDDLE, E]])).toBe(false);
	});
	it("refuses a Y, where three trails meet at one point", () => {
		expect(joinsEndToEnd([[A, B], [C, B], [E, B]])).toBe(false);
	});
	it("accepts ends that differ only in the last digits, as the Mac does", () => {
		// Two trails' ends one step of a double apart, which look joined but aren't equal.
		const near = [-92.142418, 36.754301], other = [-92.142418, 36.754301000000005];
		expect(joinsEndToEnd([[A, near], [other, B]])).toBe(true);
		expect(joinLines([[A, near], [other, B]])).toEqual([A, near, B]);
	});
	it("still refuses ends a millimeter apart", () => {
		const end = [-92.136913, 36.756405], apart = [-92.136913, 36.75640501];
		expect(joinsEndToEnd([[A, end], [apart, B]])).toBe(false);
	});
});

describe("putting trails in order and joining them, as the Mac does", () => {
	it("orders a chain picked out of order from the first trail's start", () => {
		expect(chainOrder([[C, D], [A, B], [B, C]])).toEqual([0, 2, 1]);
	});
	it("says when trails don't make one line", () => {
		expect(chainOrder([[A, B], [C, D]])).toBeNull();
	});
	it("flips each piece to meet the last, keeping the shared point once", () => {
		expect(joinLines([[A, B], [B, C]])).toEqual([A, B, C]);
		expect(joinLines([[B, A], [B, C]])).toEqual([A, B, C]);
		expect(joinLines([[A, B], [C, B]])).toEqual([A, B, C]);
		expect(joinLines([[D, C], [C, B], [A, B]])).toEqual([D, C, B, A]);
	});
	it("refuses pieces that don't meet", () => {
		expect(() => joinLines([[A, B], [C, D]])).toThrow();
	});
});
