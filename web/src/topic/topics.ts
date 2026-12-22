/** A topic page's own words and series; everything else about the pages is shared (TopicPage.tsx). */
export interface Topic {
  title: string;
  /** One plain sentence saying what the page answers. */
  opening: string;
  /** What the figures must not be taken for. */
  note?: string;
  /** Series ids as the forecast files name them, in the order shown. */
  series: string[];
  /** Its name among the topics of a news item (TOPICS in scripts/sources/news_labels.py), as the news section says it. */
  news: string;
}

export const TOPICS: Record<string, Topic> = {
  "/oil": {
    title: "Oil",
    opening: "How oil prices are developing, Brent for the world and WTI for the US, and what the EIA expects next.",
    series: ["BREPUUS", "WTIPUUS"],
    news: "oil",
  },
  "/gas": {
    title: "Gas",
    opening: "How US natural gas prices and storage are developing, and what the EIA expects next.",
    series: ["NGHHUUS", "NGWGPUS"],
    news: "gas",
  },
  "/electricity": {
    title: "Electricity",
    opening: "Whether US electricity generation is keeping pace with consumption, and what the EIA expects next.",
    note: "These are monthly national figures, not the live state of the grid.",
    series: ["TSEOTWH", "ELCOTWH"],
    news: "electricity",
  },
  "/renewables": {
    title: "Renewables",
    opening: "How much electricity US power plants generate from renewables, and what the EIA expects next.",
    series: ["RTEPGEN_US"],
    news: "renewables",
  },
};
