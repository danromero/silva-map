/**
 * Chosen trails as a GPX file for onX, which imports GPX or KML, and any other map app: one track, walked in order, so a route
 * arrives as one line. GPX rather than KML because every app reads it.
 */

export interface ExportedTrail { name: string; coordinates: number[][]; traversals?: 1 | 2 }

// The route card's own test for where trails meet. Eight places also joins ends that differ only in the last digits.
const nodeKey = (c: number[]) => `${c[0].toFixed(8)},${c[1].toFixed(8)}`;

interface Edge { a: string; b: string; line: number[][]; used: boolean; jump: boolean }

/**
 * The fewest lines that walk each chosen trail once, or twice for Walk twice, which is one line whenever the trails can be
 * walked without lifting a pen: a connected path, a loop, or a spur walked out and back. Trails meet at their ends or where one
 * ends part way along another. Where they can't make one line, as at a Y or across a gap, the walk breaks and starts again.
 */
export function walkLines(trails: ExportedTrail[]): number[][][] {
	const drawable = trails.filter((trail) => trail.coordinates.length > 1);
	const ends = new Set(drawable.flatMap((trail) => [nodeKey(trail.coordinates[0]), nodeKey(trail.coordinates.at(-1)!)]));
	const where = new Map<string, number[]>();
	const edges: Edge[] = [];
	const at = new Map<string, number[]>();
	const add = (edge: Edge) => {
		edges.push(edge);
		for (const node of edge.a === edge.b ? [edge.a] : [edge.a, edge.b]) at.set(node, [...(at.get(node) ?? []), edges.length - 1]);
		if (edge.a === edge.b) at.get(edge.a)!.push(edges.length - 1);
	};
	for (const trail of drawable) {
		// A trail another one ends on is split there, so that junction is a place to turn.
		let start = 0;
		for (let i = 1; i < trail.coordinates.length; i++) {
			if (i < trail.coordinates.length - 1 && !ends.has(nodeKey(trail.coordinates[i]))) continue;
			const line = trail.coordinates.slice(start, i + 1);
			const a = nodeKey(line[0]), b = nodeKey(line.at(-1)!);
			where.set(a, line[0]).set(b, line.at(-1)!);
			for (let n = 0; n < (trail.traversals ?? 1); n++) add({ a, b, line, used: false, jump: false });
			start = i;
		}
	}

	const lines: number[][][] = [];
	const done = new Set<string>();
	for (const first of edges.map((edge) => edge.a)) {
		if (done.has(first)) continue;
		// The trails joined to this one, and the places where an odd number of them meet: a walk has to start or end at each.
		const component: string[] = [];
		for (const queue = [first]; queue.length; ) {
			const node = queue.pop()!;
			if (done.has(node)) continue;
			done.add(node);
			component.push(node);
			for (const index of at.get(node)!) queue.push(edges[index].a, edges[index].b);
		}
		const odd = component.filter((node) => at.get(node)!.length % 2);
		// Pair them, nearest first, with jumps that aren't walked, so the whole thing is one loop to cut at the jumps.
		while (odd.length) {
			const a = odd.shift()!;
			const distance = (node: string) => Math.hypot(where.get(node)![0] - where.get(a)![0], where.get(node)![1] - where.get(a)![1]);
			const b = odd.splice(odd.reduce((best, node, i) => (distance(node) < distance(odd[best]) ? i : best), 0), 1)[0];
			add({ a, b, line: [], used: false, jump: true });
		}
		// Hierholzer's walk: follow unused edges until stuck, back up, and splice in the loops found on the way back.
		const next = new Map<string, number>();
		const stack: { node: string; edge: number }[] = [{ node: first, edge: -1 }];
		const walked: { node: string; edge: number }[] = [];
		while (stack.length) {
			const top = stack.at(-1)!;
			const choices = at.get(top.node)!;
			let i = next.get(top.node) ?? 0;
			while (i < choices.length && edges[choices[i]].used) i++;
			next.set(top.node, i);
			if (i === choices.length) {
				walked.push(stack.pop()!);
				continue;
			}
			const edge = edges[choices[i]];
			edge.used = true;
			stack.push({ node: edge.a === top.node ? edge.b : edge.a, edge: choices[i] });
		}
		// Each entry's edge leads to the next entry, so the list read in order is the walk. Start after a jump, if there is one.
		const steps = walked.slice(0, -1).map((entry, k) => ({ from: entry.node, to: walked[k + 1].node, edge: edges[entry.edge] }));
		const jump = steps.findIndex((step) => step.edge.jump);
		const ordered = jump < 0 ? steps : [...steps.slice(jump + 1), ...steps.slice(0, jump + 1)];
		let line: number[][] = [];
		for (const step of ordered) {
			if (step.edge.jump) {
				if (line.length > 1) lines.push(line);
				line = [];
				continue;
			}
			const forward = step.edge.a === step.edge.b || step.edge.a === step.from;
			const points = forward ? step.edge.line : [...step.edge.line].reverse();
			line.push(...(line.length ? points.slice(1) : points));
		}
		if (line.length > 1) lines.push(line);
	}
	// A line that ends where the first chosen trail starts is turned around to start there.
	const origin = drawable.length ? nodeKey(drawable[0].coordinates[0]) : "";
	return lines.map((line) => (nodeKey(line.at(-1)!) === origin && nodeKey(line[0]) !== origin ? line.reverse() : line));
}

const ENTITIES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" };
const escape = (text: string) => text.replace(/[&<>"']/g, (c) => ENTITIES[c]);
// Seven places is about a centimeter, finer than any trail was drawn.
const point = ([lon, lat]: number[]) => `<trkpt lat="${lat.toFixed(7)}" lon="${lon.toFixed(7)}"/>`;

/** One track named for the route, listing its trails, as one segment, or more only where the walk has to break. */
export function gpx(title: string, trails: ExportedTrail[], creator = "Silva"): string {
	const segments = walkLines(trails).map((line) => ["\t\t<trkseg>", ...line.map((c) => `\t\t\t${point(c)}`), "\t\t</trkseg>"].join("\n"));
	const names = [...new Set(trails.map((trail) => trail.name))];
	return [
		'<?xml version="1.0" encoding="UTF-8"?>',
		`<gpx version="1.1" creator="${escape(creator)}" xmlns="http://www.topografix.com/GPX/1/1">`,
		`\t<metadata><name>${escape(title)}</name></metadata>`,
		"\t<trk>",
		`\t\t<name>${escape(title)}</name>`,
		...(names.length > 1 || (names.length === 1 && names[0] !== title) ? [`\t\t<desc>${escape(names.join(", "))}</desc>`] : []),
		...segments,
		"\t</trk>",
		"</gpx>",
		"",
	].join("\n");
}

/** A file name from the route's or trail's name, without the characters Windows or macOS refuse. */
export function gpxFileName(title: string): string {
	const safe = title.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "").replace(/\s+/g, " ").trim().slice(0, 80).trim();
	return `${safe || "Trails"}.gpx`;
}

/** Hands the browser the file to save. */
export function downloadGpx(title: string, trails: ExportedTrail[], creator?: string): void {
	const link = document.createElement("a");
	link.href = URL.createObjectURL(new Blob([gpx(title, trails, creator)], { type: "application/gpx+xml" }));
	link.download = gpxFileName(title);
	document.body.append(link);
	link.click();
	link.remove();
	// Safari starts the download after the click returns, so the file has to outlive it.
	setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}
