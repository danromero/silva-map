import type { Camera } from "./render.ts";
import { clamp, hash, noise, rad, rgb, sunlight, type Style } from "./style.ts";

type Context = OffscreenCanvasRenderingContext2D;
const size = 100;
// Bleed room for outer dabs and the low branches of wide pines.
const inset = 0.82;
const variants = 12;
const tones = 8;
const colors = 5;

// Each atlas cell contains one crown. Paint the back boughs first and finish with broken
// groups of sunlit marks. Only the pigment and light change across a row of tones.
function stamp(ctx: Context, s: Style, kind: number, variant: number, tone: number) {
	const pine = kind === colors - 1,
		winter = s.season === "winter",
		bare = !pine && (winter || (s.season === "late-fall" && variant < 9));
	const [a, b] = sunlight(s),
		cs = Math.cos(s.bearing * rad),
		sn = Math.sin(s.bearing * rad);
	const lx = a * cs + b * sn,
		ly = (b * cs - a * sn) * Math.sin(s.elevation * rad) - Math.cos(s.elevation * rad) * Math.tan(s.altitude * rad);
	const swatch = s.palette[s.season][pine ? 3 : 2];
	const base = rgb(!pine && s.season === "autumn" ? [0x768045, swatch, 0xb88b45, 0x994733][kind] : swatch);
	let seq = 0;
	const rand = () => hash(++seq, variant + 31 * (pine ? 1 : 0), s.seed);
	const intensity = 0.43 + tone * 0.145;
	const ink = (l: number, snow = false) => {
		const energy = Math.max(0.12, intensity * (0.95 + l * 0.78));
		const warm = (kind - 1.5) * s.pigment * (pine ? 0 : 1);
		const color = base.map((v, k) => {
			const tint = [6, 1, -4][k] * warm;
			const value = (v + tint) * energy ** (1 / 2.2) + (energy - 1) * [11, 4, -10][k];
			return Math.round(clamp(snow ? [163, 180, 182][k] + l * 34 : value, 24, 244));
		});
		ctx.fillStyle = `rgb(${color.join(",")})`;
	};
	function dab(x: number, y: number, w: number, h: number, angle: number) {
		ctx.beginPath();
		for (let i = 0; i < 9; i++) {
			const t = (i * 2 * Math.PI) / 9,
				r = 0.73 + rand() * 0.45;
			const u = r * w * Math.cos(t),
				v = r * h * Math.sin(t);
			ctx.lineTo(x + u * Math.cos(angle) - v * Math.sin(angle), y + u * Math.sin(angle) + v * Math.cos(angle));
		}
		ctx.closePath();
		ctx.fill();
	}
	if (bare) {
		ctx.strokeStyle = winter ? "#595960" : "#4d4237";
		ctx.lineCap = "round";
		function twig(x: number, y: number, angle: number, length: number, n: number) {
			const u = x + length * Math.cos(angle),
				v = y + length * Math.sin(angle);
			ctx.lineWidth = n * 0.43;
			ctx.beginPath();
			ctx.moveTo(x, y);
			ctx.lineTo(u, v);
			ctx.stroke();
			if (n > 1) for (const side of [-1, 1]) twig(u, v, angle + side * (0.22 + rand() * 0.74), length * 0.68, n - 1);
		}
		for (let i = 0; i < 9; i++) twig(0, 9, rand() * Math.PI * 2, 9 + rand() * 7, 4);
		return;
	}
	if (pine) {
		const lean = (rand() - 0.5) * 13;
		for (let i = 0; i < 78; i++) {
			const t = i / 78,
				angle = i * 2.4 + rand() * 0.7;
			const reach = (1 - t * (0.64 + variant * 0.024)) * (24 + rand() * 22);
			const x = Math.cos(angle) * reach,
				y = Math.sin(angle) * reach * 0.38 + 5;
			const y0 = 22 - 62 * t,
				light = (0.84 * (x * lx + y * ly)) / reach + 0.46 * t - 0.22;
			ink(-0.88);
			dab(lean * t, y0, 10 - 7 * t, 14 - 9 * t, 0);
			for (let j = 0; j < 6; j++) {
				const f = (j + 1) / 6;
				ink(light + f * 0.62 - 0.28 + rand() * 0.22, winter && j > 3 && light > (variant % 4) * 0.15 - 0.14);
				dab(lean * t + x * f, y0 + y * f, reach * 0.28, 2 + reach * 0.09, Math.atan2(y, x) + (rand() - 0.5) * 0.6);
			}
		}
	} else {
		ink(-0.94);
		dab(0, 0, 36, 37, rand() * 3);
		for (let i = 0; i < 25; i++) {
			const angle = i * 2.4 + rand() * 0.7,
				dist = (1 - i / 29) * (24 + rand() * 10);
			const x = dist * Math.cos(angle),
				y = dist * Math.sin(angle),
				r = 9 + rand() * 9;
			const value = (x * lx + y * ly) / 38 + 0.46 - dist / 45 + rand() * 0.32;
			ink(value - 0.54);
			dab(x, y, r * 1.17, r, angle);
			for (let j = 0; j < 18; j++) {
				const u = rand() * 2 - 1,
					v = rand() * 2 - 1;
				const light = value + 0.36 * (u * lx + v * ly) + s.brush * (rand() - 0.5) * 0.35;
				ink(light);
				dab(x + r * u * 0.79, y + r * v * 0.75, r * (0.25 + rand() * 0.32), r * (0.13 + rand() * 0.27), angle + rand());
			}
		}
	}
}

let previous = "",
	atlas: OffscreenCanvas,
	clusters: OffscreenCanvas;
function brushes(s: Style) {
	const key = JSON.stringify([s.season, s.palette, s.seed, s.sun, s.relative, s.bearing, s.elevation, s.altitude, s.brush, s.pigment]);
	if (key !== previous) {
		atlas = new OffscreenCanvas(size * tones, size * colors * variants);
		const ctx = atlas.getContext("2d", { willReadFrequently: true })!;
		for (let i = 0; i < colors * variants; i++)
			for (let j = 0; j < tones; j++) {
				ctx.setTransform(1, 0, 0, 1, size * (j + 0.5), size * (i + 0.5));
				ctx.save();
				ctx.beginPath();
				ctx.rect(-49, -49, 98, 98);
				ctx.clip();
				ctx.scale(inset, inset);
				stamp(ctx, s, Math.floor(i / variants), i % variants, j);
				ctx.restore();
			}
		// Prefilter the same shapes for the distant canopy. Blend through the
		// intermediate scale instead of changing which trees are present.
		clusters = new OffscreenCanvas(atlas.width / 5, atlas.height / 5);
		const small = clusters.getContext("2d", { willReadFrequently: true })!;
		small.imageSmoothingQuality = "high";
		small.drawImage(atlas, 0, 0, clusters.width, clusters.height);
		previous = key;
	}
	return atlas;
}

export function woodland(ctx: Context, cam: Camera) {
	const { land, view, c, s, scale } = cam,
		{ width, height, style } = view;
	if (!style.density) return;
	const sheet = brushes(style),
		[sx, sy] = sunlight(style);
	const lx = sx * c + sy * s,
		ly = sy * c - sx * s;
	const visible = [];
	for (const [key, chunk] of land.chunks) {
		const u = ((key % 65536) + 0.5) * 100 - cam.x,
			v = (Math.floor(key / 65536) + 0.5) * 100 - cam.y;
		const lateral = u * c + v * s,
			distance = v * c - u * s;
		if (Math.abs(lateral) > (view.span * (1 - distance * cam.factor)) / 2 + 120) continue;
		for (const t of chunk) {
			const { x, y, id, height: h } = t;
			if (hash(id, 8, style.seed) > style.density) continue;
			const d = (y - cam.y) * c - (x - cam.x) * s;
			const k = scale / (1 - d * cam.factor);
			if (k <= 0) continue;
			const [px, py] = cam.project(x, y);
			if (px < -24 * k || px > width + 24 * k || py < -40 * k || py > height + 60 * k) continue;
			const local = noise(x / 47, y / 47, style.seed);
			const stand = land.mask[land.maskAt(x, y) + 1];
			const ratio = stand > 180 ? 0.66 : stand > 0 ? 0.27 : style.evergreen;
			const pine = t.kind ?? hash(id, 2, style.seed) * 0.52 + local * 0.48 < ratio;
			const edge = land.sample(land.vegetation, x, y);
			const taper = edge < 0 ? 1 : 0.76 + 0.24 * clamp(edge / 14);
			const r = taper * clamp(t.radius, 1, 12) * (1.25 + style.variation * (hash(id, 4, style.seed) * 2 - 1)) * (pine ? 0.88 : 1);
			const light = land.sample(land.light, x, y);
			const cover = land.sample(land.vegetation, x + sx * 10, y + sy * 10);
			const shade = clamp((cover - h + 4) / 12) * style.shadows;
			const tone = clamp(Math.round((light - 0.35) * 6 - shade * 1.8 + (hash(id, 1, style.seed) - 0.5) * 2), 0, tones - 1);
			const hue = clamp(Math.floor(4 * (noise(x / 38, y / 38, style.seed + 3) * 0.77 + hash(id, 3, style.seed) * 0.23)), 0, 3);
			const index = (pine ? colors - 1 : hue) * variants + Math.floor(hash(id, 5, style.seed) * variants);
			visible.push({ px, py, h, r, k, d, pine, tone, index });
		}
	}
	visible.sort((a, b) => a.d - b.d);
	const shadow = new OffscreenCanvas(64, 64);
	const wash = shadow.getContext("2d")!;
	const grad = wash.createRadialGradient(32, 32, 0, 32, 32, 32);
	grad.addColorStop(0, "#142634");
	grad.addColorStop(0.64, "#142634ba");
	grad.addColorStop(1, "#14263400");
	wash.fillStyle = grad;
	wash.fillRect(0, 0, 64, 64);
	const direction = Math.atan2(ly * cam.sin, lx);
	for (const { px, py, h, r, k } of visible) {
		const length = (h * 0.54) / Math.tan(style.altitude * rad);
		ctx.globalAlpha = 0.19 * style.shadows;
		ctx.setTransform(1, 0, 0, 1, px - lx * length * k * 0.55, py - ly * length * k * 0.55 * cam.sin);
		ctx.rotate(direction);
		const w = k * (length * 0.62 + r),
			b = k * r * 1.2;
		ctx.drawImage(shadow, -w, -b, w * 2, b * 2);
	}
	ctx.resetTransform();
	ctx.strokeStyle = "#504636";
	ctx.imageSmoothingQuality = "low";
	for (const { px, py, h, r, k, d, pine, tone, index } of visible) {
		const w = 2.45 * r * k,
			rise = h * k * cam.cos,
			tall = w * cam.sin + rise * (pine ? 0.96 : 0.5);
		const y = py - rise * (pine ? 0.6 : 0.76);
		const amount = clamp((w * style.canopyDetail) / 9);
		ctx.globalAlpha = clamp((0.45 + amount * 0.55) * (1 - cam.haze(d) * 1.5));
		if (rise > tall * 0.55) {
			ctx.lineWidth = k * 0.34;
			ctx.beginPath();
			ctx.moveTo(px, py);
			ctx.lineTo(px, y);
			ctx.stroke();
		}
		const alpha = ctx.globalAlpha;
		const dx = w / inset,
			dy = tall / inset;
		const near = clamp((w * style.canopyDetail - 12) / 18);
		if (near < 1) {
			ctx.globalAlpha = alpha * (1 - near);
			ctx.drawImage(clusters, tone * 20, index * 20, 20, 20, px - dx / 2, y - dy / 2, dx, dy);
		}
		if (near > 0) {
			ctx.globalAlpha = (alpha * near) / (1 - alpha * (1 - near));
			ctx.drawImage(sheet, tone * size, index * size, size, size, px - dx / 2, y - dy / 2, dx, dy);
		}
	}
	ctx.globalAlpha = 1;
}
