import { render, screen } from "@testing-library/react";
import { PrivacyPage } from "./PrivacyPage";
import { Site } from "./Site";

test("says what is logged, what is not kept, why there is a visitor ID, and for how long", () => {
  render(<PrivacyPage />);
  expect(screen.getByRole("heading", { name: "Privacy" })).toBeInTheDocument();
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/questions, answers, feedback, timings and cost/i);
  expect(page).toHaveTextContent(/no account and no IP address/i);
  expect(page).toHaveTextContent(/anonymous visitor ID/i);
  expect(page).toHaveTextContent(/daily limit/i);
  expect(page).toHaveTextContent(/90 days/i);
  expect(page).toHaveTextContent(/counts only/i);
  expect(page).toHaveTextContent(/backups are deleted after a further 7 days/i);
  expect(page).toHaveTextContent(/shared answers stay up after that/i);
});

test("says that a question with a cited answer is listed publicly by itself, and what keeps it off the list", () => {
  render(<PrivacyPage />);
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/added to Shared Research with that answer, for anyone to read/i);
  expect(page).toHaveTextContent(/this happens by itself/i);
  expect(page).toHaveTextContent(/left off the list if it is outside what the site covers, or if the site removed an email address/i);
  expect(page).toHaveTextContent(/does not recognise every personal detail/i);
});

test("links back to the rest of the site through the footer", () => {
  render(<Site path="/privacy" />);
  expect(screen.getByRole("link", { name: "Ask a question" })).toHaveAttribute("href", "/ask");
  expect(screen.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
});
