/**
 * The public homepage at the bare domain: the brand's field and its mark, the app icon's three firs unless the pack has its
 * own ([brand] icon), and nothing else. This hostname has no Access gate, so it answers with this one page and can't reach
 * anything else in the Worker.
 */

import { DEPLOY } from "./deploy.ts";

/** [deploy] home_host; empty for none. */
export const LANDING_HOST = DEPLOY.home_host;

const { app_name: NAME, color: GREEN, shade: SHADE, icon_svg: OWN_ICON } = DEPLOY.brand;
// The engine's mark, copied from the phone app's AppIcon.icon/Assets/Mark.svg on its 1024 canvas. Each fir is drawn whole in
// its darker shade, then its lit left half is laid on top, so no seam shows at the fold.
const SIDE = "M 322,397 L 402,587 L 364,587 L 455,777 L 189,777 L 280,587 L 242,587 Z M 702,397 L 782,587 L 744,587 L 835,777 L 569,777 L 660,587 L 622,587 Z";
const SIDE_LIT = "M 322,397 L 242,587 L 280,587 L 189,777 L 322,777 Z M 702,397 L 622,587 L 660,587 L 569,777 L 702,777 Z";
const CENTER = "M 512,207 L 619,397 L 568,397 L 674,587 L 596,587 L 707,777 L 317,777 L 428,587 L 350,587 L 456,397 L 405,397 Z";
const CENTER_LIT = "M 512,207 L 405,397 L 456,397 L 350,587 L 428,587 L 317,777 L 512,777 Z";
// The firs' own bounds, so the firs themselves are what's centered.
const BOUNDS = "189 207 646 570";
const AMBER = `<path fill="#C78A32" d="${SIDE}"/><path fill="#E6AA4C" d="${SIDE_LIT}"/>`;
/** On the green: a cream fir between two amber ones, as in the icon. */
const FIRS = `${AMBER}<path fill="#DDD3C0" d="${CENTER}"/><path fill="#FDFBF7" d="${CENTER_LIT}"/>`;
/** On a light page, such as the Access login: the middle fir takes the green. */
const FIRS_ON_LIGHT = `${AMBER}<path fill="${SHADE}" d="${CENTER}"/><path fill="${GREEN}" d="${CENTER_LIT}"/>`;
const ICON = OWN_ICON ?? `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"><rect width="1024" height="1024" fill="${GREEN}"/>${FIRS}</svg>`;
const LOGO_SVG = OWN_ICON ?? `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${BOUNDS}">${FIRS_ON_LIGHT}</svg>`;
const escape = (text: string) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const MARK = OWN_ICON
	? `<img src="data:image/svg+xml,${encodeURIComponent(OWN_ICON)}" alt="${escape(NAME)}">`
	: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${BOUNDS}" role="img" aria-label="${escape(NAME)}">${FIRS}</svg>`;

const PAGE = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="${GREEN}">
<title>${escape(NAME)}</title>
<link rel="icon" href="data:image/svg+xml,${encodeURIComponent(ICON)}">
<style>
html, body { height: 100%; margin: 0; background: ${GREEN}; }
body { display: grid; place-items: center; }
${OWN_ICON ? "img" : "svg"} { display: block; width: min(44vmin, 280px); height: auto; }
</style>
</head>
<body>
${MARK}
</body>
</html>
`;

const HEADERS = {
	"content-type": "text/html; charset=utf-8",
	"content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
	"referrer-policy": "no-referrer",
	"x-content-type-options": "nosniff",
	"strict-transport-security": "max-age=31536000; includeSubDomains",
	"cache-control": "public, max-age=3600",
};

const LOGO_HEADERS = {
	"content-type": "image/svg+xml; charset=utf-8",
	"content-security-policy": "default-src 'none'; sandbox",
	"referrer-policy": "no-referrer",
	"x-content-type-options": "nosniff",
	"strict-transport-security": "max-age=31536000; includeSubDomains",
	"cache-control": "public, max-age=86400",
};

export function handleLanding(request: Request): Response {
	if (request.method !== "GET" && request.method !== "HEAD") return new Response("Not found", { status: 404 });
	const { pathname } = new URL(request.url);
	if (pathname === "/") return new Response(request.method === "HEAD" ? null : PAGE, { headers: HEADERS });
	if (pathname === "/logo.svg") return new Response(request.method === "HEAD" ? null : LOGO_SVG, { headers: LOGO_HEADERS });
	return new Response("Not found", { status: 404 });
}
