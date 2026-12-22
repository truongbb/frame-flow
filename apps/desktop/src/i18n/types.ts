import type { vi } from "./vi";

export type Locale = "vi" | "en";

/** Interpolation values for `{name}` placeholders. */
export type Params = Record<string, string | number>;

type Widen<T> = T extends string ? string : { [K in keyof T]: Widen<T[K]> };

/** The deep string shape of the `vi` catalogue; `en` must satisfy it. Plural nodes stay `{ one: string; other: string }`. */
export type Messages = Widen<typeof vi>;

type IsPlural<T> = T extends { one: string; other: string } ? (Exclude<keyof T, "one" | "other"> extends never ? true : false) : false;

type StringPaths<T, P extends string = ""> = {
  [K in keyof T & string]: T[K] extends string ? `${P}${K}` : IsPlural<T[K]> extends true ? never : StringPaths<T[K], `${P}${K}.`>;
}[keyof T & string];

type PluralPaths<T, P extends string = ""> = {
  [K in keyof T & string]: T[K] extends string ? never : IsPlural<T[K]> extends true ? `${P}${K}` : PluralPaths<T[K], `${P}${K}.`>;
}[keyof T & string];

/** Dotted paths to string leaves (plural nodes excluded). */
export type MessageKey = StringPaths<Messages>;
/** Dotted paths to `{ one, other }` plural nodes. */
export type PluralKey = PluralPaths<Messages>;

export type T = ((key: MessageKey, params?: Params) => string) & {
  plural(key: PluralKey, count: number, params?: Params): string;
};
