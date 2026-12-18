import { useEffect, useState } from "react";
import { fetchInvestigations, Paused } from "../api";

/** Whether a forecast change can be investigated right now. The data files are served even while the API that would
 * investigate is stopped, so the page asks that API itself. */
export type Investigations = { status: "loading" | "available" | "unavailable" } | { status: "paused" | "failed"; message: string };

const FAILED = "Investigations cannot be reached right now. Please try again later.";

export function useInvestigations(): Investigations {
  const [state, setState] = useState<Investigations>({ status: "loading" });
  useEffect(() => {
    let current = true;
    fetchInvestigations()
      .then((available): Investigations => ({ status: available ? "available" : "unavailable" }))
      .catch((error): Investigations =>
        error instanceof Paused ? { status: "paused", message: error.message } : { status: "failed", message: FAILED })
      .then(answer => current && setState(answer));
    return () => { current = false; };
  }, []);
  return state;
}
