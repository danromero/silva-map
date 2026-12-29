import { load, type Source } from "./land.ts";
import { render } from "./render.ts";
import type { View } from "./style.ts";
let loaded: ReturnType<typeof load>;
addEventListener("message", async ({ data }: MessageEvent<{ source: Source; view: View; save: boolean }>) => {
	try {
		loaded ??= load(data.source);
		const canvas = render(await loaded, data.view);
		if (data.save) postMessage({ blob: await canvas.convertToBlob() });
		else {
			const bitmap = canvas.transferToImageBitmap();
			postMessage({ bitmap }, { transfer: [bitmap] });
		}
	} catch (e) {
		postMessage({ error: String(e) });
	}
});
