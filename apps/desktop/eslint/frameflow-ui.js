// Local ESLint plugin for the FrameFlow UI.
//   no-jsx-literals      user-visible text in JSX must go through t()/translate()
//   no-arbitrary-values  no arbitrary Tailwind values (text-[13px], [mask-type:x])

const HAS_TEXT = /\p{L}/u;
const MESSAGE_KEY = /^[a-z][A-Za-z0-9]*(\.[A-Za-z0-9_]+)+$/;
const TEXT_ATTRIBUTES = new Set([
  "aria-label", "aria-description", "aria-placeholder", "aria-roledescription", "aria-valuetext",
  "title", "placeholder", "alt", "label", "description", "help", "error", "tooltip",
]);
const CLASS_CALLEES = new Set(["cn", "cva", "clsx"]);

const attributeName = (attr) =>
  attr.name.type === "JSXNamespacedName" ? `${attr.name.namespace.name}:${attr.name.name.name}` : attr.name.name;

const noJsxLiterals = {
  meta: {
    type: "problem",
    docs: { description: "Disallow user-visible string literals in JSX; use t() / translate()." },
    schema: [
      {
        type: "object",
        properties: { allow: { type: "array", items: { type: "string" } } },
        additionalProperties: false,
      },
    ],
    messages: { literal: 'User-visible text "{{text}}" in JSX: use t() with a message key.' },
  },
  create(context) {
    const allow = new Set(context.options[0]?.allow ?? ["FrameFlow"]);
    const hasText = (s) => HAS_TEXT.test(s) && !allow.has(s.trim());
    const report = (node, text) => context.report({ node, messageId: "literal", data: { text: text.trim() } });
    const isChild = (container) =>
      container.parent && (container.parent.type === "JSXElement" || container.parent.type === "JSXFragment");

    return {
      JSXText(node) {
        if (hasText(node.value)) report(node, node.value);
      },
      JSXExpressionContainer(node) {
        if (!isChild(node)) return;
        const e = node.expression;
        if (e.type === "Literal" && typeof e.value === "string" && hasText(e.value)) report(e, e.value);
        else if (e.type === "TemplateLiteral") {
          const quasi = e.quasis.find((q) => hasText(q.value.cooked ?? q.value.raw));
          if (quasi) report(e, quasi.value.cooked ?? quasi.value.raw);
        }
      },
      JSXAttribute(node) {
        if (!TEXT_ATTRIBUTES.has(attributeName(node)) || !node.value) return;
        const v = node.value.type === "JSXExpressionContainer" ? node.value.expression : node.value;
        if (v.type !== "Literal" || typeof v.value !== "string") return;
        if (hasText(v.value) && !MESSAGE_KEY.test(v.value)) report(v, v.value);
      },
    };
  },
};

// The utility part of a class token: the text after the last ":" at bracket
// depth 0 (so "data-[state=open]:bg-x" -> "bg-x", "[mask-type:x]" stays whole),
// without a leading/trailing "!".
function utilityOf(token) {
  let depth = 0;
  let start = 0;
  for (let i = 0; i < token.length; i++) {
    const ch = token[i];
    if (ch === "[" || ch === "(") depth++;
    else if ((ch === "]" || ch === ")") && depth > 0) depth--;
    else if (ch === ":" && depth === 0) start = i + 1;
  }
  return token.slice(start).replace(/^!/, "").replace(/!$/, "");
}

const noArbitraryValues = {
  meta: {
    type: "problem",
    docs: { description: "Disallow arbitrary Tailwind values; use theme tokens." },
    schema: [],
    messages: {
      arbitrary: 'Arbitrary Tailwind value "{{token}}": use a theme token or add one to src/styles/index.css',
    },
  },
  create(context) {
    const sourceCode = context.sourceCode;
    const inClassContext = (node) =>
      sourceCode.getAncestors(node).some(
        (a) =>
          (a.type === "JSXAttribute" && attributeName(a) === "className") ||
          (a.type === "CallExpression" && a.callee.type === "Identifier" && CLASS_CALLEES.has(a.callee.name)),
      );
    const check = (node, text) => {
      if (!inClassContext(node)) return;
      for (const token of text.split(/\s+/)) {
        if (token && /(^|-)\[/.test(utilityOf(token))) context.report({ node, messageId: "arbitrary", data: { token } });
      }
    };
    return {
      Literal(node) {
        if (typeof node.value !== "string") return;
        if (node.parent?.type === "Property" && node.parent.key === node && !node.parent.computed) return;
        check(node, node.value);
      },
      TemplateElement(node) {
        check(node, node.value.cooked ?? node.value.raw);
      },
    };
  },
};

export default {
  meta: { name: "frameflow-ui" },
  rules: { "no-jsx-literals": noJsxLiterals, "no-arbitrary-values": noArbitraryValues },
};
