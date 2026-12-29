import { describe, expect, it } from "vitest";
import { seasonOn, styleFile, type SeasonStart } from "../src/client/scenery.ts";

/** As a package's layout.json lists them. */
const SEASONS: SeasonStart[] = [
	{ from: "04-01", season: "spring" }, { from: "05-21", season: "summer" }, { from: "09-21", season: "autumn" }, { from: "10-26", season: "late-fall" }, { from: "12-01", season: "winter" },
];
const on = (month: number, day: number) => seasonOn(new Date(2026, month - 1, day), SEASONS);

describe("the scenery's seasons", () => {
	it("follow the package's calendar, wrapping around the new year", () => {
		expect([on(1, 15), on(3, 31), on(4, 1), on(5, 20), on(5, 21), on(9, 20), on(9, 21), on(10, 25), on(10, 26), on(11, 30), on(12, 1), on(12, 31)])
			.toEqual(["winter", "winter", "spring", "spring", "summer", "summer", "autumn", "autumn", "late-fall", "late-fall", "winter", "winter"]);
	});
	it("pick that season's style, or the one style of a package without seasons", () => {
		expect(styleFile("dark", new Date(2026, 9, 10), SEASONS)).toBe("native/style-dark-autumn.json");
		expect(styleFile("light", new Date(2026, 9, 10), undefined)).toBe("native/style-light.json");
	});
});
