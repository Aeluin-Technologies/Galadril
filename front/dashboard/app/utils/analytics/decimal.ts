/** Exact fractions for finite decimal input, including normalized scientific notation. */
export interface Amount {
  readonly numerator: bigint;
  readonly denominator: bigint;
}

const amount = (n: bigint, d: bigint): Amount => {
  if (d === 0n) throw new RangeError("ANALYTICS_ZERO_DIVISOR");
  if (d === 1n) return { numerator: n, denominator: d };
  let a = n < 0n ? -n : n;
  let b = d < 0n ? -d : d;
  while (b !== 0n) [a, b] = [b, a % b];
  const divisor = d < 0n ? -a : a;
  return { numerator: n / divisor, denominator: d / divisor };
};

/** Bound both significant digits and exponent before allocating integer powers. */
export const decimal = (source: string): Amount => {
  if (source.length > 460) throw new RangeError("ANALYTICS_DECIMAL");
  const token = /^(-?)(0|[1-9]\d*)(?:\.(\d+))?(?:[eE]([+-]?\d{1,3}))?$/.exec(
    source,
  );
  if (!token || token[0] !== source) throw new TypeError("ANALYTICS_DECIMAL");
  const significand = BigInt(`${token[1]}${token[2]}${token[3] ?? ""}`);
  const exponent = Number(token[4] ?? 0);
  if (Math.abs(exponent) > 324) throw new RangeError("ANALYTICS_EXPONENT");
  const scale = BigInt((token[3]?.length ?? 0) - exponent);
  return scale < 0n
    ? amount(significand * 10n ** -scale, 1n)
    : amount(significand, 10n ** scale);
};

/** Construct a bounded count without rounding. */
export const countAmount = (value: number) => amount(BigInt(value), 1n);

/** Add exact rational values. */
export const plus = (a: Amount, b: Amount) =>
  a.denominator === b.denominator
    ? amount(a.numerator + b.numerator, a.denominator)
    : amount(
        a.numerator * b.denominator + b.numerator * a.denominator,
        a.denominator * b.denominator,
      );

/** Subtract before presentation rounding. */
export const minus = (a: Amount, b: Amount) =>
  plus(a, { ...b, numerator: -b.numerator });

/** Divide without rounding either source aggregate. */
export const divide = (a: Amount, b: Amount) =>
  amount(a.numerator * b.denominator, a.denominator * b.numerator);

/** Exact numeric ordering without converting magnitudes to binary floats. */
export const order = (a: Amount, b: Amount) => {
  const n = a.numerator * b.denominator - b.numerator * a.denominator;
  return n === 0n ? 0 : n < 0n ? -1 : 1;
};

/** Stable reduced fraction for comparisons, provenance and lossless exports. */
export const fraction = (a: Amount) => `${a.numerator}/${a.denominator}`;

/** Keep terminating decimals intact. Round recurring values to 18 places, ties to even. */
export const display = (a: Amount): string => {
  if (a.denominator === 1n) return a.numerator.toString();
  let rest = a.denominator,
    twos = 0,
    fives = 0;
  while (rest % 2n === 0n) {
    twos++;
    rest /= 2n;
  }
  while (rest % 5n === 0n) {
    fives++;
    rest /= 5n;
  }
  const places = rest === 1n ? Math.max(twos, fives) : 18;
  const scaled =
    (a.numerator < 0n ? -a.numerator : a.numerator) * 10n ** BigInt(places);
  let output = scaled / a.denominator;
  const twiceRemainder = (scaled % a.denominator) * 2n;
  if (
    twiceRemainder > a.denominator ||
    (twiceRemainder === a.denominator && output % 2n === 1n)
  )
    output++;
  const digits = output.toString().padStart(places + 1, "0");
  return `${a.numerator < 0n && output !== 0n ? "-" : ""}${digits.slice(0, -places)}.${digits.slice(-places)}`.replace(
    /\.?0+$/,
    "",
  );
};
