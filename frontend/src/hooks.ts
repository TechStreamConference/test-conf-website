import type { Reroute } from '@sveltejs/kit';

import { stripLanguagePrefix } from '$lib/helper/language-url';

/**
 * @brief Routes a path with a language prefix (e.g. `/de/imprint`) like the path without it (`/imprint`).
 * The URL in the browser keeps the prefix.
 * @param url the requested URL.
 * @returns the path to route to.
 */
export const reroute: Reroute = ({ url }) => stripLanguagePrefix(url.pathname).pathname;
