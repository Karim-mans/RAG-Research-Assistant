// During the nightly update the web server answers for the stopped API (deploy/Caddyfile): pages that need it say so.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Site } from "./Site";

const message = "This part of the site is paused for the nightly update. It should be back at about 05:05 UTC.";
function stopApi(reply: () => Response) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url.startsWith("/api/forecasts/") ? new Response("{}") : reply()));
}
const paused = () => Response.json({ status: "paused", message }, { status: 503 });
afterEach(() => { sessionStorage.clear(); vi.unstubAllGlobals(); });

test.each(["/ask", "/answers", "/answers/some-id", "/sources"])("%s says it is paused and when it returns", async (path) => {
  stopApi(paused);
  render(<Site path={path} />);
  expect(await screen.findByText(message)).toHaveAttribute("role", "status");
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  expect(screen.queryByRole("alert")).toBeNull();
});

test.each(["/answers", "/answers/some-id", "/sources"])("%s still reports an API that is down at any other time", async (path) => {
  stopApi(() => new Response(null, { status: 502 }));
  render(<Site path={path} />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/);
  expect(screen.queryByText(/paused/)).toBeNull();
});

test("a question sent during the update is kept in its box with the same message", async () => {
  stopApi(paused);
  render(<Site path="/ask" />);
  await userEvent.type(screen.getByLabelText(/your question/i), "Why did gas rise?");
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(message)).toHaveAttribute("role", "status");
  expect(screen.getByLabelText(/your question/i)).toHaveValue("Why did gas rise?");
});

test("an answer the update cuts off says it is paused", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url === "/api/questions" ? Response.json({ id: "a" }, { status: 202 }) :
    url.includes("/api/runs/") ? paused() : new Response("{}", { status: 404 })));
  render(<Site path="/ask" />);
  await userEvent.type(screen.getByLabelText(/your question/i), "Why did gas rise?");
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(message)).toBeVisible();
});
