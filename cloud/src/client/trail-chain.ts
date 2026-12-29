/**
 * The Mac's own test, chain in scripts/import_publication.py: each trail meets the next at one end, with nothing branching.
 * Some ends on the map differ only in the last digits, floating-point noise from earlier edits, so ends within END_TOLERANCE
 * degrees (about 0.1 mm) meet, as merge_short_segments.meets has it on the Mac and in cloud/src/trail-edits.ts.
 */
export const END_TOLERANCE = 1e-9;

const meets = (a: number[], b: number[]) => Math.abs(a[0] - b[0]) <= END_TOLERANCE && Math.abs(a[1] - b[1]) <= END_TOLERANCE;

/** The lines' indexes in end-to-end order, found the way chain finds them, or null when they don't make one line. */
export function chainOrder(lines: number[][][]): number[] | null {
	const ends = lines.map((line) => [line[0], line.at(-1)!]);
	for (let first = 0; first < lines.length; first++) {
		for (const tip of ends[first]) {
			const order = [first];
			const left = new Set(lines.keys());
			left.delete(first);
			let at = tip;
			while (left.size) {
				const following = [...left].filter((index) => ends[index].some((end) => meets(end, at)));
				if (following.length !== 1) break;
				const [a, b] = ends[following[0]];
				at = meets(a, at) ? b : a;
				order.push(following[0]);
				left.delete(following[0]);
			}
			if (!left.size) return order;
		}
	}
	return null;
}

export const joinsEndToEnd = (lines: number[][][]): boolean => chainOrder(lines) !== null;

/**
 * Lines already in chain order made into one, each flipped to meet the last at its shared point, as join in
 * scripts/merge_short_segments.py does, keeping the earlier piece's copy of an end that differs in the last digits.
 * Says which pieces were flipped, since a combined piece's parts then run backward.
 */
export function joinPieces(lines: number[][][]): { line: number[][]; reversed: boolean[] } {
	const [first, second] = lines;
	const forward = meets(first.at(-1)!, second[0]) || meets(first.at(-1)!, second.at(-1)!);
	const line = forward ? [...first] : [...first].reverse();
	const reversed = [!forward];
	for (const piece of lines.slice(1)) {
		const end = line.at(-1)!;
		if (meets(end, piece[0])) {
			line.push(...piece.slice(1));
			reversed.push(false);
		} else if (meets(end, piece.at(-1)!)) {
			line.push(...[...piece].reverse().slice(1));
			reversed.push(true);
		} else throw new Error("The pieces don't share an end.");
	}
	return { line, reversed };
}

export const joinLines = (lines: number[][][]): number[][] => joinPieces(lines).line;
