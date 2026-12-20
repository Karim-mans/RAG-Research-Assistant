import { NotShown, Paused } from "./api";

/** Why something could not be read: the server's own message when that is no fault (the nightly update, or an answer not shown at present), or else `otherwise`. */
export function LoadProblem({ error, otherwise, className = "notice" }: { error: unknown; otherwise: string; className?: string }) {
  return error instanceof Paused || error instanceof NotShown
    ? <p role="status" className={className}>{error.message}</p>
    : <p role="alert" className={className}>{otherwise}</p>;
}
