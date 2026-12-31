import { expect, test } from "vitest";
import { duration, gb, tokens } from "../lib/format";
test("formats sizes, tokens and time", () => {
  expect([gb(0.45), gb(7.66), gb(128.4), gb(null)]).toEqual(["450 MB", "7.7 GB", "128 GB", "Unknown"]);
  expect([tokens(8192), tokens(1048576), tokens(513)]).toEqual(["8K", "1M", "513"]);
  expect([duration(12.4), duration(75)]).toEqual(["12s", "1m 15s"]);
});
