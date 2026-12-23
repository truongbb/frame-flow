// Pure source scanners for the UI hygiene tests. They only report; the tests decide what is allowed.
import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";

export interface Finding {
  file: string;
  line: number;
  rule: "jsx-attr" | "call" | "object-prop" | "prose-literal" | "vietnamese" | "arbitrary-value" | "unstyled-control";
  text: string;
}
export interface InlineStyle { file: string; line: number; keys: string[]; staticKeys: string[]; opaque: boolean }

/** `apps/desktop/src`: vitest runs from `apps/desktop`. */
export const SRC: string = resolve(process.cwd(), "src");

export function sourceFiles(root: string, opts: { ext?: string[]; exclude?: RegExp[] } = {}): { file: string; code: string }[] {
  const { ext = [".ts", ".tsx"], exclude = [] } = opts;
  const walk = (dir: string): string[] =>
    readdirSync(resolve(root, dir), { withFileTypes: true }).flatMap((entry) => {
      const path = dir ? `${dir}/${entry.name}` : entry.name;
      return entry.isDirectory() ? walk(path) : [path];
    });
  return walk("")
    .filter((file) => ext.some((e) => file.endsWith(e)) && !exclude.some((re) => file.search(re) >= 0))
    .sort()
    .map((file) => ({ file, code: readFileSync(resolve(root, file), "utf8") }));
}

// ---------------------------------------------------------------------------------------------------------------------
// Lexer. Regular expressions alone cannot tell a comment from `http://` in a string, or an apostrophe in JSX text from
// the start of a string, so the source is first split into comments, literals, JSX tags and JSX text.

interface Span { start: number; end: number }
/** A string or template literal. In `text`, each `${…}` of a template is written as `${}`. */
interface Literal extends Span { text: string }
interface Attr { name: string; start: number; value?: Span }
interface Tag { name: string; start: number; attrs: Attr[] }
interface Source {
  /** The code with comments blanked. */
  code: string;
  /** `code` with the contents of strings, templates, regular expressions and JSX text blanked too. Same offsets. */
  skeleton: string;
  literals: Literal[];
  tags: Tag[];
}

const HOLE = "${}";
const IDENTIFIER = /[\p{L}_$][\p{L}\p{N}_$]*/uy;
const NUMBER = /\d[\w.]*/y;
const REGEX = /\/(?![*/])(?:[^\\/[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+\/[a-z]*/y;
const JSX_NAME = /[\w$][\w$.:-]*/y;
/** Keywords after which an expression starts, so `/` opens a regular expression and `<` opens a JSX tag. */
const BEFORE_EXPRESSION = new Set(["return", "typeof", "case", "default", "in", "of", "delete", "void", "throw", "do", "else", "instanceof", "await", "yield", "new"]);
/** Keywords whose `(…)` is followed by a statement, not an operator. */
const BEFORE_HEAD = new Set(["if", "while", "for", "with"]);

function unescape(raw: string): string {
  return raw.replace(/\\(?:u\{([\da-f]+)\}|u([\da-f]{4})|x([\da-f]{2})|(\r?\n)|(.))/gi, (_, a, b, c, newline, ch) => {
    const hex = a ?? b ?? c;
    if (hex) return String.fromCodePoint(parseInt(hex, 16));
    if (newline) return "";
    return ({ n: "\n", r: "\r", t: "\t", b: "\b", f: "\f", v: "\v", 0: "\0" } as Record<string, string>)[ch] ?? ch;
  });
}

/** With `jsx` off (a `.ts` file), `<` never opens a tag. */
function read(source: string, jsx = true): Source {
  const code = source.split("");
  const skeleton = source.split("");
  const literals: Literal[] = [];
  const tags: Tag[] = [];
  let i = 0;

  const blank = (buffer: string[], start: number, end: number) => {
    for (let k = start; k < end; k++) if (buffer[k] !== "\n") buffer[k] = " ";
  };
  const match = (re: RegExp): string | undefined => {
    re.lastIndex = i;
    return re.exec(source)?.[0];
  };
  const indexOf = (text: string, from: number) => {
    const at = source.indexOf(text, from);
    return at < 0 ? source.length : at;
  };

  function comment(): boolean {
    const line = source.startsWith("//", i);
    if (!line && !source.startsWith("/*", i)) return false;
    const end = line ? indexOf("\n", i) : Math.min(indexOf("*/", i + 2) + 2, source.length);
    blank(code, i, end);
    blank(skeleton, i, end);
    i = end;
    return true;
  }

  function quoted(attribute: boolean) {
    const start = i;
    const quote = source[i++];
    while (i < source.length && source[i] !== quote && (attribute || source[i] !== "\n")) i += !attribute && source[i] === "\\" ? 2 : 1;
    i = Math.min(i, source.length);
    const raw = source.slice(start + 1, i);
    blank(skeleton, start + 1, i);
    if (source[i] === quote) i++;
    literals.push({ start, end: i, text: attribute ? raw : unescape(raw) });
  }

  function template() {
    const start = i++;
    const slot = literals.push({ start, end: start, text: "" }) - 1; // keep literals in source order
    let text = "";
    for (;;) {
      const from = i;
      while (i < source.length && source[i] !== "`" && !source.startsWith("${", i)) i += source[i] === "\\" ? 2 : 1;
      i = Math.min(i, source.length);
      text += unescape(source.slice(from, i));
      blank(skeleton, from, i);
      if (source[i] !== "$") break;
      text += HOLE;
      i += 2;
      script();
    }
    i = Math.min(i + 1, source.length);
    literals[slot] = { start, end: i, text };
  }

  /** `<T,>`, `<T extends X>`, `<const T>`, or `<T>(` with no `</T` after it: type parameters, not a tag. */
  function typeParameters(): boolean {
    const head = source.slice(i, i + 200);
    if (/^<\s*(?:const\s+[\w$]+\s*(?:[,>=]|extends\b)|[\w$]+\s*(?:[,=]|extends\b))/.test(head)) return true;
    const bare = /^<\s*([\w$]+)\s*>\s*\(/.exec(head);
    return bare !== null && !source.includes(`</${bare[1]}`, i);
  }

  /** JavaScript, up to and including the `}` that closes the block it is in, or the end of the file. */
  function script() {
    let depth = 0;
    let operand = false; // the previous token ends an expression, so `/` divides and `<` compares
    let afterTag = false; // the previous token is a JSX element
    let last = "";
    let word = ""; // the previous token, when it is a keyword or an identifier that is not a member
    const heads: boolean[] = []; // for each open `(`, whether it is the head of an `if`, `while`, `for` or `with`
    while (i < source.length) {
      const ch = source[i];
      if (/\s/.test(ch)) { i++; continue; }
      if (comment()) continue;
      const tag: boolean = jsx && ch === "<" && (!operand || afterTag) && /[\p{L}_$>]/u.test(source[i + 1] ?? "") && !typeParameters();
      const wasOperand: boolean = operand;
      const before = word;
      word = "";
      afterTag = false;
      operand = true;
      let token: string | undefined;
      if (tag) { element(); afterTag = true; }
      else if (ch === '"' || ch === "'") quoted(false);
      else if (ch === "`") template();
      else if ((token = match(IDENTIFIER))) { operand = last === "." || !BEFORE_EXPRESSION.has(token); if (last !== ".") word = token; i += token.length; }
      else if ((token = match(NUMBER))) i += token.length;
      else if (ch === "/" && !wasOperand && (token = match(REGEX))) { blank(skeleton, i + 1, i + token.length); i += token.length; }
      else {
        i++;
        if (ch === "{") depth++;
        if (ch === "}" && depth-- === 0) return;
        if (ch === "(") heads.push(BEFORE_HEAD.has(before));
        const head = ch === ")" && heads.pop() === true;
        // `x!` is still an operand; `!x` and `x !== y` are not.
        operand = (ch === ")" && !head) || ch === "]" || ch === "}" || (ch === "!" && wasOperand && source[i] !== "=");
      }
      last = ch;
    }
  }

  /** A JSX element or fragment, with its children. */
  function element() {
    if (openingTag()) children();
  }

  /** Reads `<Name attr=… >`; true if children follow. */
  function openingTag(): boolean {
    const tag: Tag = { name: "", start: i++, attrs: [] };
    const name = match(JSX_NAME);
    if (name) { tag.name = name; i += name.length; tags.push(tag); }
    if (source[i] === "<") typeArguments();
    while (i < source.length) {
      const ch = source[i];
      if (comment()) continue;
      if (ch === ">") { i++; return true; }
      if (source.startsWith("/>", i)) { i += 2; return false; }
      if (ch === "{") { i++; script(); continue; } // {...spread}
      const attrName = match(JSX_NAME);
      if (!attrName) { i++; continue; }
      const attr: Attr = { name: attrName, start: i };
      tag.attrs.push(attr);
      i += attrName.length;
      const equals = match(/\s*=\s*/y);
      if (!equals) continue;
      i += equals.length;
      const start = i;
      if (source[i] === "{") { i++; script(); }
      else if (source[i] === '"' || source[i] === "'") quoted(true);
      else if (source[i] === "<") element();
      attr.value = { start, end: i };
    }
    return false;
  }

  /** `<Select<Option> …>` */
  function typeArguments() {
    let depth = 0;
    do {
      if (source[i] === "<") depth++;
      if (source[i] === ">" && source[i - 1] !== "=") depth--;
      i++;
    } while (depth > 0 && i < source.length);
  }

  function children() {
    while (i < source.length) {
      if (source.startsWith("</", i)) { i = Math.min(indexOf(">", i) + 1, source.length); return; }
      if (source[i] === "<") element();
      else if (source[i] === "{") { i++; script(); }
      else {
        const start = i;
        while (i < source.length && source[i] !== "<" && source[i] !== "{") i++;
        blank(skeleton, start, i);
      }
    }
  }

  while (i < source.length) script();
  return { code: code.join(""), skeleton: skeleton.join(""), literals, tags };
}

const readFile = (file: string, code: string) => read(code, !file.endsWith(".ts"));

const lineAt = (code: string, offset: number) => code.slice(0, offset).split("\n").length;

/** The offset just after the bracket that closes the one at `open`, or -1. */
function closing(text: string, open: number): number {
  let depth = 0;
  for (let k = open; k < text.length; k++) {
    if ("([{".includes(text[k])) depth++;
    else if (")]}".includes(text[k]) && --depth === 0) return k + 1;
  }
  return -1;
}

export function stripComments(code: string): string {
  return read(code).code;
}

// ---------------------------------------------------------------------------------------------------------------------
// Hard-coded copy

const UI_ATTRIBUTES = new Set([
  "aria-label", "aria-description", "aria-valuetext", "aria-roledescription", "title", "placeholder", "alt", "label",
  "description", "tooltip", "confirmLabel", "cancelLabel", "heading", "message", "containerAriaLabel",
]);
const UI_CALL = /(?:^|[^\w$.])(?:notify|toast(?:\s*\.\s*[\w$]+)?|(?:window\s*\.\s*)?(?:confirm|alert|prompt))\s*\(\s*$/;
const UI_PROPERTY = /(?:^|[^\w$-])(?:label|help|title|description|tooltip|placeholder|hint|message|summary)\s*:\s*$/;
const UI_QUOTED_PROPERTY = /(["'])(?:label|help|title|description|tooltip|placeholder|hint|message|summary)\1\s*:\s*$/;
const MODULE_SPECIFIER = /\b(?:from|import)\s*\(?\s*$/;
const NOT_COPY_CALL = /(?<![\w$.])(?:console\s*\.\s*[\w$]+|new\s+Error|cn|clsx|cva)\s*\(/g;
/** `d` is SVG path data. */
const NOT_COPY_ATTRIBUTES = new Set(["className", "data-testid", "d"]);

const LETTER_RUN = /\p{L}{2,}/u;

function isProse(literal: string): boolean {
  const text = literal.trim();
  const words = text.split(/\s+/).filter((word) => /\p{L}/u.test(word));
  return (words.length >= 2 && /^\p{Lu}/u.test(text)) || (/\s/.test(text) && /[.…?!]$/.test(text));
}

export function findHardcodedUiStrings(file: string, code: string, isAllowed: (literal: string) => boolean): Finding[] {
  const source = readFile(file, code);
  const attrs = source.tags.flatMap((tag) => tag.attrs);
  const uiValues = attrs.flatMap(({ name, value }) => (value && UI_ATTRIBUTES.has(name) ? [value] : []));
  const notCopy = attrs.flatMap(({ name, value }) => (value && NOT_COPY_ATTRIBUTES.has(name) ? [value] : []));
  for (const m of source.skeleton.matchAll(NOT_COPY_CALL)) {
    const open = m.index + m[0].length - 1;
    const end = closing(source.skeleton, open);
    if (end > 0) notCopy.push({ start: open, end });
  }

  const ruleOf = (literal: Literal): Finding["rule"] | undefined => {
    const from = Math.max(0, literal.start - 200);
    const before = source.skeleton.slice(from, literal.start);
    if (LETTER_RUN.test(literal.text)) {
      const isValue = ({ start, end }: Span) =>
        (start === literal.start && end === literal.end) ||
        (start < literal.start && end > literal.end &&
          source.code.slice(start, literal.start).trim() === "{" && source.code.slice(literal.end, end).trim() === "}");
      if (uiValues.some(isValue)) return "jsx-attr";
      if (UI_CALL.test(before)) return "call";
      if (UI_PROPERTY.test(before) || UI_QUOTED_PROPERTY.test(source.code.slice(from, literal.start))) return "object-prop";
    }
    if (!isProse(literal.text) || MODULE_SPECIFIER.test(before)) return undefined;
    return notCopy.some(({ start, end }) => start <= literal.start && literal.end <= end) ? undefined : "prose-literal";
  };

  return source.literals.flatMap((literal) => {
    const rule = isAllowed(literal.text) ? undefined : ruleOf(literal);
    return rule ? [{ file, line: lineAt(code, literal.start), rule, text: literal.text }] : [];
  });
}

/** Letters with Vietnamese marks. The catalogues are vi and en only, so any accented Latin vowel counts. */
const VIETNAMESE = /[àáâãèéêìíòóôõùúýăđĩũơưạ-ỹ]/i;
const hasVietnamese = (text: string) => VIETNAMESE.test(text.normalize("NFC"));

/** Literals are reported whole; other text (JSX text, regular expressions) line by line. */
export function findVietnamese(file: string, code: string): Finding[] {
  const source = readFile(file, code);
  const found = source.literals
    .filter(({ text }) => hasVietnamese(text))
    .map(({ start, text }): Finding => ({ file, line: lineAt(code, start), rule: "vietnamese", text }));
  const rest = source.code.split("");
  for (const { start, end } of source.literals) for (let k = start; k < end; k++) if (rest[k] !== "\n") rest[k] = " ";
  rest.join("").split("\n").forEach((line, index) => {
    if (hasVietnamese(line)) found.push({ file, line: index + 1, rule: "vietnamese", text: line.trim().replace(/\s+/g, " ") });
  });
  return found.sort((a, b) => a.line - b.line);
}

// ---------------------------------------------------------------------------------------------------------------------
// Styling

/** `text-[13px]`, `bg-(--x)`; not the variants `data-[state=open]:…` and `group-data-[x]/name:…`, nor Radix variables. */
function isArbitrary(token: string): boolean {
  for (let k = 0; k < token.length; k++) {
    if (token[k] !== "[" && token[k] !== "(") continue;
    const end = closing(token, k);
    if (end < 0) return false;
    if (token[k - 1] === "-" && !/^(?:\/[\w-]+)?:/.test(token.slice(end)) && !token.slice(k, end).includes("--radix-")) return true;
    k = end - 1;
  }
  return false;
}

export function findArbitraryValues(file: string, code: string): Finding[] {
  return readFile(file, code).literals.flatMap(({ start, text }) =>
    text.split(/\s+/).filter(isArbitrary).map((token): Finding => ({ file, line: lineAt(code, start), rule: "arbitrary-value", text: token })));
}

const DOM_STYLE_WRITE = /\.\s*style\s*\.\s*[\w$]+\s*(?:\*\*|\?\?|\|\||&&|[-+*/%])?=(?![=>])/g;
const STATIC_VALUE = /^(?:[-+]?(?:\d[\w.]*|\.\d+)|"[^"]*"|'[^']*'|`(?:(?!\$\{)[^`])*`)$/;
const TYPE_CAST = /\s+(?:as|satisfies)\s+[\w$.<>[\]"'|&\s,]+$/;

/** The top-level entries of the object literal in `[start, end)`, brackets included. */
function objectEntries({ code, skeleton }: Source, start: number, end: number): { key: string; value?: string }[] {
  const entries: { key: string; value?: string }[] = [];
  let from = start + 1;
  let colon = -1;
  for (let k = from; k < end; k++) {
    if ("([{".includes(skeleton[k])) { k = closing(skeleton, k) - 1; continue; }
    if (skeleton[k] === ":" && colon < 0) colon = k;
    if (skeleton[k] !== "," && k !== end - 1) continue;
    const key = code.slice(from, colon < 0 ? k : colon).trim();
    if (key.startsWith("...")) entries.push({ key: "..." });
    else if (key) entries.push({ key: key.replace(/^\[?\s*(["'`])(.*)\1\s*\]?$/s, "$2"), value: colon < 0 ? undefined : code.slice(colon + 1, k).trim() });
    from = k + 1;
    colon = -1;
  }
  return entries;
}

export function findInlineStyles(file: string, code: string): InlineStyle[] {
  const source = readFile(file, code);
  const opaque = (offset: number): InlineStyle => ({ file, line: lineAt(code, offset), keys: [], staticKeys: [], opaque: true });
  const found: (InlineStyle & { at: number })[] = [];
  for (const attr of source.tags.flatMap((tag) => tag.attrs)) {
    if (attr.name !== "style" || !attr.value || code[attr.value.start] !== "{") continue;
    const expression = attr.value.start + 1;
    const start = expression + source.code.slice(expression).search(/\S/);
    const end = source.code[start] === "{" ? closing(source.skeleton, start) : -1;
    const after = source.code.slice(end, attr.value.end - 1).trimEnd();
    if (end < 0 || (after && after.replace(TYPE_CAST, "") !== "")) {
      found.push({ at: attr.start, ...opaque(attr.start) });
      continue;
    }
    const entries = objectEntries(source, start, end);
    const isStatic = ({ value }: { value?: string }) => value !== undefined && (STATIC_VALUE.test(value) || STATIC_VALUE.test(value.replace(TYPE_CAST, "")));
    found.push({ at: attr.start, file, line: lineAt(code, attr.start), keys: entries.map((e) => e.key), staticKeys: entries.filter(isStatic).map((e) => e.key), opaque: false });
  }
  for (const m of source.skeleton.matchAll(DOM_STYLE_WRITE)) found.push({ at: m.index, ...opaque(m.index) });
  return found
    .sort((a, b) => a.at - b.at)
    .map(({ file, line, keys, staticKeys, opaque }) => ({ file, line, keys, staticKeys, opaque }));
}

const CONTROLS = new Set(["button", "input", "select", "textarea"]);

export function findUnstyledControls(file: string, code: string): Finding[] {
  return readFile(file, code).tags
    .filter(({ name, attrs }) => CONTROLS.has(name) && !attrs.some((attr) => attr.name === "className" && attr.value))
    .map(({ name, start }): Finding => ({ file, line: lineAt(code, start), rule: "unstyled-control", text: `<${name}>` }));
}

// ---------------------------------------------------------------------------------------------------------------------
// Catalogues

/** Dotted paths of every leaf. A plural, `{ one, other }`, is one leaf. */
export function messageKeys(catalogue: object): Set<string> {
  const keys = new Set<string>();
  const walk = (node: object, path: string) => {
    for (const [name, value] of Object.entries(node)) {
      const key = path ? `${path}.${name}` : name;
      const plural = typeof value === "object" && value !== null && Object.keys(value).sort().join() === "one,other";
      if (typeof value === "object" && value !== null && !plural) walk(value, key);
      else keys.add(key);
    }
  };
  walk(catalogue, "");
  return keys;
}
