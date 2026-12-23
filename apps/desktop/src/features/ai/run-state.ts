import { hasMessage, type T } from "@/i18n";

/** An AI run state's label; an unknown state is shown as received. */
export function runStateLabel(t: T, state: string): string {
  const key = `studio.ai.run.states.${state}`;
  return hasMessage(key) ? t(key) : state;
}
