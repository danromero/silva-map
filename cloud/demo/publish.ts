/**
 * The map publisher's part of the public demo (scripts/map_edit_worker.py in a hosted map): a queued edit becomes a new revision
 * at once, in the page. Trail edits go by src/trail-edits.ts, the publisher's rules ported line for line. A moved name and a
 * neighbor's name are laid over the package's layout.json and parcels.geojson. The PDF stays the shipped revision's.
 */

import { applyEdit, EditRefused, type TrailEdit } from "../src/trail-edits.ts";
import { clientView, type LiveFeature, type TrailDocument } from "../src/trail-document.ts";

type Point = [number, number];

/** What a revision made here holds beyond the package's files. */
export interface MapState {
	revision: string;
	document: TrailDocument;
	/** Places' names moved by hand, by feature ID. */
	places: Record<string, Point>;
	/** Neighbors' names, by parcel ID. */
	parcels: Record<string, string>;
}

interface Place { id: string; owner: Point | null; leader: boolean }
interface Distance { id: string; text: string; anchor: Point; pinned: Point | null; line: number[][] }
export interface Layout { places: Place[]; distances: Distance[]; trails: number[][][]; site?: { utm_zone: number | null } }
export interface Parcels { features: { properties: { id: string; name: string } }[] }
export interface Package { document: TrailDocument; layout: Layout; parcels: Parcels }

export interface Queued { kind: string; payload: Record<string, unknown> }

/**
 * The package's trails with the distance labels it draws written into them. The publisher does that when it saves a revision; a
 * revision that came another way, as the demo's did, has them only in layout.json, and then no label could be moved.
 */
export function withDistances(document: TrailDocument, layout: Layout): TrailDocument {
	const drawn = new Map(layout.distances.map((distance) => [distance.id, distance]));
	return {
		...document,
		features: document.features.map((feature) => {
			const label = drawn.get(`distance:${feature.id}`);
			return !label || feature.properties.distance_label_text ? feature : {
				...feature,
				properties: { ...feature.properties, distance_label_text: label.text, distance_label_visible: true, label_anchor_coordinates: label.anchor },
			};
		}),
	};
}

const nextRevision = (revisions: string[]) => `v${String(Math.max(...revisions.map((revision) => Number(revision.slice(1)))) + 1).padStart(4, "0")}`;

/** One edit against the newest of `states`, oldest first: the state after it, or EditRefused with why. */
export function publish(states: MapState[], edit: Queued, from: Package): MapState {
	const current = states.at(-1)!;
	const revision = nextRevision(states.map((state) => state.revision));
	const { kind, payload } = edit;
	if (kind === "undo") {
		if (payload.revision !== current.revision) throw new EditRefused("The map has changed since that edit, so it can't be undone.");
		const previous = states.at(-2);
		if (!previous) throw new EditRefused("There's no earlier map to go back to.");
		// A new number rather than the earlier one, so an open page sees it as newer than the map it shows.
		return { ...previous, revision };
	}
	if (kind === "parcel_name") {
		const id = String(payload.feature_id);
		if (!from.parcels.features.some((parcel) => parcel.properties.id === id)) throw new EditRefused("Only a neighbor's parcel can be named.");
		return { ...current, revision, parcels: { ...current.parcels, [id]: String(payload.name).split(/\s+/).filter(Boolean).join(" ") } };
	}
	const zone = from.layout.site?.utm_zone ?? undefined;
	if (kind === "labels") {
		const moved = Object.entries(payload.positions as Record<string, Point>);
		const known = new Set(from.layout.places.map((place) => place.id));
		const places = Object.fromEntries(moved.filter(([id]) => known.has(id)));
		const trails = Object.fromEntries(moved.filter(([id]) => !known.has(id)));
		const document = Object.keys(trails).length ? applyEdit(current.document, { kind: "labels", positions: trails }, zone).document : current.document;
		return { ...current, revision, document, places: { ...current.places, ...places } };
	}
	return { ...current, revision, document: applyEdit(current.document, { ...payload, kind } as TrailEdit, zone).document };
}

/** layout.json for a state: the package's, with the changed trails' distances and lines and the moved names. */
export function layoutFor(state: MapState, from: Package): Layout {
	const { trails } = clientView(state.document);
	const drawn = new Map(trails.features.map((trail) => [trail.properties.id, trail.geometry.coordinates]));
	const before = new Map(from.document.features.map((feature) => [feature.id, JSON.stringify(feature)]));
	const packaged = new Map(from.layout.distances.map((distance) => [distance.id, distance]));
	const distance = (feature: LiveFeature): Distance[] => {
		const id = `distance:${feature.id}`, kept = packaged.get(id), p = feature.properties;
		if (before.get(feature.id) === JSON.stringify(feature)) return kept ? [kept] : [];
		if (!p.distance_label_text || !p.label_anchor_coordinates) return [];
		const pinned = p.label_pinned && p.label_position_coordinates ? ((p.label_position_coordinates as number[]).slice(0, 2) as Point) : null;
		return [{ id, text: String(p.distance_label_text), anchor: (p.label_anchor_coordinates as number[]).slice(0, 2) as Point, pinned, line: drawn.get(feature.id)! }];
	};
	return {
		...from.layout,
		places: from.layout.places.map((place) => (state.places[place.id] ? { ...place, owner: state.places[place.id], leader: true } : place)),
		distances: state.document.features.filter((feature) => drawn.has(feature.id)).flatMap(distance),
		trails: [...drawn.values()],
	};
}

export function parcelsFor(state: MapState, from: Package): Parcels {
	return {
		...from.parcels,
		features: from.parcels.features.map((parcel) => (parcel.properties.id in state.parcels
			? { ...parcel, properties: { ...parcel.properties, name: state.parcels[parcel.properties.id] } } : parcel)),
	};
}
