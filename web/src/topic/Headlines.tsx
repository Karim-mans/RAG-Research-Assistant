// Other outlets' headlines at the foot of a topic page: title, outlet, time and a link that opens the outlet. They are
// not the site's own checked content, so they have a plain list of their own with no panel, and say so.
import { useRef } from "react";
import { dayName } from "../chart/model";
import { Part } from "../Part";
import { useFile, usePublication } from "../publication";

// scripts/headlines/strip.py writes this beside the publications.
type Headline = { title: string; url: string; at: string };
type Outlet = { id: string; outlet: string; time: string; credit: string; refreshed_at: string; headlines: Headline[] };

// A feed that keeps failing leaves its last headlines in the file, and a run that is killed leaves them all.
const STALE_MS = 3 * 24 * 3600 * 1000;

const moment = (at: string) => `${dayName(at.slice(0, 10))}, ${at.slice(11, 16)} UTC`;

export function Headlines() {
  return <Part name="The headlines from other outlets"><Strip /></Part>;
}

function Strip() {
  const { data, error } = useFile<{ outlets: Outlet[] }>(usePublication().headlines, "headlines.json");
  // The strip stays while its file is read again, so it does not blink. A file that cannot be read takes it down: the
  // file is deleted when nothing may be shown.
  const last = useRef<Outlet[]>([]);
  if (data !== undefined || error !== undefined) last.current = data?.outlets ?? [];
  const outlets = last.current.filter((each) => Date.now() - Date.parse(each.refreshed_at) <= STALE_MS);
  if (!outlets.length) return null;
  const items = outlets.flatMap((each) => each.headlines.map((headline) => ({ ...headline, outlet: each.outlet, updated: each.time === "updated" })))
    .sort((a, b) => b.at.localeCompare(a.at));
  // The outlets are read one by one, so the line gives the check that is longest ago.
  const checked = outlets.map((each) => each.refreshed_at).sort()[0];
  return (
    <section className="outside" aria-labelledby="outside-headlines">
      <h2 id="outside-headlines">Headlines from other outlets</h2>
      <p className="section-date">Not checked by this site, and not used in its answers. Last checked {moment(checked)}</p>
      <ul>
        {items.map((item) => (
          <li key={item.url}>
            <span className="outlet">{item.outlet}</span>
            <a href={item.url}>{item.title} ↗</a>
            <time dateTime={item.at}>{item.updated && "Updated "}{moment(item.at)}</time>
          </li>
        ))}
      </ul>
      <small>{outlets.map((each) => each.credit).join(" ")}</small>
    </section>
  );
}
