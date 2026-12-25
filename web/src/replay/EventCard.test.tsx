import { kindOf } from "./EventCard";

test.each([
  ["Strikes on Hormuz vessels resume", "conflict"], ["Attack damages Qatar LNG facility", "conflict"],
  ["US sanctions Iranian crude oil", "sanctions"], ["US signs Iran memorandum", "agreement"],
  ["US announces strategic oil release", "stocks"], ["IEA announces remaining stock releases", "stocks"],
  ["Golden Pass LNG ships first cargo", "shipping"], ["OPEC+ agrees July output increase", "output"], ["UAE leaves OPEC", "output"],
  ["QatarEnergy declares force majeure", "other"],
])("the picture for %s is of the kind %s", (label, kind) => expect(kindOf(label).name).toBe(kind));
