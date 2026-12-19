import { useEffect, useState } from "react";
import { fetchInvestigations } from "../api";

/** Whether a forecast change can be investigated right now. The data files are served even while the API that would
 * investigate is stopped, so the page asks that API itself. */
export type Investigations = { status: "loading" | "available" | "unavailable" } | { status: "unreachable"; error: unknown };

/** Shown when the API gives no answer outside the nightly update (LoadProblem). */
export const UNREACHABLE = "Investigations cannot be reached right now. Please try again later.";

export function useInvestigations(): Investigations {
  const [state, setState] = useState<Investigations>({ status: "loading" });
  useEffect(() => {
    let current = true;
    fetchInvestigations()
      .then((available): Investigations => ({ status: available ? "available" : "unavailable" }))
      .catch((error): Investigations => ({ status: "unreachable", error }))
      .then(answer => current && setState(answer));
    return () => { current = false; };
  }, []);
  return state;
}
