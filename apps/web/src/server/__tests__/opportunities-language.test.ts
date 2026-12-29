import { describe, expect, it } from "vitest";
import { outputLanguageRule } from "@/server/opportunities";

describe("outputLanguageRule", () => {
	it("adds nothing when no language is requested or it is English", () => {
		expect(outputLanguageRule(undefined)).toBe("");
		expect(outputLanguageRule("en")).toBe("");
	});

	it("asks for the report in the requested language, keeping prompts verbatim", () => {
		const rule = outputLanguageRule("it");
		expect(rule).toContain("in Italian");
		expect(rule).toContain("exactly as they appear");
	});
});
