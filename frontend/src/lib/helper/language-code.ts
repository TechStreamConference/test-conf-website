// Two or three letters, optionally followed by a region of two letters or three digits.
const LANGUAGE_CODE_PATTERN = /^[a-z]{2,3}(?:-(?:[a-z]{2}|\d{3}))?$/i;

/**
 * @brief Checks whether a text has the form of a language code, not whether the language exists.
 * @param text the text to check, e.g. `de`, `de-AT` or `imprint`.
 * @returns true if the text looks like a language code.
 */
export function looksLikeLanguageCode(text: string): boolean {
    return LANGUAGE_CODE_PATTERN.test(text);
}
