import { error } from '@sveltejs/kit';
import { z } from 'zod';

import { hasSessionCookie } from '$bff/content-language';
import { setDisplayLanguage } from '$bff/v1/users.server';

import { setLanguageCookie } from '$lib/helper/language-cookie.server';

import { locales } from '$paraglide/runtime';

import type { RequestHandler } from './$types';

const HTTP_UNAUTHORIZED = 401;

const CHOOSE_LANGUAGE_BODY = z.object({ language: z.enum(locales) });

/**
 * @brief Stores the UI language that the visitor explicitly chose: always in the cookie, and for a logged-in user
 * also in the backend. The response has the status of the backend if it could not store the language.
 * @throws HttpError with status 400 if the body does not contain a UI language.
 */
export const PUT: RequestHandler = async (event) => {
    const body: unknown = await event.request.json().catch(() => undefined);
    const result = CHOOSE_LANGUAGE_BODY.safeParse(body);
    if (!result.success) {
        error(400, 'The body does not contain a UI language.');
    }

    const { language } = result.data;
    setLanguageCookie(event.cookies, language);

    if (hasSessionCookie(event)) {
        const stored = await setDisplayLanguage(event, { language });
        // A 401 only means that the session has expired, so nobody is logged in and the cookie is enough.
        if (!stored.ok && stored.status !== HTTP_UNAUTHORIZED) {
            return new Response(null, { status: stored.status });
        }
    }
    return new Response(null, { status: 204 });
};
