// Shown on every page (the layout in Site.tsx holds it), so the shared answers, the Sources, MCP server and Privacy pages and the "not financial advice" line are always one click away.
export function SiteFooter() {
  return (
    <footer className="site-footer">
      <a href="/ask">Ask a question</a>
      <a href="/answers">Shared answers</a>
      <a href="/sources">Sources</a>
      <a href="/mcp-server">MCP server</a>
      <a href="/privacy">Privacy</a>
      <span>Not financial advice.</span>
    </footer>
  );
}
