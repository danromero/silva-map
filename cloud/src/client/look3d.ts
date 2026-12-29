import type { ExpressionSpecification, GeoJSONSource, Map as MapView, PointLike } from "maplibre-gl";

/**
 * The 3D view's trails and names: look B of the trails-and-labels mockup, Dan's pick on December 2 (prototypes/trails-labels).
 * While tilted, a trail is a brown line on a wide sand lane, the woods stand back from it (TRAIL_CLEARING_M in trees3d.ts), and
 * each name is a card on a short stem to its spot. The cards are MapLibre symbols, so MapLibre stands each on the ground, hides it
 * behind a hill, and lets the more important name win where two would overlap; the page's own names, placed for the flat map,
 * step aside. Flat, everything is as the package draws it.
 */

export const CARDS = "place-cards";
const TRAIL_LAYERS = ["trail-halo", "trail", "trail-link"] as const;
type Theme = "light" | "dark";
type TrailLayer = (typeof TRAIL_LAYERS)[number];
type LinePaint = { "line-color"?: string; "line-width"?: number | ExpressionSpecification };

const zoomed = (stops: [number, number][]): ExpressionSpecification => ["interpolate", ["linear"], ["zoom"], ...stops.flat()];
const LANE: Record<Theme, { lane: string; line: string }> = { light: { lane: "#ece3c8", line: "#5b4a36" }, dark: { lane: "#5c5240", line: "#ece3c8" } };

/** The trail layers' paint while tilted. */
export function trailPaint(theme: Theme): Record<TrailLayer, LinePaint> {
	const line = { "line-color": LANE[theme].line, "line-width": zoomed([[14, 2], [16, 2.4], [19, 3.4]]) };
	return { "trail-halo": { "line-color": LANE[theme].lane, "line-width": zoomed([[14, 8], [16, 12], [19, 22]]) }, trail: line, "trail-link": line };
}

/** Which name wins where two cards would overlap: the lower first. */
export const RANK: Record<string, number> = { meadow: 1, structure: 2, crossing: 3, landmark: 3, neighbor_field: 4, parcel: 5 };
const NEIGHBOR = new Set(["neighbor_field", "parcel"]);

export interface Card { id: string; name: string; kind: string; anchor: number[] }
export interface CardColors { ink: string; paper: string; neighbor_label: string }

/** The cards' grounds by kind, and their edge and shadow; text and stems take the map's ink. */
const FACE: Record<Theme, { card: string; meadow: string; neighbor: string; edge: string; shadow: string }> = {
	light: { card: "#fffef9", meadow: "#f7f5d8", neighbor: "#eef0e4", edge: "rgba(53,46,39,0.22)", shadow: "rgba(0,0,0,0.18)" },
	dark: { card: "#3a4234", meadow: "#46462f", neighbor: "#353c30", edge: "rgba(232,233,217,0.22)", shadow: "rgba(0,0,0,0.45)" },
};
const CARD_H = 24, STEM = 12, DOT = 2.5, PAD = 8, MARGIN = 2;
/** The image's bottom is this far under the dot's middle, so `icon-offset` puts the dot on the spot. */
const DOT_DROP = 4;

/** A card on its stem, drawn at `ratio` device pixels per CSS pixel: a capsule with the name, a stem down, a dot at its foot. */
export function drawCard(card: Card, theme: Theme, colors: CardColors, font: string, ratio: number): ImageData {
	const measure = document.createElement("canvas").getContext("2d")!;
	measure.font = `600 12px ${font}`;
	const width = Math.ceil(measure.measureText(card.name).width) + PAD * 2;
	const dotY = MARGIN + CARD_H + STEM + DOT - 0.5, w = width + MARGIN * 2, h = dotY + DOT_DROP;
	const canvas = document.createElement("canvas");
	canvas.width = w * ratio;
	canvas.height = h * ratio;
	const ctx = canvas.getContext("2d")!, face = FACE[theme], mid = MARGIN + width / 2;
	ctx.scale(ratio, ratio);
	ctx.shadowColor = face.shadow;
	ctx.shadowBlur = 3;
	ctx.shadowOffsetY = 1;
	ctx.beginPath();
	ctx.roundRect(MARGIN, MARGIN, width, CARD_H, CARD_H / 2);
	ctx.fillStyle = card.kind === "meadow" ? face.meadow : NEIGHBOR.has(card.kind) ? face.neighbor : face.card;
	ctx.fill();
	ctx.shadowColor = "transparent";
	ctx.strokeStyle = face.edge;
	ctx.lineWidth = 1;
	ctx.stroke();
	ctx.beginPath();
	ctx.moveTo(mid, MARGIN + CARD_H);
	ctx.lineTo(mid, MARGIN + CARD_H + STEM);
	ctx.strokeStyle = colors.ink;
	ctx.lineWidth = 1.5;
	ctx.stroke();
	ctx.beginPath();
	ctx.arc(mid, dotY, DOT, 0, Math.PI * 2);
	ctx.fillStyle = colors.ink;
	ctx.fill();
	ctx.font = measure.font;
	ctx.textBaseline = "middle";
	ctx.textAlign = "center";
	ctx.fillStyle = NEIGHBOR.has(card.kind) ? colors.neighbor_label : colors.ink;
	ctx.fillText(card.name, mid, MARGIN + CARD_H / 2 + 0.5);
	return ctx.getImageData(0, 0, canvas.width, canvas.height);
}

export interface Look3dHost {
	map: MapView;
	theme: () => Theme;
	colors: () => CardColors;
	font: () => string;
	/** Whether a card under the pointer would open on a click, which only plain browsing does (map-mode.ts). */
	canHover: () => boolean;
}

export function createLook3d({ map, theme, colors, font, canHover }: Look3dHost) {
	// The trail layers' own paint while the 3D look is on this style, to put back when flat; null when it's off.
	let saved: Partial<Record<TrailLayer, LinePaint>> | null = null;
	let cardsKey = "", cardCount = 0;
	const ratio = Math.min(3, Math.max(2, Math.ceil(globalThis.devicePixelRatio || 1)));

	// A new style starts flat, with its own paint and none of the cards' images.
	map.on("style.load", () => {
		saved = null;
		cardsKey = "";
		cardCount = 0;
	});
	map.on("mouseenter", CARDS, () => { if (canHover()) map.getCanvas().style.cursor = "pointer"; });
	map.on("mouseleave", CARDS, () => { map.getCanvas().style.cursor = ""; });

	/** On while tilted. */
	function apply(on: boolean): void {
		if (on && !saved) {
			const paint = trailPaint(theme());
			saved = {};
			for (const id of TRAIL_LAYERS) {
				if (!map.getLayer(id)) continue;
				const names = Object.keys(paint[id]) as (keyof LinePaint)[];
				saved[id] = Object.fromEntries(names.map((name) => [name, map.getPaintProperty(id, name)]));
				for (const name of names) map.setPaintProperty(id, name, paint[id][name]);
			}
		} else if (!on && saved) {
			for (const [id, paint] of Object.entries(saved)) {
				if (map.getLayer(id)) for (const name of Object.keys(paint) as (keyof LinePaint)[]) map.setPaintProperty(id, name, paint[name]);
			}
			saved = null;
		}
		if (!on) {
			if (map.getLayer(CARDS)) map.removeLayer(CARDS);
			if (map.getSource(CARDS)) map.removeSource(CARDS);
			cardsKey = "";
			cardCount = 0;
		}
	}

	/** The names showing now, as cards; only while tilted. */
	function setCards(cards: Card[]): void {
		const look = theme(), key = `${look} ${cards.map((card) => `${card.id}=${card.name}`).join("|")}`;
		if (key === cardsKey && map.getSource(CARDS)) return;
		const ink = colors(), face = font();
		const features = cards.map((card) => {
			const icon = `card:${look}:${card.kind}:${card.name}`;
			if (!map.hasImage(icon)) map.addImage(icon, drawCard(card, look, ink, face, ratio), { pixelRatio: ratio });
			return { type: "Feature" as const, geometry: { type: "Point" as const, coordinates: card.anchor }, properties: { id: card.id, icon, rank: RANK[card.kind] ?? 6 } };
		});
		const data = { type: "FeatureCollection" as const, features };
		const source = map.getSource(CARDS) as GeoJSONSource | undefined;
		if (source) source.setData(data);
		else {
			map.addSource(CARDS, { type: "geojson", data });
			map.addLayer({
				id: CARDS, type: "symbol", source: CARDS,
				layout: {
					"icon-image": ["get", "icon"], "icon-anchor": "bottom", "icon-offset": [0, DOT_DROP],
					"icon-pitch-alignment": "viewport", "icon-rotation-alignment": "viewport", "icon-allow-overlap": false, "icon-padding": 4,
					"symbol-sort-key": ["get", "rank"], "symbol-z-order": "source",
				},
			});
		}
		cardsKey = key;
		cardCount = cards.length;
	}

	/** The place whose card is under a click, if any. */
	function cardAt(point: PointLike): string | undefined {
		if (!map.getLayer(CARDS)) return undefined;
		return map.queryRenderedFeatures(point, { layers: [CARDS] })[0]?.properties?.id as string | undefined;
	}

	// For the browser checks.
	(globalThis as unknown as { mapLook3d: () => unknown }).mapLook3d = () => ({ trails: saved !== null, cards: cardCount, layer: !!map.getLayer(CARDS) });

	return { apply, setCards, cardAt };
}

export type Look3d = ReturnType<typeof createLook3d>;
