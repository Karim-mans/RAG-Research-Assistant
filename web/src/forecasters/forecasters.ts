// The forecasters as the page knows them, in the order of scripts/forecasters/registry.py, which is the list that counts:
// the published file leaves out one with no figures or that may not be shown, so the page needs the names to say who is
// missing (tests/test_forecaster_page_list.py holds the two lists together). Each has a look of its own on the chart, the
// same for both prices, so that the lines differ in their dashes and marker shapes and never by colour alone.

export type Look = "eia" | "world-bank" | "ecb" | "australia" | "imf";

export interface KnownForecaster {
  series: string;
  price: "brent" | "us_gas";
  name: string;
  look: Look;
  /** How often the page expects its publisher to be read without a failure, in days: the nightly run reads the scripted
   * ones each night; the Australian and IMF figures are entered by hand after each edition. */
  readEvery: number;
}

export const FORECASTERS: KnownForecaster[] = [
  { series: "BREPUUS", price: "brent", name: "EIA", look: "eia", readEvery: 2 },
  { series: "WB_BRENT", price: "brent", name: "World Bank", look: "world-bank", readEvery: 2 },
  { series: "ECB_SPF_BRENT", price: "brent", name: "ECB survey", look: "ecb", readEvery: 2 },
  // Quarterly and half-yearly editions, with a month's grace to read each one.
  { series: "AU_REQ_BRENT", price: "brent", name: "Australia", look: "australia", readEvery: 92 + 31 },
  { series: "IMF_WEO_OIL", price: "brent", name: "IMF", look: "imf", readEvery: 183 + 31 },
  { series: "NGHHUUS", price: "us_gas", name: "EIA", look: "eia", readEvery: 2 },
  { series: "WB_US_GAS", price: "us_gas", name: "World Bank", look: "world-bank", readEvery: 2 },
];

const LOOKS: Look[] = ["eia", "world-bank", "ecb", "australia", "imf"];

/** A forecaster's look; one the page does not know yet takes one by its place among the lines. */
export function lookOf(series: string, place: number): Look {
  return FORECASTERS.find((f) => f.series === series)?.look ?? LOOKS[place % LOOKS.length];
}
