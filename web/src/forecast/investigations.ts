import { useEffect, useState } from "react";
import { fetchInvestigations } from "../api";
import { usePublication } from "../publication";

/** Whether a forecast change can be investigated right now. The data files are served even while the API that would
 * investigate is stopped, so the page asks that API itself. */
export type Investigations = { status: "loading" | "available" | "unavailable" }
  | { status: "paused"; message: string } | { status: "unreachable"; error: unknown };

/** Shown when the API gives no answer outside the nightly update (LoadProblem). */
export const UNREACHABLE = "Investigations cannot be reached right now. Please try again later.";

/** Asked again when the page starts again from another version, as when a data series is taken off the site. */
export function useInvestigations(): Investigations {
  const { load } = usePublication();
  const [state, setState] = useState<Investigations>({ status: "loading" });
  useEffect(() => {
    let current = true;
    fetchInvestigations()
      .then(({ available, message }): Investigations =>
        message ? { status: "paused", message } : { status: available ? "available" : "unavailable" })
      .catch((error): Investigations => ({ status: "unreachable", error }))
      .then(answer => current && setState(answer));
    return () => { current = false; };
  }, [load]);
  return state;
}
