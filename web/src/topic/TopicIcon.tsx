// The small pictures on Home's links: a drop, a flame, a bolt, a turbine and a turning arrow. They only repeat the word
// beside them, so screen readers skip them.
const FILLED: Record<string, string> = {
  oil: "M12 3C12 3 5.5 10.6 5.5 15a6.5 6.5 0 0 0 13 0C18.5 10.6 12 3 12 3Z",
  gas: "M12.5 2.5C13.5 7 18.5 9.5 18.5 15a6.5 6.5 0 0 1-13 0c0-2.6 1.4-4.4 2.8-6 .3 1.6 1 2.5 2 3C10 9 10.6 5.5 12.5 2.5Z",
  electricity: "M13.5 2.5 5 13.5H11L9.5 21.5 19 9.5H12.5Z",
};
const DRAWN: Record<string, string> = {
  renewables: "M12 10.5V21.5M12 9 12 2M12 9 18 12.7M12 9 6 12.7",
  replay: "M4.5 4.5V10H10M5 10A7.5 7.5 0 1 1 4.5 14",
};

export function TopicIcon({ name }: { name: string }) {
  return (
    <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
      {FILLED[name] && <path d={FILLED[name]} fill="currentColor" />}
      {DRAWN[name] && <path d={DRAWN[name]} fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />}
    </svg>
  );
}
