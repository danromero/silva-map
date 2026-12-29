import type { CheckOff, ChangeStatus, Role, Task, TaskChange } from "../task-rules.ts";
import type { LineCollection } from "./pending.ts";

export interface Waypoint {
	id: string;
	name: string;
	latitude: number;
	longitude: number;
	accuracy: number | null;
	photo_hash: string | null;
	thumb_hash: string | null;
	created_at: number;
	created_by: string;
	deleted: boolean;
	seq: number;
}

export class SignedOut extends Error {}

/** When the Access session ends, requests redirect to its login, which a script can't follow. */
async function request(path: string, init?: RequestInit, accept: number[] = []): Promise<Response> {
	const response = await fetch(path, { ...init, redirect: "manual" });
	if (response.type === "opaqueredirect" || response.status === 403) throw new SignedOut();
	if (!response.ok && !accept.includes(response.status)) throw new Error(`HTTP ${response.status}`);
	return response;
}

export async function pullChanges(since: number): Promise<{ changes: Waypoint[]; cursor: number; more: boolean }> {
	return (await request(`/api/sync?since=${since}`)).json();
}

export async function pushChange(pin: Waypoint): Promise<{ id: string; seq: number; status: string }> {
	const body = JSON.stringify({
		changes: [{
			id: pin.id, name: pin.name, latitude: pin.latitude, longitude: pin.longitude, accuracy: pin.accuracy,
			photo_hash: pin.photo_hash, thumb_hash: pin.thumb_hash, created_at: pin.created_at, deleted: pin.deleted, base_seq: pin.seq,
		}],
	});
	const response = await request("/api/sync", { method: "POST", headers: { "content-type": "application/json" }, body });
	return ((await response.json()) as { results: { id: string; seq: number; status: string }[] }).results[0];
}

export interface Hike {
	id: string;
	name: string;
	/** Usually walk, hike, ruck, drive or run. A kind this page doesn't know reads as a hike. */
	activity: string;
	map_revision: string;
	started_at: number;
	ended_at: number;
	distance_m: number;
	active_seconds: number;
	point_count: number;
	segment_count: number;
	track_hash: string | null;
	created_at: number;
	created_by: string;
	updated_at: number;
	updated_by: string;
	deleted: boolean;
	seq: number;
}

export async function pullHikes(since: number): Promise<{ changes: Hike[]; cursor: number; more: boolean }> {
	return (await request(`/api/hikes?since=${since}`)).json();
}

/** Sends the hike's fields back as they are, with any change made to its name, kind or deletion. The track and figures don't change. */
export async function pushHike(hike: Hike): Promise<{ id: string; seq: number; status: string }> {
	const { seq, created_at: _created, created_by: _by, updated_at: _updated, updated_by: _updater, ...fields } = hike;
	const body = JSON.stringify({ changes: [{ ...fields, base_seq: seq }] });
	const response = await request("/api/hikes", { method: "POST", headers: { "content-type": "application/json" }, body });
	return ((await response.json()) as { results: { id: string; seq: number; status: string }[] }).results[0];
}

/** Longitude and latitude, in the pieces the phone recorded. */
export type Track = [number, number][][];

export async function fetchTrack(hash: string): Promise<Track> {
	const response = await request(`/api/files/${hash}`);
	const text = new Response(response.body!.pipeThrough(new DecompressionStream("gzip")));
	const file = (await text.json()) as { segments: { coordinate: { latitude: number; longitude: number } }[][] };
	return file.segments.map((segment) => segment.map((fix) => [fix.coordinate.longitude, fix.coordinate.latitude] as [number, number]));
}

export function photoUrl(hash: string): string | null {
	return /^[0-9a-f]{64}$/.test(hash) ? `/api/files/${hash}` : null;
}

export interface Segment {
	feature_id: string;
	name: string;
	traversals: 1 | 2;
	length_m: number;
	geometry: { type: "LineString"; coordinates: [number, number][] };
}

export interface Route {
	id: string;
	name: string;
	map_revision: string;
	segments: Segment[];
	created_at: number;
	updated_at: number;
	deleted: boolean;
	version: number;
}

export async function listRoutes(): Promise<Route[]> {
	return ((await (await request("/api/routes")).json()) as { routes: Route[] }).routes;
}

/** Saves from `base_version`, 0 for a new route. A conflict returns the route as it now stands. */
export async function saveRoute(id: string, route: { name: string; map_revision: string; segments: Segment[]; deleted: boolean; base_version: number }): Promise<{ route: Route; conflict: boolean }> {
	const response = await request(`/api/routes/${id}`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(route) }, [409]);
	return { route: ((await response.json()) as { route: Route }).route, conflict: response.status === 409 };
}

export interface Note {
	feature_id: string;
	text: string;
	updated_at: number;
	version: number;
}

export async function listNotes(): Promise<Note[]> {
	return ((await (await request("/api/notes")).json()) as { notes: Note[] }).notes;
}

/** Saves from `base_version`, 0 for a first note. A conflict returns the note as it now stands. */
export async function saveNote(featureId: string, text: string, base_version: number): Promise<{ note: Note; conflict: boolean }> {
	const response = await request(`/api/notes/${encodeURIComponent(featureId)}`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ text, base_version }) }, [409]);
	return { note: ((await response.json()) as { note: Note }).note, conflict: response.status === 409 };
}

export interface MapEdit {
	id: string;
	kind: string;
	status: "queued" | "applying" | "published" | "failed";
	detail: string | null;
	revision: string | null;
	created_at: number;
	updated_at: number;
	/** What the edit does, such as the trails a combine joins, so the page can draw it before it's published. */
	payload?: Record<string, unknown>;
}

/** The trails the maps draw, from the live trails API (plans/live-trails-plan.md). `tag` changes with every edit and deploy. */
export interface LiveTrails { tag: string; version: number; revision: string; live: boolean; trails: LineCollection; potential: LineCollection }

export async function getTrails(): Promise<LiveTrails> {
	return (await request("/api/trails")).json() as Promise<LiveTrails>;
}

export async function listMapEdits(): Promise<{ can_edit: boolean; edits: MapEdit[] }> {
	return (await request("/api/map-edits")).json();
}

export async function queueMapEdit(kind: string, payload: unknown): Promise<MapEdit> {
	const body = JSON.stringify({ id: crypto.randomUUID(), kind, payload });
	return ((await (await request("/api/map-edits", { method: "POST", headers: { "content-type": "application/json" }, body })).json()) as { edit: MapEdit }).edit;
}

export async function changeMapEdit(id: string, action: "retry" | "dismiss"): Promise<void> {
	await request(`/api/map-edits/${id}/${action}`, { method: "POST" });
}

// Task records, changes and roles are the Worker's own types, from the file that also holds its task rules.
export type { CheckOff, CompleteChange, PlaceFields, ReportChange, Role, SaveChange, Task, TaskChange } from "../task-rules.ts";

export async function getMe(): Promise<{ email: string; role: Role }> {
	return (await request("/api/me")).json();
}

export interface Person { email: string; name: string; role: Role }

export type TaskResult = ChangeStatus;

export interface TaskPage {
	role: Role;
	email: string;
	people: Person[];
	/** A task this person may no longer see arrives as `gone`. */
	tasks: (Task | { id: string; gone: true; seq: number })[];
	completions: CheckOff[];
	cursor: number;
	more: boolean;
}

export async function pullTasks(since: number): Promise<TaskPage> {
	return (await request(`/api/tasks?since=${since}`)).json();
}

/** Every ID is chosen here, so sending a change twice is harmless. */
export async function pushTasks(changes: TaskChange[]): Promise<TaskResult[]> {
	const response = await request("/api/tasks", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ changes }) });
	return ((await response.json()) as { results: { id: string; status: TaskResult }[] }).results.map((result) => result.status);
}

/** A task's or a check-off's photo. It answers 404 until the phone has uploaded it. */
export function taskPhotoUrl(hash: string): string | null {
	return /^[0-9a-f]{64}$/.test(hash) ? `/api/tasks/files/${hash}` : null;
}
