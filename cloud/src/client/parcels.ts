// The neighbors' parcels: a name on each, a wash under the pointer, and a card with the town's details when one is chosen.
// Dan asked for this on November 10. The names are his, `neighbor_name` in the map revision, and he renames a neighbor from
// the card, which queues a `parcel_name` edit like any other map edit. His own parcels aren't in the file, so they never
// carry a name, a wash or a card.
import type { GeoJSONSource, LngLat, Map as MapView, Point as ScreenPoint } from "maplibre-gl";
import type { MapEdit } from "./api.ts";
import type { FindEntry } from "./find.ts";

/** As `PARCEL_NAME_LIMIT` in the Worker and the publisher. */
export const PARCEL_NAME_LIMIT = 60;
/** Names wait until the map is a little closer than for the places, since there can be hundreds. */
export const PARCEL_LABEL_ZOOM = 16;

type Ring = [number, number][];
type Geometry = { type: "Polygon"; coordinates: Ring[] } | { type: "MultiPolygon"; coordinates: Ring[][] };

export interface ParcelProperties {
	id: string;
	/** Dan's name for the neighbor. Empty shows none. */
	name: string;
	/** As the town lists it, or null when it has no record. */
	owner: string | null;
	address: string | null;
	acres: number | null;
	town: string;
	parcel_id: string;
	/** The name of a neighbor field Dan drew on this parcel. That field's label already names the parcel. */
	field_name: string | null;
	anchor: [number, number];
	area: [number, number, number, number];
}

export interface ParcelCollection {
	type: "FeatureCollection";
	features: { type: "Feature"; geometry: Geometry; properties: ParcelProperties }[];
}

export const NO_PARCELS: ParcelCollection = { type: "FeatureCollection", features: [] };

/** The newest name queued for each parcel, which shows until the published map carries it. */
export function pendingNames(edits: MapEdit[]): Map<string, string> {
	const names = new Map<string, string>();
	for (const edit of [...edits].sort((a, b) => a.created_at - b.created_at)) {
		const { feature_id: id, name } = edit.payload ?? {};
		if (edit.kind === "parcel_name" && typeof id === "string" && typeof name === "string") names.set(id, name.split(/\s+/).filter(Boolean).join(" "));
	}
	return names;
}

/** 12 MAIN ST -> 12 Main St. */
export function addressText(address: string | null): string {
	return (address ?? "").trim().toLowerCase().replace(/\s+/g, " ").replace(/(^|[\s/-])([a-z])/g, (_, gap: string, letter: string) => gap + letter.toUpperCase());
}

/** What a parcel is called in the list and on its card: Dan's name, else its address, else the town's number. */
export function parcelTitle(parcel: ParcelProperties, name: string): string {
	return name || addressText(parcel.address) || `${parcel.town} ${parcel.parcel_id}`;
}

export function acresText(acres: number | null): string {
	return acres === null ? "" : `${acres.toLocaleString(undefined, { maximumFractionDigits: 1 })} ac`;
}

function insideRing(x: number, y: number, ring: Ring): boolean {
	let inside = false;
	for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
		const [xi, yi] = ring[i], [xj, yj] = ring[j];
		if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
	}
	return inside;
}

/** Whether a point is on the parcel, holes left out. */
export function contains(geometry: Geometry, [x, y]: [number, number]): boolean {
	const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
	return polygons.some(([outer, ...holes]) => insideRing(x, y, outer) && !holes.some((hole) => insideRing(x, y, hole)));
}

/** The parcel at a point, or null. Where two parcels overlap, the smaller one, which is likelier the one meant. */
export function parcelAt(parcels: ParcelCollection, point: [number, number]): ParcelProperties | null {
	const [x, y] = point;
	const hits = parcels.features.filter(({ properties: { area: [west, south, east, north] } }) => x >= west && x <= east && y >= south && y <= north)
		.filter((feature) => contains(feature.geometry, point));
	const size = (p: ParcelProperties) => (p.area[2] - p.area[0]) * (p.area[3] - p.area[1]);
	return hits.map((feature) => feature.properties).sort((a, b) => size(a) - size(b))[0] ?? null;
}

export interface ParcelLabel { id: string; name: string; kind: "parcel"; anchor: number[]; area: number[]; minZoom: number }

/** A name for each parcel that has one, except where Dan's field of the same name already labels it. */
export function parcelLabels(parcels: ParcelCollection, nameOf: (id: string) => string): ParcelLabel[] {
	return parcels.features.map((feature) => feature.properties)
		.filter((parcel) => nameOf(parcel.id) && nameOf(parcel.id) !== parcel.field_name)
		.map((parcel) => ({ id: parcel.id, name: nameOf(parcel.id), kind: "parcel", anchor: parcel.anchor, area: parcel.area, minZoom: PARCEL_LABEL_ZOOM }));
}

export interface ParcelsHost {
	map: MapView;
	/** The chosen-trail blue for this theme, which a chosen parcel shares. */
	color: () => string;
	/** Whether hovering may show a parcel now: not while placing a pin, editing zones or labels, or picking a task's place. */
	canHover: () => boolean;
	/** Whether a trail or pin is under the pointer, which comes first. */
	busyAt: (point: ScreenPoint) => boolean;
	/** Whether this person may rename neighbors. */
	canEdit: () => boolean;
	rename: (id: string, name: string) => void;
	/** Names changed, so the labels and Find need drawing again. */
	namesChanged: () => void;
}

const SOURCE = "parcels";

export function createParcels(host: ParcelsHost, initial: ParcelCollection) {
	const { map } = host;
	let parcels = initial;
	let byId = new Map(parcels.features.map((feature) => [feature.properties.id, feature.properties]));
	let featuresById = new Map(parcels.features.map((feature) => [feature.properties.id, feature]));
	let pending = new Map<string, string>();
	let hoverId: string | null = null, selectedId: string | null = null;
	const tip = document.createElement("div");
	tip.id = "parcel-tip";
	tip.setAttribute("aria-hidden", "true");
	tip.hidden = true;
	document.body.append(tip);

	const nameOf = (id: string) => pending.get(id) ?? byId.get(id)?.name ?? "";
	const filterFor = (id: string | null) => ["==", ["get", "id"], id ?? ""] as unknown as boolean;

	// Highlight layers and the parcels GeoJSON source are added only while a parcel is hovered or chosen, so MapLibre does no
	// work for them on idle 2D or 3D frames.
	function draw(): void {
		if (!map.isStyleLoaded() && !map.getLayer("boundary")) return;
		const hover = hoverId && hoverId !== selectedId ? hoverId : null;
		const active = [hover, selectedId].filter((id): id is string => id !== null).map((id) => featuresById.get(id)).filter((f): f is ParcelCollection["features"][number] => f !== undefined);
		const color = host.color();
		const before = map.getLayer("boundary") ? "boundary" : undefined;
		if (active.length === 0) {
			for (const id of ["parcel-hover", "parcel-selected-fill", "parcel-selected-line"]) if (map.getLayer(id)) map.removeLayer(id);
			if (map.getSource(SOURCE)) map.removeSource(SOURCE);
			return;
		}
		const data: ParcelCollection = { type: "FeatureCollection", features: active };
		const source = map.getSource(SOURCE) as GeoJSONSource | undefined;
		if (source) source.setData(data);
		else map.addSource(SOURCE, { type: "geojson", data });
		if (hover) {
			if (!map.getLayer("parcel-hover")) map.addLayer({ id: "parcel-hover", type: "fill", source: SOURCE, filter: filterFor(hover), paint: { "fill-color": color, "fill-opacity": 0.08 } }, before);
			else map.setFilter("parcel-hover", filterFor(hover));
		} else if (map.getLayer("parcel-hover")) map.removeLayer("parcel-hover");
		if (selectedId) {
			if (!map.getLayer("parcel-selected-fill")) map.addLayer({ id: "parcel-selected-fill", type: "fill", source: SOURCE, filter: filterFor(selectedId), paint: { "fill-color": color, "fill-opacity": 0.14 } }, before);
			else map.setFilter("parcel-selected-fill", filterFor(selectedId));
			// The parcel's own line from the map files, which stops at the map's edge, rather than the outline of the wash.
			if (!map.getLayer("parcel-selected-line")) {
				map.addLayer({ id: "parcel-selected-line", type: "line", source: "boundary", filter: filterFor(selectedId), layout: { "line-join": "round" },
					paint: { "line-color": color, "line-width": ["interpolate", ["linear"], ["zoom"], 14, 1.5, 18, 2.5] as unknown as number } }, before);
			} else map.setFilter("parcel-selected-line", filterFor(selectedId));
		} else {
			if (map.getLayer("parcel-selected-fill")) map.removeLayer("parcel-selected-fill");
			if (map.getLayer("parcel-selected-line")) map.removeLayer("parcel-selected-line");
		}
	}

	function setHover(id: string | null, point?: ScreenPoint): void {
		if (id !== hoverId) {
			// Only ever undo a pointer this set, so a trail's own stays.
			if (id) map.getCanvas().style.cursor = "pointer";
			else if (hoverId) map.getCanvas().style.cursor = "";
			hoverId = id;
			draw();
		}
		const parcel = id ? byId.get(id) : undefined;
		tip.hidden = !parcel || !point;
		if (!parcel || !point) return;
		const address = addressText(parcel.address);
		const title = parcelTitle(parcel, nameOf(parcel.id));
		tip.textContent = title === address || !address ? title : `${title} · ${address}`;
		const flip = point.x + 16 + tip.offsetWidth > innerWidth - 8;
		tip.style.left = `${flip ? point.x - 16 - tip.offsetWidth : point.x + 16}px`;
		tip.style.top = `${point.y - tip.offsetHeight / 2}px`;
	}

	const at = (lngLat: LngLat) => parcelAt(parcels, [lngLat.lng, lngLat.lat]);

	map.on("style.load", draw);
	if (map.getLayer("boundary")) draw();
	if (matchMedia("(hover: hover)").matches) {
		map.on("mousemove", (event) => {
			const ok = host.canHover() && !map.isMoving() && !host.busyAt(event.point);
			setHover(ok ? at(event.lngLat)?.id ?? null : null, event.point);
		});
		map.on("mouseout", () => setHover(null));
		map.on("movestart", () => setHover(null));
	}

	function facts(parcel: ParcelProperties): HTMLElement {
		const list = document.createElement("dl");
		list.className = "parcel-facts";
		const row = (term: string, value: string) => {
			if (!value) return;
			const dt = document.createElement("dt"), dd = document.createElement("dd");
			dt.textContent = term;
			dd.textContent = value;
			list.append(dt, dd);
		};
		row("Owner of record", parcel.owner ?? "No record");
		row("Address", addressText(parcel.address));
		row("Size", parcel.acres === null ? "" : `${acresText(parcel.acres)}, as the town lists it`);
		row("Parcel", `${parcel.town} ${parcel.parcel_id}`);
		return list;
	}

	function renameForm(parcel: ParcelProperties): HTMLElement {
		const form = document.createElement("form");
		form.className = "parcel-name";
		const label = document.createElement("label");
		label.textContent = "Name on the map";
		const input = document.createElement("input");
		input.type = "text";
		input.maxLength = PARCEL_NAME_LIMIT;
		input.value = nameOf(parcel.id);
		input.placeholder = "No name";
		input.autocomplete = "off";
		label.append(input);
		const save = document.createElement("button");
		save.type = "submit";
		save.textContent = "Save Name";
		const changed = () => input.value.split(/\s+/).filter(Boolean).join(" ") !== nameOf(parcel.id);
		save.disabled = true;
		input.oninput = () => { save.disabled = !changed(); };
		form.onsubmit = (event) => {
			event.preventDefault();
			if (!changed()) return;
			host.rename(parcel.id, input.value.split(/\s+/).filter(Boolean).join(" "));
			save.disabled = true;
		};
		form.append(label, save);
		return form;
	}

	return {
		/** The parcels for Find. They're listed only for a search, since there can be hundreds. */
		entries(): FindEntry[] {
			return parcels.features.map(({ properties: parcel }): FindEntry => {
				const name = nameOf(parcel.id), address = addressText(parcel.address);
				return {
					id: parcel.id, name: parcelTitle(parcel, name), group: "Neighbors", bounds: parcel.area, searchOnly: true,
					meta: [acresText(parcel.acres), name ? address : "", `${parcel.town} ${parcel.parcel_id}`].filter(Boolean).join(" · "),
					aliases: [parcel.owner ?? "", address, parcel.parcel_id, parcel.field_name ?? ""].filter(Boolean),
				};
			});
		},
		/** The card's details, and for Dan the name box. Null for anything that isn't a neighbor's parcel. */
		details(id: string): HTMLElement[] | null {
			const parcel = byId.get(id);
			if (!parcel) return null;
			return host.canEdit() ? [facts(parcel), renameForm(parcel)] : [facts(parcel)];
		},
		labels: () => parcelLabels(parcels, nameOf),
		has: (id: string) => byId.has(id),
		selected: () => selectedId,
		select(id: string | null): void {
			selectedId = id && byId.has(id) ? id : null;
			draw();
		},
		/** The parcel clicked, if any. Choosing it is the caller's, which opens its card. */
		at,
		/** The map files of a newly served map. */
		setData(next: ParcelCollection): void {
			parcels = next;
			byId = new Map(parcels.features.map((feature) => [feature.properties.id, feature.properties]));
			featuresById = new Map(parcels.features.map((feature) => [feature.properties.id, feature]));
			if (selectedId && !byId.has(selectedId)) selectedId = null;
			draw();
		},
		/** Names still publishing. Returns whether any changed what's drawn. */
		setPending(edits: MapEdit[]): boolean {
			const next = pendingNames(edits);
			const same = next.size === pending.size && [...next].every(([id, name]) => pending.get(id) === name);
			pending = next;
			if (!same) host.namesChanged();
			return !same;
		},
		clearHover: () => setHover(null),
	};
}

export type Parcels = ReturnType<typeof createParcels>;
