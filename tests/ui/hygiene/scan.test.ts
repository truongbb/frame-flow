import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { findArbitraryValues, findHardcodedUiStrings, findInlineStyles, findUnstyledControls, findVietnamese, messageKeys, sourceFiles, stripComments } from "./scan";

const allowed = (s: string) => s === "studio.save";
const rules = (code: string) => findHardcodedUiStrings("x.tsx", code, allowed).map((f) => f.rule);

describe("findHardcodedUiStrings", () => {
  it("flags literal and template UI attributes", () => {
    expect(rules(`<button aria-label="Close" />`)).toEqual(["jsx-attr"]);
    expect(rules("<div aria-label={`${label} resize ${handle}`} />")).toEqual(["jsx-attr"]);
    expect(rules(`<input placeholder="Search" title="Find it" />`)).toEqual(["jsx-attr", "jsx-attr"]);
  });
  it("accepts message keys, empty alt and expressions", () => {
    expect(rules(`<IconButton label="studio.save" /><img alt="" /><b title={t("a.b")} />`)).toEqual([]);
  });
  it("flags literal toasts and confirms, once each", () => {
    expect(rules("notify(\"Setup saved.\"); window.confirm(\"Discard?\"); toast.error(`Failed ${x}`)")).toEqual(["call", "call", "call"]);
    expect(rules(`notify(t("studio.saved"))`)).toEqual([]);
  });
  it("flags copy in label/help objects and prose tuples", () => {
    expect(rules(`[{ value: "manual", label: "Manual", help: "Code runs OCR" }]`)).toEqual(["object-prop", "object-prop"]);
    expect(rules(`const S = [["settings-ai", "AI Connections"]];`)).toEqual(["prose-literal"]);
  });
  it("ignores keys, errors, classes and imports", () => {
    expect(rules(`if (e.key === "Escape") throw new Error("engine media request returned 500"); cn("flex items-center"); import x from "./A B";`)).toEqual([]);
  });
  it("reports the 1-based line", () => {
    expect(findHardcodedUiStrings("x.tsx", `\n\n<b title="Hi there" />`, allowed)[0].line).toBe(3);
  });
});

it("stripComments keeps strings and line count", () => {
  const out = stripComments(`const u = "http://a"; // note\n/* x\ny */ {/* z */}`);
  expect(out).toContain(`"http://a"`); expect(out).not.toMatch(/note|x|z/); expect(out.split("\n")).toHaveLength(3);
});

it.each(["if (ok)", "while (a(b))", "for (;;)"])("reads a regular expression right after %s", (head) => {
  expect(findVietnamese("x.ts", `${head} /["']/.test(s); // Đã lưu`)).toEqual([]);
});
it("still divides after any other closing bracket", () => {
  expect(findVietnamese("x.ts", `const n = f(a) / 2; const s = "Đã lưu"; // b / c`)).toHaveLength(1);
  expect(findVietnamese("x.ts", `x.if(a) / 2; const s = "Đã lưu"; // b / c`)).toHaveLength(1);
});

it("findVietnamese ignores comments", () => {
  expect(findVietnamese("x.ts", `// Duyệt\nconst a = "Đã lưu";`)).toEqual([expect.objectContaining({ line: 2, rule: "vietnamese" })]);
});

it.each([
  ["text-[13px] p-2", 1], ["rounded-[2px]", 1], ["bg-(--color-x)", 1],
  ["data-[state=open]:bg-accent [&_svg]:size-4", 0],
  ["w-(--radix-select-trigger-width) max-h-[var(--radix-popover-content-available-height)]", 0],
])("findArbitraryValues(%s)", (cls, n) => expect(findArbitraryValues("x.tsx", `cn("${cls}")`)).toHaveLength(n));

describe("findInlineStyles", () => {
  it("separates dynamic and static keys", () => {
    expect(findInlineStyles("x.tsx", `<div style={{ left: x, top: y }} />`)).toEqual([{ file: "x.tsx", line: 1, keys: ["left", "top"], staticKeys: [], opaque: false }]);
    expect(findInlineStyles("x.tsx", `<div style={{ position: "absolute", height: 224, ...rest }} />`)[0]).toMatchObject({ keys: ["position", "height", "..."], staticKeys: ["position", "height"] });
    expect(findInlineStyles("x.tsx", `<div style={{ "--frame-ratio": w / h } as CSSProperties} />`)[0].keys).toEqual(["--frame-ratio"]);
  });
  it("marks non-literal and DOM styles opaque", () => {
    expect(findInlineStyles("x.tsx", `<div style={s} />`)[0].opaque).toBe(true);
    expect(findInlineStyles("x.ts", `el.style.cssText = "position:absolute";`)[0].opaque).toBe(true);
  });
});

it("findUnstyledControls", () => {
  expect(findUnstyledControls("x.tsx", `<button type="button" onClick={f}>`)).toHaveLength(1);
  expect(findUnstyledControls("x.tsx", `<button className={cn("x")} type="button"><Button>`)).toHaveLength(0);
});

it("messageKeys flattens plurals to one key", () => {
  expect([...messageKeys({ a: { b: "x", n: { one: "1", other: "n" } } })].sort()).toEqual(["a.b", "a.n"]);
});

describe("reading real-world source", () => {
  it("is not confused by apostrophes and slashes in JSX text", () => {
    const code = `const a = <p>Don't // stay</p>;\nconst b = <b title="Hi there" />; // it's "quoted text."`;
    expect(stripComments(code)).toContain("Don't // stay");
    expect(findHardcodedUiStrings("x.tsx", code, allowed)).toEqual([expect.objectContaining({ line: 2, rule: "jsx-attr", text: "Hi there" })]);
  });
  it("is not confused by regular expressions, division or generics", () => {
    expect(rules(`const q = s.replace(/["'\`]/g, ""); const r = a / b; const m = "Not found here"; const d = c / 2;`)).toEqual(["prose-literal"]);
    expect(rules(`const f = <T,>(v: T) => useState<string>("Not found here"); const g = <T>(v: T) => "Done now.";`)).toEqual(["prose-literal", "prose-literal"]);
    expect(rules(`const n = x < y ? "Not found here" : "k";`)).toEqual(["prose-literal"]);
  });
  it("does not look for JSX in .ts files", () => {
    expect(findHardcodedUiStrings("x.ts", `const a = <Foo>bar; const b = "Not found here";`, allowed)).toHaveLength(1);
  });
  it("reads nested templates and blanks comments inside them", () => {
    const code = "const u = `a ${b ? `Not ${/* why */ c} found` : \"k\"} // kept`;";
    expect(stripComments(code)).toBe("const u = `a ${b ? `Not ${          c} found` : \"k\"} // kept`;");
    expect(findHardcodedUiStrings("x.ts", code, allowed)).toEqual([expect.objectContaining({ rule: "prose-literal", text: "Not ${} found" })]);
  });
  it("keeps the line right after a multi-line comment and template", () => {
    expect(findHardcodedUiStrings("x.ts", "/* a\nb */\nconst q = `x\ny`;\nnotify('Saved now');", allowed)).toEqual([{ file: "x.ts", line: 5, rule: "call", text: "Saved now" }]);
  });
});

describe("findHardcodedUiStrings edge cases", () => {
  it("reads literals wrapped in an expression container", () => {
    expect(rules(`<b title={"Hi"} /><b title={\`Hi\`} /><b title={open ? "a" : "b"} />`)).toEqual(["jsx-attr", "jsx-attr"]);
  });
  it("ignores other attributes and calls with a similar name", () => {
    expect(rules(`<b data-title="Hi" type="button" />; api.confirm("sure"); myToast("sure"); x = { subtitle: "sure" }`)).toEqual([]);
  });
  it("needs a run of two letters", () => {
    expect(rules(`<b title="×" label="A" />; notify(\`\${a} \${b}\`)`)).toEqual([]);
  });
  it("skips prose anywhere inside errors, console, class helpers and class or test-id attributes", () => {
    expect(rules("throw new Error(`Bad ${x ?? \"Not found here\"} value.`); console.warn(\"Not good at all.\", { a: \"Not good at all.\" });")).toEqual([]);
    expect(rules(`<b className={on ? "A b" : "C d"} data-testid="A b" />; cva("A b", { v: { x: "C d" } }); clsx("A b")`)).toEqual([]);
    expect(rules(`export { a } from "./A B"; import "./A B"; notify2(new Error("A b"), "Not good")`)).toEqual(["prose-literal"]);
  });
  it("finds prose by its closing punctuation", () => {
    expect(rules("const a = [\"still loading…\", `${n} videos left.`, \"are you sure?\", \"a b\", \"v1.\"];")).toEqual(["prose-literal", "prose-literal", "prose-literal"]);
  });
});

it("findVietnamese reports literals whole and JSX text by line", () => {
  const found = findVietnamese("x.tsx", "const a = <p>\n  Đã lưu\n</p>;\nconst b = `Còn ${n} mục`; const c = \"Save × 2\";");
  expect(found.map((f) => [f.line, f.text])).toEqual([[2, "Đã lưu"], [4, "Còn ${} mục"]]);
});

it.each([
  ["w-[${x}px]", 1], ["md:hover:p-[7px]!", 1], ["bg-[red]/50", 1], ["data-[side=top]:mt-[3px]", 1],
  ["group-data-[state=open]/item:flex", 0], ["[&_a:not(.x)]:underline", 0], ["-mt-1 p-2.5", 0],
])("findArbitraryValues in a template (%s)", (cls, n) => expect(findArbitraryValues("x.tsx", `const c = \`flex ${cls}\`;`)).toHaveLength(n));

describe("findInlineStyles edge cases", () => {
  it("reads shorthand, computed and nested values", () => {
    const code = "<div style={{ left, [`--x`]: f({ a: 1, b: 2 }), width: `${w}%`, top: -4, color: `red`, right: on ? 1 : 2, }} />";
    expect(findInlineStyles("x.tsx", code)[0]).toEqual({ file: "x.tsx", line: 1, keys: ["left", "--x", "width", "top", "color", "right"], staticKeys: ["top", "color"], opaque: false });
  });
  it("looks through type casts, not into strings", () => {
    const code = `<div style={{ a: "x" as const, b: "pinned as top", c: w as number } satisfies CSSProperties} />`;
    expect(findInlineStyles("x.tsx", code)[0]).toMatchObject({ keys: ["a", "b", "c"], staticKeys: ["a", "b"], opaque: false });
  });
  it("treats a choice between objects as opaque", () => {
    expect(findInlineStyles("x.tsx", `<div style={on ? { left: 1 } : {}} />`)).toEqual([{ file: "x.tsx", line: 1, keys: [], staticKeys: [], opaque: true }]);
  });
  it("sees DOM writes but not reads, comparisons or text", () => {
    expect(findInlineStyles("x.ts", `ref.current!.style.width = w;\nel.style.top += 1;`).map((s) => s.line)).toEqual([1, 2]);
    expect(findInlineStyles("x.ts", `if (el.style.width === w) f(el.style.top); const s = "el.style.top = 1"; // el.style.top = 1`)).toEqual([]);
  });
});

it("findUnstyledControls looks at the control's own attributes", () => {
  expect(findUnstyledControls("x.tsx", `<div>\n<select onChange={(e) => a > b} title={<i className="x" />}><option /></select></div>`)).toEqual([{ file: "x.tsx", line: 2, rule: "unstyled-control", text: "<select>" }]);
  expect(findUnstyledControls("x.tsx", `<input\n  onChange={(e) => f(e)}\n  className="x"\n/>`)).toEqual([]);
  expect(findUnstyledControls("x.ts", `const s = "<button>"; // <input>`)).toEqual([]);
});

it("sourceFiles walks folders, filters and returns relative paths", () => {
  const root = mkdtempSync(join(tmpdir(), "hygiene-"));
  try {
    mkdirSync(join(root, "ui/deep"), { recursive: true });
    for (const f of ["a.ts", "ui/b.tsx", "ui/deep/c.ts", "ui/d.css"]) writeFileSync(join(root, f), f);
    expect(sourceFiles(root)).toEqual([{ file: "a.ts", code: "a.ts" }, { file: "ui/b.tsx", code: "ui/b.tsx" }, { file: "ui/deep/c.ts", code: "ui/deep/c.ts" }]);
    expect(sourceFiles(root, { exclude: [/^ui\/deep\//] }).map((f) => f.file)).toEqual(["a.ts", "ui/b.tsx"]);
    expect(sourceFiles(root, { ext: [".css"] }).map((f) => f.file)).toEqual(["ui/d.css"]);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
