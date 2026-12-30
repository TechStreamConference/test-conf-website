import { LANGUAGE_LIKE_ROUTES } from '$lib/helper/language-like-routes';
import { looksLikeLanguageCode } from '$lib/helper/language-code';

export interface StrippedLanguagePrefix {
    languageCode: string | undefined;
    pathname: string;
}

/**
 * @brief Splits a path into its language prefix, if any, and the path without it.
 * A first segment that looks like a language code is a language prefix, unless it is the name of a route.
 *
 * @see LANGUAGE_LIKE_ROUTES
 *
 * @param pathname an absolute path, e.g. `/de/imprint` or `/imprint`.
 * @returns the lowercase language code (undefined if the path has none) and the absolute path without it.
 */
export function stripLanguagePrefix(pathname: string): StrippedLanguagePrefix {
    const [, firstSegment = '', ...remainingSegments] = pathname.split('/');
    if (!looksLikeLanguageCode(firstSegment) || LANGUAGE_LIKE_ROUTES.has(firstSegment)) {
        return { languageCode: undefined, pathname };
    }
    return {
        languageCode: firstSegment.toLowerCase(),
        pathname: `/${remainingSegments.join('/')}`
    };
}

/**
 * @brief Adds a language prefix to a path and replaces an existing one,
 * e.g. `/imprint` and `/de/imprint` both become `/en/imprint` for `en`.
 * @param pathname an absolute path with or without a language prefix.
 * @param languageTag the language to prefix the path with.
 * @returns the path with exactly one language prefix.
 */
export function withLanguagePrefix(pathname: string, languageTag: string): string {
    const { pathname: strippedPathname } = stripLanguagePrefix(pathname);
    return strippedPathname === '/' ? `/${languageTag}` : `/${languageTag}${strippedPathname}`;
}

/**
 * @brief Adds the language prefix of the current path to an internal link.
 * An external link stays unchanged, and so does every link if the current path has no language prefix.
 * @param href the target of the link. It is internal if it is an absolute path.
 * @param pathname the current path.
 * @returns the target of the link, with the language prefix of the current path if there is one.
 */
export function localizeHref(href: string, pathname: string): string {
    // A URL such as `//example.com` leads to another host.
    if (!href.startsWith('/') || href.startsWith('//')) {
        return href;
    }
    const { languageCode } = stripLanguagePrefix(pathname);
    return languageCode === undefined ? href : withLanguagePrefix(href, languageCode);
}
