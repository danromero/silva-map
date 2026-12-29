/**
 * Puts a pack's data/records.json into a new map, through the Worker's own API so each record passes its checks. Days are counted
 * back from today, so a demo opened next year still reads as this week's. Used by the public demo in the browser and by
 * scripts/run_local_map.cjs in Node, so nothing here may touch the DOM or Node.
 */

export type Call = (who: string, method: string, url: string, body: string | Uint8Array, type: string) => Promise<Response>;
interface Trail { id?: string; geometry: { coordinates: number[][] }; properties: { id: string; name: string; length_m?: number } }
// records.json's own shape, checked by the Worker as each record goes in.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Records = Record<string, any[] | undefined>;

export function metres(line: number[][]): number {
	const rad = Math.PI / 180;
	return line.slice(1).reduce((sum, [x, y], i) => {
		const [px, py] = line[i];
		return sum + 6371008.8 * Math.hypot((x - px) * rad * Math.cos((y + py) / 2 * rad), (y - py) * rad);
	}, 0);
}

async function gzip(text: string): Promise<Uint8Array> {
	return new Uint8Array(await new Response(new Blob([text]).stream().pipeThrough(new CompressionStream("gzip"))).arrayBuffer());
}

const hex = (bytes: ArrayBuffer) => [...new Uint8Array(bytes)].map((byte) => byte.toString(16).padStart(2, "0")).join("");

export async function seedRecords(records: Records, trails: Trail[], revision: string, call: Call): Promise<void> {
	const morning = new Date();
	morning.setHours(9, 0, 0, 0);
	const ago = (days: number) => new Date(morning).setDate(morning.getDate() - days);
	const day = (days: number) => {
		const date = new Date(ago(days));
		return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
	};
	const post = async (who: string, method: string, url: string, body: unknown, type = "application/json") => {
		const answer = await call(who, method, url, type === "application/json" ? JSON.stringify(body) : (body as Uint8Array), type);
		const text = await answer.text(), results = text.startsWith("{") ? (JSON.parse(text) as { results?: { status: string }[] }).results : null;
		const refused = results?.find((result) => !["applied", "unchanged"].includes(result.status));
		if (!answer.ok || refused) throw new Error(`data/records.json: ${method} ${url} for ${who}: ${refused ? refused.status : `${answer.status} ${text}`}`);
	};
	const place = (at: object) => ({ place_kind: null, place_id: null, place_name: null, latitude: null, longitude: null, ...at });
	for (const { by, due_in: due, done, ...task } of records.tasks ?? []) {
		await post(by, "POST", "/api/tasks", { changes: [{ op: task.assignee === undefined && !task.kind ? "report" : "save", kind: "once", ...task, ...place(task.place), due_on: due === undefined ? null : day(-due) }] });
		for (const check of done ?? []) {
			await post(check.by, "POST", "/api/tasks", { changes: [{ op: "complete", id: check.id, task_id: task.id, done_at: ago(check.days_ago), done_on: day(check.days_ago), note: check.note ?? "" }] });
		}
	}
	for (const { by, days_ago: days, ...pin } of records.pins ?? []) {
		await post(by, "POST", "/api/sync", { changes: [{ accuracy: null, photo_hash: null, thumb_hash: null, ...pin, created_at: ago(days), deleted: false, base_seq: 0 }] });
	}
	for (const { by, feature, text } of records.notes ?? []) await post(by, "PUT", `/api/notes/${encodeURIComponent(feature)}`, { text, base_version: 0 });
	for (const { by, id, name, trails: walked } of records.routes ?? []) {
		const segments = (walked as { trail: string; traversals?: number }[]).map(({ trail, traversals = 1 }) => {
			const found = trails.find((feature) => feature.id === trail || feature.properties.id === trail);
			if (!found) throw new Error(`data/records.json: route ${name} names ${trail}, which isn't a trail on the map`);
			return { feature_id: trail, name: found.properties.name, traversals, length_m: found.properties.length_m ?? metres(found.geometry.coordinates), geometry: { type: "LineString", coordinates: found.geometry.coordinates.map((p) => p.slice(0, 2)) } };
		});
		await post(by, "PUT", `/api/routes/${id}`, { name, map_revision: revision, segments, deleted: false, base_version: 0 });
	}
	for (const { by, id, name, activity, days_ago: days, minutes, track } of records.hikes ?? []) {
		const started = ago(days), step = minutes * 60_000 / (track.length - 1);
		const fixes = (track as number[][]).map(([longitude, latitude], i) => ({ coordinate: { latitude, longitude }, timestamp: (started + i * step) / 1000, accuracy: 5 }));
		const file = await gzip(JSON.stringify({ format: 1, segments: [fixes] }));
		const hash = hex(await crypto.subtle.digest("SHA-256", file as BufferSource));
		await post(by, "PUT", `/api/files/${hash}`, file, "application/gzip");
		await post(by, "POST", "/api/hikes", { changes: [{ id, name, activity, map_revision: revision, started_at: started, ended_at: started + minutes * 60_000, distance_m: metres(track), active_seconds: minutes * 60, point_count: track.length, segment_count: 1, track_hash: hash, deleted: false, base_seq: 0 }] });
	}
}
