import { describe, expect, it } from "vitest";
import sheets from "#sheets";
import script from "../../scripts/export_pdf.py?raw";
import { PRINT_LAYERS, sheetsFor, type SheetIndex } from "../src/client/print.ts";

const index = sheets as unknown as SheetIndex;
const part = (name: string) => index.pages.find((page) => page.part === name)!.page;

describe("stacking the PDF sheets", () => {
	it("draws everything but the repeated zone names when nothing is hidden", () => {
		const pages = sheetsFor(index, new Set());
		expect(pages).toContain(part("trails"));
		expect(pages).not.toContain(part("zone-names-extra-meadows"));
		expect(pages.slice(-2)).toEqual([index.key.first, index.notes.first]);
	});
	it("always keeps the title and trails", () => {
		const pages = sheetsFor(index, new Set(PRINT_LAYERS));
		expect(pages).toEqual([part("title"), part("trails")]);
	});
	it("takes a meadow's name with its area", () => {
		const pages = sheetsFor(index, new Set(["meadows"]));
		expect(pages).not.toContain(part("meadows-area"));
		expect(pages).not.toContain(part("labels-meadows"));
		expect(pages).toContain(part("labels-fields"));
	});
	it("prints a zone's own name once the place named the same is gone", () => {
		expect(sheetsFor(index, new Set(["names"]))).toContain(part("zone-names-extra-meadows"));
		expect(sheetsFor(index, new Set(["fields"]))).toContain(part("zone-names-extra-fields"));
		expect(sheetsFor(index, new Set(["fields"]))).not.toContain(part("zone-names-extra-meadows"));
	});
	it("picks the key and notes that describe what's left", () => {
		const hidden = new Set(["water", "zones", "distances"]);
		const pages = sheetsFor(index, hidden);
		expect(pages).toContain(index.key.first + 2 ** index.key.layers.indexOf("water") + 2 ** index.key.layers.indexOf("zones"));
		expect(pages).toContain(index.notes.first + 2 ** index.notes.layers.indexOf("distances"));
	});
	it("offers every layer the exporter can leave out", () => {
		const layers = /^LAYERS=\(([^)]*)\)/m.exec(script)![1].match(/\w+/g);
		expect([...PRINT_LAYERS].sort()).toEqual([...layers!].sort());
	});
});
