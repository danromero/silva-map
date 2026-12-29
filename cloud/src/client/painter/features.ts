import type { Camera } from "./render.ts";
import { paths, type Feature } from "./land.ts";
import { clamp, hash, rad, rgb, sunlight, type Point } from "./style.ts";

type Context = OffscreenCanvasRenderingContext2D;

function path(ctx: Context, cam: Camera, f: Feature, h = 0) {
	ctx.beginPath();
	for (const line of paths(f)) {
		// Drape long survey segments over intermediate DEM samples.
		let prev: Point | undefined;
		for (const p of line) {
			const [x, y] = cam.land.xy(p);
			if (prev) {
				const dx = x - prev[0],
					dy = y - prev[1],
					steps = Math.ceil(Math.hypot(dx, dy) / 6);
				for (let i = 1; i < steps; i++) ctx.lineTo(...cam.project(prev[0] + (dx * i) / steps, prev[1] + (dy * i) / steps, h));
				ctx.lineTo(...cam.project(x, y, h));
			} else ctx.moveTo(...cam.project(x, y, h));
			prev = [x, y];
		}
	}
}
function stroke(ctx: Context, color: string, width: number, alpha = 1) {
	ctx.globalAlpha = alpha;
	ctx.strokeStyle = color;
	ctx.lineWidth = width;
	ctx.stroke();
	ctx.globalAlpha = 1;
}

export function streamsAndTrails(ctx: Context, cam: Camera, above: boolean) {
	const { view, land, scale } = cam,
		{ style } = view;
	const unit = Math.min(view.width, view.height * 1.4) / 1440;
	ctx.lineJoin = ctx.lineCap = "round";
	for (const f of land.features.water) {
		const width = Math.max(2.1 * unit, scale * 2.35) * (f.properties.feeder ? 0.55 : 1);
		path(ctx, cam, f);
		const alpha = above ? (style.streams ? 1 : 0.81) : 1;
		stroke(ctx, "#344a40", width * 1.8, alpha * 0.8);
		stroke(ctx, style.streams ? "#b4d3ca" : "#94b6ad", width, alpha);
		ctx.setLineDash([width * 1.3, width * 6, width * 3, width * 11]);
		stroke(ctx, "#e4e4c9", width * 0.5, style.reflections * alpha);
		ctx.setLineDash([]);
	}
	for (const f of land.features.roads) {
		path(ctx, cam, f);
		const w = Math.max(2 * unit, scale * 5);
		stroke(ctx, "#594e3c", w * 1.3, above ? 0.35 : 1);
		stroke(ctx, "#cab592", w, above ? 0.68 : 1);
	}
	for (const f of [...land.features.stone_walls, ...land.features.site.filter((f) => f.properties.kind === "wall")]) {
		path(ctx, cam, f);
		stroke(ctx, "#696557", scale * 1.5, 0.62);
		ctx.setLineDash([scale * 2, scale * 0.4]);
		stroke(ctx, "#beb79c", scale, 0.75);
		ctx.setLineDash([]);
	}
	if (style.trails === "hidden") return;
	const tech = style.trails === "technical",
		enhanced = style.trails === "enhanced";
	for (const f of land.features.trails) {
		path(ctx, cam, f);
		const w = Math.max((enhanced || tech ? 2.5 : 1.95) * unit, scale * (f.properties.link ? 0.98 : 1.65));
		const alpha = above && !enhanced && !tech ? 0.79 : 1;
		if (tech) stroke(ctx, "#4f3d2d", w * 1.7, alpha * 0.56);
		else {
			stroke(ctx, "#493e2f", w * 2.05, alpha * 0.15);
			stroke(ctx, "#554735", w * 1.48, alpha * 0.33);
		}
		if (tech && f.properties.link) ctx.setLineDash([4 * unit, 3 * unit]);
		stroke(ctx, tech ? (f.properties.link ? "#f4c065" : "#fff5de") : enhanced ? "#ffdd9c" : "#d7bc90", w, alpha);
		ctx.setLineDash([]);
		if (tech) continue;
		const line = paths(f)[0];
		for (let i = 1; i < line.length; i++) {
			const p = line[i],
				light = land.sample(land.light, ...land.xy(p));
			ctx.beginPath();
			ctx.moveTo(...cam.point(line[i - 1]));
			ctx.lineTo(...cam.point(p));
			const width = w * (0.75 + 0.58 * hash(i, 4, style.seed));
			stroke(ctx, light < 0.9 ? "#826f5d" : "#f2dbb2", width, 0.24);
			if (above && scale > 1) {
				const [u, v] = cam.point(p),
					[a, b] = cam.point(line[i - 1]);
				const n = Math.ceil(Math.hypot(u - a, v - b) / scale);
				for (let j = 0; j < n; j++) {
					const t = hash(i, j, style.seed);
					ctx.beginPath();
					ctx.ellipse(
						a + (u - a) * t,
						b + (v - b) * t,
						width * 0.75,
						width * (0.33 + hash(i, j, style.seed + 1) * 0.34),
						Math.atan2(v - b, u - a),
						0,
						Math.PI * 2,
					);
					ctx.fillStyle = t < 0.55 ? "#ffedc22b" : "#604d3926";
					ctx.fill();
				}
			}
		}
	}
}

export function site(ctx: Context, cam: Camera) {
	const {
		scale,
		land,
		view: { style },
	} = cam;
	for (const f of land.features.site) {
		const kind = f.properties.kind;
		if (!["pond", "driveway", "detail", "wetland"].includes(String(kind))) continue;
		path(ctx, cam, f);
		ctx.fillStyle = kind === "pond" ? "#53797a" : kind === "wetland" ? "#858967" : "#b7a68a";
		ctx.fill("evenodd");
		if (kind === "pond") {
			stroke(ctx, "#405c4a", scale * 1.4);
			ctx.save();
			ctx.clip();
			stroke(ctx, "#95b7a5", scale * 4, 0.5);
			const points = paths(f)[0].map((p) => cam.point(p));
			for (let i = 0; i < points.length; i++) {
				const [x, y] = points[i],
					[u, v] = points[(i + Math.floor(points.length / 2)) % points.length];
				const r = hash(i, 2, style.seed);
				ctx.beginPath();
				ctx.moveTo(x + r * (u - x), y + r * (v - y));
				ctx.lineTo(x + r * (u - x) + scale * 2, y + r * (v - y));
				stroke(ctx, "#d2d9bd", 0.28 * scale, style.reflections);
			}
			ctx.restore();
		}
	}
}

// Use the surveyed triangle normals and actual roof elevations wherever the pack has a mesh.
export function buildings(ctx: Context, cam: Camera) {
	const {
			scale,
			land,
			view: { style, width, height },
		} = cam,
		mesh = land.mesh;
	const [x, y] = sunlight(style),
		a = style.altitude * rad,
		h = style.roofHeight;
	for (const f of land.features.structures) {
		ctx.save();
		ctx.translate((-(x * cam.c + y * cam.s) * scale * h) / Math.tan(a), (-(y * cam.c - x * cam.s) * scale * cam.sin * h) / Math.tan(a));
		path(ctx, cam, f);
		ctx.fillStyle = `rgba(45,48,43,${0.4 * style.shadows})`;
		ctx.fill();
		ctx.restore();
		if (!mesh) {
			path(ctx, cam, f);
			ctx.fillStyle = "#534035";
			ctx.fill();
			path(ctx, cam, f, h);
			ctx.fillStyle = `rgb(${rgb(style.roof).join(",")})`;
			ctx.fill();
			stroke(ctx, "#675046", 0.4 * scale);
		}
	}
	if (!mesh) return;
	const { index, roofs, local } = mesh,
		{ vertex_bytes: stride, vertices, triangles } = index.roofs;
	const v = new DataView(roofs),
		ids = new Uint32Array(roofs, vertices * stride, triangles * 3);
	const points: Point[] = [],
		light: number[] = [],
		depth: number[] = [];
	let start = 0;
	for (const building of index.roofs.buildings) {
		const [cx, cy] = local(...building.middle),
			z = land.sample(land.z, cx, cy);
		for (let i = start; i < start + building.vertices; i++) {
			const j = i * stride;
			const [u, w] = local(v.getFloat32(j, true), v.getFloat32(j + 4, true)),
				up = v.getFloat32(j + 8, true);
			points[i] = cam.project(u, w, up + (z - land.sample(land.z, u, w)) * style.exaggeration);
			depth[i] = (w * cam.c - u * cam.s) * cam.cos + up * cam.sin;
			light[i] = ((x * v.getInt8(j + 12) - y * v.getInt8(j + 13)) * Math.cos(a) + v.getInt8(j + 14) * Math.sin(a)) / 127;
		}
		start += building.vertices;
	}
	const order = [];
	for (let i = 0; i < ids.length; i += 3) {
		const [u, w] = points[ids[i]];
		if (u >= -scale * 40 && u <= width + scale * 40 && w >= -scale * 40 && w <= height + scale * 40) order.push(i);
	}
	const mean = (values: number[], i: number) => (values[ids[i]] + values[ids[i + 1]] + values[ids[i + 2]]) / 3;
	order.sort((a, b) => mean(depth, a) - mean(depth, b));
	const roof = rgb(style.season === "winter" ? 0xc6c2b9 : style.roof);
	for (const i of order) {
		const first = ids[i];
		// Some mesh exports carry straight-up vertex normals on pitched roofs.
		// Recover each actual roof plane from its three survey vertices.
		const edge = (id: number, k: number) => v.getFloat32(id * stride + k, true) - v.getFloat32(first * stride + k, true);
		const u = ids[i + 1],
			w = ids[i + 2];
		const cross = (j: number, k: number) => edge(u, j) * edge(w, k) - edge(w, j) * edge(u, k);
		const nx = cross(4, 8),
			ny = cross(8, 0),
			nz = cross(0, 4);
		const dot = ((x * nx - y * ny) * Math.cos(a) + nz * Math.sin(a)) * Math.sign(nz);
		const illumination = Math.abs(nz) > 0.0001 ? dot / Math.hypot(nx, ny, nz) : mean(light, i);
		const l = 0.79 + illumination * 0.49;
		const color = v.getInt8(first * stride + 14) < 30 ? [148, 139, 116] : roof;
		ctx.fillStyle = `rgb(${color.map((t) => Math.round(t * l)).join(",")})`;
		ctx.beginPath();
		ctx.moveTo(...points[first]);
		ctx.lineTo(...points[ids[i + 1]]);
		ctx.lineTo(...points[ids[i + 2]]);
		ctx.closePath();
		ctx.fill();
		stroke(ctx, ctx.fillStyle, 0.66);
	}
}

export function details(ctx: Context, cam: Camera) {
	const { land, view, scale } = cam,
		{ width, height, show } = view;
	const on = (name: string) => show.includes(name);
	const unit = Math.max(width / 1440, height / 1100);
	ctx.save();
	if (on("Contours"))
		for (const f of land.features.contours) {
			path(ctx, cam, f);
			stroke(ctx, "#f6e8c5", unit * (f.properties.index ? 1.4 : 0.65), 0.52);
		}
	if (on("Property"))
		for (const f of land.features.boundary)
			if (!f.properties.neighbor) {
				path(ctx, cam, f);
				ctx.setLineDash([8 * unit, 5 * unit]);
				stroke(ctx, "#fff0c9", 2 * unit);
				ctx.setLineDash([]);
			}
	ctx.font = `italic ${16 * unit}px Georgia,serif`;
	ctx.textAlign = "center";
	ctx.lineJoin = "round";
	const taken: [number, number, number][] = [];
	function label(text: string, [x, y]: Point, force = false) {
		const half = ctx.measureText(text).width / 2 + 6 * unit;
		if (
			!force &&
			(x < half ||
				x > width - half ||
				y < 18 * unit ||
				y > height - 8 * unit ||
				taken.some(([u, v, r]) => Math.abs(u - x) < r + half && Math.abs(v - y) < 23 * unit))
		)
			return;
		taken.push([x, y, half]);
		ctx.lineWidth = 3 * unit;
		ctx.strokeStyle = "#26372ecc";
		ctx.fillStyle = "#fff3db";
		ctx.strokeText(text, x, y);
		ctx.fillText(text, x, y);
	}
	if (on("Places")) for (const p of land.places) label(p.name, cam.point(p.owner ?? p.anchor));
	for (const f of land.features.trails) {
		const line = paths(f)[0],
			p = line[Math.floor(line.length / 2)];
		const parts = [];
		if (on("Trail names")) parts.push(f.properties.name);
		if (on("Distances") && f.properties.length_m) parts.push(Math.round(+f.properties.length_m) + " m");
		if (parts.length) label(parts.join(" · "), cam.point(p));
	}
	const readout = [];
	if (on("Coordinates"))
		readout.push(
			view.center
				.slice()
				.reverse()
				.map((x) => x.toFixed(5))
				.join(", "),
		);
	if (on("Elevation")) readout.push(cam.focus.toFixed(1) + " m");
	if (on("Slope")) readout.push(Math.round(100 * land.sample(land.slope, cam.x, cam.y)) + "%");
	if (readout.length) {
		label("+", [width / 2, height / 2 + 5 * unit], true);
		label(readout.join(" · "), [width / 2, height - 32 * unit], true);
	}
	if (on("Scale")) {
		const m = 10 ** Math.floor(Math.log10(view.span / 5)),
			w = m * scale;
		ctx.beginPath();
		ctx.moveTo(32 * unit, height - 30 * unit);
		ctx.lineTo(32 * unit + w, height - 30 * unit);
		stroke(ctx, "#fff3db", 3 * unit);
		label(m + " m", [32 * unit + w / 2, height - 40 * unit], true);
	}
	if (on("Compass")) {
		ctx.translate(width - 50 * unit, 68 * unit);
		ctx.rotate(-view.style.bearing * rad);
		label("N", [0, -24 * unit], true);
		ctx.beginPath();
		ctx.moveTo(0, -18 * unit);
		ctx.lineTo(6 * unit, 14 * unit);
		ctx.lineTo(0, 8 * unit);
		ctx.lineTo(-6 * unit, 14 * unit);
		ctx.fill();
	}
	ctx.restore();
}
