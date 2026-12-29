import seed from "virtual:zones-seed";
import { zoneTests } from "./zones-suite.ts";

// test/fixtures/zones-seed.json, which the tests' Worker starts from too.
zoneTests(seed, { acres: 146.6, latitude: 36.75, lot: "Mill Lot", lotNeighbors: ["3", "9"] });
