import { estimates, monthName } from "./model";
import type { Edition } from "./types";

/** Says which of the months shown are estimates, and what that means for the page's other figures; nothing without any. */
export function EstimateNote({ edition, range }: { edition: Edition; range: { from: string; through: string } }) {
  const months = estimates(edition).map((p) => p.month).filter((m) => m >= range.from && m <= range.through);
  if (!months.length) return null;
  const names = new Intl.ListFormat("en-GB").format(months.map((m) => monthName(m)));
  return (
    <p className="estimate-note">
      {names} {months.length === 1 ? "is EIA’s own estimate" : "are EIA’s own estimates"}, made before the real{" "}
      {months.length === 1 ? "figure was" : "figures were"} out, so no forecast is scored against {months.length === 1 ? "it" : "them"}.
    </p>
  );
}
