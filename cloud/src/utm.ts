/**
 * Meters on the ground, as the publishing code measures them: NAD83 / UTM in the property's zone ([area] local_crs, EPSG:269NN,
 * which the map package gives as `site.utm_zone`), which pyproj runs as UTM on the GRS80 ellipsoid with no datum shift
 * (scripts/smooth_trails.py `to_m`, `to_geo`). Krüger's series to sixth order, as Karney (2011) gives it and as PROJ's own
 * transverse Mercator uses, so the two agree to well under a millimeter.
 */

const A = 6378137;
const F = 1 / 298.257222101;
const K0 = 0.9996;
const FALSE_EASTING = 500000;

const N = F / (2 - F);
const E = Math.sqrt(F * (2 - F));
const RECTIFYING = A / (1 + N) * (1 + N ** 2 / 4 + N ** 4 / 64 + N ** 6 / 256);
const n = N, n2 = n * n, n3 = n2 * n, n4 = n3 * n, n5 = n4 * n, n6 = n5 * n;
// Karney (2011), equations 35 and 36.
const ALPHA = [
	n / 2 - 2 * n2 / 3 + 5 * n3 / 16 + 41 * n4 / 180 - 127 * n5 / 288 + 7891 * n6 / 37800,
	13 * n2 / 48 - 3 * n3 / 5 + 557 * n4 / 1440 + 281 * n5 / 630 - 1983433 * n6 / 1935360,
	61 * n3 / 240 - 103 * n4 / 140 + 15061 * n5 / 26880 + 167603 * n6 / 181440,
	49561 * n4 / 161280 - 179 * n5 / 168 + 6601661 * n6 / 7257600,
	34729 * n5 / 80640 - 3418889 * n6 / 1995840,
	212378941 * n6 / 319334400,
];
const BETA = [
	n / 2 - 2 * n2 / 3 + 37 * n3 / 96 - n4 / 360 - 81 * n5 / 512 + 96199 * n6 / 604800,
	n2 / 48 + n3 / 15 - 437 * n4 / 1440 + 46 * n5 / 105 - 1118711 * n6 / 3870720,
	17 * n3 / 480 - 37 * n4 / 840 - 209 * n5 / 4480 + 5569 * n6 / 90720,
	4397 * n4 / 161280 - 11 * n5 / 504 - 830251 * n6 / 7257600,
	4583 * n5 / 161280 - 108847 * n6 / 3991680,
	20648693 * n6 / 638668800,
];

/** The UTM zone, 1 to 60, a longitude in degrees falls in: what [area] local_crs "auto" picks for the bbox centre. */
export function utmZoneOf(lon: number): number {
	return Math.min(60, Math.max(1, Math.floor((lon + 180) / 6) + 1));
}

export interface Projection {
	/** Longitude and latitude in degrees to easting and northing in meters. */
	toMeters(lon: number, lat: number): [number, number];
	/** Easting and northing in meters back to longitude and latitude in degrees. */
	toDegrees(x: number, y: number): [number, number];
}

/** UTM in one zone; zone 15's central meridian is 93° W. */
export function utm(zone: number): Projection {
	if (!Number.isInteger(zone) || zone < 1 || zone > 60) throw new RangeError(`No UTM zone ${zone}`);
	const lon0 = (zone * 6 - 183) * Math.PI / 180;
	return { toMeters: (lon, lat) => toMeters(lon, lat, lon0), toDegrees: (x, y) => toDegrees(x, y, lon0) };
}

function toMeters(lon: number, lat: number, lon0: number): [number, number] {
	const phi = lat * Math.PI / 180, lambda = lon * Math.PI / 180 - lon0;
	const sinPhi = Math.sin(phi);
	const t = Math.sinh(Math.atanh(sinPhi) - E * Math.atanh(E * sinPhi));
	const xiP = Math.atan2(t, Math.cos(lambda));
	const etaP = Math.atanh(Math.sin(lambda) / Math.sqrt(1 + t * t));
	let xi = xiP, eta = etaP;
	for (let j = 1; j <= 6; j++) {
		xi += ALPHA[j - 1] * Math.sin(2 * j * xiP) * Math.cosh(2 * j * etaP);
		eta += ALPHA[j - 1] * Math.cos(2 * j * xiP) * Math.sinh(2 * j * etaP);
	}
	return [FALSE_EASTING + K0 * RECTIFYING * eta, K0 * RECTIFYING * xi];
}

function toDegrees(x: number, y: number, lon0: number): [number, number] {
	const xi = y / (K0 * RECTIFYING), eta = (x - FALSE_EASTING) / (K0 * RECTIFYING);
	let xiP = xi, etaP = eta;
	for (let j = 1; j <= 6; j++) {
		xiP -= BETA[j - 1] * Math.sin(2 * j * xi) * Math.cosh(2 * j * eta);
		etaP -= BETA[j - 1] * Math.cos(2 * j * xi) * Math.sinh(2 * j * eta);
	}
	const tauP = Math.sin(xiP) / Math.sqrt(Math.sinh(etaP) ** 2 + Math.cos(xiP) ** 2);
	const lambda = Math.atan2(Math.sinh(etaP), Math.cos(xiP));
	// The latitude whose conformal latitude is tauP, by Newton's method (Karney 2011, equations 19 to 21).
	const e2 = E * E;
	let tau = tauP;
	for (let i = 0; i < 10; i++) {
		const root = Math.sqrt(1 + tau * tau);
		const sigma = Math.sinh(E * Math.atanh(E * tau / root));
		const tauI = tau * Math.sqrt(1 + sigma * sigma) - sigma * root;
		const step = (tauP - tauI) / Math.sqrt(1 + tauI * tauI) * (1 + (1 - e2) * tau * tau) / ((1 - e2) * root);
		tau += step;
		if (Math.abs(step) < 1e-15) break;
	}
	return [(lambda + lon0) * 180 / Math.PI, Math.atan(tau) * 180 / Math.PI];
}
