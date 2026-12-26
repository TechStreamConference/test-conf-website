import { error } from '@sveltejs/kit';
import { z } from 'zod';

import { locales } from '$paraglide/runtime';

import { setLanguageCookie } from '$lib/helper/language-cookie.server';

import type { RequestHandler } from './$types';

const CHOOSE_LANGUAGE_BODY = z.object({ language: z.enum(locales) });

/**
 * @brief Stores the UI language that the visitor explicitly chose.
 * @throws HttpError with status 400 if the body does not contain a UI language.
 */
export const PUT: RequestHandler = async (event) => {
    const body: unknown = await event.request.json().catch(() => undefined);
    const result = CHOOSE_LANGUAGE_BODY.safeParse(body);
    if (!result.success) {
        error(400, 'The body does not contain a UI language.');
    }

    setLanguageCookie(event.cookies, result.data.language);
    return new Response(null, { status: 204 });
};
