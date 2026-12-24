import { render, screen, within } from "@testing-library/react";
import { AnswerView } from "./AnswerView";
import type { Answer } from "./types";

const cited: Answer = {
  run_id: "run-cited",
  question: "How did US gas stocks change?", title: "How did US gas stocks change?", follow_up_to: null,
  kind: "answer",
  claims: [
    {
      statement: "Stocks rose 5%.",
      citations: [
        {
          ref: "P1.1",
          quote: "rose 5 percent",
          title: "Storage report",
          date: "2026-02-01",
          url: "https://www.eia.gov/todayinenergy/detail.php?id=1",
          publisher: "U.S. Energy Information Administration (EIA), Today in Energy",
        },
      ],
    },
  ],
  gap: "No figure for March.",
  message: null,
};

test("shows each claim with its citations' publisher and a link to the original", () => {
  render(<AnswerView askId="ask-1" answer={cited} />);
  const claim = screen.getByText("Stocks rose 5%.").closest("li")!;
  expect(within(claim).getByText(/Today in Energy/)).toBeInTheDocument();
  expect(within(claim).getByText(/rose 5 percent/)).toBeInTheDocument();
  const link = within(claim).getByRole("link", { name: /Storage report/ });
  expect(link).toHaveAttribute("href", "https://www.eia.gov/todayinenergy/detail.php?id=1");
});

test("shows the evidence gap on its own line", () => {
  render(<AnswerView askId="ask-1" answer={cited} />);
  expect(screen.getByText("Evidence gap")).toBeInTheDocument();
  expect(screen.getByText("No figure for March.")).toBeInTheDocument();
});

test("says how many statements were left out, and nothing when none were", () => {
  const { rerender } = render(<AnswerView askId="ask-1" answer={{ ...cited, left_out: 1 }} />);
  expect(screen.getByText("1 statement was left out because a figure or date in it is not in the source it cites.")).toBeInTheDocument();
  rerender(<AnswerView askId="ask-1" answer={{ ...cited, left_out: 2 }} />);
  expect(screen.getByText("2 statements were left out because a figure or date in each is not in the source it cites.")).toBeInTheDocument();
  for (const left_out of [0, undefined]) {
    rerender(<AnswerView askId="ask-1" answer={{ ...cited, left_out }} />);
    expect(screen.queryByText(/left out/)).not.toBeInTheDocument();
  }
});

test("a refusal says no answer could be verified and why", () => {
  render(
    <AnswerView
      askId="ask-1"
      answer={{ ...cited, kind: "refusal", claims: [], gap: "No winter 2027 outlook.", message: "I couldn’t verify an answer." }}
    />,
  );
  expect(screen.getByRole("heading", { name: /no verified answer/i })).toBeInTheDocument();
  expect(screen.getByText("I couldn’t verify an answer.")).toBeInTheDocument();
  expect(screen.getByText("No winter 2027 outlook.")).toBeInTheDocument();
});

test("a citation failure says the answer did not match its sources and shows no claims", () => {
  render(
    <AnswerView
      askId="ask-1"
      answer={{ ...cited, kind: "citation_failure", claims: [], gap: null, message: "The model could not produce verifiable citations for this answer." }}
    />,
  );
  expect(screen.getByRole("heading", { name: "The answer did not match its sources, so it is not shown" })).toBeInTheDocument();
  expect(screen.queryByText("Stocks rose 5%.")).not.toBeInTheDocument();
});
