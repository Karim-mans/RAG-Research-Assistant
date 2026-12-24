"""The plain rules that give a news item its topics and region (scripts/sources/news_labels.py). Every item is invented."""

import unittest

from scripts.daily.news import listed_publishers
from scripts.sources.news_labels import HOME, labels, opening_words
from scripts.sources.registry import REGISTRY


def topics(source, title, text=""):
    return labels(source, title, text)["topics"]


def region(source, title, text=""):
    return labels(source, title, text)["region"]


class TopicTest(unittest.TestCase):
    def test_the_title_gives_one_topic_several_or_none(self):
        for title, expected in {
            "U.S. crude oil output rose in May": ["oil"],
            "Gasoline prices fell before the holiday": ["oil"],
            "Propane stocks are high": ["oil"],
            "Natural gas storage ended winter low": ["gas"],
            "Power plants burned more natural gas in June": ["gas", "electricity"],
            "Electricity demand set a record": ["electricity"],
            "Two reactors return to service": ["electricity"],
            "Wind and solar output grew": ["renewables"],
            "Solar generation passed coal": ["renewables"],
            "Coal exports fell": [],
            "Power consumption will hit a record": ["electricity"],
            "Data centers raise electrical load": ["electricity"],
            "Hydro output fell in the drought": ["renewables"],
            "Hydroelectricity met a third of demand": ["renewables"],
        }.items():
            with self.subTest(title):
                self.assertEqual(topics("eia_news", title), expected)

    def test_a_word_inside_another_name_is_not_its_topic(self):
        for title, expected in {
            "Renewable diesel imports fell": ["renewables"],
            "Sustainable aviation fuel output doubled": ["renewables"],
            "Greenhouse gas emissions fell": [],
            "People's Power projects announced": [],
            "Funds for clean energy jobs": [],
            "Nuclear Decommissioning Authority names a chair": [],
            "Thousands of clean power jobs": [],
            "National Grid sponsors a pavilion": [],
            "Wind-down of a coal mine": [],
            "Natural gas plant liquids exports grew": ["oil"],
        }.items():
            with self.subTest(title):
                self.assertEqual(topics("desnz", title), expected)

    def test_an_item_about_a_renewable_source_is_renewables_and_not_electricity(self):
        for title, expected in {
            "Wind farm approved": ["renewables"],
            "Rooftop solar for new builds": ["renewables"],
            "Electricity generation from solar could exceed coal": ["renewables"],
            "Solar generation with battery storage rises": ["renewables"],
            "Solar power plants approved": ["renewables"],
            "Solar and wind generated a record share of U.S. electricity": ["renewables"],
            "Distributed solar generating capacity grew": ["renewables"],
            "Wind and solar generated more than gas": ["gas", "renewables"],
            "Nuclear and coal plants retire": ["electricity"],
            "Power prices rose": ["electricity"],
            "Fossil generation could rise": ["electricity"],
            "Coal generating capacity retired": ["electricity"],
            "A generation of young people will get clean energy jobs": [],
            "Solar industry generating thousands of jobs": ["renewables"],
            "Revenue generation from offshore wind leases": ["renewables"],
            "Next generation nuclear project endorsed": ["electricity"],
        }.items():
            with self.subTest(title):
                self.assertEqual(topics("desnz", title), expected)

    def test_electricity_named_in_its_own_right_stays_beside_renewables(self):
        for title, expected in {
            "Nuclear and hydropower output rose": ["electricity", "renewables"],
            "France's nuclear and hydropower output led to more exports": ["electricity", "renewables"],
            "Coal-fired power fell as wind rose": ["electricity", "renewables"],
            "Gas-fired and solar plants were built": ["gas", "electricity", "renewables"],
            "Fossil-generated power fell behind wind": ["electricity", "renewables"],
            "Solar farm to connect to the grid": ["electricity", "renewables"],
            "Transmission line to carry wind power south": ["electricity", "renewables"],
            "New transmission line begins commercial operations": ["electricity"],
            "Fusion and solar research funded": ["renewables"],
            "Electricity generation from solar could exceed coal": ["renewables"],
            "Solar generation with battery storage rises": ["renewables"],
            "Solar power plants approved": ["renewables"],
        }.items():
            with self.subTest(title):
                self.assertEqual(topics("eia_news", title), expected)

    def test_great_british_energy_is_renewables(self):
        self.assertEqual(topics("desnz", "Great British Energy board appointed"), ["renewables"])
        self.assertEqual(topics("desnz", "Great British Energy puts solar panels on schools"), ["renewables"])
        self.assertEqual(topics("desnz", "GB Energy chair appointed"), ["renewables"])
        self.assertEqual(topics("desnz", "Great British Energy – Nuclear picks sites for small reactors"), ["electricity"])
        self.assertEqual(region("desnz", "Great British Energy board appointed"), "uk")

    def test_fusion_and_electric_cars_are_no_topic(self):
        for title in ("Britain to lead the nuclear fusion race", "UK and US fusion energy partnership",
                      "Hybrid vehicle sales rose as electric and plug-in vehicle shares stayed flat",
                      "Hybrid sales rise while battery electric sales fall", "EV sales passed a million",
                      "Grants for electric cars extended", "Nuclear fusion reactor reaches a milestone",
                      "Electric-vehicle sales rose", "Electric bus fleet expands", "Electric SUVs sell well",
                      "EV batteries get cheaper"):
            with self.subTest(title):
                self.assertEqual(topics("eia_news", title), [])
        opening = "A fifth of new vehicles sold were hybrid electric, battery electric, or plug-in hybrid electric vehicles."
        self.assertEqual(topics("eia_news", "Vehicle sales shifted", opening), [])
        self.assertEqual(topics("eia_news", "Electric bills rose"), ["electricity"])

    def test_the_opening_words_decide_only_when_the_title_names_no_topic(self):
        text = "Output of crude oil and natural gas rose."
        self.assertEqual(topics("eia_news", "Wells decline faster", text), ["oil", "gas"])
        self.assertEqual(topics("eia_news", "Electricity use rose", text), ["electricity"])

    def test_a_price_cap_is_on_gas_and_electricity_and_an_outlook_covers_every_topic(self):
        self.assertEqual(topics("ofgem", "Energy price cap will fall from April"), ["gas", "electricity"])
        self.assertEqual(topics("eia_steo", "Short-Term Energy Outlook, May 2026"),
                         ["oil", "gas", "electricity", "renewables"])

    def test_the_weekly_reports_have_their_own_topic(self):
        self.assertEqual(topics("eia_petroleum", "Weekly Petroleum Status Report, week ending May 1, 2026"), ["oil"])
        self.assertEqual(topics("eia_gas_storage", "Weekly Natural Gas Storage Report, week ending May 1, 2026"), ["gas"])


class RegionTest(unittest.TestCase):
    def test_an_item_has_its_publishers_region_unless_it_is_about_elsewhere(self):
        for source, title, expected in (
            ("eia_news", "Electricity demand set a record", "us"),
            ("bls", "Consumer Price Index, May 2026", "us"),
            ("fed", "Minutes of the Federal Open Market Committee", "us"),
            ("ons", "Consumer price inflation, UK: May 2026", "uk"),
            ("ofgem", "Energy price cap will fall from April", "uk"),
            ("desnz", "Wind farm approved", "uk"),
            ("eia_news", "Global oil demand slowed", "global"),
            ("eia_news", "Brazil expands its solar capacity", "global"),
            ("eia_news", "OPEC raises its output", "global"),
            ("desnz", "Countries back a world target for clean power", "global"),
        ):
            with self.subTest(title):
                self.assertEqual(region(source, title), expected)

    def test_the_place_named_first_is_the_one_it_is_about(self):
        self.assertEqual(region("eia_news", "China, the United States, and Japan hold most oil stocks"), "global")
        for place in ("Colombia", "Vietnam", "Pakistan", "the EU", "Poland"):
            self.assertEqual(region("eia_news", f"LNG imports grew in {place}"), "global", place)
        self.assertEqual(region("eia_news", "Electric bills in Hawaii are twice those in New Mexico"), "us")

    def test_every_publisher_in_the_news_list_has_a_country(self):
        self.assertEqual(listed_publishers(REGISTRY) - set(HOME), set())

    def test_its_own_countrys_trade_and_agreements_stay_its_own(self):
        self.assertEqual(region("eia_news", "U.S. coal exports to China fell"), "us")
        self.assertEqual(region("eia_news", "Texas produces more gas than most countries"), "us")
        self.assertEqual(region("desnz", "UK and Norway sign a pact"), "uk")
        self.assertEqual(region("desnz", "UK and US agree on fusion"), "uk")
        self.assertEqual(region("desnz", "US and UK agree on fusion"), "uk")
        self.assertEqual(region("eia_news", "UK and U.S. gas prices drew closer"), "us")
        self.assertEqual(region("desnz", "World’s largest wind farm approved"), "uk")
        self.assertEqual(region("desnz", "A world-leading fusion plan"), "uk")
        self.assertEqual(region("desnz", "International investors back wind"), "uk")

    def test_an_item_about_the_other_country_alone_takes_that_country(self):
        self.assertEqual(region("eia_news", "Britain closes its last coal plant"), "uk")

    def test_a_name_that_holds_a_place_says_nothing_of_the_region(self):
        self.assertEqual(region("desnz", "Wind deal signed", "The International Energy Agency welcomed it."), "uk")
        self.assertEqual(region("eia_news", "Reactors restarted", "The International Atomic Energy Agency reported it."), "us")
        self.assertEqual(region("eia_news", "Uranium prices rose", "The World Nuclear Association said so."), "us")
        self.assertEqual(region("desnz", "Wind deal signed", "Prices in New England rose."), "us")
        self.assertEqual(region("eia_news", "Solar output grew", "A farm in New South Wales opened."), "us")
        self.assertEqual(region("eia_news", "Oil prices fell", "The International community met in Paris."), "global")

    def test_a_unit_named_after_britain_is_no_place(self):
        opening = "Henry Hub averaged $2.93 per million British thermal units (MMBtu) in May."
        self.assertEqual(region("eia_news", "Natural gas prices fell", opening), "us")
        self.assertEqual(region("eia_gas_storage", "Weekly Natural Gas Storage Report", opening), "us")
        self.assertEqual(region("eia_news", "Gas prices fell", "Prices were $3 per MMBtu (million British-Thermal units)."), "us")
        self.assertEqual(region("desnz", "Help for British homes", "Grants for British homes."), "uk")
        self.assertEqual(region("eia_news", "Gas prices fell", "British gas prices fell."), "uk")

    def test_the_opening_words_decide_when_the_title_names_no_place(self):
        self.assertEqual(region("eia_news", "Diesel prices rose", "Refineries in Russia closed."), "global")
        self.assertEqual(region("eia_news", "Diesel prices rose", "U.S. prices rose after refineries in Russia closed."), "us")
        self.assertEqual(region("desnz", "New pact signed", "It will help us all."), "uk")


class OpeningWordsTest(unittest.TestCase):
    def test_it_is_the_publishers_own_opening_and_not_a_note_about_the_article(self):
        doc = {"source": "eia_news", "paragraphs": ["The TIE was reposted to correct a data point.",
                                                    "Storage  rose.\nIt had fallen.", "More."]}
        self.assertEqual(opening_words(doc), "Storage rose. It had fallen.")

    def test_it_is_cut_at_a_word_so_that_a_person_can_be_shown_all_of_it(self):
        text = opening_words({"source": "desnz", "paragraphs": ["word " * 300]})
        self.assertLessEqual(len(text), 500)
        self.assertTrue(text.endswith("word …"))

    def test_the_publishers_read_by_title_alone_have_none(self):
        for source in ("bls", "ons", "fed", "ofgem", "eia_steo", "commons_library"):
            self.assertEqual(opening_words({"source": source, "paragraphs": ["Gasoline rose."]}), "")


if __name__ == "__main__":
    unittest.main()
