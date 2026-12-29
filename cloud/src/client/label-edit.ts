import { Marker, type Map as MapView } from "maplibre-gl";

export interface EditableLabel { id: string; text: string; at: number[] }

/** The feature a label belongs to. A distance label's ID wraps its trail's. */
export const featureOfLabel = (id: string) => id.replace(/^distance:/, "");

export interface LabelEditHost {
	map: MapView;
	labels: () => EditableLabel[];
	setEditing: (editing: boolean) => void;
	save: (positions: Record<string, [number, number]>) => Promise<void>;
	failed: (error: unknown) => void;
}

/** Each name becomes a draggable marker at its saved spot. Only the ones moved are sent. */
export function createLabelEdit(host: LabelEditHost) {
	const bar = document.getElementById("label-bar")!, save = document.getElementById("label-save") as HTMLButtonElement;
	let markers: Marker[] = [];
	const moved = new Map<string, [number, number]>();

	function finish(): void {
		for (const marker of markers) marker.remove();
		markers = [];
		moved.clear();
		bar.hidden = true;
		host.setEditing(false);
	}

	function count(): void {
		save.disabled = moved.size === 0;
		save.textContent = moved.size ? `Save ${moved.size} Label${moved.size === 1 ? "" : "s"}` : "Save Labels";
	}

	function start(): void {
		host.setEditing(true);
		bar.hidden = false;
		count();
		for (const label of host.labels()) {
			const node = document.createElement("div");
			node.className = "edit-label";
			node.textContent = label.text;
			const marker = new Marker({ element: node, draggable: true }).setLngLat(label.at as [number, number]).addTo(host.map);
			marker.on("dragend", () => {
				const { lng, lat } = marker.getLngLat();
				moved.set(featureOfLabel(label.id), [lng, lat]);
				node.classList.add("moved");
				count();
			});
			markers.push(marker);
		}
	}

	save.onclick = () => {
		if (!moved.size) return;
		void host.save(Object.fromEntries(moved)).then(finish).catch(host.failed);
	};
	document.getElementById("label-cancel")!.onclick = finish;
	return { start, active: () => bar.hidden === false };
}

export type LabelEdit = ReturnType<typeof createLabelEdit>;
