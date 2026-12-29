import { site, slugOf } from "./site.ts";

interface SheetPage { part: string; page: number; needs: string[]; unless?: string[] }
interface Combination { first: number; layers: string[] }
export interface SheetIndex { revision: string; size: [number, number]; pages: SheetPage[]; key: Combination; notes: Combination }

const GROUPS: [string, string][][] = [
	[["distances", "Trail distances"], ["names", "Place names"], ["zones", "Zones"], ["crossings", "Crossings"]],
	[["meadows", "Meadows"], ["fields", "Neighbor fields"], ["buildings", "Buildings"], ["water", "Water"], ["walls", "Stone walls"], ["parcels", "Owned parcels"], ["neighbors", "Neighbor parcels"], ["terrain", "Terrain shading"], ["contours", "Contours"]],
	[["key", "Key"], ["scale", "Scale and north"], ["notes", "Notes"]],
];

export const PRINT_LAYERS = GROUPS.flat().map(([id]) => id);

/** The pages to stack, bottom first, for this set of hidden layers. */
export function sheetsFor(index: SheetIndex, hidden: ReadonlySet<string>): number[] {
	const on = (layer: string) => !hidden.has(layer);
	const pages = index.pages.filter((page) => page.needs.every(on) && !page.unless?.every(on)).map((page) => page.page);
	const variant = ({ first, layers }: Combination) => first + layers.reduce((mask, layer, bit) => mask + (hidden.has(layer) ? 2 ** bit : 0), 0);
	if (on("key")) pages.push(variant(index.key));
	if (on("notes")) pages.push(variant(index.notes));
	return pages;
}

/** Returns `reset`, for when a newly published map has replaced the sheets this has loaded. */
export function setUpPrint(): { reset: () => void } {
	const get = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
	const dialog = get<HTMLDialogElement>("print"), preview = get("print-preview"), status = get("print-status"), download = get<HTMLButtonElement>("print-download");
	const boxes = new Map<string, HTMLInputElement>();
	let shown: string | null = null, rendering = false, again = false;

	for (const group of GROUPS) {
		const set = document.createElement("fieldset");
		for (const [id, text] of group) {
			const label = document.createElement("label");
			const box = document.createElement("input");
			box.type = "checkbox";
			box.checked = true;
			box.onchange = () => void render();
			boxes.set(id, box);
			label.append(box, text);
			set.append(label);
		}
		get("print-layers").append(set);
	}

	// Loaded the first time someone opens this, so the map itself stays light.
	let loaded: Promise<{ lib: typeof import("pdf-lib"); index: SheetIndex; source: import("pdf-lib").PDFDocument }> | undefined;
	const load = () => (loaded ??= (async () => {
		const [lib, index, bytes] = await Promise.all([
			import("pdf-lib"),
			fetch("/print/hosted-sheets.json").then((response) => response.json()) as Promise<SheetIndex>,
			fetch("/print/hosted-sheets.pdf").then((response) => response.arrayBuffer()),
		]);
		return { lib, index, source: await lib.PDFDocument.load(bytes) };
	})());

	async function compose(hidden: Set<string>): Promise<Uint8Array> {
		const { lib, index, source } = await load();
		const out = await lib.PDFDocument.create();
		const name = site().name;
		out.setTitle(name ? `${name} - Trail Map` : "Trail Map");
		const page = out.addPage(index.size);
		for (const sheet of await out.embedPdf(source, sheetsFor(index, hidden))) page.drawPage(sheet);
		return out.save();
	}

	// Drawn here rather than left to the browser's PDF viewer, which Safari and phones won't show inside a page.
	let drawer: Promise<typeof import("pdfjs-dist")> | undefined;
	const loadDrawer = () => (drawer ??= (async () => {
		const [pdfjs, worker] = await Promise.all([import("pdfjs-dist"), import("pdfjs-dist/build/pdf.worker.min.mjs?url")]);
		pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
		return pdfjs;
	})());

	async function show(bytes: Uint8Array): Promise<void> {
		const pdfjs = await loadDrawer();
		// The drawer takes ownership of what it's given, and these bytes are also the download.
		const document_ = await pdfjs.getDocument({ data: bytes.slice(), isEvalSupported: false }).promise;
		try {
			const page = await document_.getPage(1);
			const whole = page.getViewport({ scale: 1 });
			const fit = Math.min((preview.clientWidth || innerWidth) / whole.width, (preview.clientHeight || innerHeight) / whole.height);
			const viewport = page.getViewport({ scale: fit * Math.min(devicePixelRatio, 2) });
			const canvas = document.createElement("canvas");
			canvas.width = Math.floor(viewport.width);
			canvas.height = Math.floor(viewport.height);
			await page.render({ canvasContext: canvas.getContext("2d")!, viewport }).promise;
			// The old page stays up until this one is drawn, so a toggle doesn't flash blank.
			preview.replaceChildren(canvas);
		} finally {
			void document_.destroy();
		}
	}

	async function render(): Promise<void> {
		// One at a time. Toggles made during it are covered by a single follow-up.
		if (rendering) { again = true; return; }
		rendering = true;
		download.disabled = true;
		status.textContent = "Rendering…";
		const hidden = new Set([...boxes].filter(([, box]) => !box.checked).map(([id]) => id));
		let ready = false;
		try {
			const bytes = await compose(hidden);
			const url = URL.createObjectURL(new Blob([bytes as BlobPart], { type: "application/pdf" }));
			if (shown) URL.revokeObjectURL(shown);
			shown = url;
			ready = true;
			download.dataset.bytes = String(bytes.length);
			// The PDF is good even if the picture of it can't be drawn, so it can still be downloaded.
			status.textContent = await show(bytes).then(() => "", () => "Preview unavailable. Download still works.");
		} catch {
			loaded = undefined;
			status.textContent = "Couldn’t make the PDF. Change a layer to retry.";
		}
		rendering = false;
		if (again) { again = false; void render(); return; }
		// After a failure the last preview no longer matches the boxes, so it can't be downloaded.
		download.disabled = !ready;
	}

	get("pdf-button").onclick = () => {
		dialog.showModal();
		void render();
	};
	get("print-close").onclick = () => dialog.close();
	download.onclick = () => {
		if (!shown) return;
		const link = document.createElement("a");
		link.href = shown;
		link.download = site().name ? `${slugOf(site().name)}-trail-map.pdf` : "trail-map.pdf";
		link.click();
	};
	return { reset: () => { loaded = undefined; } };
}
