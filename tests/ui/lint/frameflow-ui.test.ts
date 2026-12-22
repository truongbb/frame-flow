// tests/ui/lint/frameflow-ui.test.ts
import { RuleTester } from "eslint";
import tseslint from "typescript-eslint";
import { describe, it } from "vitest";
import plugin from "../../../apps/desktop/eslint/frameflow-ui.js";

RuleTester.describe = describe; RuleTester.it = it; RuleTester.itOnly = it.only;
const tester = new RuleTester({ languageOptions: { parser: tseslint.parser, parserOptions: { ecmaFeatures: { jsx: true } } } });

tester.run("no-jsx-literals", plugin.rules["no-jsx-literals"], {
  valid: [
    "<p>{t('nav.projects')}</p>", "<span>/</span>", "<span> · </span>", "<b>FrameFlow</b>",
    "<IconButton label=\"common.save\" />", "<div className=\"flex gap-2\" />", "<a href=\"/x\" />",
  ],
  invalid: [
    { code: "<p>Projects</p>", errors: 1 },
    { code: "<p>Dự án</p>", errors: 1 },
    { code: "<p>{'Save'}</p>", errors: 1 },
    { code: "<p>{`Save ${n}`}</p>", errors: 1 },
    { code: "<button aria-label=\"Close\" />", errors: 1 },
    { code: "<input placeholder={\"Search\"} />", errors: 1 },
    { code: "<Field label=\"Name\" />", errors: 1 },
  ],
});

tester.run("no-arbitrary-values", plugin.rules["no-arbitrary-values"], {
  valid: [
    "<p className=\"text-base p-2 data-[state=open]:bg-surface [&_svg]:size-4\" />",
    "<p className=\"max-h-(--radix-select-content-available-height)\" />",
    "cn('group-has-[.x]:hidden', ok && 'h-8')", "cva('h-8', { variants: { size: { sm: 'h-7' } } })",
    "const label = 'text-[13px]'", // not a class context
  ],
  invalid: [
    { code: "<p className=\"text-[13.5px]\" />", errors: 1 },
    { code: "<p className={`p-[7px] ${x}`} />", errors: 1 },
    { code: "cn('hover:w-[calc(100%-2px)]')", errors: 1 },
    { code: "cva('h-8', { variants: { v: { a: 'top-[50%]' } } })", errors: 1 },
    { code: "<p className=\"[mask-type:luminance]\" />", errors: 1 },
  ],
});
