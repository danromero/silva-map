import { beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { NOTE_LIMIT } from "../src/notes.ts";
import { OWNER, resetDatabase, testEnv } from "./setup.ts";

const ORIGIN = "https://map.example.com";
const FEATURE = "network-0123456789abcdef";
const OTHER = "robin@example.com";
let env: ReturnType<typeof testEnv>;
let actor = OWNER;

async function call(path: string, init: RequestInit = {}) {
	return handle(new Request(ORIGIN + path, init), env, { email: actor, person: true });
}

async function put(text: unknown, base_version: unknown, feature = FEATURE) {
	const body = JSON.stringify({ text, base_version });
	return call(`/api/notes/${feature}`, { method: "PUT", body, headers: { "content-type": "application/json", "content-length": String(body.length) } });
}

async function list() {
	return (await (await call("/api/notes")).json<{ notes: { feature_id: string; text: string; version: number }[] }>()).notes;
}

beforeEach(async () => {
	await resetDatabase();
	env = testEnv();
	actor = OWNER;
});

describe("notes", () => {
	it("saves a note and lists it", async () => {
		const response = await put("Blowdown at the far end", 0);
		expect(response.status).toBe(200);
		expect(await list()).toMatchObject([{ feature_id: FEATURE, text: "Blowdown at the far end", version: 1 }]);
	});
	it("takes the next version on an edit", async () => {
		await put("One", 0);
		await put("Two", 1);
		expect(await list()).toMatchObject([{ text: "Two", version: 2 }]);
	});
	it("gives a stale save the current note instead", async () => {
		await put("One", 0);
		await put("Two", 1);
		const stale = await put("From the other window", 1);
		expect(stale.status).toBe(409);
		expect((await stale.json<{ note: { text: string; version: number } }>()).note).toMatchObject({ text: "Two", version: 2 });
		expect(await list()).toMatchObject([{ text: "Two" }]);
	});
	it("treats a second first save as stale", async () => {
		await put("One", 0);
		expect((await put("Also first", 0)).status).toBe(409);
	});
	it("keeps a cleared note's place in line", async () => {
		await put("One", 0);
		await put("", 1);
		expect(await list()).toMatchObject([{ text: "", version: 2 }]);
		expect((await put("Back again", 2)).status).toBe(200);
	});
	it("keeps each person's notes private", async () => {
		await put("Mine", 0);
		actor = OTHER;
		expect(await list()).toEqual([]);
		expect((await put("Theirs", 0)).status).toBe(200);
		actor = OWNER;
		expect(await list()).toMatchObject([{ text: "Mine" }]);
	});
	it("takes a place's ID as well as a trail's", async () => {
		expect((await put("Gate", 0, "00000000-0000-4000-8000-abcdef000002")).status).toBe(200);
	});
	it("refuses a bad ID, length or version", async () => {
		expect((await put("x", 0, "bad%20id")).status).toBe(400);
		expect((await put("x", 0, "bad%E0%A4%A")).status).toBe(400); // Not even percent-encoding.
		expect((await put("x".repeat(NOTE_LIMIT + 1), 0)).status).toBe(400);
		expect((await put("x", -1)).status).toBe(400);
		expect((await put(5, 0)).status).toBe(400);
	});
});
