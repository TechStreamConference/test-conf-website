import type { RequestEvent } from '@sveltejs/kit';

import { getLanguageCookie } from '$lib/helper/language-cookie.server';
import { stripLanguagePrefix } from '$lib/helper/language-url';

// Mirrors `SESSION_COOKIE_NAME` in the backend's `session.py`.
const SESSION_COOKIE_NAME = '__Host-session';

/**
 * @brief Whether the browser sent a session cookie. The session can still be expired, only the backend knows.
 * @param event the request event
 * @returns true if there is a session cookie
 */
export function hasSessionCookie(event: RequestEvent): boolean {
    return event.cookies.get(SESSION_COOKIE_NAME) !== undefined;
}

/**
 * @brief Returns the language that the visitor explicitly asked for with this request.
 * The language in the URL (e.g. `de` for `/de/imprint`) always wins. Without one, it is the language in the
 * cookie, but only for a visitor who is not logged in: the backend stores the language of a logged-in user and
 * picks it by itself. The language in the URL is not necessarily a UI language.
 *
 * This reads `event.url`, so SvelteKit runs a `load` function that calls it again when the URL changes.
 *
 * @param event the request event
 * @returns the language, or undefined if the backend negotiates the language
 */
export function getExplicitLanguage(event: RequestEvent): string | undefined {
    const { languageCode } = stripLanguagePrefix(event.url.pathname);
    if (languageCode !== undefined) {
        return languageCode;
    }
    if (hasSessionCookie(event)) {
        return undefined;
    }
    return getLanguageCookie(event.cookies);
}

/**
 * @brief Builds the query for a backend call that returns content in one language.
 * If the visitor chose a language, the query asks the backend for exactly this language.
 * If not, the query is empty and the backend picks the language by itself.
 *
 * @see getExplicitLanguage
 *
 * @param event the request event
 * @returns a query with the `language` parameter, or an empty query
 */
export function getLanguageQuery(event: RequestEvent): { language?: string } {
    const language = getExplicitLanguage(event);
    return language === undefined ? {} : { language };
}

/**
 * @brief Adds the headers to the response of a page that shows content in one language.
 * The `Vary` header tells caches that the language depends on the `Accept-Language` header and on the cookies.
 * A cache then does not send a page that was made for one visitor to a visitor with a different request.
 *
 * @param event the request event of the page
 * @param isPrivate if true, the response also gets `Cache-Control: private`. Then only the browser of the visitor
 * may store the page. A shared cache, for example a proxy, must not store it.
 */
export function setLanguageHeaders(event: RequestEvent, isPrivate: boolean): void {
    event.setHeaders({
        vary: 'Accept-Language, Cookie',
        ...(isPrivate ? { 'cache-control': 'private' } : {})
    });
}
