// The shapes the API returns (api/answer.py and api/app.py).

export type Citation = {
  ref: string;
  quote: string;
  title: string | null;
  date: string | null;
  url: string | null;
  publisher: string | null;
};

export type Claim = { statement: string; citations: Citation[] };

export type Answer = {
  run_id: string;
  question: string;
  // Only an answer has claims; the others carry a message saying why there is none.
  kind: "answer" | "refusal" | "citation_failure" | "declined";
  claims: Claim[];
  gap: string | null;
  message: string | null;
};

// One entry of the Sources page (api/sources.py); licence and credit are null where the registry records none.
export type Source = {
  id: string;
  publisher: string;
  licence: string | null;
  credit: string | null;
  terms_url: string | null;
};
