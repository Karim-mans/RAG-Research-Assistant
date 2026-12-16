import { render, screen } from "@testing-library/react";
import { ForecastChart } from "./ForecastChart";
import { HENRY_HUB } from "./sample";

test("draws a latest observation as its own mark, apart from the outcome line", () => {
  // A made-up provisional value for a month no edition has recorded yet; the sample itself has none.
  render(
    <ForecastChart
      editions={HENRY_HUB}
      focus={5}
      showEarlier={false}
      showOutcome
      observations={[{ date: "2026-11-20", value: 4.1 }]}
      unit="dollars per million Btu"
      selected={null}
      onSelect={() => {}}
    />,
  );
  expect(screen.getByRole("img", { name: "Latest observation 2026-11-20: $4.10" })).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "November 2026 edition, dollars per million Btu" })).toBeInTheDocument();
});
