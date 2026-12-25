// The replay's movement: the line travels to the next step, which the page reaches when the line does, and the axes slide
// to their new range. Only the drawing moves. What stands between two editions is no forecast, so nothing here is ever
// written out as a figure.
import { useLayoutEffect, useRef, useState } from "react";

const AXES_MS = 500;
export const STEP_MS = 1800;  // from step to step while the replay plays: long enough to read a step's line
export const PRESS_MS = 600;  // a step taken by hand, and the rest of one that was paused

export interface Spot { at: number; value: number }

/** What is drawn at one moment. */
interface Frame {
  /** The line's vertices: the steps reached and the one it travels to or, while it draws back, the one just left. */
  trail: Spot[];
  /** How far along the trail the line has come: 2.5 is halfway between its third and fourth vertex. */
  head: number;
  /** The time axis's start and end, then the value axis's. */
  axes: number[];
}

/** Whether the visitor wants no movement: each step is then drawn at once. */
export const still = () => typeof window.matchMedia !== "function" || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const ease = (t: number) => t * t * (3 - 2 * t);
const between = (from: number, to: number, t: number) => from + (to - from) * t;

/** The line and axes to draw now, on their way to the last of `points`. While the replay plays, the line keeps one pace
 * for the whole of a step, so that it runs on from step to step without a stop. */
export function useGlide(points: Spot[], axes: number[], playing: boolean) {
  const goal: Frame = { trail: points, head: points.length - 1, axes };
  const [shown, setShown] = useState(goal);
  const now = useRef(goal);  // the frame drawn last, from which a new movement starts

  useLayoutEffect(() => {
    const from = now.current;
    const draw = (frame: Frame) => { now.current = frame; setShown(frame); };
    const way = Math.abs(goal.head - from.head);
    // The page's clock can call a step reached a frame before the line is there.
    const arrived = way < 0.05 && from.axes.every((edge, i) => edge === axes[i]);
    // A leap, as from the last step back to the first, has no path to follow.
    if (arrived || way > 2 || still()) return draw(goal);

    const trail = points.length > from.head ? points : from.trail;
    const lineMs = playing ? STEP_MS : PRESS_MS;
    let began: number | null = null;
    let next = requestAnimationFrame(function move(time) {
      began ??= time;
      const past = time - began;
      if (past >= Math.max(lineMs, AXES_MS)) return draw(goal);
      const line = Math.min(1, past / lineMs);
      const slide = ease(Math.min(1, past / AXES_MS));
      draw({
        trail, head: between(from.head, goal.head, playing ? line : ease(line)),
        axes: axes.map((edge, i) => between(from.axes[i], edge, slide)),
      });
      next = requestAnimationFrame(move);
    });
    return () => cancelAnimationFrame(next);
  }, [points.length, axes.join(), playing]);

  const whole = Math.floor(shown.head);
  const [last, following] = [shown.trail[whole], shown.trail[whole + 1]];
  const part = shown.head - whole;
  const tip = part > 0 && following
    ? { at: between(last.at, following.at, part), value: between(last.value, following.value, part) } : null;
  return { line: [...shown.trail.slice(0, whole + 1), ...(tip ? [tip] : [])], tip, axes: shown.axes };
}
