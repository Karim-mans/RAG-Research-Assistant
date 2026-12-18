/** What a series' latest observations cover when it is not what the outlook's own figure covers. */
export const OBSERVATION_SCOPE: Record<string, { label: string; note: string }> = {
  NGWGPUS: {
    label: "Lower 48 states",
    note: "EIA’s weekly storage covers the Lower 48 states; the outlook’s end-of-month figure is the US total, about 1% higher.",
  },
};
