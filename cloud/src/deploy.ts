/**
 * This deployment's settings: cloud/deploy.generated.json, which scripts/deploy_config.py writes from the pack's property.toml,
 * bundled in by the build (cloud/deploy-config.ts). The tests get cloud/test/deploy.fixture.json in its place.
 */

import generated from "virtual:deploy-config";

export interface DeployConfig {
	format: number;
	worker: string;
	d1_name: string;
	r2_bucket: string;
	/** The public homepage's hostname; empty for none. */
	home_host: string;
	map_host: string;
	/** The email check's hostname; empty for none. */
	check_host: string;
	/** Such as https://team.cloudflareaccess.com. */
	access_team_domain: string;
	access_aud: string;
	/** Issuers of a team's former name, honored for the sessions made before the rename (access.ts). */
	access_retired_issuers: string[];
	/** The day they stop being honored, YYYY-MM-DD, from midnight UTC; empty for none. */
	access_retired_until: string;
	/** Lower-case addresses that may edit the map, its zones and trails. */
	editors: string[];
	/** "owner/repo" whose map publisher workflow the Worker starts; empty starts nothing. */
	github_repo: string;
	user_agent: string;
	/** The phone app's URL scheme, which the Connect page sends its token back to. */
	connect_scheme: string;
	/** [area] center_lat, for the zones' meters (zone-model.ts). */
	center_lat: number;
	brand: { app_name: string; color: string; dark: string; shade: string; icon_svg: string | null };
}

export const DEPLOY: DeployConfig = generated;

/** Whether this signed-in address may change the map, the zones and the live trails. */
export const isEditor = (email: string): boolean => DEPLOY.editors.includes(email);
