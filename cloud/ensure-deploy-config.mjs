// Before `npm run dev`, `build` and `typecheck`: a checkout that lacks cloud/deploy.generated.json writes it from its own
// property.toml, so a fresh worktree builds without a manual step. It never overwrites the file; deploys write their own
// (scripts/cloud_deploy.py). Where it can't be written, the build stops later with cloud/deploy-config.ts's message.
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const script = resolve(root, "scripts/deploy_config.py");
if (!existsSync(resolve(import.meta.dirname, "deploy.generated.json")) && existsSync(script) && existsSync(resolve(root, "property.toml"))) {
	const venv = resolve(root, ".venv/bin/python");
	try {
		execFileSync(existsSync(venv) ? venv : "python3", [script], { cwd: root, stdio: "inherit" });
	} catch {
		// The build's own message says what to run.
	}
}
