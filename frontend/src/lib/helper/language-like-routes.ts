/**
 * @brief The top-level routes whose names look like a language code, e.g. `faq`.
 * They win over a language: `/faq` is the route, not the start page in the language `faq`.
 */
export const LANGUAGE_LIKE_ROUTES: ReadonlySet<string> = new Set<string>();
