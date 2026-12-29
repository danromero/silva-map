import { describe, expect, it } from "vitest";
import type { MapEdit } from "../src/client/api.ts";
import { editNotice, isLater, previewed, timeLeft } from "../src/client/edits.ts";
import { featureOfLabel } from "../src/client/label-edit.ts";

const NOW = 1_000_000_000;
/** The bar's text with its non-breaking spaces read as spaces. */
const plain = (text?: string) => text?.replaceAll("\u00a0", " ");
const edit = (fields: Partial<MapEdit>): MapEdit => ({ id: "a", kind: "remove", status: "queued", detail: null, revision: null, created_at: NOW - 1000, updated_at: NOW - 1000, ...fields });

describe("what the edit bar says", () => {
	it("says nothing with nothing queued", () => {
		expect(editNotice([], "v0038", NOW)).toBeNull();
	});
	it("counts what's publishing", () => {
		expect(plain(editNotice([edit({}), edit({ id: "b", status: "applying" })], "v0038", NOW)?.text)).toBe("Publishing 2 edits… About 4 min left.");
	});
	it("names the stage the Mac is on", () => {
		expect(plain(editNotice([edit({ status: "applying", detail: "building the map" })], "v0038", NOW)?.text)).toBe("Publishing 1 edit: building the map… About 4 min left.");
		expect(plain(editNotice([edit({}), edit({ id: "b", status: "applying", detail: "deploying" })], "v0038", NOW)?.text)).toBe("Publishing 2 edits: deploying… About 4 min left.");
	});
	it("counts down from the usual four minutes, from the oldest edit waiting", () => {
		const at = (minutes: number) => plain(editNotice([edit({ created_at: NOW - minutes * 60_000 }), edit({ id: "b" })], "v0038", NOW)?.text);
		expect([at(1.5), at(3.1), at(4), at(9)]).toEqual([
			"Publishing 2 edits… About 3 min left.", "Publishing 2 edits… About 1 min left.", "Publishing 2 edits… Almost done.", "Publishing 2 edits… Almost done.",
		]);
		expect(at(11)).toBe("Still waiting to publish 2 edits.");
		expect(timeLeft(0)).toBe("About\u00a04\u00a0min\u00a0left.");
	});
	it("says so when the Mac has gone quiet", () => {
		expect(editNotice([edit({ created_at: NOW - 11 * 60_000 })], "v0038", NOW)?.text).toBe("Still waiting to publish 1 edit.");
	});
	it("puts a failure first, with its reason", () => {
		const notice = editNotice([edit({}), edit({ id: "b", status: "failed", detail: "Only trails on the current map can be combined." })], "v0038", NOW);
		expect(notice).toMatchObject({ text: "Couldn’t publish: Only trails on the current map can be combined.", actions: ["retry", "dismiss"] });
	});
	it("offers a reload once a newer map is live", () => {
		expect(editNotice([edit({ status: "published", revision: "v0039" })], "v0038", NOW)).toMatchObject({ text: "Map updated to v0039.", actions: ["reload", "undo"] });
	});
	it("offers undo after the reload", () => {
		expect(editNotice([edit({ status: "published", revision: "v0039" })], "v0039", NOW)?.actions).toEqual(["undo", "dismiss"]);
	});
	it("doesn't offer to undo an undo", () => {
		expect(editNotice([edit({ kind: "undo", status: "published", revision: "v0038" })], "v0038", NOW)?.actions).toEqual(["dismiss"]);
	});
	it("says it's loading a newly published map instead of offering a reload", () => {
		expect(editNotice([edit({ status: "published", revision: "v0039" })], "v0038", NOW, "v0039")).toMatchObject({ text: "Loading v0039…", actions: [] });
	});
	it("still puts a failure or a waiting edit before loading", () => {
		expect(plain(editNotice([edit({}), edit({ id: "b", status: "published", revision: "v0039" })], "v0038", NOW, "v0039")?.text)).toBe("Publishing 1 edit… About 4 min left.");
	});
	it("reports the most recently published", () => {
		const older = edit({ id: "a", status: "published", revision: "v0039", updated_at: NOW - 500 });
		const newer = edit({ id: "b", status: "published", revision: "v0040", updated_at: NOW - 100 });
		expect(editNotice([older, newer], "v0038", NOW)?.text).toBe("Map updated to v0040.");
	});
	it("reports the latest map, whichever edit was marked last", () => {
		const later = edit({ id: "a", status: "published", revision: "v0050", updated_at: NOW - 500 });
		const markedLast = edit({ id: "b", status: "published", revision: "v0049", updated_at: NOW - 100 });
		expect(editNotice([later, markedLast], "v0048", NOW)?.text).toBe("Map updated to v0050.");
		expect(editNotice([later, markedLast], "v0050", NOW)?.text).toBe("Published v0050.");
	});
	it("says nothing about an edit published before the map showing, once the later one is put away", () => {
		// November 11: OK on "Published v0050." left v0049's edit as the newest still marked published.
		const dismissed = edit({ id: "a", kind: "cut", status: "dismissed", revision: "v0050", updated_at: NOW - 100 });
		const earlier = edit({ id: "b", kind: "cut", status: "published", revision: "v0049", updated_at: NOW - 500 });
		expect(editNotice([dismissed, earlier], "v0050", NOW)).toBeNull();
	});
	it("orders revisions by number", () => {
		expect([isLater("v0050", "v0049"), isLater("v0049", "v0050"), isLater("v0100", "v0099"), isLater("v0050", "v0050")]).toEqual([true, false, true, false]);
		expect(isLater("draft", "v0050")).toBe(true);
	});
});

describe("which edits the page draws early", () => {
	it("draws those waiting and those published but not loaded here yet", () => {
		const edits = [edit({ id: "q" }), edit({ id: "a", status: "applying" }), edit({ id: "p", status: "published", revision: "v0039" }),
			edit({ id: "old", status: "published", revision: "v0038" }), edit({ id: "f", status: "failed" })];
		expect(previewed(edits, new Set(["p"])).map((e) => e.id)).toEqual(["q", "a", "p"]);
	});
});

describe("label IDs", () => {
	it("finds the trail behind a distance label", () => {
		expect(featureOfLabel("distance:network-0123")).toBe("network-0123");
		expect(featureOfLabel("0a1b2c3d")).toBe("0a1b2c3d");
	});
});
