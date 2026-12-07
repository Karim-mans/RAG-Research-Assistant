"""The searches a well-behaved research agent makes for each development question.

Each search is what the agent's search tool accepts: one publisher and, for publishers whose editions are tagged
with the month they report on (BLS, ONS, the EIA outlook), up to six reference months. They follow the research
prompt: one search per publisher, the months the question names, and "early YEAR" as its first quarter.

When a question compares parts that sit in different documents of one publisher (two meetings, two articles),
each part gets its own search with a focused query, as the agent writes one. Other searches use the question.
Everything is written from the question alone, not from the reference passages, so the retrieval evaluation
measures the search the agent runs. The agent evaluation compares only the publisher and months.
"""


def search(source_id, *months, query=None):
    fields = {"source_id": source_id}
    if months:
        fields["reference_months"] = sorted(months)
    if query:
        fields["query"] = query
    return fields


SEARCHES = {
    # Pilot questions.
    "henry-hub": [search("eia_steo", "2025-01")],
    "california-batteries": [search("eia_news")],
    "hydrogen-baseline": [search("eia_news")],
    "uk-inflation": [search("ons", "2025-02", "2025-12")],
    "hamburg-grid": [search("clew")],
    "croatia-renewables": [search("clew")],
    "central-banks": [search("boe"), search("fed")],
    "fed-unemployment": [search("fed")],
    # Development questions.
    "us-early-inflation": [search("bls", "2025-01", "2025-02", "2025-03", "2026-01", "2026-02", "2026-03")],
    "march-inflation-drivers": [search("bls", "2026-03"), search("ons", "2026-03")],
    "uk-quarter-drivers": [search("ons", "2026-01", "2026-02", "2026-03")],
    "march-gasoline-reversal": [search("bls", "2025-03", "2026-03")],
    "us-food-index-bases": [search("bls", "2026-03")],
    # October 2025 is not in the archive: report the gap instead of retrying.
    "sep-oct-cpi-gap": [search("bls", "2025-09", "2025-10")],
    "october-monthly-gap": [search("bls", "2025-10")],
    "fed-boe-september": [search("fed"), search("boe")],
    "boe-majority-reversal": [search("boe", query="Bank of England November 2025 Bank Rate decision MPC vote"),
                              search("boe", query="Bank of England December 2025 Bank Rate cut MPC vote")],
    "boe-easing-pauses": [search("boe", query="Bank of England May 2025 Bank Rate decision"),
                          search("boe", query="Bank of England June 2025 Bank Rate decision"),
                          search("boe", query="Bank of England August 2025 Bank Rate decision"),
                          search("boe", query="Bank of England September 2025 Bank Rate decision")],
    "dual-mandate-vs-uk": [search("fed"), search("boe")],
    "fed-projection-revision": [search("fed")],
    "fed-projections-promise": [search("fed", query="December 2025 FOMC projections median real GDP growth 2026"),
                                search("fed", query="FOMC economic projections uncertainty around the projections")],
    # The forecast is in the outlook edition; the reported 2025 price comes later, in EIA news.
    "henry-hub-vintage-check": [search("eia_steo", "2025-01"), search("eia_news")],
    "gas-price-path": [search("eia_steo", "2026-01"),
                       search("eia_news", query="Henry Hub natural gas spot price rebound in 2025"),
                       search("eia_news", query="January outlook Henry Hub price forecast for 2026 and 2027")],
    "gas-regional-exception": [search("eia_news", query="Northwest natural gas spot market prices 2025"),
                               search("eia_news", query="national retail natural gas price forecasts for customers 2025")],
    # The evidence is in EIA news articles, not in the outlook editions themselves.
    "winter-outlook-update": [search("eia_news", query="EIA October 2025 winter outlook household heating costs"),
                              search("eia_news", query="EIA December 2025 outlook update household heating costs")],
    "my-heating-bill": [search("eia_news")],
    "heating-exposure": [search("eia_news", query="main fuels used for US home heating share of households"),
                         search("eia_news", query="EIA October 2025 winter outlook heating bill changes by fuel")],
    "storage-start-finish": [search("eia_news", query="Lower 48 natural gas storage at the end of winter 2025"),
                             search("eia_news", query="Lower 48 natural gas storage at the end of the 2025 refill season")],
    "storage-two-seasons": [search("eia_news", query="Lower 48 natural gas storage end of 2025 injection season above average"),
                            search("eia_news", query="Lower 48 natural gas storage end of 2026 injection season above average")],
    "capacity-vs-stock": [search("eia_news", query="US natural gas storage capacity increase in 2024"),
                          search("eia_news", query="natural gas inventories at the end of the following winter")],
    "august-storage-forecast": [search("eia_steo", "2025-08"),
                                search("eia_news", query="August 2025 forecast of end-October natural gas inventories compared with normal"),
                                search("eia_news", query="natural gas inventories at the end of October 2025 compared with average")],
    "batteries-and-curtailment": [search("eia_news", query="California curtailment of renewable power"),
                                  search("eia_news", query="California batteries displace natural gas in the evening")],
    "battery-economics": [search("eia_news", query="battery storage price arbitrage explained"),
                          search("eia_news", query="California shift from midday solar to evening battery output")],
    "texas-california-solar": [search("eia_news", query="ERCOT Texas additional renewables 2025 grid needs"),
                               search("eia_news", query="California additional renewables 2025 grid needs")],
    "solar-pipeline-risk": [search("eia_news", query="US solar capacity additions in the first half of 2025"),
                            search("eia_news", query="third quarter 2025 solar projects delayed")],
    "summer-load": [search("eia_news", query="PJM June 2025 peak electricity demand record Eastern US"),
                    search("eia_news", query="Lower 48 July 2025 national peak electricity demand record")],
    "load-growth-horizons": [search("eia_news", query="July 2025 US power demand records"),
                             search("eia_news", query="drivers of US electricity demand growth besides data centers")],
    "demand-forecast-regions": [search("eia_steo", "2025-07"), search("eia_news")],
    "august-pipeline-outturn": [search("eia_news")],
}
