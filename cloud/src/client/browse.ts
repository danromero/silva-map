/**
 * Browse: one button for the lists, which are tabs over whichever of them is open. On a wide page (wide.css) they're a card
 * under the search box, with Layers beside it. On a phone, 480 px and narrower (phone.css), arranged as the iPhone app is,
 * they're a sheet over the bottom of the map that Layers opens in too, with a handle to drag. The card or sheet holds one thing
 * at a time, each still opened and filled by its own module. This watches which is showing and dresses the page to match, so
 * none of them has to know about it.
 */

/** Never matches where there is no page, as in the unit tests of modules that import this. */
const phone = typeof matchMedia === "function" ? matchMedia("(max-width: 480px)") : ({ matches: false } as MediaQueryList);
/** Up to this width a wide page has no room for Layers beside the lists' card (wide.css). */
const TIGHT = 711;
const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const shows = (id: string) => { const node = document.getElementById(id); return node !== null && !node.hidden; };

/** What the card or sheet has: a list with the tabs over it, one thing opened from a list or the map, or Layers on a phone. */
type Holds = "layers" | "list" | "detail";
const SHEETS = ["panel", "zones", "layers"];
/** Cards for what's picked on the map. On a phone one that opens puts the sheet away, which would cover it. */
const CARDS = ["route", "slope", "canopy", "crossing", "stand"];
const DETAILS = ["panel-detail", "hike-detail", "task-form", "task-view"];

function holds(): Holds | null {
	if (phone.matches && shows("layers")) return "layers";
	// Zones being edited are one thing, with their own Done, until that's over.
	if (shows("zones")) return shows("zones-actions") && shows("zones-save") ? "detail" : "list";
	if (!shows("panel")) return null;
	return DETAILS.some(shows) || !element("lists").querySelector('[aria-expanded="true"]') ? "detail" : "list";
}

function dress(): Holds | null {
	const now = holds(), body = document.body;
	if (now === null) {
		delete body.dataset.sheet;
		delete body.dataset.sheetFull;
		body.style.removeProperty("--sheet");
	} else body.dataset.sheet = now;
	return now;
}

/** Room to leave around a thing the map moves to: clear of the top row, and of the card at the left or the sheet at the bottom. */
export function mapPadding(): { top: number; bottom: number; left: number; right: number } {
	if (!phone.matches) {
		const right = Math.max(0, ...["panel", "zones", ...CARDS].filter(shows).map((id) => element(id).offsetLeft + element(id).offsetWidth));
		if (right && right + 280 < innerWidth) return { top: 92, bottom: 56, left: right + 40, right: 92 };
		// In a window too narrow to fit beside the cards, it goes over the bottom one.
		const covered = Math.max(32, ...CARDS.filter(shows).map((id) => innerHeight - element(id).offsetTop));
		return { top: 92, bottom: Math.max(0, Math.min(covered + 24, innerHeight - 92 - 80)), left: 56, right: 92 };
	}
	const height = innerHeight, top = 88;
	// offsetTop leaves out the slide the sheet opens with.
	const over = dress() === null ? CARDS.filter(shows).map((id) => element(id).offsetTop) : [element("sheet-head").offsetTop];
	const covered = Math.max(76, ...over.map((edge) => height - edge));
	return { top, bottom: Math.max(0, Math.min(covered + 24, height - top - 80)), left: 32, right: 32 };
}

export interface BrowseHost {
	closePanel: () => void;
	closeLayers: () => void;
	/** Asks for the spot a new pin goes. */
	addPin: () => void;
	/** After the card or sheet opens, closes or changes height, so names can move out from under it. */
	moved: () => void;
}

export function createBrowse(host: BrowseHost): void {
	const lists = element("lists"), head = element("sheet-head"), handle = element("sheet-handle");
	const browse = element("browse-button");
	const search = element<HTMLInputElement>("search-query"), menu = element("menu-button");
	let last = "list-button", before = dress();
	let movedTimer = 0;

	const settled = () => {
		clearTimeout(movedTimer);
		movedTimer = window.setTimeout(host.moved, 260); // After the sheet's slide.
	};
	const full = (on: boolean) => {
		document.body.toggleAttribute("data-sheet-full", on);
		document.body.style.removeProperty("--sheet");
		handle.setAttribute("aria-label", on ? "Shrink" : "Expand");
		settled();
	};
	function shut(...ids: string[]): void {
		if (ids.includes("layers") && shows("layers")) host.closeLayers();
		if (ids.includes("panel") && shows("panel")) host.closePanel();
		// Editing them, the first press only stops that. It asks about unsaved changes, and No leaves them where they are.
		if (ids.includes("zones") && shows("zones")) element("zones-close").click();
		if (ids.includes("zones") && shows("zones") && !shows("zones-save")) element("zones-close").click();
	}
	/** What can't stay open beside this. A wide page has room for everything but two in the card's place, or Layers over it. */
	function rivals(id: string): string[] {
		if (phone.matches) return SHEETS.filter((other) => other !== id);
		// Where the two share the left, a list leaves the room to what was picked. One thing open, such as a task being written, stays.
		if (CARDS.includes(id)) return innerWidth <= TIGHT && holds() === "list" ? ["panel", "zones"] : [];
		if (id === "layers") return innerWidth <= TIGHT ? ["panel", "zones"] : [];
		return [id === "panel" ? "zones" : "panel", ...(innerWidth <= TIGHT ? ["layers"] : [])];
	}

	phone.addEventListener("change", () => {
		if (phone.matches && (shows("panel") || shows("zones"))) shut("layers");
		before = dress();
	});

	const open = new Set([...SHEETS, ...CARDS].filter(shows));
	new MutationObserver(() => {
		for (const id of [...SHEETS, ...CARDS]) {
			if (!shows(id)) open.delete(id);
			else if (!open.has(id)) {
				open.add(id);
				shut(...rivals(id));
				if (id === "panel" && shows("zones")) host.closePanel();
			}
		}
		const now = dress();
		// Only when it differs: setting it is itself a change this sees.
		const listing = String(now === "list");
		if (browse.getAttribute("aria-expanded") !== listing) browse.setAttribute("aria-expanded", listing);
		if ((now === null) !== (before === null)) full(false);
		before = now;
	}).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["hidden", "aria-expanded"] });

	browse.onclick = () => {
		if (!phone.matches && holds() === "list") shut("panel", "zones");
		else (document.getElementById(last) ?? element("list-button")).click();
	};
	lists.addEventListener("click", (event) => {
		const tab = (event.target as Element).closest("button");
		if (!tab) return;
		last = tab.id;
		// The list's own button would close it. A tab that's already open stays.
		if (tab.getAttribute("aria-expanded") === "true" && holds() === "list") event.stopPropagation();
	}, { capture: true });
	element("sheet-close").onclick = () => (phone.matches ? shut(...SHEETS) : shut("panel", "zones"));
	element("panel-add").onclick = () => {
		if (phone.matches) host.closePanel();
		host.addPin();
	};

	// Typing needs the room: the keyboard covers the lower half. The sheet goes up at once, without its slide: Safari scrolls the
	// page to where the field is right now, and one still on its way up ends off the top of the screen.
	document.addEventListener("focusin", (event) => {
		const field = event.target as Element;
		if (!phone.matches || !field.matches("#panel :is(input, textarea)")) return;
		document.body.classList.add("sheet-dragging");
		full(true);
		field.getBoundingClientRect();
		requestAnimationFrame(() => { if (!dragging) document.body.classList.remove("sheet-dragging"); });
	});

	// While searching, the menu's place is Back's.
	let searching = false;
	menu.addEventListener("pointerdown", () => { searching = phone.matches && document.activeElement === search; });
	menu.addEventListener("click", (event) => {
		if (!searching) return;
		searching = false;
		event.stopImmediatePropagation();
		search.value = "";
		search.blur();
	}, { capture: true });

	// On a phone the handle and tabs drag the sheet: up to full, down to half, and down again to close. A tap on the handle does the first two.
	let from: { y: number; height: number; at: number } | null = null, dragging = false;
	handle.onclick = () => full(!document.body.hasAttribute("data-sheet-full"));
	head.addEventListener("pointerdown", (event) => {
		if (event.isPrimary && phone.matches) from = { y: event.clientY, height: innerHeight - head.offsetTop, at: performance.now() };
	});
	head.addEventListener("pointermove", (event) => {
		if (!from || !event.isPrimary) return;
		if (!dragging && Math.abs(event.clientY - from.y) < 6) return;
		if (!dragging) {
			dragging = true;
			head.setPointerCapture(event.pointerId);
			document.body.classList.add("sheet-dragging");
		}
		document.body.style.setProperty("--sheet", `${Math.max(68, Math.min(innerHeight - 76, from.height + from.y - event.clientY))}px`);
	});
	const drop = (event: PointerEvent) => {
		if (!from || !event.isPrimary) return;
		const { y, height, at } = from, wasDragging = dragging;
		from = null;
		dragging = false;
		document.body.classList.remove("sheet-dragging");
		if (!wasDragging) return;
		if (event.type === "pointercancel") return full(document.body.hasAttribute("data-sheet-full"));
		// Where it would come to rest: a flick goes further than the finger did.
		const moved = y - event.clientY, rest = height + moved + (moved / Math.max(1, performance.now() - at)) * 160;
		if (rest < innerHeight * 0.3) shut(...SHEETS);
		else full(rest > innerHeight * 0.68);
	};
	head.addEventListener("pointerup", drop);
	head.addEventListener("pointercancel", drop);
}
