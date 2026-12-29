/**
 * Map files are addressed by their content. The manifest, always asked for fresh, names the revision served and each file's
 * hash, and every other map file's address carries its hash, which the Worker checks against its own manifest before letting
 * the browser keep the file for good (src/index.ts). So a file is downloaded once, and kept across publishes that don't
 * change it, such as the painted grounds when only a trail moves. Until December 1, 2026 addresses carried the revision and
 * files were kept an hour, so a deploy that changed a file without a new revision showed the old one for that hour.
 */

interface Manifest {
	revision: string;
	files: Record<string, { sha256: string }>;
}

/** Enough of a file's hash to name it: 64 bits. */
const HASH_LENGTH = 16;

let revision = "";
/** Each revision's files by path, with the start of their hashes, from the newest manifest read for it. */
const hashes = new Map<string, Map<string, string>>();

/**
 * The manifest the Worker wrote into the page (src/index.ts), read once, so the first map files are asked for without a
 * round trip. Later calls ask the Worker, since the page may be older than what's served.
 */
function manifestInPage(): Manifest | null {
	const node = document.getElementById("map-manifest");
	if (!node) return null;
	node.remove();
	try {
		return JSON.parse(node.textContent ?? "") as Manifest;
	} catch {
		return null;
	}
}

/** The revision served now, from the manifest, which also gives each of its files' addresses. */
export async function servedRevision(): Promise<string> {
	let manifest = manifestInPage();
	if (!manifest) {
		const response = await fetch("/map/manifest.json", { cache: "no-store" });
		if (!response.ok) throw new Error(`manifest.json: ${response.status}`);
		manifest = (await response.json()) as Manifest;
	}
	hashes.set(manifest.revision, new Map(Object.entries(manifest.files).map(([file, { sha256 }]) => [file, sha256.slice(0, HASH_LENGTH)])));
	return manifest.revision;
}

export function useRevision(value: string): void {
	revision = value;
}

/**
 * A map file's address for the revision this page shows, or the one given, such as `native/trails.geojson`. A file the
 * manifest doesn't list falls back to the revision, which the Worker lets the browser keep only after checking with it.
 */
export function mapUrl(file: string, of = revision): string {
	const hash = hashes.get(of)?.get(file);
	return hash ? `/map/${file}?h=${hash}` : `/map/${file}?v=${encodeURIComponent(of)}`;
}

export async function mapJson<T>(file: string, of = revision): Promise<T> {
	const response = await fetch(mapUrl(file, of));
	if (!response.ok) throw new Error(`${file}: ${response.status}`);
	return response.json() as Promise<T>;
}

/**
 * A file one layer draws, fetched the first time it's wanted and then kept. It gives null, or the copy it already had, when
 * the fetch fails, as for a revision from before the layer, and tries again the next time it's asked. With `follow`, a
 * published map swapped in fetches its own copy; without, the page keeps the copy it first loaded, for files map edits
 * don't change. The fall line, the tractor study and the forest stands each had a loader of their own until November 11.
 */
export function layerFile<T>(file: string, { follow = false } = {}): () => Promise<T | null> {
	let data: T | null = null, from = "";
	let loading: Promise<T | null> | null = null;
	return () => {
		const wanted = mapUrl(file);
		if (data && (!follow || from === wanted)) return Promise.resolve(data);
		loading ??= mapJson<T>(file)
			.then((loaded) => { data = loaded; from = wanted; return loaded; }, () => data)
			.finally(() => { loading = null; });
		return loading;
	};
}
