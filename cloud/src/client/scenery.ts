/**
 * The enchanted base map's two app-side parts (scripts/scenery.py makes the rest): which season's style to load, and the
 * glyph images, cut from the package's sheet and added the way `crossing` and `rock` are. A package without scenery has
 * neither, and the map draws as it did.
 */

export interface SeasonStart {
	/** The first day of the season, MM-DD. */
	from: string;
	season: string;
}

interface SheetIndex {
	pixelRatio: number;
	images: Record<string, { x: number; y: number; width: number; height: number }>;
}

export interface SceneryImages {
	pixelRatio: number;
	images: Map<string, ImageData>;
}

/** The season on a date, by the package's starting dates, which wrap around the year. Null for a package without seasons. */
export function seasonOn(date: Date, seasons: SeasonStart[] | undefined): string | null {
	if (!seasons?.length) return null;
	const day = `${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
	const table = [...seasons].sort((a, b) => a.from.localeCompare(b.from));
	let current = table[table.length - 1].season;
	for (const entry of table) if (day >= entry.from) current = entry.season;
	return current;
}

/** The style file for a theme on a date: that season's, or the package's one style when it has no seasons. */
export function styleFile(theme: "light" | "dark", date: Date, seasons: SeasonStart[] | undefined): string {
	const season = seasonOn(date, seasons);
	return season ? `native/style-${theme}-${season}.json` : `native/style-${theme}.json`;
}

/** Every image on a theme's sheet, by name. Null when the package has no sheet. */
export async function loadSceneryImages(theme: "light" | "dark", url: (file: string) => string): Promise<SceneryImages | null> {
	try {
		const [index, blob] = await Promise.all([
			fetch(url("native/scenery.json")).then((response) => (response.ok ? (response.json() as Promise<SheetIndex>) : null)),
			fetch(url(`native/scenery-${theme}.png`)).then((response) => (response.ok ? response.blob() : null)),
		]);
		if (!index || !blob) return null;
		const sheet = await createImageBitmap(blob);
		const canvas = document.createElement("canvas");
		canvas.width = sheet.width;
		canvas.height = sheet.height;
		const context = canvas.getContext("2d", { willReadFrequently: true })!;
		context.drawImage(sheet, 0, 0);
		const images = new Map<string, ImageData>();
		for (const [name, { x, y, width, height }] of Object.entries(index.images)) images.set(name, context.getImageData(x, y, width, height));
		return { pixelRatio: index.pixelRatio, images };
	} catch {
		// The map still draws, without trees.
		return null;
	}
}
