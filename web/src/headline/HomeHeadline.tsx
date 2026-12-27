import { useEffect, useState } from "react";
import { isOff, readNotices } from "../forecast/notices";
import type { ForecastIndex } from "../forecast/types";
import { usePublication, type Load } from "../publication";
import { readOutlook, type Outlook } from "../topic/series";
import { HeadlineChart, HeadlineSpace } from "./HeadlineChart";

const BRENT = "BREPUUS";

async function readBrent(load: Load) {
  const [index, notices] = await Promise.all([load("index.json") as Promise<ForecastIndex>, readNotices(load)]);
  return isOff(notices, BRENT) ? null : readOutlook(BRENT, index, load);
}

/** Brent beside Home's title. Without its file, or with Brent taken off the site, the title stands alone. */
export function HomeHeadline() {
  const { load } = usePublication();
  const [read, setRead] = useState<Outlook | null | "loading">("loading");
  useEffect(() => {
    let wanted = true;
    setRead("loading");
    readBrent(load).catch(() => null).then((outlook) => { if (wanted) setRead(outlook); });
    return () => { wanted = false; };
  }, [load]);
  if (read === "loading") return <HeadlineSpace />;
  return read && <HeadlineChart {...read} />;
}
