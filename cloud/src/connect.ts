/**
 * How a phone gets its Access service token: the app opens this page in a sign-in session, so the person has
 * already passed Access, and the token comes back only to that session through the callback address.
 * Each person's token is a Worker secret, named from a hash of their address, added by scripts/cloud_add_person.py.
 */

import { DEPLOY } from "./deploy.ts";

/** The phone app's own address, [ios] url_scheme. */
export const CALLBACK = `${DEPLOY.connect_scheme}://connected`;
const { color, dark } = DEPLOY.brand;

const TREE = "M 48,104 C 55,100 59,93 58,84 C 56,77 50,73 41,69 C 35,74 26,74 22,69 C 16,70 11,66 12,61 C 8,58 9,51 15,48 C 14,43 19,39 25,39 C 25,34 31,31 37,32 C 39,27 46,24 52,26 C 55,20 65,19 70,23 C 75,20 83,22 86,27 C 92,26 97,30 97,35 C 105,33 110,37 110,43 C 116,44 119,49 116,54 C 121,59 118,66 112,68 C 110,73 103,76 97,73 C 91,77 84,76 80,72 Q 85,69 90,63 C 80,66 73,73 70,81 C 67,91 72,100 79,104 Q 63,102 48,104 Z M 28,55 C 38,54 48,58 55,64 C 56,57 54,50 50,44 C 58,49 63,58 63,68 C 66,61 73,55 81,52 C 73,58 67,67 64,76 C 55,66 43,58 28,55 Z";

function page(body: string, status = 200): Response {
	return new Response(`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="robots" content="noindex">
<title>Connect iPhone</title>
<style>
:root { --r-sm: 6px; --r-md: 10px; --silva-green: ${color}; --silva-green-dark: ${dark}; }
body { margin: 0; padding: 48px 16px; font: 15px/20px -apple-system, BlinkMacSystemFont, system-ui, sans-serif; }
main { max-width: 360px; margin: 0 auto; }
.mark { width: 32px; height: 32px; border-radius: var(--r-sm); background: var(--silva-green); display: grid; place-items: center; margin-bottom: 16px; }
h1 { margin: 0 0 12px; font-size: 20px; line-height: 24px; font-weight: 600; }
p { margin: 0 0 24px; opacity: 0.78; }
button { width: 100%; min-height: 44px; border: 0; border-radius: var(--r-sm); background: var(--silva-green); color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
@media (prefers-color-scheme: dark) { button, .mark { background: var(--silva-green-dark); } }
</style>
</head>
<body><main><div class="mark"><svg xmlns="http://www.w3.org/2000/svg" width="20" height="16" viewBox="8.7 20 111 84.4" aria-hidden="true"><path fill="#fff" fill-rule="evenodd" d="${TREE}"/></svg></div>${body}</main></body>
</html>`, { status, headers: { "content-type": "text/html; charset=utf-8" } });
}

function escape(value: string): string {
	return value.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

async function secretName(email: string): Promise<string> {
	const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(email));
	return `DEVICE_TOKEN_${[...new Uint8Array(digest)].slice(0, 8).map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

interface StoredToken {
	client_id: string;
	client_secret: string;
}

async function tokenFor(env: object, email: string): Promise<StoredToken | null> {
	const value = (env as Record<string, unknown>)[await secretName(email)];
	if (typeof value !== "string") return null;
	try {
		const token = JSON.parse(value) as StoredToken;
		return token.client_id && token.client_secret ? token : null;
	} catch {
		return null;
	}
}

export function connectPage(email: string): Response {
	return page(`<h1>Connect this iPhone?</h1>
<p>Waypoints and photos on this iPhone will sync to your private account, ${escape(email)}.</p>
<form method="post" action="/connect"><button>Connect</button></form>`);
}

export async function completeConnect(env: object, email: string): Promise<Response> {
	const token = await tokenFor(env, email);
	if (!token) return page("<h1>Not set up yet</h1><p>This address doesn't have a device token. Ask whoever added you.</p>", 404);
	const fragment = new URLSearchParams({ id: token.client_id, secret: token.client_secret }).toString();
	// In the fragment, so it isn't sent to any server. Request logs are off as well.
	return new Response(null, { status: 303, headers: { location: `${CALLBACK}#${fragment}` } });
}
