# Measurements before launch

Measured on 2026-12-18 on a MacBook with 8 GB of memory, with other work running beside it, so the times are a guide rather than a benchmark. The server (2 GB, ARM) is slower; what still has to be measured there is at the end.

## Page loads and the chart

The built page in Chrome, with the Explorer files of the 23 editions to November 2026 and the API's answers compressed as Caddy compresses them. Medians of five first visits. The phone is a Pixel 7 screen with a processor slowed four times and a slow 4G connection (1.6 Mbit/s, 150 ms). "Ready" is when the page's own content shows: the first card, the chart or the first entry.

| Page | Desktop ready | Phone ready | Downloaded |
| --- | --- | --- | --- |
| Home | 0.10 s | 1.6 s | 150 KB |
| Latest changes | 0.11 s | 1.5 s | 151 KB |
| Forecast Explorer, with a second edition and a three-year range | 0.12 s | 1.6 s | 164 KB |
| Research Assistant | 0.08 s | 1.1 s | 144 KB |
| Shared Research | 0.11 s | 1.5 s | 144 KB |
| Sources, How It Works, MCP, Privacy | 0.10 s or less | 1.0 to 1.5 s | 144 KB or less |

In the Explorer, moving to the next point takes 12 ms on the desktop and 34 ms on the phone until the next frame, and changing the edition 12 ms and 47 ms.

Home moved while it loaded: the question box was drawn first and pushed down when the cards arrived (a layout shift of 0.37 on the desktop and 0.34 on the phone, where 0.1 or less counts as good). Latest changes moved by 0.11 on the phone. Both now keep room for the cards, and no page moves by more than 0.01. `web/e2e/pages.spec.ts` opens every page at both sizes and fails if one moves by 0.1, runs wider than the screen or gets an error.

## Explaining a forecast change

From the 19 answers saved by the first scored investigations, real runs against the full archive on the Mac:

| | Median | Range |
| --- | --- | --- |
| Time | 17 s | 10 to 28 s |
| Cost of the answer | $0.010 | $0.007 to $0.019 |

The cost is an estimate: the tokens used at the prices in `scripts/daily/spend.py`, plus $0.0025 for each rerank. It leaves out the judge and the investigator, and counts cached tokens at the full price. Five prepared explanations for an edition would cost about $0.05, under their $0.25 cap.

## The nightly run

Building the forecast values and the Explorer files from a copy of the archive takes 7 s and 236 MB of memory at its peak. The rest of the run (collecting, exporting, embedding, copying the index) was not measured here.

`tests/test_daily_run.py` forces the forecast step to fail, then the card step, then a file changed after it was checked. Each time the API goes on serving the same Explorer files as before. It then rolls back to the earlier bundle and reads the earlier edition's files from the API. This uses the real switch and rollback code on a small archive, not the server.

## Still to measure on the server

- The length and peak memory of a whole nightly run, and of its explanations step, which has never run there.
- How long the site takes to come back after the run, and one rollback of the index (`deploy/aws/site.sh rollback-bundle`).
- The time of a live investigation there.
