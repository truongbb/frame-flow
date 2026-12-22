// tests/ui/lib/utils.test.ts
import { expect, it } from "vitest";
import { cn } from "@/lib/utils";
it("keeps a custom-scale font size next to a colour", () => expect(cn("text-md", "text-muted")).toBe("text-md text-muted"));
it("resolves conflicts inside the custom type scale", () => expect(cn("text-sm", "text-md")).toBe("text-md"));
it("resolves radius and height conflicts", () => { expect(cn("rounded-md", "rounded-lg")).toBe("rounded-lg"); expect(cn("h-8", "h-7")).toBe("h-7"); });
it("drops falsy inputs", () => expect(cn("a", false && "b", undefined, "c")).toBe("a c"));
