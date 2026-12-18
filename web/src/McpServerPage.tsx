import { RecordPage } from "./RecordPage";
// The search-only MCP server (api/mcp.py), for people who would rather ask their own AI assistant. Setup steps were
// checked against each assistant's own documentation in December 2026; menu labels change, so each links its source.
export function McpServerPage() {
  const address = `${window.location.origin}/mcp`;
  return (
    <RecordPage title="Use the archive from your AI assistant" intro="Connect a remote MCP client to search published releases. Your assistant writes the answer from the passages it finds. No account or API key is needed.">
      <h2>Server address</h2>
      <pre><code>{address}</code></pre>
      <p>
        The server uses Streamable HTTP. No model runs on this side.
      </p>

      <h2>Tools</h2>
      <ul>
        <li>
          <code>search_archive</code>: one search, optionally narrowed to a publisher (<code>source_id</code>) and to
          the editions that report on given months. Returns about five passages, each with its ref, publisher, date,
          source link, licence and credit line.
        </li>
        <li>
          <code>list_publishers</code>: the publishers, what each covers, the latest release held, and how to credit
          it.
        </li>
        <li>
          <code>read_around_passage</code>: the paragraphs around a returned passage, or the whole table a table row
          comes from, by the passage's ref.
        </li>
      </ul>

      <h2>Add it to your assistant</h2>
      <h3>Claude</h3>
      <p>
        In Claude, open Customize, then Connectors, choose Add, then Add custom connector, and paste the address. On a
        Team or Enterprise plan an owner adds it under Organization settings, Connectors.{" "}
        <a href="https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp" target="_blank" rel="noopener noreferrer">
          Claude's instructions
        </a>
      </p>
      <h3>Claude Code</h3>
      <p>Run this in a terminal:</p>
      <pre>
        <code>claude mcp add --transport http energy-releases {address}</code>
      </pre>
      <p>
        <a href="https://code.claude.com/docs/en/mcp" target="_blank" rel="noopener noreferrer">
          Claude Code's instructions
        </a>
      </p>
      <h3>VS Code</h3>
      <p>
        Add the server to <code>.vscode/mcp.json</code> in a workspace, or to your user profile's MCP configuration,
        then start it from the MCP servers list:
      </p>
      <pre>
        <code>{JSON.stringify({ servers: { "energy-releases": { type: "http", url: address } } }, null, 2)}</code>
      </pre>
      <p>
        <a href="https://code.visualstudio.com/docs/agents/reference/mcp-configuration" target="_blank" rel="noopener noreferrer">
          VS Code's instructions
        </a>
      </p>
      <p>
        Other assistants that take a remote MCP server by its URL, such as ChatGPT's custom MCP servers, work the same
        way: give them the address above.
      </p>

      <h2>Limits</h2>
      <p>
        Each caller may make 10 calls a minute and 100 a day, counted apart from questions asked on this site. A call
        over a limit returns no passages and a note saying when to try again. The service also stops for everyone
        when it reaches its daily spending limit, until midnight UTC.
      </p>

      <h2>Sources and licences</h2>
      <p>
        Every passage is a quotation from a publisher's release and comes with that publisher's licence and credit
        line: quote it as written, link the source and credit the publisher. Bank of England material is not served.
        The publishers, their licences and terms of reuse are on the <a href="/sources">Sources page</a>. Calls are
        logged without the search text; see <a href="/privacy">Privacy</a>.
      </p>
    </RecordPage>
  );
}
