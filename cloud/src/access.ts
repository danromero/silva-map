/** Checks Cloudflare Access's signed proof. It's the only login, and a gate removed by mistake fails closed. */

import { DEPLOY } from "./deploy.ts";

export interface AccessConfig {
	ACCESS_TEAM_DOMAIN: string;
	ACCESS_AUD: string;
}

type Keys = { kid: string; key: JsonWebKey }[];
export type CertificateSource = (teamDomain: string) => Promise<Keys>;

// Signing keys, not request state. Refetched hourly and whenever an unknown key appears.
let cached: { keys: Keys; until: number } | null = null;
// Each key imported once for the hour its certificates are kept, rather than on every request.
let imported = new Map<string, Promise<CryptoKey>>();

const fetchCertificates: CertificateSource = async (teamDomain) => {
	const response = await fetch(`${teamDomain}/cdn-cgi/access/certs`);
	if (!response.ok) throw new Error(`certs ${response.status}`);
	const body = await response.json<{ keys: (JsonWebKey & { kid: string })[] }>();
	return body.keys.map((key) => ({ kid: key.kid, key }));
};

function decode(part: string): Uint8Array {
	const text = atob(part.replaceAll("-", "+").replaceAll("_", "/"));
	return Uint8Array.from(text, (c) => c.charCodeAt(0));
}

async function keyFor(kid: string, config: AccessConfig, source: CertificateSource, now: number): Promise<CryptoKey | null> {
	const find = () => cached?.keys.find((entry) => entry.kid === kid)?.key ?? null;
	if (!cached || cached.until <= now || !find()) {
		cached = { keys: await source(config.ACCESS_TEAM_DOMAIN), until: now + 3_600_000 };
		imported = new Map();
	}
	const jwk = find();
	if (!jwk) return null;
	let key = imported.get(kid);
	if (!key) {
		key = crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
		key.catch(() => imported.delete(kid));
		imported.set(kid, key);
	}
	return key;
}

/** Set for a person who logged in, or a device using a service token. */
export interface AccessClaims {
	email?: string;
	common_name?: string;
}

/**
 * This team's earlier name, [deploy] access_retired_issuer, for a team that was renamed. Access still passes a session made
 * before the rename, with the old name as its issuer, so the old name is honored until [deploy] access_retired_until, when the last
 * of them has ended; without a date it isn't. Everything else is checked as for any token: signed by this team's keys, for this application, unexpired. A
 * browser that kept such a session got the Worker's 403 on every page, and Access's sign-out couldn't clear it, until this.
 */
export const RETIRED_ISSUERS: readonly { iss: string; until: number }[] = DEPLOY.access_retired_issuers.map((iss) => ({ iss, until: Date.parse(DEPLOY.access_retired_until) }));

/** The claims of a valid, unexpired token issued by this team for this application, or null. */
export async function verifyAccessAssertion(
	token: string | null, config: AccessConfig, source: CertificateSource = fetchCertificates, now = Date.now(), retired = RETIRED_ISSUERS,
): Promise<AccessClaims | null> {
	if (!token) return null;
	try {
		const [headerPart, payloadPart, signaturePart, extra] = token.split(".");
		if (!headerPart || !payloadPart || !signaturePart || extra !== undefined) return null;
		const text = new TextDecoder();
		const header = JSON.parse(text.decode(decode(headerPart))) as { alg?: string; kid?: string };
		// Fixed, so a token can't choose a weaker algorithm for itself.
		if (header.alg !== "RS256" || !header.kid) return null;
		const key = await keyFor(header.kid, config, source, now);
		if (!key) return null;
		const signed = new TextEncoder().encode(`${headerPart}.${payloadPart}`);
		if (!(await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, decode(signaturePart), signed))) return null;
		const payload = JSON.parse(text.decode(decode(payloadPart))) as AccessClaims & { iss?: string; aud?: string | string[]; exp?: number; nbf?: number };
		const audiences = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
		const seconds = now / 1000;
		const issuer = payload.iss === config.ACCESS_TEAM_DOMAIN || retired.some((r) => r.iss === payload.iss && now < r.until);
		const valid = issuer && audiences.includes(config.ACCESS_AUD)
			&& typeof payload.exp === "number" && payload.exp > seconds && (payload.nbf === undefined || payload.nbf <= seconds);
		return valid ? { email: payload.email, common_name: payload.common_name } : null;
	} catch (error) {
		console.error(JSON.stringify({ event: "access_check_failed", message: (error as Error).message }));
		return null;
	}
}

export function resetAccessCacheForTests(): void {
	cached = null;
	imported = new Map();
}
