import { site, streamsAndTrails, buildings, details } from "./features.ts";
import { woodland } from "./crowns.ts";
import { clamp, mix, rad, noise, hash, type View, type Point } from "./style.ts";
import type { Land } from "./land.ts";

export class Camera {
	c: number;
	s: number;
	sin: number;
	cos: number;
	scale: number;
	focus: number;
	x: number;
	y: number;
	factor: number;
	constructor(
		public land: Land,
		public view: View,
	) {
		const { bearing, elevation, fov } = view.style;
		this.c = Math.cos(bearing * rad);
		this.s = Math.sin(bearing * rad);
		this.sin = Math.sin(elevation * rad);
		this.cos = Math.cos(elevation * rad);
		this.scale = view.width / view.span;
		[this.x, this.y] = land.xy(view.center);
		this.focus = land.sample(land.z, this.x, this.y);
		this.factor = (2 * Math.tan((fov * rad) / 2) * this.cos) / view.span;
	}
	project(x: number, y: number, h = 0): Point {
		const a = x - this.x,
			b = y - this.y,
			d = -a * this.s + b * this.c,
			scale = this.scale / (1 - d * this.factor);
		const z = (this.land.sample(this.land.z, x, y) - this.focus) * this.view.style.exaggeration + h;
		return [this.view.width / 2 + (a * this.c + b * this.s) * scale, this.view.height / 2 + (d * this.sin - z * this.cos) * scale];
	}
	point(p: Point) {
		return this.project(...this.land.xy(p));
	}
	haze(d: number) {
		return clamp(((this.view.height / 2 / this.scale / this.sin - d) * this.cos * this.view.style.atmosphere) / 1800, 0, 0.5);
	}
}

// Walk away from the viewer on each ray. The near ridge hides lower samples behind it.
// Interpolate the projected spans, so even near-vertical cliffs leave no holes.
function ground(ctx: OffscreenCanvasRenderingContext2D, cam: Camera, start: number, end: number) {
	const { land, scale, s, c, sin, cos, view } = cam,
		{ width, height, style } = view;
	const { cols, rows } = land.info;
	const img = ctx.createImageData(end - start, height),
		out = img.data;
	const step = clamp(1.4 / scale, 0.8, 3),
		limit = (height / scale / sin) * 0.75 + 350;
	for (let col = start; col < end; col++) {
		let last = Infinity,
			r = 0,
			g = 0,
			b = 0,
			edge = height;
		const lateral = (col + 0.5 - width / 2) / scale;
		for (let d = limit; d >= -limit && edge > 0; d -= step) {
			const q = 1 - d * cam.factor,
				a = lateral * q;
			const x = cam.x + a * c - d * s,
				y = cam.y + a * s + d * c;
			const u = x / land.dx - 0.5,
				v = y / land.dy - 0.5;
			if (u < 0 || v < 0 || u >= cols - 1 || v >= rows - 1 || q <= 0) continue;
			const i = (u | 0) + (v | 0) * cols,
				f = u % 1,
				t = v % 1;
			const z = land.z;
			const h = mix(mix(z[i], z[i + 1], f), mix(z[i + cols], z[i + cols + 1], f), t);
			const row = height / 2 + ((d * sin - (h - cam.focus) * style.exaggeration * cos) * scale) / q;
			if (row > height + 16 && last === Infinity) continue;
			if (last === Infinity) edge = clamp(Math.round(row), 0, height);
			const haze = cam.haze(d);
			const grain = style.brush * ((noise(x / 5, y / 1.8, style.seed) - 0.5) * 11 + (noise(x / 1.1, y / 0.8, style.seed) - 0.5) * 7);
			const channel = (k: number) => {
				const j = i * 3 + k,
					p = land.color,
					n = 3 * cols;
				return mix(mix(mix(p[j], p[j + 3], f), mix(p[j + n], p[j + n + 3], f), t) + grain, [182, 198, 202][k], haze);
			};
			const red = channel(0),
				green = channel(1),
				blue = channel(2);
			while (edge > 0 && edge - 0.5 >= row) {
				const amount = clamp((edge - 0.5 - row) / (last - row || 1));
				const o = (--edge * (end - start) + col - start) * 4;
				out[o] = mix(red, r, amount);
				out[o + 1] = mix(green, g, amount);
				out[o + 2] = mix(blue, b, amount);
				out[o + 3] = 255;
			}
			last = row;
			r = red;
			g = green;
			b = blue;
		}
	}
	ctx.putImageData(img, start, 0);
}

// Tie broken grass marks and angular ledge facets to DEM cells, so they stay put on pan.
function brushwork(ctx: OffscreenCanvasRenderingContext2D, cam: Camera) {
	const { view, land, scale } = cam,
		{ style } = view;
	const amount = clamp((scale - 0.35) * 0.9) * style.brush;
	if (!amount) return;
	const { cols } = land.info;
	for (let i = 0; i < land.z.length; i++) {
		const rock = land.slope[i] > 0.72;
		if (land.vegetation[i] > 6 || hash(i, 4, style.seed) > 0.58) continue;
		const x = ((i % cols) + hash(i, 2, style.seed)) * land.dx,
			y = (Math.floor(i / cols) + hash(i, 3, style.seed)) * land.dy;
		const [u, v] = cam.project(x, y);
		if (u < 0 || v < 0 || u >= view.width || v >= view.height) continue;
		const length = scale * (1.3 + hash(i, 7, style.seed) * 3);
		const pitch = clamp(((land.z[i - 1] ?? land.z[i]) - (land.z[i + 1] ?? land.z[i])) / (2 * land.dx), -0.7, 0.7);
		ctx.globalAlpha = amount * (rock ? 0.32 : 0.17);
		ctx.fillStyle = hash(i, 5, style.seed) < 0.5 ? (rock ? "#685c51" : "#766540") : "#f5e2aa";
		ctx.beginPath();
		ctx.moveTo(u - length * 0.5, v);
		ctx.lineTo(u + length * 0.62, v + pitch * length);
		ctx.lineTo(u + length * 0.25, v + pitch * length + (rock ? 1.8 : 0.33) * scale);
		ctx.fill();
	}
	ctx.globalAlpha = 1;
}

export function render(land: Land, view: View) {
	land.shade(view.style);
	const cam = new Camera(land, view);
	const canvas = new OffscreenCanvas(view.width, view.height),
		ctx = canvas.getContext("2d", { willReadFrequently: true })!;
	for (let i = 0; i < view.width; i += 512) ground(ctx, cam, i, Math.min(i + 512, view.width));
	ctx.globalCompositeOperation = "destination-over";
	ctx.fillStyle = "#ede9d8";
	ctx.fillRect(0, 0, view.width, view.height);
	ctx.globalCompositeOperation = "source-over";
	brushwork(ctx, cam);
	site(ctx, cam);
	streamsAndTrails(ctx, cam, false);
	woodland(ctx, cam);
	streamsAndTrails(ctx, cam, true);
	buildings(ctx, cam);
	details(ctx, cam);
	return canvas;
}
