/** What scripts/build_demo_site.cjs bundles for the demo: server.ts's DemoData and the repository's address. */
declare module "virtual:demo-data" {
	const data: import("./server.ts").DemoData & { repo: string };
	export default data;
}
