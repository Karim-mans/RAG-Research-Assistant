// A page writes only what it knows. A missing or mistyped value stops the part it is in, which then says that it cannot be
// shown (Part.tsx), rather than print "NaN", "null" or "Invalid Date", or count an empty value as zero.

/** The number itself. */
export function finite(value: number): number {
  if (!Number.isFinite(value)) throw new TypeError(`Not a number: ${value}`);
  return value;
}

/** A word or number that goes into a sentence as it stands. */
export function known<T extends string | number>(value: T): T {
  if (typeof value !== "string" && !Number.isFinite(value)) throw new TypeError(`Not a word or a number: ${value}`);
  return value;
}
