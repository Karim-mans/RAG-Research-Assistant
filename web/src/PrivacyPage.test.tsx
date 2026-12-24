import { render, screen } from "@testing-library/react";
import { PrivacyPage } from "./PrivacyPage";
import { Site } from "./Site";

test("says what is logged, what is not kept, and for how long", () => {
  render(<PrivacyPage />);
  expect(screen.getByRole("heading", { name: "Privacy" })).toBeInTheDocument();
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/questions, answers, feedback, timings and cost/i);
  expect(page).toHaveTextContent(/the time taken, the cost and an anonymous caller ID, but not the search text/i);
  expect(page).toHaveTextContent(/also logged when the site turns it away, because a daily limit was reached/i);
  expect(page).toHaveTextContent(/runs on Amazon Web Services \(AWS\) in Sweden/i);
  expect(page).toHaveTextContent(/no account and no IP address/i);
  expect(page).toHaveTextContent(/90 days, then reduced to counts only, without the IDs/i);
  expect(page).toHaveTextContent(/backups are deleted after a further 7 days/i);
  expect(page).toHaveTextContent(/an answer that cites its sources stays up after that with its question, whether or not it is listed/i);
});

test("names the companies a question goes to, and what they are not sent", () => {
  render(<PrivacyPage />);
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/sends your question, and your reply .* to two companies: OpenAI, .* and Cohere/i);
  expect(page).toHaveTextContent(/if you say why an answer is wrong, that goes to OpenAI, and a suggestion drawn from it may go to Cohere/i);
  expect(page).toHaveTextContent(/the text of a search through MCP goes to both/i);
  expect(page).toHaveTextContent(/first removes any email address, phone number or similar identifier that it recognises/i);
  expect(page).toHaveTextContent(/sends neither company your visitor ID or your IP address/i);
});

test("says how long the companies keep what they receive, where they say it, and the site's own setting", () => {
  render(<PrivacyPage />);
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/OpenAI keeps what it receives for up to 30 days, or longer/i);
  expect(page).toHaveTextContent(/Cohere deletes what it logs after 30 days, unless the law or a contract requires it to keep it, or the use is flagged/i);
  expect(page).toHaveTextContent(/the site has switched off the use of its data to train Cohere’s models/i);
  expect(screen.getByRole("link", { name: "OpenAI’s data controls" }))
    .toHaveAttribute("href", "https://developers.openai.com/api/docs/guides/your-data");
  expect(screen.getByRole("link", { name: "Cohere’s data commitments" }))
    .toHaveAttribute("href", "https://cohere.com/enterprise-data-commitments");
});

test("says all that the visitor ID is used for", () => {
  render(<PrivacyPage />);
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/anonymous visitor ID derived from a keyed hash of the address/i);
  expect(page).toHaveTextContent(/daily limits and to count visitors and how many come back/i);
  expect(page).toHaveTextContent(/links the questions that come from one address/i);
});

test("says where to ask for an answer to be taken down, that the request is public, and what happens then", () => {
  render(<PrivacyPage />);
  expect(screen.getByRole("heading", { name: "Taking an answer down" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open an issue on GitHub" }))
    .toHaveAttribute("href", "https://github.com/Karim-mans/RAG-Research-Assistant/issues/new");
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/give the address of the answer’s page, .* You need a GitHub account/i);
  expect(page).toHaveTextContent(/anyone can read what you write there and see your GitHub name beside it/i);
  expect(page).toHaveTextContent(/leave any personal detail out of it/i);
  expect(page).toHaveTextContent(/leaves the list and its link stops working/i);
  expect(page).toHaveTextContent(/deleted from the site’s records once they are 90 days old/i);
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
