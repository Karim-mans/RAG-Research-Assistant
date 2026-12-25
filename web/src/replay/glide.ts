// The replay's movement: the line travels on to the step just reached and the axes slide to their new range. Only the
// drawing moves. What stands between two editions is no forecast, so nothing here is ever written out as a figure.
import { useLayoutEffect, useRef, useState } from "react";

const AXES_MS = 500;
const PRESS_MS = 600;  // a step taken by hand, and the rest of one that was paused

export interface Spot { at: number; value: number }

/** What is drawn at one moment. */
interface Frame {
  /** The line's vertices: the steps reached or, while the line draws back, those and the step just left. */
  trail: Spot[];
  /** How far along the trail the line has come: 2.5 is halfway between its third and fourth vertex. */
  head: number;
  /** The time axis's start and end, then the value axis's. */
  axes: number[];
}

const still = () => typeof window.matchMedia !== "function" || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const ease = (t: number) => t * t * (3 - 2 * t);
const between = (from: number, to: number, t: number) => from + (to - from) * t;

/** The line and axes to draw now, on their way to the steps reached. With `travel`, the time a playing replay gives each
 * step, the line keeps one pace for the whole of it, so that it runs on from step to step without a stop. */
export function useGlide(points: Spot[], axes: number[], travel: number | null) {
  const goal: Frame = { trail: points, head: points.length - 1, axes };
  const [shown, setShown] = useState(goal);
  const now = useRef(goal);  // the frame drawn last, from which a new movement starts
  const steps = useRef(points.length);

  useLayoutEffect(() => {
    const from = now.current;
    const draw = (frame: Frame) => { now.current = frame; setShown(frame); };
    const near = Math.abs(points.length - steps.current) <= 1;
    steps.current = points.length;
    const arrived = from.head === goal.head && from.axes.every((edge, i) => edge === axes[i]);
    // A leap, as from the last step back to the first, has no path to follow.
    if (arrived || !near || still()) return draw(goal);

    const trail = points.length > from.head ? points : from.trail;
    const lineMs = travel ?? PRESS_MS;
    let began: number | null = null;
    let next = requestAnimationFrame(function move(time) {
      began ??= time;
      const past = time - began;
      if (past >= Math.max(lineMs, AXES_MS)) return draw(goal);
      const line = Math.min(1, past / lineMs);
      const slide = ease(Math.min(1, past / AXES_MS));
      draw({
        trail, head: between(from.head, goal.head, travel === null ? ease(line) : line),
        axes: axes.map((edge, i) => between(from.axes[i], edge, slide)),
      });
      next = requestAnimationFrame(move);
    });
    return () => cancelAnimationFrame(next);
  }, [points.length, axes.join(), travel]);

  const whole = Math.floor(shown.head);
  const [last, following] = [shown.trail[whole], shown.trail[whole + 1]];
  const part = shown.head - whole;
  const tip = part > 0 && following
    ? { at: between(last.at, following.at, part), value: between(last.value, following.value, part) } : null;
  return { line: [...shown.trail.slice(0, whole + 1), ...(tip ? [tip] : [])], tip, axes: shown.axes };
}
