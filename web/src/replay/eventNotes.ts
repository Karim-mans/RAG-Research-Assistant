// What an event's card says beyond the event itself: one or two plain sentences and, where one is free to use, a
// photograph. Written by hand and approved by Karim, by the event's ID (scripts/dated_events/reviewed.json); an event
// without a note shows EIA's own sentence instead. A note tells only what was public when EIA's document reported the event,
// so that the replay never tells of something later, and it never says that the event moved a price.

import b2TakeOff from "./photos/b2-take-off.webp";
import bigHill from "./photos/big-hill.webp";
import covePoint from "./photos/cove-point.webp";
import oilReservePipes from "./photos/oil-reserve-pipes.webp";
import rasLaffan from "./photos/ras-laffan.webp";
import straitOfHormuz from "./photos/strait-of-hormuz.webp";
import tomahawkLaunch from "./photos/tomahawk-launch.webp";
import versaillesSigning from "./photos/versailles-signing.webp";

/** A document the sentences rest on besides EIA's own. */
export type Source = { name: string; url: string; published_on: string };
/** A photograph that needs no licence, with what it really shows when that is not the event itself. */
export type Photo = { src: string; alt: string; caption: string; credit: string; url: string };
export type EventNote = { text: string; sources: Source[]; photo?: Photo };

const opec = (published_on: string, page: string): Source => ({ name: "OPEC", url: `https://www.opec.org/pr-detail/${page}.html`, published_on });
const EIGHT = "Eight OPEC+ countries, among them Saudi Arabia and Russia,";

export const EVENT_NOTES: Record<string, EventNote> = {
  "6f67e9b16c": {
    text: "The United States put sanctions on two of Russia’s largest oil producers, Gazprom Neft and Surgutneftegas, and on 183 ships, most of them oil tankers.",
    sources: [{ name: "US Treasury", url: "https://home.treasury.gov/news/press-releases/jy2777", published_on: "2025-01-10" }],
  },
  "4da63542e8": {
    text: "The United States put sanctions on more than 30 people, companies and ships that it said were helping to sell and carry Iranian oil.",
    sources: [{ name: "US Treasury", url: "https://home.treasury.gov/news/press-releases/sb0026", published_on: "2025-02-24" }],
  },
  bb9e9ad326: {
    text: `${EIGHT} confirmed that they would slowly bring back 2.2 million barrels a day of oil they had been holding off the market, starting on 1 April 2025.`,
    sources: [opec("2025-03-03", "518-03-march-2025")],
  },
  "609f312afa": {
    text: `${EIGHT} agreed to raise output by 411,000 barrels a day in May 2025. That put three months of planned increases into one.`,
    sources: [opec("2025-04-03", "557-03-april-2025")],
  },
  "14f54f293e": {
    text: `${EIGHT} agreed to raise output by another 411,000 barrels a day in July 2025, and said they could pause or reverse the increases.`,
    sources: [opec("2025-05-31", "1360566-31-may-2025")],
  },
  adfa780db9: {
    text: "Israel attacked sites across Iran, including the uranium enrichment plant at Natanz. The EIA pointed to a risk to the region’s oil output and to shipping through the Strait of Hormuz.",
    sources: [{ name: "UN News", url: "https://news.un.org/en/story/2025/06/1164351", published_on: "2025-06-13" }],
  },
  "5b92c55abf": {
    text: "The United States joined the conflict between Israel and Iran with air strikes on Iran.",
    sources: [],
    photo: {
      src: b2TakeOff, credit: "US Air Force, Senior Airman Bryce Moore",
      alt: "A bomber taking off at night, seen from behind, its engines glowing",
      caption: "A US B-2 bomber taking off from Missouri for the strikes, 21 June 2025.",
      url: "https://www.dvidshub.net/image/9127323",
    },
  },
  d36f117f48: {
    text: "Iran fired missiles at Al Udeid Air Base in Qatar in answer to the US strikes. Qatar said that it had intercepted them and that nobody was hurt. A ceasefire between Iran and Israel followed.",
    sources: [{ name: "Qatar’s foreign ministry", published_on: "2025-06-23",
      url: "https://mofa.gov.qa/en/qatar/latest-articles/latest-news/details/2025/06/23/advisor-to-prime-minister-and-official-spokesperson-for-ministry-of-foreign-affairs--qatar-strongly-condemns-attack-that-targeted-al-udeid-air-base" }],
  },
  ba70ef4a9a: {
    text: `${EIGHT} agreed to raise output by 548,000 barrels a day in August 2025, more than in each of the months before.`,
    sources: [opec("2025-07-05", "569-05-july-2025")],
  },
  "4ed05e1fef": {
    text: `${EIGHT} agreed to raise output by 547,000 barrels a day in September 2025, as part of bringing back 2.2 million barrels a day.`,
    sources: [opec("2025-08-03", "572-03-august-2025")],
  },
  "58450e279e": { text: "OPEC+ said that it would raise output by 137,000 barrels a day in October 2025, a smaller step than in the months before.", sources: [] },
  a8b8115bcd: {
    text: `${EIGHT} agreed to raise output by another 137,000 barrels a day in November 2025.`,
    sources: [opec("2025-10-05", "578-05-october-2025")],
  },
  fe2e5e0415: {
    text: `${EIGHT} confirmed that they would not raise output in January, February or March 2026.`,
    sources: [opec("2025-11-30", "583-30-november-2025")],
  },
  "995aecc9e2": {
    text: "Energy Transfer stopped developing its Lake Charles plant for exporting liquefied natural gas (LNG). It said that its money was better spent on gas pipelines.",
    sources: [{ name: "Energy Transfer", published_on: "2025-12-18",
      url: "https://ir.energytransfer.com/news-releases/news-release-details/energy-transfer-announces-suspension-development-lake-charles" }],
  },
  d59de99bfc: { text: "OPEC+ confirmed again that it would keep output flat until the end of March 2026, and left room to change its plans.", sources: [] },
  "67a5dce575": {
    text: `${EIGHT} confirmed once more that they would not raise output in March 2026.`,
    sources: [opec("2026-02-01", "589-1-february-2026")],
  },
  a6bdd8d77e: {
    text: "The United States and its partners began a large military operation against Iran, striking command centers, air defenses, and missile and drone launch sites.",
    sources: [{ name: "US Central Command", published_on: "2026-02-28",
      url: "https://www.centcom.mil/MEDIA/PUBLIC-RELEASES/Article/4418396/us-forces-launch-operation-epic-fury/" }],
    photo: {
      src: tomahawkLaunch, credit: "US Navy",
      alt: "A burst of flame on a warship’s deck as a missile is launched",
      caption: "A US Navy ship firing a missile during the operation, 28 February 2026.",
      url: "https://www.dvidshub.net/image/9542618",
    },
  },
  "067753b67d": {
    text: `${EIGHT} agreed to start raising output again, by 206,000 barrels a day in April 2026.`,
    sources: [opec("2026-03-01", "593-1-march-2026")],
  },
  "21138cdbef": {
    text: "Qatar’s state energy company said that events outside its control kept it from delivering the gas it had promised. Buyers in Asia had to look for other cargoes.",
    sources: [],
  },
  "5bf9f73d40": {
    text: "The United States said that it would release 172 million barrels from its emergency oil reserve. It was part of a 400-million-barrel release by the 32 members of the International Energy Agency, the largest ever.",
    sources: [
      { name: "US Energy Department", published_on: "2026-03-11",
        url: "https://www.energy.gov/articles/united-states-release-172-million-barrels-oil-strategic-petroleum-reserve" },
      { name: "International Energy Agency", published_on: "2026-03-11",
        url: "https://www.iea.org/news/iea-member-countries-to-carry-out-largest-ever-oil-stock-release-amid-market-disruptions-from-middle-east-conflict" },
    ],
    photo: {
      src: oilReservePipes, credit: "US Energy Department",
      alt: "A worker in a red helmet beside large white pipes",
      caption: "Pipes of the US emergency oil reserve. The photo is older and carries no date.",
      url: "https://www.energy.gov/hgeo/opr/strategic-petroleum-reserve",
    },
  },
  "24da78164b": {
    text: "For 60 days, the United States let foreign ships carry goods between its own ports. The law known as the Jones Act normally allows only US ships to do that.",
    sources: [],
  },
  "223cdeadf7": {
    text: "An attack damaged two production lines at Ras Laffan, Qatar’s plant for exporting liquefied natural gas (LNG). They make up 17% of the country’s export capacity.",
    sources: [],
    photo: {
      src: rasLaffan, credit: "Earth Science and Remote Sensing Unit, NASA Johnson Space Center, ISS016-E-21742",
      alt: "A harbor and an industrial town on a desert coast, seen from space",
      caption: "Ras Laffan and its harbor from the International Space Station, January 2008.",
      url: "https://eol.jsc.nasa.gov/SearchPhotos/photo.pl?mission=ISS016&roll=E&frame=21742",
    },
  },
  a1d2e6c33e: {
    text: "Golden Pass, a new plant in Texas owned by QatarEnergy and ExxonMobil, shipped its first liquefied natural gas (LNG). It is the ninth LNG export plant in the United States.",
    sources: [{ name: "Golden Pass LNG", url: "https://www.goldenpasslng.com/newsroom/first-lng-export-cargo-departs-golden-pass-lng", published_on: "2026-04-22" }],
  },
  "248782fac3": { text: "The United Arab Emirates left OPEC, the group of oil-producing countries that agrees how much its members pump.", sources: [] },
  "6280e06b11": {
    text: "The United States and Iran signed an agreement meant to get ships moving through the Strait of Hormuz again, among other things.",
    sources: [{ name: "The White House", url: "https://www.whitehouse.gov/releases/2026/06/president-trumps-iran-agreement-is-america-first-in-action/", published_on: "2026-06-19" }],
    photo: {
      src: versaillesSigning, credit: "White House, Daniel Torok",
      alt: "Donald Trump signing a paper at a table while Emmanuel Macron looks on",
      caption: "President Trump signing the memorandum at the Palace of Versailles, 17 June 2026.",
      url: "https://www.whitehouse.gov/gallery/president-donald-j-trump-signs-a-memorandum-of-understanding-between-the-islamic-republic-of-iran-and-the-united-states-at-the-palace-of-versailles-france-on-june-17-2026/",
    },
  },
  cd278e508c: {
    text: "Attacks on ships in the Strait of Hormuz started again, and far fewer ships carrying liquefied natural gas (LNG) went through. The US military said that Iran had attacked three commercial ships.",
    sources: [{ name: "US Central Command", published_on: "2026-07-07",
      url: "https://www.centcom.mil/MEDIA/PUBLIC-RELEASES/Article/4535772/us-forces-complete-new-round-of-retaliatory-strikes-against-iran/" }],
    photo: {
      src: straitOfHormuz, credit: "US Central Command",
      alt: "A gray warship on a hazy sea with mountains behind it",
      caption: "A US Navy ship as work to clear mines from the strait began, 11 April 2026, before these attacks.",
      url: "https://www.dvidshub.net/image/9609002",
    },
  },
  "433773cba4": {
    text: "Energia Costa Azul, a new plant on Mexico’s Pacific coast, shipped its first liquefied natural gas (LNG). It runs on gas from the United States.",
    sources: [],
  },
  dee8d6f9c3: { text: "Freeport LNG, a gas export plant in Texas, began planned maintenance that was expected to last until late August.", sources: [] },
  "243798f34b": {
    text: "Cheniere finished expanding its Corpus Christi plant in Texas, which exports liquefied natural gas (LNG), by taking over the last of seven new production lines.",
    sources: [{ name: "Cheniere", published_on: "2026-08-31",
      url: "https://lngir.cheniere.com/news-events/press-releases/detail/345/cheniere-announces-substantial-completion-of-ccl-stage-3" }],
  },
  b830c59217: {
    text: "The United States offered companies up to 40 million barrels from its emergency oil reserve, for delivery in November and December. They have to give the oil back later, with some extra.",
    sources: [{ name: "US Energy Department", published_on: "2026-09-29",
      url: "https://www.energy.gov/articles/united-states-energy-department-continues-execution-strategic-reserve-release-commitments" }],
    photo: {
      src: bigHill, credit: "US Energy Department",
      alt: "Buildings, ponds and roads in a green clearing, seen from the air",
      caption: "Big Hill in Texas, one of the reserve’s four storage sites. The photo is older and carries no date.",
      url: "https://www.energy.gov/hgeo/opr/spr-storage-sites",
    },
  },
  "80f9ce1054": {
    text: "Cove Point LNG, a gas export plant in Maryland, finished planned maintenance.",
    sources: [],
    photo: {
      src: covePoint, credit: "US Coast Guard, Donnie Brzuska",
      alt: "A red gas tanker beside a pier, with a small Coast Guard boat in front",
      caption: "A gas tanker arriving at Cove Point in July 2003.",
      url: "https://www.dvidshub.net/image/1074290",
    },
  },
  "4ec3096d31": { text: "The International Energy Agency said that its members would send the rest of the emergency oil they had promised to the market.", sources: [] },
};
