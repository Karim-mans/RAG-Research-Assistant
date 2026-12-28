"""The prices compared and who forecasts them. Adding a forecaster is one more line in FORECASTERS, a source or a series
in sources.json, and the code that saves its figures."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    id: str
    label: str
    unit: str
    outcome: str  # the EIA outlook series whose recorded months make the real yearly price
    lowest: float  # a yearly average outside these is taken for a misread file and refused
    highest: float


@dataclass(frozen=True)
class Forecaster:
    series: str  # its series in sources.json, which holds its credit and the off switch
    source: str
    price: str
    name: str
    publication: str
    counted: bool = True  # whether it enters the lowest, the highest, the gap and the scores
    note: str | None = None  # what a visitor must know to read its figure


# The dearest year so far was near 112 dollars for Brent (2012) and 9 for Henry Hub (2005 and 2008).
PRICES = (Price("brent", "Brent crude oil", "dollars per barrel", "BREPUUS", 10, 300),
          Price("us_gas", "US natural gas (Henry Hub)", "dollars per million Btu", "NGHHUUS", 0.5, 30))

FORECASTERS = (
    Forecaster("BREPUUS", "eia_steo", "brent", "EIA", "Short-Term Energy Outlook"),
    Forecaster("WB_BRENT", "world_bank", "brent", "World Bank", "Commodity Markets Outlook"),
    Forecaster("ECB_SPF_BRENT", "ecb_spf", "brent", "ECB survey", "Survey of Professional Forecasters",
               note="The average of the professional forecasters the European Central Bank asks. Many of them follow "
                    "futures prices. The survey covers next year and later, not the current year. Averages are shown to "
                    "the nearest cent."),
    Forecaster("AU_REQ_BRENT", "australia_req", "brent", "Australia", "Resources and Energy Quarterly"),
    Forecaster("IMF_WEO_OIL", "imf_weo", "brent", "IMF", "World Economic Outlook", counted=False,
               note="The average of several crude oils, not Brent alone, so it is shown but not counted."),
    Forecaster("NGHHUUS", "eia_steo", "us_gas", "EIA", "Short-Term Energy Outlook"),
    Forecaster("WB_US_GAS", "world_bank", "us_gas", "World Bank", "Commodity Markets Outlook"),
)
BY_SERIES = {forecaster.series: forecaster for forecaster in FORECASTERS}
PRICE_BY_ID = {price.id: price for price in PRICES}
