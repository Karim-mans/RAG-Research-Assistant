import { render, screen } from "@testing-library/react";
import { PrivacyPage } from "./PrivacyPage";
import { Site } from "./Site";

test("says what is logged, what is not kept, and for how long", () => {
  render(<PrivacyPage />);
  expect(screen.getByRole("heading", { name: "Privacy" })).toBeInTheDocument();
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/questions, answers, feedback, timings and cost/i);
  expect(page).toHaveTextContent(/the time taken, the cost and an anonymous caller ID, but not the search text/i);
  expect(page).toHaveTextContent(/no account and no IP address/i);
  expect(page).toHaveTextContent(/90 days, then reduced to counts only, without the IDs/i);
  expect(page).toHaveTextContent(/backups are deleted after a further 7 days/i);
  expect(page).toHaveTextContent(/an answer that cites its sources stays up after that with its question, whether or not it is listed/i);
});

test("names the companies a question goes to, and what they are not sent", () => {
  render(<PrivacyPage />);
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/sends your question, and your reply .* to two companies: OpenAI, .* and Cohere/i);
  expect(page).toHaveTextContent(/if you say why an answer is wrong, that goes to OpenAI/i);
  expect(page).toHaveTextContent(/the text of a search through MCP goes to both/i);
  expect(page).toHaveTextContent(/first removes any email address, phone number or similar identifier that it recognises/i);
  expect(page).toHaveTextContent(/sends neither company your visitor ID or your IP address/i);
});

test("says all that the visitor ID is used for", () => {
  render(<PrivacyPage />);
  const page = screen.getByRole("main");
  expect(page).toHaveTextContent(/anonymous visitor ID derived from a keyed hash of the address/i);
  expect(page).toHaveTextContent(/daily limits and to count visitors and how many come back/i);
  expect(page).toHaveTextContent(/links the questions that come from one address/i);
});

test("says where to ask for an answer to be taken down, once there is a contact, and offers nothing until then", () => {
  const contact = { label: "the project’s issues", href: "https://example.com/issues", isPublic: true };
  const { rerender } = render(<PrivacyPage contact={contact} />);
  expect(screen.getByRole("heading", { name: "Taking an answer down" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: contact.label })).toHaveAttribute("href", contact.href);
  expect(screen.getByRole("main")).toHaveTextContent(/taken off the list and its link stops working/i);
  expect(screen.getByRole("main")).toHaveTextContent(/anyone can read what you write there/i);
  rerender(<PrivacyPage contact={{ ...contact, isPublic: false }} />);
  expect(screen.getByRole("main")).not.toHaveTextContent(/anyone can read what you write there/i);
  rerender(<PrivacyPage contact={null} />);
  expect(screen.getByRole("main")).not.toHaveTextContent(/taken down|taking an answer down/i);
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
