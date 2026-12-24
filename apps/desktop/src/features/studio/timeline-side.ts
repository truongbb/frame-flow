/** Where the subtitle list sits: beside the video (in a window wide enough for it) or under it. Kept between videos. */
export type TimelineSide = "right" | "bottom";
const KEY = "frameflow.studio.timelineSide";

export function readTimelineSide(): TimelineSide {
  try { return localStorage.getItem(KEY) === "bottom" ? "bottom" : "right"; } catch { return "right"; }
}
export function writeTimelineSide(side: TimelineSide): void {
  try { localStorage.setItem(KEY, side); } catch { /* the choice then lasts for this video only */ }
}
