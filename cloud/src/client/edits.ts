import { changeMapEdit, listMapEdits, queueMapEdit, type MapEdit } from "./api.ts";

const WAITING_TOO_LONG_MS = 10 * 60_000;
/** How long a publish usually takes, from the click to the map being served: 2.4 to 3.2 minutes for v0039, v0049 and v0051, so
 * rounded up, since a count that runs out early reads worse than one that finishes ahead. */
const TYPICAL_PUBLISH_MS = 4 * 60_000;
const POLL_MS = 10_000;
/** Checks to wait for a published map to be served before offering Reload instead. The deploy finishes before an edit is marked published, so one is usually enough. */
const LOAD_TRIES = 6;

export interface EditNotice {
	text: string;
	/** Which buttons it offers, in order. */
	actions: ("reload" | "undo" | "dismiss" | "retry")[];
	edit?: MapEdit;
}

const plural = (count: number) => `${count} edit${count === 1 ? "" : "s"}`;

/** A rough time left for a publish that started `elapsed` ms ago, in whole minutes, then "Almost done." past the usual time. Its
 * spaces don't break, so on a phone the bar wraps before it rather than leaving "left." alone on a line. */
export function timeLeft(elapsed: number): string {
	const minutes = Math.ceil((TYPICAL_PUBLISH_MS - elapsed) / 60_000);
	return (minutes >= 1 ? `About ${minutes} min left.` : "Almost done.").replaceAll(" ", "\u00a0");
}
const waiting = (edit: MapEdit) => edit.status === "queued" || edit.status === "applying";

/** A revision's number, such as 49 for v0049, or NaN for anything else. */
const revisionNumber = (revision: string | null) => Number(/^v(\d+)$/.exec(revision ?? "")?.[1] ?? NaN);

/** Whether `revision` is a later map than `than`. Revisions that aren't vNNNN can only be told apart. */
export function isLater(revision: string, than: string): boolean {
	const a = revisionNumber(revision), b = revisionNumber(than);
	return Number.isNaN(a) || Number.isNaN(b) ? revision !== than : a > b;
}

/** The published edit with the latest map, whose revision should be served. By revision, not by when it was marked: after OK on
 * the latest, an earlier edit still marked published must not read as a newer map, as v0049 did under v0050 on November 11. */
const newestPublished = (edits: MapEdit[]) => {
	const order = (edit: MapEdit) => revisionNumber(edit.revision) || -1;
	return edits.filter((edit) => edit.status === "published").sort((a, b) => order(b) - order(a) || b.updated_at - a.updated_at)[0];
};

/** The one thing worth saying about the queue right now, failures first. `loading` names a published map being fetched. */
export function editNotice(edits: MapEdit[], pageRevision: string, now: number, loading: string | null = null): EditNotice | null {
	const failed = edits.find((edit) => edit.status === "failed");
	if (failed) return { text: `Couldn’t publish: ${failed.detail || "unknown error"}`, actions: ["retry", "dismiss"], edit: failed };
	const queued = edits.filter(waiting);
	if (queued.length) {
		const oldest = Math.min(...queued.map((edit) => edit.created_at));
		if (now - oldest > WAITING_TOO_LONG_MS) return { text: `Still waiting to publish ${plural(queued.length)}.`, actions: [] };
		// The Mac names the stage it's on, such as "building the map" or "deploying", while it applies.
		const stage = queued.find((edit) => edit.status === "applying" && edit.detail)?.detail;
		return { text: `Publishing ${plural(queued.length)}${stage ? `: ${stage}` : ""}… ${timeLeft(now - oldest)}`, actions: [] };
	}
	if (loading) return { text: `Loading ${loading}…`, actions: [] };
	const published = newestPublished(edits);
	if (!published?.revision) return null;
	if (published.revision === pageRevision) return { text: `Published ${published.revision}.`, actions: published.kind === "undo" ? ["dismiss"] : ["undo", "dismiss"], edit: published };
	// An edit published before the map this page shows has nothing to say: a later one replaced it, and Reload can't reach it.
	if (!isLater(published.revision, pageRevision)) return null;
	return { text: `Map updated to ${published.revision}.`, actions: published.kind === "undo" ? ["reload"] : ["reload", "undo"], edit: published };
}

/** What to draw over the map files: edits still waiting, and those published while this page watched but not loaded yet. */
export function previewed(edits: MapEdit[], landed: ReadonlySet<string>): MapEdit[] {
	return edits.filter((edit) => waiting(edit) || (edit.status === "published" && landed.has(edit.id)));
}

export interface EditsHost {
	failed: (error: unknown) => void;
	/** Runs once it's known whether this person can edit the map. */
	ready: (canEdit: boolean) => void;
	/** Draws these edits over the map, before the Mac has published them. */
	preview: (edits: MapEdit[]) => void;
	/** Fetches the map that's served now, if it isn't the one showing, and returns its revision. Drawing waits for `preview`. */
	load: () => Promise<string>;
}

export async function createEdits(host: EditsHost, revision: string) {
	const bar = document.getElementById("edit-status")!;
	let pageRevision = revision;
	let edits: MapEdit[] = [], canEdit = false, timer: ReturnType<typeof setTimeout> | undefined;
	// Edits this page has seen waiting, then those of them published but not in the map it shows yet.
	const seen = new Set<string>(), landed = new Set<string>();
	let target: string | null = null, tries = 0, loading: string | null = null;

	const LABELS = { reload: "Reload", undo: "Undo", dismiss: "OK", retry: "Retry" } as const;

	function act(action: EditNotice["actions"][number], edit?: MapEdit): void {
		if (action === "reload") { location.reload(); return; }
		const job = action === "undo" ? queue("undo", { revision: edit!.revision }).then(() => changeMapEdit(edit!.id, "dismiss")) : changeMapEdit(edit!.id, action);
		void job.then(refresh).catch(host.failed);
	}

	function paint(): void {
		const notice = editNotice(edits, pageRevision, Date.now(), loading);
		bar.hidden = !notice;
		bar.replaceChildren();
		if (!notice) return;
		bar.append(notice.text);
		for (const action of notice.actions) {
			const button = document.createElement("button");
			button.type = "button";
			button.textContent = LABELS[action];
			button.onclick = () => act(action, notice.edit);
			bar.append(button);
		}
	}

	const behind = () => target !== null && isLater(target, pageRevision) && tries < LOAD_TRIES;

	/** Swaps in a newly published map without a reload, keeping what's on screen. */
	async function catchUp(): Promise<void> {
		tries++;
		// Only an edit published while this page watched is worth saying so for. Otherwise the page was opened after it.
		loading = landed.size ? target : null;
		paint();
		const before = pageRevision;
		try {
			const served = await host.load();
			pageRevision = served;
			if (served === target) landed.clear();
			// Nothing published here is on its way, so the page already has what's served, whatever the queue's newest says.
			else if (served === before && !landed.size) tries = LOAD_TRIES;
		} catch {
			// The next check tries again, and after that Reload is offered.
		} finally {
			loading = null;
		}
	}

	async function refresh(): Promise<void> {
		clearTimeout(timer);
		const answer = await listMapEdits();
		edits = answer.edits;
		canEdit = answer.can_edit;
		for (const edit of edits) {
			if (waiting(edit)) seen.add(edit.id);
			else if (edit.status === "published" && seen.delete(edit.id)) landed.add(edit.id);
		}
		const newest = newestPublished(edits)?.revision ?? null;
		if (newest !== target) {
			target = newest;
			tries = 0;
		}
		if (behind()) await catchUp();
		host.preview(previewed(edits, landed));
		paint();
		if (edits.some(waiting) || behind()) timer = setTimeout(() => void refresh().catch(host.failed), POLL_MS);
	}

	async function queue(kind: string, payload: unknown): Promise<void> {
		const edit = await queueMapEdit(kind, payload);
		seen.add(edit.id);
		// Already published, as the public demo does in the page (demo/server.ts), so its map is there to load now.
		if (!waiting(edit)) return refresh();
		edits = [{ ...edit, payload: edit.payload ?? (payload as Record<string, unknown>) }, ...edits.filter((other) => other.id !== edit.id)];
		host.preview(previewed(edits, landed));
		paint();
		clearTimeout(timer);
		timer = setTimeout(() => void refresh().catch(host.failed), POLL_MS);
	}

	await refresh();
	host.ready(canEdit);
	return { queue, refresh, canEdit: () => canEdit };
}

export type Edits = Awaited<ReturnType<typeof createEdits>>;
