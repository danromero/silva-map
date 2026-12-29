import type { Map as MapView } from "maplibre-gl";
import { phonePadding } from "./phone.ts";

type Bounds = [number, number, number, number];
export const GROUPS = ["Trails", "Potential Trails", "Places", "Routes", "Pins", "Neighbors"] as const;

/** One thing the search box finds: a trail, a potential trail, a place, a saved route, a pin or a neighbor. */
export interface FindEntry {
	id: string;
	name: string;
	meta: string;
	group: (typeof GROUPS)[number];
	bounds: Bounds;
	/** Set for a trail the route card can show. */
	trail?: boolean;
	/** Earlier names, and note text, that should still find this one. */
	aliases?: string[];
	/** The start of this feature's note, shown under its name. */
	note?: string;
	/** Found only by typing, so the list under the search box isn't hundreds of neighbors long. */
	searchOnly?: boolean;
}

const byName = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** Names containing the query, in group order, with names starting with it first. An empty query lists everything but what's
 * found only by typing, apart from `open`. */
export function findMatches(entries: readonly FindEntry[], query: string, open: string | null = null): FindEntry[] {
	const wanted = query.trim().toLocaleLowerCase();
	const hit = (entry: FindEntry) => (wanted || !entry.searchOnly || entry.id === open)
		&& [entry.name, ...(entry.aliases ?? [])].some((name) => name.toLocaleLowerCase().includes(wanted));
	const later = (entry: FindEntry) => (wanted && !entry.name.toLocaleLowerCase().startsWith(wanted) ? 1 : 0);
	return entries.filter(hit).sort((a, b) => GROUPS.indexOf(a.group) - GROUPS.indexOf(b.group) || later(a) - later(b) || byName.compare(a.name, b.name));
}

export function boundsOf(coordinates: number[][]): Bounds {
	const xs = coordinates.map((c) => c[0]), ys = coordinates.map((c) => c[1]);
	return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** Moves the map to a feature, clear of a panel `right` pixels wide. */
export function frame(map: MapView, [west, south, east, north]: Bounds, right = 0): void {
	const edge = 56;
	map.fitBounds([[west, south], [east, north]], {
		padding: phonePadding() ?? { top: edge, bottom: edge + 40, left: edge, right: edge + right },
		maxZoom: 18,
		duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 600,
	});
}

export interface PlaceHost {
	map: MapView;
	/** The note box for a feature with no card of its own. */
	noteField: (id: string | null) => HTMLElement;
	/** Any map edits this person can make to it. */
	actions: (entry: FindEntry) => HTMLElement[];
	/** What to show about it above its note, such as a neighbor's parcel's details. */
	details: (entry: FindEntry) => HTMLElement[];
	/** The feature open in the panel changed, or none is. */
	opened: (id: string | null) => void;
	closePanelOnNarrow: () => void;
}

/**
 * A place, potential trail or neighbor in the side panel: what it is, its details, its note and any edits. A trail has its
 * own card instead. The left panel in plans/web-ui-plan.md, step 4, takes this over.
 */
export function createPlace(host: PlaceHost) {
	const list = document.getElementById("panel-list")!;
	let shown: FindEntry | null = null;

	function render(entry: FindEntry): void {
		const opened = document.createElement("div");
		opened.className = "find-open";
		if (entry.meta) {
			const meta = document.createElement("p");
			meta.className = "meta";
			meta.textContent = entry.meta;
			opened.append(meta);
		}
		// On a phone the panel covers the map, so the place needs a way back to it.
		const onMap = document.createElement("button");
		onMap.type = "button";
		onMap.className = "find-on-map";
		onMap.textContent = "Show on Map";
		onMap.onclick = () => { host.closePanelOnNarrow(); frame(host.map, entry.bounds); };
		opened.append(...host.details(entry), host.noteField(entry.id), ...host.actions(entry), onMap);
		list.replaceChildren(opened);
	}

	return {
		open(entry: FindEntry): void {
			if (entry.id !== shown?.id) host.opened(entry.id);
			shown = entry;
			render(entry);
		},
		close(): void {
			if (shown) host.opened(null);
			shown = null;
			host.noteField(null);
		},
		shown: (): FindEntry | null => shown,
	};
}

export type Place = ReturnType<typeof createPlace>;
