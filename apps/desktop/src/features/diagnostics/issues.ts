import type { components } from "@/lib/api/schema";
type Issue = components["schemas"]["DiagnosticIssue"];
export function sortIssues(issues: Issue[]): Issue[] {
  const order = { error: 0, warning: 1, info: 2 };
  return [...issues].sort((a, b) => order[a.severity] - order[b.severity]);
}
