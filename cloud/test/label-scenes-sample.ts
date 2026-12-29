// The sample map's half of build-label-fixture.ts. The whole map is the crop: it is small.
import type { LabelScenes } from "./build-label-fixture.ts";

const PHONE = [390, 844], DESKTOP = [1280, 800];
const CABIN = [-114.63629945, 44.51746775], MIDDLE = [-114.6297, 44.5215], BIRCH_FORD = [-114.6336471, 44.5158812];
const STONE_FORD = [-114.6276743, 44.5256755], ASTER = [-114.6228467, 44.5250288];

export default {
	source: "ios/Silva/Resources/Sample/native/layout.json",
	crop: [[-114.6514182, 44.5046257, -114.6085818, 44.5353743]],
	scenesEastOf: -114.605,
	foreign: [-114.595, 44.52], structure: [-114.59, 44.52], thinning: [-114.585, 44.52],
	cases: [
		{ name: "Nothing at the opening view, names just past the margin", screen: PHONE, center: CABIN, overview: 16, views: [{ zoom: 16 }, { zoom: 16.34 }, { zoom: 16.35 }] },
		{ name: "Phone zooming in on the cabin", screen: PHONE, center: CABIN, views: [15, 15.5, 16, 16.5, 17, 17.5, 18, 18.5, 19].map((zoom) => ({ zoom })) },
		{ name: "Desktop zooming in and back out", screen: DESKTOP, center: MIDDLE, views: [14.5, 15, 15.5, 16, 16.75, 16, 15.5, 14.75].map((zoom) => ({ zoom })) },
		{ name: "Names clear of the trails beside a crossing mark", screen: PHONE, center: BIRCH_FORD, views: [16.25, 17, 17.5, 18].map((zoom) => ({ zoom })) },
		{ name: "A second crossing mark on a wide screen", screen: DESKTOP, center: STONE_FORD, views: [16, 16.75, 17.5, 18.25].map((zoom) => ({ zoom })) },
		{ name: "Controls covering part of the map", screen: PHONE, center: CABIN, views: [
			{ zoom: 16.5 },
			{ zoom: 16.5, controls: [[0, 300, 390, 260]] },
			{ zoom: 17, controls: [[0, 0, 390, 420]] },
			{ zoom: 17 },
		] },
		{ name: "Panning names toward the edge of the screen", screen: PHONE, center: CABIN, views: [
			{ zoom: 16.75 },
			{ zoom: 16.75, center: [-114.6351, 44.5175] },
			{ zoom: 16.75, center: [-114.6343, 44.5175] },
			{ zoom: 16.75, center: [-114.6363, 44.5195] },
		] },
		{ name: "Distances along the trails", screen: DESKTOP, center: STONE_FORD, views: [18, 18.5, 19].map((zoom) => ({ zoom })) },
		{ name: "A name inside a meadow", screen: PHONE, center: ASTER, views: [16, 16.25, 16.5, 16.75, 17].map((zoom) => ({ zoom })) },
	],
} satisfies LabelScenes;
