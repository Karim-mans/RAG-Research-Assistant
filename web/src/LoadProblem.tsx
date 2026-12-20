import { Paused } from "./api";

/** Why something could not be read: the nightly update's own message, which is no fault, or else `otherwise`. */
export function LoadProblem({ error, otherwise, className = "notice" }: { error: unknown; otherwise: string; className?: string }) {
  return error instanceof Paused
    ? <p role="status" className={className}>{error.message}</p>
    : <p role="alert" className={className}>{otherwise}</p>;
}
