import type { LabelLayout } from "../labels.ts";
import type { LineCollection } from "../pending.ts";
import type { Map as MapView } from "maplibre-gl";
import { mapUrl } from "../map-files.ts";
import { defaults, opening, presetOf, presets, pigments, overlays, rad, clamp, type Point, type Style } from "./style.ts";
import { layers } from "./land.ts";
import "./view.css";

export function openPainting(map: MapView, trails: LineCollection, layout: LabelLayout & { terrain: number[] }) {
	const panel = document.createElement("dialog");
	panel.id = "painting";
	panel.setAttribute("aria-label", "Make a picture");
	panel.innerHTML = `<canvas aria-label="Illustrated landscape"></canvas>
	<div class="paint-bar"><button id="paint-done">Done</button>
	<select aria-label="Preset" id="paint-preset"></select>
	<button id="paint-controls">Adjust</button>
	<button id="paint-save">Export</button></div>
	<div class="paint-zoom"><button aria-label="Zoom out" id="paint-out">−</button><button id="paint-fit">Reset view</button><button aria-label="Zoom in" id="paint-in">+</button></div>
	<aside hidden><label>Season<select id="paint-season"></select></label>
	<label>Trails<select id="paint-trails"></select></label>
	<div id="paint-sliders"></div>
	<details><summary>Map details</summary></details>
	<label>PNG long edge<select id="paint-size"></select></label>
	<small>Seasons and inferred species are illustrative. Scale applies at the center across the view.</small></aside>
	<output role="status"></output>`;
	document.body.append(panel);
	const canvas = panel.querySelector("canvas")!,
		status = panel.querySelector("output")!,
		aside = panel.querySelector("aside")!;
	const el = (id: string) => panel.querySelector<HTMLElement>("#paint-" + id)!;
	const worker = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
	const urls = Object.fromEntries(
		["elevation.json", "elevation.bin", ...layers.map((l) => l + ".geojson")].map((f) => [f, mapUrl("native/" + f)]),
	);
	let style = { ...defaults },
		center = map.getCenter().toArray() as Point;
	const [west, south, east, north] = layout.terrain;
	const limit = () =>
		Math.min(
			(east - west) * 111320 * Math.cos(center[1] * rad),
			(((north - south) * 111320 * panel.clientWidth) / panel.clientHeight) * 0.76,
		);
	const home = () => (map.getCanvas().clientWidth * 40075017 * Math.cos(map.getCenter().lat * rad)) / (512 * 2 ** map.getZoom());
	let span = home(),
		busy = false,
		dirty = false,
		save = false;
	let initialized = false,
		paintedSpan = 0;
	const show = new Set<string>(opening);
	function draw() {
		nameStyle();
		panel.dataset.ready = "false";
		if (busy) {
			dirty = true;
			return;
		}
		busy = true;
		dirty = false;
		span = Math.min(span, limit());
		const exporting = save;
		save = false;
		const longEdge = Number((el("size") as HTMLSelectElement).value);
		const ratio = exporting ? longEdge / Math.max(panel.clientWidth, panel.clientHeight) : style.quality;
		const width = Math.round(panel.clientWidth * ratio);
		const height = Math.round(panel.clientHeight * ratio);
		status.textContent = exporting ? "Preparing PNG…" : "Painting…";
		(el("save") as HTMLButtonElement).disabled = true;
		worker.postMessage({
			source: initialized ? undefined : { urls, trails, places: layout.places },
			view: { width, height, center, span, style, show: [...show] },
			save: exporting,
		});
	}
	worker.onerror = () => {
		status.textContent = "Could not start the landscape renderer.";
	};
	worker.onmessage = ({ data }) => {
		busy = false;
		if (data.error) {
			status.textContent = data.error;
			return;
		}
		initialized = true;
		if (data.blob) {
			const link = document.createElement("a");
			link.href = URL.createObjectURL(data.blob);
			link.download = "landscape-" + style.season + ".png";
			link.click();
			setTimeout(() => URL.revokeObjectURL(link.href), 60000);
		} else if (!dirty) {
			canvas.width = data.bitmap.width;
			canvas.height = data.bitmap.height;
			const bitmap = canvas.getContext("bitmaprenderer");
			if (bitmap) bitmap.transferFromImageBitmap(data.bitmap);
			else {
				canvas.getContext("2d")!.drawImage(data.bitmap, 0, 0);
				data.bitmap.close();
			}
			paintedSpan = span;
			canvas.style.transform = "";
		} else data.bitmap.close();
		if (dirty) draw();
		else {
			status.textContent = "";
			panel.dataset.ready = "true";
			(el("save") as HTMLButtonElement).disabled = false;
		}
	};
	function menu(id: string, values: string[], change: (v: string) => void) {
		const select = el(id) as HTMLSelectElement;
		for (const value of values) select.add(new Option(value[0].toUpperCase() + value.slice(1).replace("-", " "), value));
		select.onchange = () => {
			change(select.value);
			draw();
		};
		return select;
	}
	const season = menu("season", Object.keys(pigments), (v) => (style.season = v as Style["season"]));
	const trail = menu("trails", ["natural", "enhanced", "technical", "hidden"], (v) => (style.trails = v));
	menu("size", ["4096", "8192"], () => {});
	const sliders: [keyof Style, string, number, number, number][] = [
		["elevation", "View angle", 40, 90, 1],
		["bearing", "Bearing", -180, 180, 1],
		["exaggeration", "Relief", 1, 2, 0.05],
		["fov", "Field of view", 0, 20, 1],
		["atmosphere", "Atmosphere", 0, 1, 0.05],
		["sun", "Sun bearing", 0, 360, 1],
		["altitude", "Sun height", 20, 75, 1],
		["ambient", "Ambient", 0.2, 0.8, 0.05],
		["shadows", "Shadows", 0, 1.5, 0.05],
		["density", "Woodland", 0, 1, 0.05],
		["evergreen", "Inferred pine & fir", 0, 1, 0.05],
		["variation", "Crown variation", 0, 0.5, 0.05],
		["canopyDetail", "Foliage", 0, 1.5, 0.1],
		["detail", "Terrain detail", 0, 2, 0.1],
		["brush", "Brushwork", 0, 1.5, 0.1],
		["pigment", "Pigment", 0, 1.5, 0.1],
		["reflections", "Reflections", 0, 1, 0.05],
		["seed", "Seed", 1, 9999, 1],
		["quality", "Preview resolution", 0.5, 2, 0.25],
	];
	function sync() {
		season.value = style.season;
		trail.value = style.trails;
		el("sliders").replaceChildren();
		for (const [k, title, min, max, step] of sliders) {
			const label = document.createElement("label"),
				input = document.createElement("input"),
				value = document.createElement("span");
			label.textContent = title;
			input.type = "range";
			input.min = String(min);
			input.max = String(max);
			input.step = String(step);
			value.textContent = input.value = String(style[k]);
			input.oninput = () => {
				value.textContent = input.value;
				Object.assign(style, { [k]: +input.value });
				draw();
			};
			label.append(input, value);
			el("sliders").append(label);
		}
		for (const k of ["relative", "streams"] as const) {
			const input = document.createElement("input"),
				label = document.createElement("label");
			label.textContent = k === "relative" ? "Camera-relative sun" : "Enhance streams";
			input.type = "checkbox";
			input.checked = style[k];
			input.onchange = () => {
				style[k] = input.checked;
				draw();
			};
			label.append(input);
			el("sliders").append(label);
		}
	}
	for (const name of overlays) {
		const label = document.createElement("label"),
			input = document.createElement("input");
		input.type = "checkbox";
		input.checked = show.has(name);
		label.textContent = name;
		label.append(input);
		input.onchange = () => {
			if (input.checked) show.add(name);
			else show.delete(name);
			draw();
		};
		panel.querySelector("details")!.append(label);
	}
	const preset = menu("preset", Object.keys(presets), (v) => {
		style = { ...defaults, ...presets[v] };
		sync();
	});
	// A changed style isn't the preset it began as, so the menu says Custom, which can't be chosen, until it matches one again.
	const custom = new Option("Custom", "");
	custom.disabled = custom.hidden = true;
	preset.add(custom);
	function nameStyle() {
		preset.value = presetOf(style) ?? "";
	}
	sync();
	el("controls").onclick = () => {
		aside.hidden = !aside.hidden;
		el("controls").setAttribute("aria-expanded", String(!aside.hidden));
	};
	el("done").onclick = () => panel.close();
	el("fit").onclick = () => {
		center = map.getCenter().toArray() as Point;
		span = home();
		draw();
	};
	el("save").onclick = () => {
		save = true;
		draw();
	};
	function zoom(f: number) {
		span = clamp(span * f, 70, limit());
		if (paintedSpan) canvas.style.transform = `scale(${paintedSpan / span})`;
		draw();
	}
	el("in").onclick = () => zoom(0.72);
	el("out").onclick = () => zoom(1 / 0.72);
	canvas.onwheel = (e) => {
		e.preventDefault();
		zoom(Math.exp(clamp(e.deltaY * 0.001, -0.4, 0.4)));
	};
	let drag: Point | undefined;
	canvas.onpointerdown = (e) => {
		drag = [e.clientX, e.clientY];
		canvas.setPointerCapture(e.pointerId);
	};
	canvas.onpointermove = (e) => {
		if (drag) canvas.style.transform = `translate(${e.clientX - drag[0]}px,${e.clientY - drag[1]}px)`;
	};
	canvas.onpointerup = (e) => {
		if (!drag) return;
		const dx = e.clientX - drag[0],
			dy = (e.clientY - drag[1]) / Math.sin(style.elevation * rad),
			a = style.bearing * rad,
			m = span / panel.clientWidth / 111320;
		center = [
			clamp(center[0] - ((dx * Math.cos(a) - dy * Math.sin(a)) * m) / Math.cos(center[1] * rad), west, east),
			clamp(center[1] + (dx * Math.sin(a) + dy * Math.cos(a)) * m, south, north),
		];
		drag = undefined;
		draw();
	};
	canvas.onpointercancel = () => {
		drag = undefined;
		canvas.style.transform = "";
	};
	panel.onclose = () => {
		window.removeEventListener("resize", draw);
		worker.terminate();
		panel.remove();
	};
	panel.showModal();
	window.addEventListener("resize", draw);
	draw();
}
