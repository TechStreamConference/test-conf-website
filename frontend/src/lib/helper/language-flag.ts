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
