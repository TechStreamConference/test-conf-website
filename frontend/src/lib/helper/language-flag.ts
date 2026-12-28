import type { Locale } from '$paraglide/runtime';

import { normalizeLanguageTag } from '$lib/helper/translate';

/**
 * @brief The native name of a language, e.g. `Deutsch` for `de`.
 * @param languageTag the language tag.
 * @returns the native name of the language, or the tag itself if it cannot be resolved.
 */
export function nativeLanguageName(languageTag: string): string {
    return (
        new Intl.DisplayNames([languageTag], { type: 'language' }).of(languageTag) ?? languageTag
    );
}

export type FlagCode = 'de' | 'gb' | 'us';

/**
 * @brief The flag of a UI language. With `secondary`, it is a combination of two flags.
 */
export interface FlagCodes {
    primary: FlagCode;
    secondary?: FlagCode;
}

// The flag for each UI language. TypeScript requires an entry for every language in `Locale`, so this
// cannot forget one. English has no single country or flag, so it combines two flags into one.
const LANGUAGE_FLAGS: Record<Locale, FlagCodes> = {
    de: { primary: 'de' },
    en: { primary: 'us', secondary: 'gb' }
};

/**
 * @brief The code(s) of the flag(s) to show for a UI language.
 * @param languageTag the language tag (e.g. from the backend).
 * @returns the flag code(s) for the language.
 */
export function flagCodesForLanguage(languageTag: string): FlagCodes {
    return LANGUAGE_FLAGS[normalizeLanguageTag(languageTag) as Locale];
}
