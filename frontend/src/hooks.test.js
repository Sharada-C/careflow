import { describe, expect, it } from "vitest";
import { singleFlight } from "./hooks.js";

describe("singleFlight (double-click guard)", () => {
  it("ignores a second call while the first is still running", async () => {
    const guard = singleFlight();
    let calls = 0;
    let finish;
    const slow = () => new Promise((resolve) => { calls += 1; finish = resolve; });

    const first = guard(slow);
    expect(await guard(slow)).toEqual({ skipped: true });
    finish("admitted");
    expect(await first).toEqual({ ok: true, data: "admitted" });
    expect(calls).toBe(1);
  });

  it("runs again once the previous call has finished", async () => {
    const guard = singleFlight();
    expect(await guard(async () => 1)).toEqual({ ok: true, data: 1 });
    expect(await guard(async () => 2)).toEqual({ ok: true, data: 2 });
  });

  it("reports a failure instead of throwing, and is not left stuck", async () => {
    const guard = singleFlight();
    const boom = new Error("Bed B-1 is not available");
    expect(await guard(async () => { throw boom; })).toEqual({ ok: false, error: boom });
    expect(await guard(async () => "fine")).toEqual({ ok: true, data: "fine" });
  });
});
