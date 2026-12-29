import { findMatches, type FindEntry } from "./find.ts";

/**
 * The search box at the top left, as Google Maps has it (plans/web-ui-plan.md, step 2). Clicked, a list drops down under it
 * with what was opened lately and the saved routes; typed into, it searches trails, places, routes, pins and neighbors.
 * `/` puts the cursor in it. What a chosen thing opens is main.ts's.
 */

const RECENT_KEY = "map-recent";
export const RECENT_LIMIT = 6;

export interface Section {
	group: string;
	entries: FindEntry[];
}

/** The id first, without its earlier place, and no more than the limit. */
export function remembered(recent: readonly string[], id: string, limit = RECENT_LIMIT): string[] {
	return [id, ...recent.filter((item) => item !== id)].slice(0, limit);
}

/** A saved list of ids, or none if it's damaged. */
export function restoredRecent(saved: unknown): string[] {
	return Array.isArray(saved) ? [...new Set(saved.filter((id): id is string => typeof id === "string"))].slice(0, RECENT_LIMIT) : [];
}

/** What the list shows: recent things still on the map, then the saved routes, before anything is typed; the matches after. */
export function sections(entries: readonly FindEntry[], query: string, recent: readonly string[]): Section[] {
	if (query.trim()) {
		const found: Section[] = [];
		for (const entry of findMatches(entries, query)) {
			if (found.at(-1)?.group !== entry.group) found.push({ group: entry.group, entries: [] });
			found.at(-1)!.entries.push(entry);
		}
		return found;
	}
	const byId = new Map(entries.map((entry) => [entry.id, entry]));
	const lately = recent.map((id) => byId.get(id)).filter((entry): entry is FindEntry => entry !== undefined);
	const routes = findMatches(entries, "").filter((entry) => entry.group === "Routes" && !recent.includes(entry.id));
	return [{ group: "Recent", entries: lately }, { group: "Routes", entries: routes }].filter((section) => section.entries.length > 0);
}

export interface SearchHost {
	entries: () => FindEntry[];
	/** Opens what was chosen: a trail's card, a place in the panel, a saved route or a pin. */
	go: (entry: FindEntry) => void;
	/** Fetches what the list shows that may be out of date, such as the saved routes, as it opens. */
	opening?: () => Promise<void>;
}

export function createSearch(host: SearchHost) {
	const box = document.getElementById("search")!;
	const input = document.getElementById("search-query") as HTMLInputElement;
	const list = document.getElementById("search-list")!;
	let recent: string[] = [];
	try {
		recent = restoredRecent(JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]"));
	} catch {
		// A private window, or a damaged list: start with none.
	}
	let shown: FindEntry[] = [];
	let active = -1;

	function remember(id: string): void {
		recent = remembered(recent, id);
		try {
			localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
		} catch {
			// Not kept, but still listed for this visit.
		}
	}

	function setOpen(open: boolean): void {
		list.hidden = !open;
		input.setAttribute("aria-expanded", String(open));
		if (!open) highlight(-1);
	}

	function highlight(index: number): void {
		active = index;
		list.querySelectorAll<HTMLElement>("[role=option]").forEach((row, i) => row.setAttribute("aria-selected", String(i === index)));
		const row = index >= 0 ? document.getElementById(`search-option-${index}`) : null;
		if (row) {
			input.setAttribute("aria-activedescendant", row.id);
			row.scrollIntoView({ block: "nearest" });
		} else input.removeAttribute("aria-activedescendant");
	}

	/** Draws the list for what's typed, and opens it if there's anything to show. A miss says so. */
	function render(): void {
		const found = sections(host.entries(), input.value, recent);
		shown = found.flatMap((section) => section.entries);
		active = -1;
		input.removeAttribute("aria-activedescendant");
		list.replaceChildren();
		if (found.length === 0 && input.value.trim()) {
			const empty = document.createElement("p");
			empty.textContent = "No matches.";
			list.append(empty);
		}
		let index = 0;
		for (const [n, section] of found.entries()) {
			const group = document.createElement("div");
			group.setAttribute("role", "group");
			group.setAttribute("aria-labelledby", `search-group-${n}`);
			const heading = document.createElement("h2");
			heading.id = `search-group-${n}`;
			heading.setAttribute("role", "presentation");
			heading.textContent = section.group;
			group.append(heading);
			for (const entry of section.entries) {
				const row = document.createElement("button");
				row.type = "button";
				row.id = `search-option-${index++}`;
				row.tabIndex = -1;
				row.setAttribute("role", "option");
				row.setAttribute("aria-selected", "false");
				const text = document.createElement("span");
				const name = document.createElement("span");
				name.textContent = entry.name;
				const meta = document.createElement("span");
				meta.className = "meta";
				meta.textContent = entry.meta;
				text.append(name, meta);
				if (entry.note) {
					const note = document.createElement("span");
					note.className = "meta note-preview";
					note.textContent = entry.note;
					text.append(note);
				}
				row.append(text);
				row.onclick = () => pick(entry);
				group.append(row);
			}
			list.append(group);
		}
		setOpen(document.activeElement === input && list.childElementCount > 0);
	}

	function pick(entry: FindEntry): void {
		remember(entry.id);
		input.value = "";
		setOpen(false);
		input.blur();
		host.go(entry);
	}

	input.onfocus = () => {
		render();
		void host.opening?.().then(() => { if (document.activeElement === input && active < 0) render(); });
	};
	input.oninput = render;
	input.onkeydown = (event) => {
		if (event.key === "ArrowDown" || event.key === "ArrowUp") {
			if (shown.length === 0) return;
			event.preventDefault();
			if (list.hidden) setOpen(true);
			const step = event.key === "ArrowDown" ? 1 : -1;
			highlight(active < 0 ? (step > 0 ? 0 : shown.length - 1) : (active + step + shown.length) % shown.length);
		} else if (event.key === "Enter") {
			// The highlighted row, or the best match for what's typed.
			const entry = shown[active] ?? (input.value.trim() ? shown[0] : undefined);
			if (entry) pick(entry);
		} else if (event.key === "Escape") {
			// The box's own: the map's Esc shouldn't also clear a route.
			event.stopPropagation();
			input.value = "";
			setOpen(false);
			input.blur();
		}
	};
	// The list closes when the cursor leaves the box, by a click on the map, Tab or anything else.
	box.addEventListener("focusout", (event) => { if (!box.contains(event.relatedTarget as Node | null)) setOpen(false); });
	// A click on a row keeps the cursor in the box until the row is chosen.
	list.addEventListener("mousedown", (event) => event.preventDefault());

	return {
		focus(): void {
			input.focus();
			input.select();
		},
		/** Something opened from the map, such as a place's name, is listed as recent too. */
		remember,
		/** Draws an open list again after the map or the routes change. */
		refresh(): void {
			if (!list.hidden && active < 0) render();
		},
	};
}

export type Search = ReturnType<typeof createSearch>;
