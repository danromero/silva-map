/**
 * The map package's format. Raise it when a change to what scripts/build_ios_map.py writes would break phones built before
 * the change: those phones keep the map they have until the app is updated, instead of replacing it with one they can't read.
 * The phone app's MapStore.swift `readableFormat` is the newest a build reads, and scripts/test_ios_map_style.py keeps the two equal.
 */
export const MAP_FORMAT = 1;

/** What a phone downloads after connecting, with the hash it checks each file against. Written at build time. */
export interface MapManifest {
	revision: string;
	format: number;
	files: Record<string, { sha256: string; size: number }>;
}

export async function mapManifest(files: Record<string, Uint8Array>): Promise<MapManifest> {
	const revision = files["revision.txt"];
	if (!revision) throw new Error("The map package has no revision.txt.");
	const entries = await Promise.all(Object.entries(files).sort(([a], [b]) => a.localeCompare(b)).map(async ([path, bytes]) => {
		const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
		const sha256 = [...digest].map((byte) => byte.toString(16).padStart(2, "0")).join("");
		return [path, { sha256, size: bytes.length }] as const;
	}));
	return { revision: new TextDecoder().decode(revision).trim(), format: MAP_FORMAT, files: Object.fromEntries(entries) };
}
