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

## On the server

Measured on the live server (t4g.small, 2 GB of memory) on 18 December 2026.

| What | Result |
| --- | --- |
| Nightly run, 16 to 18 December (three runs, before the Explorer) | 82 to 92 min |
| Whole run with the Explorer's first build, 15,213 new passages | 69 min; the site was down for about 71 |
| Its longest steps | switch 23 min, public index 20 min, forecasts 15 min, embed 6 min |
| Its peak memory, RAM and swap together | 5.2 GB, while building the public index |
| Least swap left free during it | 560 MB of about 4.2 GB |
| Its cost | $0.42, of which $0.36 was the Explorer's first report searches, which are saved |
| Index rollback and back (`deploy/aws/site.sh rollback-bundle`) | 85 s and 86 s |

That run left the prepared explanations off. It was also the first to write only new passages to the public index, a step that had taken about an hour on earlier nights. Memory is the tightest limit: it fits, with little to spare, and the index grows with each Ofgem quarter and outlook edition. The larger server (t4g.medium) is the next step if a run is ever killed for memory.

A failed run was also seen to leave the site on its previous index: one stopped at its spend cap while embedding, and the site came back on the index it had before.

Each nightly run now records the time, memory and swap of every step, shown on the dashboard ([usage](usage.md#what-each-step-took)). Sampling takes under 0.1 ms twice a second, about a second over a 90-minute run.

### The night of 20 December 2026

The archive was upgraded to schema version 7, then one normal run followed, which found no new documents (EIA was refusing the collector). The pages were opened about once a minute from outside, through the private tunnel.

| What | Result |
| --- | --- |
| Archive upgrade on the live archive (475 MB) | under 1 s; its backup 25 s and its checks 23 s |
| Whole run | 58 min; the Assistant was paused for 61 |
| Pages during it | all answered in 72 rounds, except one Home request that timed out, cause unknown |
| A data series off, then on (`deploy/aws/site.sh series`) | 8 s and 9 s until the site changed; the target was one minute |
| Index rollback and back | about 92 s and 103 s until the API was healthy; the pages stayed up |

| Step | Time | Peak memory | Peak swap | Least memory and swap left |
| --- | --- | --- | --- | --- |
| backup | 3 s | 0.14 GB | 0 | 5.66 GB |
| collect | 23 s | 0.16 GB | 0 | 5.65 GB |
| summarize | 4 s | 0.19 GB | 0 | 5.62 GB |
| export | 2 min 33 s | 0.23 GB | 0 | 5.54 GB |
| keywords | 30 s | 0.69 GB | 0.02 GB | 5.17 GB |
| embed | 3 min 28 s | 1.55 GB | 1.50 GB | 2.19 GB |
| public index | 18 min 31 s | 1.10 GB | 3.77 GB | 0.99 GB |
| check | 8 min 37 s | 1.53 GB | 3.28 GB | 1.18 GB |
| forecasts | 31 s | 0.49 GB | 1.02 GB | 4.02 GB |
| switch | 23 min 9 s | 1.52 GB | 2.47 GB | 2.02 GB |

Nothing was stopped for memory. The prepared explanations were off. A night that adds many passages needs more than this one did.

### Reading the index from its files (21 December 2026)

Measured on a stand-in of the server's index in a cloud container (15 GB of memory, a fast disk, one Rayon worker): 234,321 passages in the full collection and 233,865 public ones, with random 1,536-number vectors. Opening a collection through Chroma loads its whole vector index, so the public index step had held both (3.77 GB, which matched the server's peak swap that night), and the switch had read every passage's text back through Chroma twice. Both now read Chroma's files instead (docs/indexing.md). Memory is anonymous memory, which cannot be dropped without swapping; the vector files read in place are cached disk pages the system can drop.

| Night | Public index step before | After | Peak memory before | After |
| --- | --- | --- | --- | --- |
| Nothing new | 131 s | 32 s | 3.77 GB | 0.39 GB |
| 2,000 new and 50 revised passages | 197 s | 99 s | 3.53 GB | 2.34 GB (the public vector index, opened to write) |

Both ways wrote the same 2,050 passages and left the same public collection (vectors within 7.5e-9). Describing the index before the switch took 40 s and 46 s through Chroma and takes 8 s and 12 s now, still searching one vector through Chroma each time. The rest of the switch, copying the Chroma store into the bundle, still takes about 260 s here; keeping the public collection in its own store is the next step. The server is slower in both, mostly from swapping, so its own nights are the real measure.

## Still to measure on the server

- The explanations step, which has never run there.
- The time of a live investigation there.
