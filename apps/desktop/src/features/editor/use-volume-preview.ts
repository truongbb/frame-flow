import { useCallback, useEffect, useRef, useState } from "react";
import { previewScale, previewVolume } from "./preview/sync";

/**
 * "Listen" for the volume sliders: plays the sounds of a mix together, each at the level of its slider, so the user can
 * hear what they set. It is a sketch with plain media elements, like the studio player (preview/sync.ts): a media
 * element cannot play louder than 100%, so when a level is above it every sound is turned down by the same factor and
 * the balance stays the one the render uses (the render applies the same linear gains).
 *
 * Nothing may keep sounding after the user moves on, so it stops on: unmount (leaving the screen or the panel), a
 * press or key anywhere outside the elements marked with {@link VOLUME_PREVIEW_SCOPE}, the window losing focus or being
 * hidden, a change of the sounds, and the end of the sounds.
 */

export interface PreviewTrack {
  /** The role in the mix: "original", "background", "vocals" or "voice". */
  key: string;
  url: string;
  /** The linear gain the render applies (0 to 2). */
  gain: number;
  /** Follows the video's own time: starts at the playhead. Otherwise it starts at 0. */
  timeline?: boolean;
  /** A short sample that repeats for as long as the others play. */
  loop?: boolean;
}

/** Spread on the listen button and on the sliders: a press inside them does not stop the sound. */
export const VOLUME_PREVIEW_SCOPE = { "data-volume-preview": "" } as const;
const SCOPE_SELECTOR = "[data-volume-preview]";

export interface VolumePreview {
  playing: boolean;
  /** The last start failed: no sound could be played. */
  failed: boolean;
  available: boolean;
  toggle(): void;
  stop(): void;
}

/** Lets a media element go: paused, its source dropped so nothing is held or fetched. */
function release(el: HTMLAudioElement): void {
  try { el.pause(); } catch { /* an element that cannot pause has nothing playing */ }
  try {
    el.removeAttribute("src");
    el.load();
  } catch { /* the same */ }
}

export function useVolumePreview(
  tracks: PreviewTrack[],
  opts: {
    /** Where the timeline tracks start, in seconds; read when the sound starts. */
    startS?: () => number;
    /** Runs when the sound starts: the caller silences anything else that is playing. */
    onStart?: () => void;
  } = {},
): VolumePreview {
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);
  const els = useRef(new Map<string, HTMLAudioElement>());
  const session = useRef(0);
  const latest = useRef({ tracks, opts });
  useEffect(() => { latest.current = { tracks, opts }; });

  // What the sounds are, and what their levels are: a change of the first stops the sound, a change of the second only moves the level.
  const sources = tracks.map((t) => `${t.key}|${t.url}|${t.timeline ? 1 : 0}|${t.loop ? 1 : 0}`).join("\n");
  const levels = tracks.map((t) => `${t.key}:${t.gain}`).join("\n");

  /** Stops every element. Returns whether anything was playing. Safe to call at any time and from an unmounting effect. */
  const teardown = useCallback((): boolean => {
    session.current++;
    const map = els.current;
    if (map.size === 0) return false;
    for (const el of map.values()) release(el);
    map.clear();
    return true;
  }, []);
  const stop = useCallback(() => { if (teardown()) setPlaying(false); }, [teardown]);

  const start = useCallback(() => {
    teardown();
    const { tracks: list, opts: o } = latest.current;
    if (list.length === 0) return;
    o.onStart?.();
    const mine = ++session.current;
    const offset = Math.max(0, o.startS?.() ?? 0);
    const scale = previewScale(list.map((t) => t.gain));
    const onEnded = () => {
      // Done when everything that does not repeat has ended.
      if ([...els.current.values()].every((el) => el.loop || el.ended)) stop();
    };
    for (const track of list) {
      const el = new Audio();
      el.preload = "auto";
      el.loop = !!track.loop;
      el.volume = previewVolume(track.gain, scale);
      el.src = track.url;
      if (track.timeline && offset > 0) {
        const place = () => { el.currentTime = offset; };
        // Some engines drop a position set before the length is known.
        try { place(); } catch { /* set again below */ }
        el.addEventListener("loadedmetadata", place, { once: true });
      }
      el.addEventListener("ended", onEnded);
      els.current.set(track.key, el);
    }
    setFailed(false);
    setPlaying(true);
    const plays = [...els.current.values()].map((el) => {
      try { return Promise.resolve(el.play()).then(() => true, () => false); } catch { return Promise.resolve(false); }
    });
    void Promise.all(plays).then((results) => {
      // A newer start or a stop already dealt with these elements.
      if (session.current !== mine || results.some(Boolean)) return;
      setFailed(true);
      stop();
    });
  }, [teardown, stop]);

  const toggle = useCallback(() => { if (els.current.size > 0) stop(); else start(); }, [start, stop]);

  // The same sound at another level.
  useEffect(() => {
    const scale = previewScale(latest.current.tracks.map((t) => t.gain));
    for (const t of latest.current.tracks) {
      const el = els.current.get(t.key);
      if (el) el.volume = previewVolume(t.gain, scale);
    }
  }, [levels]);

  // Other sounds (another mode, a new voice track, a renewed address): what plays no longer matches.
  // Synchronizes the external media elements with the sources: the state only follows what the elements are doing.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => { stop(); }, [sources, stop]);

  // Leaving: the screen, the panel or the studio unmounts it, and WebKit keeps a detached element sounding.
  useEffect(() => () => { teardown(); }, [teardown]);

  useEffect(() => {
    if (!playing) return;
    const outside = (e: Event) => {
      if (e.target instanceof Element && e.target.closest(SCOPE_SELECTOR)) return;
      stop();
    };
    const hidden = () => { if (document.hidden) stop(); };
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("click", outside, true);
    document.addEventListener("keydown", outside, true);
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("blur", stop);
    window.addEventListener("pagehide", stop);
    window.addEventListener("popstate", stop);
    window.addEventListener("hashchange", stop);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("click", outside, true);
      document.removeEventListener("keydown", outside, true);
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("blur", stop);
      window.removeEventListener("pagehide", stop);
      window.removeEventListener("popstate", stop);
      window.removeEventListener("hashchange", stop);
    };
  }, [playing, stop]);

  return { playing, failed, available: tracks.length > 0, toggle, stop };
}
