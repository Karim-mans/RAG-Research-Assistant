// Each test is a visitor of its own, so what one test uses of a limit per visitor never reaches another. Without it all
// of them are 127.0.0.1: on a slow machine switch.spec.ts opens /latest often and long enough for its cards to use up
// the minute's looks for a saved explanation (LOOKUPS_PER_MINUTE in api/limits.py), and the next page is refused with a
// 429. The local proxy forwards this header and the fake API trusts it from there, as behind Caddy.
import { createHash } from "node:crypto";
import { test as base } from "@playwright/test";

export const test = base.extend({
  extraHTTPHeaders: async ({}, use, info) => {
    const [a, b, c] = createHash("sha256").update(`${info.testId} ${info.repeatEachIndex} ${info.retry}`).digest();
    await use({ "X-Forwarded-For": `172.${16 + a % 16}.${b}.${c}` });
  },
});
