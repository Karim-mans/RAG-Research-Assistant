import { Paused } from "./api";

/** Why something could not be read: the nightly update's own message, which is no fault, or else `otherwise`. */
export function LoadProblem({ error, otherwise }: { error: unknown; otherwise: string }) {
  return error instanceof Paused
    ? <p role="status" className="notice">{error.message}</p>
    : <p role="alert" className="notice">{otherwise}</p>;
}
