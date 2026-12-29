import type { Route } from "./api.ts";

const SHOWN = 3;

/**
 * The sentence a combine, break or split adds to its question when saved routes use the trails it changes, or "" when none do.
 * Such a route keeps its stored lines, but Edit Using Current Map then grows it to the whole combined trail, or shrinks it to the
 * one piece that kept the ID, so the person should know before the map changes under it.
 */
export function routesChanged(routes: readonly Route[], ids: readonly string[]): string {
	const wanted = new Set(ids);
	const names = routes.filter((route) => !route.deleted && route.segments.some((s) => wanted.has(s.feature_id))).map((route) => `“${route.name}”`);
	if (!names.length) return "";
	const listed = names.length <= SHOWN ? names.join(", ") : `${names.slice(0, SHOWN).join(", ")} and ${names.length - SHOWN} more`;
	return ` This changes the saved ${names.length === 1 ? "route" : "routes"} ${listed}.`;
}
