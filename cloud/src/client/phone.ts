/**
 * A phone's layout, 480 px and narrower (phone.css), arranged as the iPhone app is: search and Locate along the top, Layers,
 * Browse and 3D along the bottom, and everything else in a sheet that opens over the bottom of the map. The lists that are
 * buttons on a wide page are the sheet's tabs. The sheet holds one thing at a time: the panel, Zones or Layers, each still
 * opened and filled by its own module. This watches which is showing and dresses the sheet to match, so none of them has to
 * know about it. A wider page never sees any of this.
 */

/** Never matches where there is no page, as in the unit tests of modules that import this. */
const phone = typeof matchMedia === "function" ? matchMedia("(max-width: 480px)") : ({ matches: false } as MediaQueryList);
const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const shows = (id: string) => { const node = document.getElementById(id); return node !== null && !node.hidden; };

/** What the sheet has: Layers, a list with the tabs over it, or one thing opened from a list or the map. */
type Holds = "layers" | "list" | "detail";
const SHEETS = ["panel", "zones", "layers"];
/** Cards that sit over the bottom row of buttons. One that opens puts the sheet away, which would cover it. */
const CARDS = ["route", "slope", "canopy", "crossing", "stand"];
const DETAILS = ["panel-detail", "hike-detail", "task-form", "task-view"];

function holds(): Holds | null {
	if (!phone.matches) return null;
	if (shows("layers")) return "layers";
	if (shows("zones")) return "list";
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

/** Room to leave around a thing the map moves to on a phone: under the search box and over the sheet. Null on a wider page. */
export function phonePadding(): { top: number; bottom: number; left: number; right: number } | null {
	if (!phone.matches) return null;
	const height = innerHeight, top = 88;
	// offsetTop leaves out the slide the sheet opens with.
	const over = dress() === null ? CARDS.filter(shows).map((id) => element(id).offsetTop) : [element("sheet-head").offsetTop];
	const covered = Math.max(76, ...over.map((edge) => height - edge));
	return { top, bottom: Math.max(0, Math.min(covered + 24, height - top - 80)), left: 32, right: 32 };
}

/** What names keep clear of on a phone, besides what every page has. */
export function phoneCovers(): HTMLElement[] {
	return phone.matches ? ["search", "locate", "sheet-head", "zones"].filter(shows).map((id) => element(id)) : [];
}

export interface PhoneHost {
	closePanel: () => void;
	closeLayers: () => void;
	/** Asks for the spot a new pin goes. */
	addPin: () => void;
	/** After the sheet opens, closes or changes height, so names can move out from under it. */
	moved: () => void;
}

export function createPhone(host: PhoneHost): void {
	const lists = element("lists"), row = element("sheet-row"), head = element("sheet-head"), handle = element("sheet-handle");
	const browse = element("browse-button"), home = browse.parentElement!;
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
		if (ids.includes("zones") && shows("zones")) element("zones-close").click();
	}

	const arrange = () => {
		if (phone.matches) row.prepend(lists);
		else home.append(lists);
		before = dress();
	};
	arrange();
	phone.addEventListener("change", arrange);

	const open = new Set([...SHEETS, ...CARDS].filter(shows));
	new MutationObserver(() => {
		if (!phone.matches) return;
		for (const id of [...SHEETS, ...CARDS]) {
			if (!shows(id)) open.delete(id);
			else if (!open.has(id)) {
				open.add(id);
				shut(...SHEETS.filter((other) => other !== id));
			}
		}
		const now = dress();
		// Only when it differs: setting it is itself a change this sees.
		const listing = String(now === "list");
		if (browse.getAttribute("aria-expanded") !== listing) browse.setAttribute("aria-expanded", listing);
		if ((now === null) !== (before === null)) full(false);
		before = now;
	}).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["hidden", "aria-expanded"] });

	browse.onclick = () => (document.getElementById(last) ?? element("list-button")).click();
	lists.addEventListener("click", (event) => {
		const tab = (event.target as Element).closest("button");
		if (!tab || !phone.matches) return;
		last = tab.id;
		// A wide page's button closes its own list. A tab that's already open stays.
		if (tab.getAttribute("aria-expanded") === "true" && holds() === "list") event.stopPropagation();
	}, { capture: true });
	element("sheet-close").onclick = () => shut(...SHEETS);
	element("panel-add").onclick = () => { host.closePanel(); host.addPin(); };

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

	// The handle and tabs drag the sheet: up to full, down to half, and down again to close. A tap on the handle does the first two.
	let from: { y: number; height: number; at: number } | null = null, dragging = false;
	handle.onclick = () => full(!document.body.hasAttribute("data-sheet-full"));
	head.addEventListener("pointerdown", (event) => {
		if (event.isPrimary) from = { y: event.clientY, height: innerHeight - head.offsetTop, at: performance.now() };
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
