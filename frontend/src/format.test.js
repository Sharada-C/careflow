import { describe, expect, it } from "vitest";
import { daysAgo, minutes, since, words } from "./format.js";
import { describeError as de } from "./api.js";

describe("format", () => {
  it("formats missing and present minutes", () => {
    expect(minutes(null)).toBe("n/a");
    expect(minutes(43.6)).toBe("44 min");
  });
  it("describes elapsed time", () => {
    const now = Date.parse("2026-11-17T10:00:00Z");
    expect(since("2026-11-17T09:30:00Z", now)).toBe("30 min");
    expect(since("2026-11-17T07:45:00Z", now)).toBe("2 h 15 min");
  });
  it("counts days back in UTC", () => {
    expect(daysAgo(6, new Date("2026-11-17T01:00:00Z"))).toBe("2026-11-11");
  });
  it("makes readable labels", () => {
    expect(words("HIGH_WAIT_TIME")).toBe("High wait time");
  });
});

describe("api errors", () => {
  it("uses string details", () => {
    expect(de({ detail: "Alert is already resolved" }, 409)).toBe("Alert is already resolved");
  });
  it("joins validation errors", () => {
    const body = { detail: [{ loc: ["body", "queue_length"], msg: "must be >= 0" }] };
    expect(de(body, 422)).toBe("queue_length: must be >= 0");
  });
  it("explains 403 and 401 without a body", () => {
    expect(de(null, 403)).toContain("role");
    expect(de(null, 401)).toContain("Sign in");
  });
});
