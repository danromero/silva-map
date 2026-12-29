import { LngLatBounds, type GeoJSONSource, type Map as MapView } from "maplibre-gl";
import { fetchTrack, pullHikes, pushHike, type Hike, type Track } from "./api.ts";
import { milesText } from "./routes.ts";
import { phonePadding } from "./phone.ts";

/** The Hikes list in the side panel. Opening a hike draws its track, in the phone's line style, and pieces stay apart as recorded. */

export interface HikeHost {
	map: MapView;
	say: (text: string, action?: { label: string; run: () => void }) => void;
	quiet: () => void;
	/** Hides the message showing now after `ms`, unless another has replaced it. */
	quietSoon: (ms: number) => void;
	failed: (error: unknown) => void;
	/** Whether the panel is open on hikes. */
	showing: () => boolean;
	/** Width the side panel covers, so a track isn't fitted under it. */
	panelWidth: () => number;
	hidePanelOnNarrow: () => void;
	/** Lifts or restores the limits on panning and zooming out, for a track that leaves the terrain. */
	setLimited: (limited: boolean) => void;
	inTerrain: (longitude: number, latitude: number) => boolean;
}

export type Hikes = ReturnType<typeof createHikes>;

const KINDS = ["walk", "hike", "ruck", "drive", "run"];
const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
/** A kind this page doesn't know reads as a hike, as on the phone. */
const kindOf = (hike: Hike) => (KINDS.includes(hike.activity) ? hike.activity : "hike");
const titled = (kind: string) => kind[0].toUpperCase() + kind.slice(1);

function timeText(seconds: number): string {
	const total = Math.max(0, Math.trunc(seconds));
	const two = (n: number) => String(n).padStart(2, "0");
	return total >= 3600 ? `${Math.trunc(total / 3600)}:${two(Math.trunc(total / 60) % 60)}:${two(total % 60)}` : `${Math.trunc(total / 60)}:${two(total % 60)}`;
}

/** The name the phone gives a hike of this kind, so one still at its default follows a change of kind. */
const defaultName = (kind: string, hike: Hike) => `${titled(kind)}, ${new Date(hike.started_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}`;

export function createHikes(host: HikeHost) {
	const { map } = host;
	const hikes = new Map<string, Hike>();
	const tracks = new Map<string, Track>();
	let cursor = 0;
	let openId: string | null = null;
	/** The hike whose track is on the map, which can outlast its page. */
	let shownId: string | null = null;
	let undo: { name: string } | null = null;
	let undoTimer = 0;

	const nameInput = element<HTMLInputElement>("hike-name");
	const kindInput = element<HTMLSelectElement>("hike-kind");
	const list = element("panel-list");
	const detail = element("hike-detail");
	const live = () => [...hikes.values()].filter((hike) => !hike.deleted).sort((a, b) => b.started_at - a.started_at);
	const shownTrack = () => (shownId && tracks.get(shownId)) || null;

	function draw(): void {
		const lines = (shownTrack() ?? []).filter((segment) => segment.length > 1);
		(map.getSource("track") as GeoJSONSource | undefined)?.setData(lines.length
			? { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: lines } }
			: { type: "FeatureCollection", features: [] });
	}

	function fit(): void {
		const track = shownTrack();
		const points = track?.flat() ?? [];
		if (points.length < 2) return;
		const bounds = points.reduce((box, point) => box.extend(point), new LngLatBounds(points[0], points[0]));
		host.setLimited(points.every(([longitude, latitude]) => host.inTerrain(longitude, latitude)));
		map.fitBounds(bounds, {
			padding: phonePadding() ?? { top: 60, left: 40, right: 40 + host.panelWidth(), bottom: 90 }, maxZoom: 18,
			duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 600,
		});
	}

	/** Takes the track off the map and restores the map's limits. */
	function clear(): void {
		shownId = null;
		draw();
		host.setLimited(true);
	}

	async function show(hike: Hike): Promise<void> {
		shownId = hike.id;
		draw();
		if (!hike.track_hash) return;
		try {
			if (!tracks.has(hike.id)) tracks.set(hike.id, await fetchTrack(hike.track_hash));
		} catch (error) {
			if (shownId === hike.id) host.failed(error);
			return;
		}
		// Another hike may have been opened while this one loaded.
		if (shownId !== hike.id) return;
		draw();
		fit();
	}

	function renderList(): void {
		openId = null;
		element("panel-title").textContent = "Hikes";
		detail.hidden = true;
		element("panel-detail").hidden = true;
		list.hidden = false;
		list.replaceChildren();
		const rows = live();
		if (rows.length === 0) {
			const empty = document.createElement("p");
			empty.textContent = "No hikes yet. Hikes you finish on your iPhone appear here.";
			list.append(empty);
		}
		for (const hike of rows) {
			const row = document.createElement("button");
			row.type = "button";
			const text = document.createElement("span");
			const name = document.createElement("span");
			name.textContent = hike.name;
			const meta = document.createElement("span");
			meta.className = "meta";
			meta.textContent = [titled(kindOf(hike)), new Date(hike.started_at).toLocaleDateString(undefined, { dateStyle: "medium" }), milesText(hike.distance_m), timeText(hike.active_seconds)].join(" · ");
			text.append(name, meta);
			row.append(text);
			row.onclick = () => open(hike.id);
			list.append(row);
		}
	}

	function open(id: string): void {
		const hike = hikes.get(id);
		if (!hike) return;
		openId = id;
		element("panel-title").textContent = "Hike";
		list.hidden = true;
		element("panel-detail").hidden = true;
		detail.hidden = false;
		nameInput.value = hike.name;
		kindInput.value = kindOf(hike);
		const when = new Date(hike.started_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
		element("hike-meta").textContent = `${when} · ${milesText(hike.distance_m)} · ${timeText(hike.active_seconds)}${hike.point_count === 0 ? " · no GPS track" : ""}`;
		void show(hike);
	}

	async function save(hike: Hike): Promise<boolean> {
		try {
			const result = await pushHike(hike);
			if (result.status === "missing_file") throw new Error("missing track");
			await refresh();
			return true;
		} catch (error) {
			host.failed(error);
			return false;
		}
	}

	async function refresh(): Promise<void> {
		try {
			for (let more = true; more; ) {
				const page = await pullHikes(cursor);
				for (const change of page.changes) hikes.set(change.id, change);
				cursor = page.cursor;
				more = page.more;
			}
		} catch (error) {
			host.failed(error);
			return;
		}
		if (shownId && hikes.get(shownId)?.deleted) {
			clear();
			if (openId === shownId && host.showing()) renderList();
		} else if (host.showing() && !openId) renderList();
	}

	nameInput.closest("form")!.addEventListener("submit", async (event) => {
		event.preventDefault();
		const hike = openId ? hikes.get(openId) : undefined;
		const name = nameInput.value.trim();
		if (hike && name && (await save({ ...hike, name, activity: kindInput.value }))) renderList();
	});

	// A name still at its default follows the kind, as on the phone.
	let previousKind = "";
	kindInput.addEventListener("focus", () => { previousKind = kindInput.value; });
	kindInput.addEventListener("change", () => {
		const hike = openId ? hikes.get(openId) : undefined;
		if (hike && nameInput.value === defaultName(previousKind || kindOf(hike), hike)) nameInput.value = defaultName(kindInput.value, hike);
		previousKind = kindInput.value;
	});

	element("hike-show").onclick = () => {
		fit();
		host.hidePanelOnNarrow();
	};

	element("hike-delete").onclick = async () => {
		const hike = openId ? hikes.get(openId) : undefined;
		if (!hike || !(await save({ ...hike, deleted: true }))) return;
		clear();
		renderList();
		undo = hike;
		clearTimeout(undoTimer);
		host.say(`Deleted “${hike.name.slice(0, 40)}”.`, {
			label: "Undo",
			run: async () => {
				clearTimeout(undoTimer);
				undo = null;
				host.quiet();
				const restored = hikes.get(hike.id);
				if (restored && (await save({ ...restored, deleted: false })) && host.showing()) renderList();
			},
		});
		undoTimer = setTimeout(() => { undo = null; }, 8000);
		host.quietSoon(8000);
	};

	return { refresh, renderList, draw, clear, isOpen: () => openId !== null, undoing: () => undo !== null };
}
