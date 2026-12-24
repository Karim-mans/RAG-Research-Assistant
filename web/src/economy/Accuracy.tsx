// How past forecasts did, as both Economy pages show it next to the forecasts it scores: one table by lead time, with the
// bias and the average size of error named apart and the counts each rests on. Figures come ready-made from the page's
// file (scripts/economy/accuracy.py); nothing is worked out here but their wording.
import { Part } from "../Part";
import type { Accuracy as Scored, AccuracyBand } from "../inflation/types";
import { inSentence } from "./FedProjections";
import { finite, known } from "../known";

const BANDS: Record<string, string> = {
  "0-3": "0 to 3 months", "4-6": "4 to 6 months", "7-12": "7 to 12 months", "13+": "13 months or more",
  "0-5": "0 to 5 months", "6-11": "6 to 11 months", "12-23": "12 to 23 months", "24+": "24 months or more",
};

/** "+0.25" or "−0.25" in points; "+27.5" in hundredths of a point. */
function signed(value: number, hundredths: boolean) {
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${unsigned(value, hundredths)}`;
}

/** "0.25" in points; "27.5" in hundredths of a point. */
const unsigned = (value: number, hundredths: boolean) => Math.abs(finite(value)).toFixed(hundredths ? 1 : 2);

function yearsText(years: string[]) {
  if (!years.length) return "none";
  return years.length === 1 ? `1 (${known(years[0])})` : `${years.length} (${years[0]} to ${years[years.length - 1]})`;
}

type Props = { accuracy: Scored; name: string };

export function Accuracy(props: Props) {
  return <Part name={`How past ${props.name} did`}><Table {...props} /></Part>;
}

function Table({ accuracy, name }: Props) {
  if (!accuracy.scored) {
    return (
      <div className="accuracy">
        <h4>How past {name} did</h4>
        <p>No accuracy figure is given. {accuracy.why_not_scored}</p>
      </div>
    );
  }
  const hundredths = accuracy.error_in.startsWith("hundredths");
  const outcomes = (["latest", "first"] as const).filter((o) => accuracy.outcomes[o]);
  const fewest = accuracy.no_average_below;
  const figures = (band: AccuracyBand, outcome: "latest" | "first") => {
    const scored = band[outcome];
    if (scored) return [<td key="bias">{signed(scored.bias, hundredths)}</td>, <td key="size">{unsigned(scored.size, hundredths)}</td>];
    const why = !band.forecasts ? "none" : fewest === null ? "no average" : `no average: fewer than ${known(fewest)} years`;
    return [<td key="bias">{why}</td>, <td key="size">{why}</td>];
  };
  return (
    <div className="accuracy">
      <h4>How past {name} did</h4>
      <p>
        Each forecast is compared with {inSentence(accuracy.outcome)}. Its error is the forecast minus that outcome,
        in {accuracy.error_in}, so a positive error means the forecast was too high. Lead time is
        the {accuracy.lead_time}.
      </p>
      <p>
        The <strong>bias</strong> is the average error with its sign: whether forecasts ran too high or too low. The <strong>average
        size of error</strong> ignores the sign: how far off they were. A bias near zero can mean that misses high and low cancelled
        out, so it does not on its own mean the forecasts were accurate. Many editions forecast the same period, so each period’s
        errors are averaged first and every period counts once.
      </p>
      <div className="forecast-table">
        <table>
          <caption>How past {name} did, by lead time</caption>
          <thead>
            <tr>
              {["Lead time", "Forecasts", "Target periods", "Years"].map((h) => <th key={h} scope="col">{h}</th>)}
              {outcomes.flatMap((o) => [
                <th key={`${o} bias`} scope="col">Bias against {accuracy.outcomes[o]}</th>,
                <th key={`${o} size`} scope="col">Average size of error against {accuracy.outcomes[o]}</th>,
              ])}
            </tr>
          </thead>
          <tbody>
            {accuracy.bands.map((band) => (
              <tr key={band.band}>
                <th scope="row">{BANDS[band.band] ?? band.band}</th>
                <td>{band.forecasts}</td>
                <td>{band.target_periods}</td>
                <td>{yearsText(band.years)}{band.forecasts > 0 && band.few ? ", few" : ""}</td>
                {outcomes.flatMap((o) => figures(band, o))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        A band resting on fewer than {accuracy.few_below} {accuracy.few_in} is marked as few
        {fewest !== null && <>, and one resting on fewer than {fewest} years shows no average</>}.
        {accuracy.years_differ && " The bands rest on different years, so a longer lead time is not simply worse or better."}
      </p>
      {accuracy.bands.filter((band) => band.missing).map((band) => (
        <p key={band.band}>
          {BANDS[band.band] ?? band.band}: {band.missing} target period{band.missing === 1 ? " was" : "s were"} left out
          and counted as missing, as {band.missing_why.join("; ")}.
        </p>
      ))}
    </div>
  );
}
