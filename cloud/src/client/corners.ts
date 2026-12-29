import { Marker, type Map as MapView } from "maplibre-gl";

/**
 * The map's corners, as Google Maps has them (plans/web-ui-plan.md, step 1): Layers at the bottom left, or the top right on a
 * phone; Locate, zoom and the scale at the bottom right; the menu at the top right with the account, PDF, Edit Labels and
 * Sign Out. What's inside Layers is layers.ts's.
 */

const FEET_PER_METER = 3.28084;
const SCALE_WIDTH = 80;

/** A round step of 1, 2 or 5 times a power of ten, no larger than the value. */
function step(value: number): number {
	const power = 10 ** Math.floor(Math.log10(value));
	const lead = value / power;
	return Number(((lead >= 5 ? 5 : lead >= 2 ? 2 : 1) * power).toPrecision(1));
}

/** The scale bar for meters per pixel: feet up to a thousand, then miles, at most `width` pixels long. */
export function scaleFor(metersPerPixel: number, width = SCALE_WIDTH): { text: string; width: number } {
	const feet = metersPerPixel * width * FEET_PER_METER;
	if (feet < 1000) {
		const shown = step(feet);
		return { text: `${shown} ft`, width: Math.round((width * shown) / feet) };
	}
	const miles = feet / 5280, shown = step(miles);
	return { text: `${shown} mi`, width: Math.round((width * shown) / miles) };
}

/** Whether a spot is inside the map's terrain, the only ground it can show. */
export function onMap([west, south, east, north]: [number, number, number, number], longitude: number, latitude: number): boolean {
	return longitude >= west && longitude <= east && latitude >= south && latitude <= north;
}

export interface CornersHost {
	map: MapView;
	say: (text: string) => void;
	/** West, south, east, north: where the map stops. */
	terrain: [number, number, number, number];
}

export function createCorners({ map, say, terrain }: CornersHost) {
	const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
	const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

	/** Layers and the menu open from their buttons, one at a time, since on a phone both open at the top right. */
	function popover(buttonId: string, panelId: string) {
		const button = element<HTMLButtonElement>(buttonId), panel = element(panelId);
		const set = (open: boolean) => {
			panel.hidden = !open;
			button.setAttribute("aria-expanded", String(open));
		};
		return { button, panel, set, open: () => !panel.hidden };
	}
	const layers = popover("layers-button", "layers");
	const menu = popover("menu-button", "menu");
	layers.button.onclick = () => { menu.set(false); layers.set(!layers.open()); };
	// Zones opens at the left too. Where there's no room for Layers beside it (style.css), Layers goes away.
	element("zones-button").addEventListener("click", () => { if (innerWidth <= 680) layers.set(false); });
	menu.button.onclick = () => { layers.set(false); menu.set(!menu.open()); };
	// The menu's items each start something, so choosing one puts the menu away. A click anywhere else does too. Layers
	// stays open while the map is moved or clicked, so a switch can be tried against the view.
	menu.panel.addEventListener("click", (event) => { if ((event.target as Element).closest("button, a")) menu.set(false); });
	document.addEventListener("pointerdown", (event) => {
		const target = event.target as Node;
		if (menu.open() && !menu.panel.contains(target) && !menu.button.contains(target)) menu.set(false);
	});

	// Locate: where the phone or computer says it is, with a dot, if that's on the map.
	const locate = element<HTMLButtonElement>("locate");
	let you: Marker | undefined;
	locate.onclick = () => {
		if (!("geolocation" in navigator)) return say("This browser can't find your location.");
		locate.disabled = true;
		navigator.geolocation.getCurrentPosition((position) => {
			locate.disabled = false;
			const { longitude, latitude } = position.coords;
			if (!onMap(terrain, longitude, latitude)) {
				you?.remove();
				return say("You're outside the map, so it stays where it is.");
			}
			if (!you) {
				const dot = document.createElement("div");
				dot.className = "you-here";
				dot.setAttribute("aria-label", "You are here");
				you = new Marker({ element: dot });
			}
			you.setLngLat([longitude, latitude]).addTo(map);
			map.easeTo({ center: [longitude, latitude], zoom: Math.max(map.getZoom(), 17), duration: reduced() ? 0 : 600 });
		}, (error) => {
			locate.disabled = false;
			say(error.code === error.PERMISSION_DENIED ? "Location is off for this site." : "Couldn't find your location.");
		}, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
	};

	// Zoom, for a mouse without a wheel. A phone pinches, so these are hidden there.
	const zoomIn = element<HTMLButtonElement>("zoom-in"), zoomOut = element<HTMLButtonElement>("zoom-out");
	zoomIn.onclick = () => map.zoomIn({ duration: reduced() ? 0 : 250 });
	zoomOut.onclick = () => map.zoomOut({ duration: reduced() ? 0 : 250 });

	const scale = element("scale"), bar = scale.firstElementChild as HTMLElement;
	function update(): void {
		const zoom = map.getZoom();
		zoomIn.disabled = zoom >= map.getMaxZoom() - 0.01;
		zoomOut.disabled = zoom <= map.getMinZoom() + 0.01;
		const y = map.getContainer().clientHeight / 2;
		const meters = map.unproject([0, y]).distanceTo(map.unproject([100, y])) / 100;
		const shown = scaleFor(meters);
		bar.textContent = shown.text;
		bar.style.width = `${shown.width}px`;
	}
	map.on("move", update);
	map.on("resize", update);
	map.once("load", update);

	return {
		closeLayers: () => layers.set(false),
		/** Who's signed in, at the top of the menu. */
		account(email: string): void {
			const line = element("menu-account");
			line.textContent = email;
			line.hidden = !email;
		},
		/** Esc puts away the menu or Layers, if one is open, and says so. */
		escape(): boolean {
			if (menu.open()) { menu.set(false); menu.button.focus(); return true; }
			if (layers.open()) { layers.set(false); layers.button.focus(); return true; }
			return false;
		},
	};
}
