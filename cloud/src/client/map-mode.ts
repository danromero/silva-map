/**
 * Who owns the map's clicks, Esc and cursor right now: one answer every site asks. Until December 2 four places decided, each
 * with its own list of what to defer to, so a place name clicked while choosing a task's spot opened that place and dropped the
 * task form, an Add Pin click with a zone tool on also merged, split or took a trail, and Esc went to the zones and to the rest
 * of the page at once.
 *
 * The modes, the first one on winning: placing a pin and choosing a task's spot or trail (the most recent request, since
 * entering one leaves the other), moving names, splitting a trail, the zones panel, and plain browsing.
 */

export type MapMode = "add-pin" | "task-pick" | "labels" | "split" | "zones" | "browse";

const ORDER: Exclude<MapMode, "browse">[] = ["add-pin", "task-pick", "labels", "split", "zones"];

interface Source {
	on: () => boolean;
	/** True while a click places something, which the map shows with a crosshair. */
	crosshair?: () => boolean;
	/** Leaves the mode, for one that another request replaces. */
	leave?: () => void;
}

export function createMapMode(container: () => HTMLElement) {
	const sources = new Map<MapMode, Source>();

	const owner = (): MapMode => ORDER.find((mode) => sources.get(mode)?.on()) ?? "browse";

	/** The cursor the owner wants. Hover cursors elsewhere apply only while browsing, so they can't fight this one. */
	function sync(): void {
		const now = sources.get(owner());
		container().classList.toggle("placing", now?.crosshair?.() === true);
	}

	return {
		/** Tells this how to know a mode is on, and how to leave it. */
		add(mode: Exclude<MapMode, "browse">, source: Source): void {
			sources.set(mode, source);
		},
		owner,
		/** Entering a mode leaves any other that can be left, so two requests for a click never stand at once. */
		enter(mode: MapMode): void {
			for (const [other, source] of sources) if (other !== mode && source.on()) source.leave?.();
		},
		sync,
	};
}

export type MapModes = ReturnType<typeof createMapMode>;
