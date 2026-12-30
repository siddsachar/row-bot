/**
 * Moves the clock SHIFT_DAYS ahead (vitest.ahead.config.ts), so a test whose
 * fixed date runs out fails that much earlier than on the day itself.
 */
const RealDate = Date;
const days = Number(process.env.SHIFT_DAYS ?? 60);
if (!(days > 0)) throw new Error('SHIFT_DAYS is not a number of days.');
const ahead = days * 86_400_000;

class DateAhead extends RealDate {
  constructor(...given: unknown[]) {
    if (given.length) super(...(given as [number]));
    else super(RealDate.now() + ahead);
  }
  static now() {
    return RealDate.now() + ahead;
  }
}

globalThis.Date = DateAhead as DateConstructor;
