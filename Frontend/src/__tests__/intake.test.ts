import { describe, expect, it } from "vitest";
import {
  FOLLOW_UP_MESSAGE, UNAVAILABLE_FALLBACK, buildPayload, describeFailure, label, parseEdit, sourceLabel, unavailableNotice,
} from "@/lib/intake";
import type { PendingItem } from "@/lib/types";

const PENDING: PendingItem[] = [
  { field: "year", value: 2018, source: "dvla" },
  { field: "engine_size", value: 1.4, source: "dvla" },
  { field: "postcode", value: "RG1 2AB", source: "document" },
];

describe("buildPayload", () => {
  it("confirms unchanged rows and sends edited rows as corrections", () => {
    expect(buildPayload("v9", PENDING, { year: "2018", engine_size: "1.6", postcode: "RG1 2AB" })).toEqual({
      version: "v9", confirm: ["year", "postcode"], corrections: { engine_size: 1.6 },
    });
  });

  it("treats a row left alone as unchanged", () => {
    expect(buildPayload("v", PENDING, {}).confirm).toEqual(["year", "engine_size", "postcode"]);
  });

  it("counts 7 and 7.0 as the same number", () => {
    expect(buildPayload("v", [{ field: "insurance_grade", value: 7, source: "dvla" }], { insurance_grade: "7.0" }).confirm)
      .toEqual(["insurance_grade"]);
  });
});

describe("parseEdit", () => {
  it.each([
    [2018, " 2019 ", 2019], [1.4, "1.6", 1.6], ["RG1 2AB", " M1 1AA ", "M1 1AA"],
    [2018, "abcd", "abcd"], [1.4, "", ""],
  ])("%j + %j -> %j", (original, text, expected) => {
    expect(parseEdit(original as never, text)).toBe(expected);
  });
});

describe("labels", () => {
  it("are friendly, with a fallback", () => {
    expect(label("insurance_grade")).toBe("Insurance group (1-50)");
    expect(label("annual_mileage")).toBe("Annual mileage");
    expect(sourceLabel("dvla")).toBe("From your DVLA lookup");
    expect(sourceLabel("x")).toBe("From x");
  });
});

describe("describeFailure", () => {
  it("asks to reload when the details changed (409)", () => {
    const out = describeFailure(409, "pending details changed");
    expect(out.reload).toBe(true);
    expect(out.message).toMatch(/reloaded/);
  });

  it("lists refused corrections per field without reloading (422)", () => {
    const out = describeFailure(422, { problems: [{ field: "engine_size", kind: "invalid", reason: "engine size must be at most 10" }] });
    expect(out.reload).toBe(false);
    expect(out.message).toContain("Engine size (litres): engine size must be at most 10");
  });

  it.each([[422, "Not waiting for confirmation: ['age']"], [500, undefined]])("gives a generic message for %s", (status, detail) => {
    const out = describeFailure(status, detail);
    expect(out.message).toBeTruthy();
    expect(out.reload).toBe(false);
  });
});

describe("unavailableNotice", () => {
  it("uses the backend's own wording, or a safe default", () => {
    expect(unavailableNotice("Try later")).toBe("Try later");
    expect(unavailableNotice("")).toBe(UNAVAILABLE_FALLBACK);
    expect(unavailableNotice(undefined)).toBe(UNAVAILABLE_FALLBACK);
    expect(unavailableNotice({ nope: 1 })).toBe(UNAVAILABLE_FALLBACK);
  });

  it("the follow-up message is plain text", () => {
    expect(FOLLOW_UP_MESSAGE).toContain("confirmed");
  });
});
