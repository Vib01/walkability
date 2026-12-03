// Block 5: "Is it clear yet?" scoring. Runs in the browser and in Node tests.
(function (root) {
  const COLORS = {
    plowed: "#00692f",   // a sidewalk machine actually passed after the storm
    likely: "#2fb344",   // enough time has passed for this priority
    progress: "#f59f00", // about halfway through the expected window
    not_yet: "#d63939",  // too early
    ongoing: "#868e96",  // storm hasn't ended yet
    "1A": "#1864ab", "S": "#1864ab", "1": "#1c7ed6", "2": "#4dabf7", "3": "#a5d8ff", "4": "#d0ebff",
  };
  const LABELS = {
    plowed: "Plowed (GPS confirmed)", likely: "Likely clear", progress: "In progress",
    not_yet: "Not cleared yet", ongoing: "Storm ongoing",
  };

  function fmtHours(h) {
    if (h < 1) return Math.max(1, Math.round(h * 60)) + " min";
    if (h < 48) return Math.round(h) + " h";
    return (h / 24).toFixed(1) + " days";
  }
  function fmtClock(sec) {
    return new Date(sec * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
  }

  /**
   * props: {Priority, Steep, plow_sidewalk, plow_street} (plow_* = unix seconds or null)
   * ctx:   {at: ms, stormEnd: ms|null, bigStorm: bool, clearHours: {...}, bigFactor: number}
   */
  function score(props, ctx) {
    const pr = String(props.Priority || "").trim() || "4";
    const steep = props.Steep === "Y";
    const notes = [];
    if (steep) notes.push("STEEP: expect ice even when cleared");
    if (props.SchoolZone || pr === "S") notes.push("school zone");

    if (ctx.stormEnd == null) {
      return { status: "priority", color: COLORS[pr] || COLORS["4"], weight: steep ? 5 : 3,
               label: "Priority " + pr, notes };
    }
    const endS = ctx.stormEnd / 1000;
    if (props.plow_street && props.plow_street >= endS)
      notes.push("road beside it plowed " + fmtClock(props.plow_street));
    if (ctx.at < ctx.stormEnd) {
      return { status: "ongoing", color: COLORS.ongoing, weight: 3, label: LABELS.ongoing, notes };
    }
    if (props.plow_sidewalk && props.plow_sidewalk >= endS && props.plow_sidewalk <= ctx.at / 1000) {
      notes.unshift("sidewalk plow passed " + fmtClock(props.plow_sidewalk));
      return { status: "plowed", color: COLORS.plowed, weight: steep ? 6 : 4, label: LABELS.plowed, notes };
    }
    const need = (ctx.clearHours[pr] ?? ctx.clearHours["4"]) * (ctx.bigStorm ? ctx.bigFactor : 1);
    const h = (ctx.at - ctx.stormEnd) / 3.6e6;
    let status;
    if (h >= need) status = "likely";
    else if (h >= need / 2) status = "progress";
    else status = "not_yet";
    if (status !== "likely") notes.unshift("priority " + pr + ", ~" + fmtHours(need - h) + " to go (estimate)");
    else notes.unshift("priority " + pr + ", expected done " + fmtHours(h - need) + " ago (estimate)");
    return { status, color: COLORS[status], weight: steep ? 5 : 3, label: LABELS[status], notes };
  }

  const api = { score, COLORS, LABELS, fmtHours };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WinterScore = api;
})(this);
