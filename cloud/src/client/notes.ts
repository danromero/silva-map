import { listNotes, saveNote, type Note } from "./api.ts";

const SAVE_AFTER_MS = 600;
export const NOTE_LIMIT = 10_000;

interface Elements { field: HTMLTextAreaElement; status: HTMLElement }

/** Notes save themselves shortly after typing stops. Text that hasn't reached the server stays in `drafts`, so it's never lost to a failed save. */
export function createNotes() {
	const saved = new Map<string, Note>();
	const drafts = new Map<string, string>();
	const failed = new Set<string>();
	const conflicts = new Map<string, Note>();
	const saving = new Set<string>();
	const justSaved = new Set<string>();
	const timers = new Map<string, ReturnType<typeof setTimeout>>();
	const editors = new Set<{ id: string | null; elements: Elements }>();

	const text = (id: string) => drafts.get(id) ?? saved.get(id)?.text ?? "";

	function button(label: string, run: () => void): HTMLButtonElement {
		const node = document.createElement("button");
		node.type = "button";
		node.textContent = label;
		node.onclick = run;
		return node;
	}

	function paint(id: string): void {
		for (const editor of editors) {
			if (editor.id !== id) continue;
			const { field, status } = editor.elements;
			if (!drafts.has(id) && field.value !== text(id)) field.value = text(id);
			if (conflicts.has(id)) status.replaceChildren("Changed in another window.", button("Keep Mine", () => keepMine(id)), button("Use Saved", () => useSaved(id)));
			else if (failed.has(id)) status.replaceChildren("Couldn’t save. Your text is still here.", button("Retry", () => void flush(id)));
			else status.textContent = saving.has(id) || drafts.has(id) ? "Saving…" : justSaved.has(id) ? "Saved" : "";
		}
	}

	function adopt(id: string): void {
		const latest = conflicts.get(id);
		if (latest) saved.set(id, latest);
		conflicts.delete(id);
	}

	function keepMine(id: string): void {
		adopt(id);
		void flush(id);
	}

	function useSaved(id: string): void {
		adopt(id);
		drafts.delete(id);
		paint(id);
	}

	async function flush(id: string): Promise<void> {
		clearTimeout(timers.get(id));
		timers.delete(id);
		if (saving.has(id) || conflicts.has(id) || !drafts.has(id)) return;
		const wanted = drafts.get(id)!;
		if (wanted === (saved.get(id)?.text ?? "")) {
			drafts.delete(id);
			paint(id);
			return;
		}
		saving.add(id);
		failed.delete(id);
		paint(id);
		try {
			const result = await saveNote(id, wanted, saved.get(id)?.version ?? 0);
			saving.delete(id);
			if (result.conflict) conflicts.set(id, result.note);
			else {
				saved.set(id, result.note);
				if (drafts.get(id) === wanted) {
					drafts.delete(id);
					justSaved.add(id);
				} else void flush(id);
			}
		} catch {
			saving.delete(id);
			failed.add(id);
		}
		paint(id);
	}

	function typed(id: string, value: string): void {
		drafts.set(id, value);
		justSaved.delete(id);
		failed.delete(id);
		clearTimeout(timers.get(id));
		timers.set(id, setTimeout(() => void flush(id), SAVE_AFTER_MS));
		paint(id);
	}

	function flushAll(): void {
		for (const id of [...drafts.keys()]) void flush(id);
	}

	addEventListener("beforeunload", (event) => { if (drafts.size) event.preventDefault(); });
	document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flushAll(); });

	/** Connects a text box to the note of whichever feature it's showing. */
	function attach(elements: Elements) {
		const editor = { id: null as string | null, elements };
		editors.add(editor);
		elements.field.maxLength = NOTE_LIMIT;
		elements.field.oninput = () => { if (editor.id) typed(editor.id, elements.field.value); };
		elements.field.onblur = () => { if (editor.id) void flush(editor.id); };
		return {
			show(id: string | null): void {
				if (id === editor.id) return;
				if (editor.id) void flush(editor.id);
				editor.id = id;
				if (!id) return;
				elements.field.value = text(id);
				justSaved.delete(id);
				paint(id);
			},
		};
	}

	return {
		text,
		attach,
		/** Picks up changes from another window or device, leaving anything being typed alone. */
		async refresh(): Promise<void> {
			for (const note of await listNotes()) {
				if (drafts.has(note.feature_id) || saving.has(note.feature_id)) continue;
				saved.set(note.feature_id, note);
				paint(note.feature_id);
			}
		},
	};
}

export type Notes = ReturnType<typeof createNotes>;

/** The text box and its status line, for the places that build their own. */
export function noteElements(): Elements & { root: HTMLElement } {
	const root = document.createElement("div");
	root.className = "note-field";
	const label = document.createElement("label");
	label.textContent = "Note";
	const field = document.createElement("textarea");
	field.rows = 3;
	field.placeholder = "Add a note";
	label.append(field);
	const status = document.createElement("p");
	status.setAttribute("role", "status");
	root.append(label, status);
	return { root, field, status };
}
