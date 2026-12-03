// Node test for web/scoring.js. Run: node tests/scoring.test.js
const assert = require("assert");
const { score } = require("../winter_run_map/web/scoring.js");

const H = 3.6e6;
const end = Date.UTC(2026, 0, 10, 12);
const base = { clearHours: { S: 12, "1A": 12, "1": 24, "2": 48, "3": 72, "4": 120 }, bigFactor: 1.5, bigStorm: false };
const ctx = (hoursAfter, extra = {}) => ({ ...base, stormEnd: end, at: end + hoursAfter * H, ...extra });

assert.equal(score({ Priority: "2" }, { ...base, stormEnd: null, at: end }).status, "priority");
assert.equal(score({ Priority: "2" }, ctx(-1)).status, "ongoing");
assert.equal(score({ Priority: "2" }, ctx(10)).status, "not_yet");
assert.equal(score({ Priority: "2" }, ctx(30)).status, "progress");
assert.equal(score({ Priority: "2" }, ctx(50)).status, "likely");
assert.equal(score({ Priority: "2" }, ctx(50, { bigStorm: true })).status, "progress"); // needs 72 h
assert.equal(score({ Priority: "1A" }, ctx(13)).status, "likely");
// GPS pass after storm end beats the estimate
assert.equal(score({ Priority: "4", plow_sidewalk: end / 1000 + 3600 }, ctx(2)).status, "plowed");
// a pass from before the storm ended doesn't count
assert.equal(score({ Priority: "4", plow_sidewalk: end / 1000 - 3600 }, ctx(2)).status, "not_yet");
// a pass after the chosen run time doesn't count either
assert.equal(score({ Priority: "4", plow_sidewalk: end / 1000 + 5 * 3600 }, ctx(2)).status, "not_yet");
// steep warning and street-plow note
const r = score({ Priority: "1", Steep: "Y", plow_street: end / 1000 + 60 }, ctx(30));
assert.ok(r.notes.some(n => n.includes("STEEP")));
assert.ok(r.notes.some(n => n.includes("road beside it plowed")));
console.log("scoring.test.js: all passed");
