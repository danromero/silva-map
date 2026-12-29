/** cloud/deploy.generated.json, or the tests' fixture, as the build bundles it: see cloud/deploy-config.ts. */
declare module "virtual:deploy-config" {
	const config: import("./deploy.ts").DeployConfig;
	export default config;
}
/** The pack's data/zones-seed.json, or no zones when it has none; the tests' own in tests. */
declare module "virtual:zones-seed" {
	const zones: import("./zone-model.ts").ZoneDocument;
	export default zones;
}
