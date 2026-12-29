/**
 * The public demo's page: the hosted map as it is (src/client/main.ts), with its server in the tab (server.ts), a note that says
 * it's a demo, and a menu to look as someone else or start again. Built by scripts/build_demo_site.cjs.
 */

import wasm from "sql.js/dist/sql-wasm-browser.wasm?url";
import data from "virtual:demo-data";
import "./demo.css";

/** The tab's own copy: gone when the tab closes, and never sent. */
const COPY = "silva-demo", WHO = "silva-demo-person", NOTED = "silva-demo-noted";
const store = {
	get(key: string): string | null { try { return sessionStorage.getItem(key); } catch { return null; } },
	/** Storage can be off or full. The demo then works until the page is reloaded. */
	set(key: string, value: string): void { try { sessionStorage.setItem(key, value); } catch { /* Kept in memory only. */ } },
	drop(key: string): void { try { sessionStorage.removeItem(key); } catch { /* Nothing was kept. */ } },
};

function base64(bytes: Uint8Array): string {
	let text = "";
	for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
	return btoa(text);
}

/** How each role reads in the menu. */
const LOOKS: Record<string, string> = { assigner: "View as Owner", worker: "View as Worker", guest: "View as Guest" };

function menuItem(text: string, run: () => void): HTMLButtonElement {
	const button = document.createElement("button");
	button.type = "button";
	button.textContent = text;
	button.onclick = run;
	return button;
}

async function start(): Promise<void> {
	const realFetch = window.fetch.bind(window);
	const copy = store.get(COPY), split = copy?.indexOf(" ") ?? -1;
	const { createDemoServer } = await import("./server.ts");
	const server = await createDemoServer({
		data, wasm, fetch: realFetch,
		saved: copy && copy.slice(0, split) === data.build ? copy.slice(split + 1) : null,
		keep: (bytes) => store.set(COPY, `${data.build} ${base64(bytes)}`),
	});
	const who = server.people.find((person) => person.email === store.get(WHO)) ?? server.people[0];

	window.fetch = async (input, init) => {
		const url = new URL(input instanceof Request ? input.url : input, location.href);
		if (url.origin !== location.origin) return realFetch(input, init);
		if (url.pathname.startsWith("/api/")) {
			return server.api(who.email, init?.method ?? "GET", url.pathname + url.search, init?.body as string | undefined, new Headers(init?.headers).get("content-type") ?? undefined);
		}
		return server.mapFile(url.pathname) ?? realFetch(input, init);
	};

	const signOut = document.querySelector<HTMLAnchorElement>("#menu a")!;
	signOut.before(...server.people.filter((person) => person !== who).map((person) => menuItem(LOOKS[person.role] ?? person.name, () => {
		store.set(WHO, person.email);
		location.reload();
	})), menuItem("Start Over", () => {
		if (!confirm("Undo everything you changed in this demo?")) return;
		store.drop(COPY);
		location.reload();
	}));
	signOut.href = data.repo;
	signOut.textContent = "Get the Code";
	signOut.target = "_blank";
	signOut.rel = "noopener";

	const note = document.getElementById("demo-note")!;
	note.hidden = store.get(NOTED) !== null;
	note.querySelector("button")!.onclick = () => { note.hidden = true; store.set(NOTED, "1"); };

	await import("../src/client/main.ts");
}

start().catch((error) => {
	console.error(error);
	const message = document.getElementById("message")!;
	message.textContent = "The demo couldn't start. It needs a current browser.";
	message.hidden = false;
});
