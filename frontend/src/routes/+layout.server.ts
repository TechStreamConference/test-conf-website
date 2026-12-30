import { getExplicitLanguage } from '$bff/content-language';
import { setLanguageHeaders } from '$bff/content-language';
import { getCurrentUser } from '$bff/v1/auth.server';
import { loadGlobals } from '$bff/v1/globals.server';
import { GenericBackendError } from '$bff/errors';

import { withDefaultLanguage } from '$lib/helper/language';
import { UserState } from '$lib/helper/menus';

import type { LayoutServerLoad } from './$types';

const HTTP_UNAUTHORIZED = 401;

export const load: LayoutServerLoad = async (event) => {
    const [globals, user] = await Promise.all([loadGlobals(event), getCurrentUser(event)]);

    // A 401 only means that nobody is logged in. Every other failure is a real backend error.
    if (!user.ok && user.status !== HTTP_UNAUTHORIZED) {
        throw new GenericBackendError('getCurrentUser', user);
    }

    setLanguageHeaders(event, user.ok || getExplicitLanguage(event) !== undefined);
    // The backend picks the language of the page. The globals exist in every UI language.
    // A page can replace it with `withLanguage`.
    const { languageTag, isLanguageFallback } = globals.languageDetails;
    return withDefaultLanguage(event, languageTag, {
        isLanguageFallback,
        userState: user.ok ? UserState.LoggedIn : UserState.LoggedOut,
        user: user.ok ? user.data : null,
        footerText: globals.footerText
    });
};
