import { describe, expect, it } from "vitest";
import { MAP_FORMAT, mapManifest } from "../src/map-manifest.ts";

const text = (value: string) => new TextEncoder().encode(value);

describe("map manifest", () => {
	it("lists each file with its hash and size, and the revision", async () => {
		const manifest = await mapManifest({ "revision.txt": text("v0033\n"), "native/a.json": text("abc") });
		expect(manifest.revision).toBe("v0033");
		expect(manifest.format).toBe(MAP_FORMAT);
		expect(Object.keys(manifest.files)).toEqual(["native/a.json", "revision.txt"]);
		expect(manifest.files["native/a.json"]).toEqual({
			// The published SHA-256 of "abc" (FIPS 180-2), in four parts.
			sha256: ["ba7816bf8f01cfea", "414140de5dae2223", "b00361a396177a9c", "b410ff61f20015ad"].join(""),
			size: 3,
		});
	});

	it("refuses a package with no revision", async () => {
		await expect(mapManifest({ "native/a.json": text("abc") })).rejects.toThrow("revision");
	});
});
