import type { RequestEvent } from '@sveltejs/kit';
import { parseSetCookie } from 'set-cookie-parser';

import { env } from '$env/dynamic/private';

import { client } from '$gen/client.gen';

import { CSRF_HEADER_NAME } from '$lib/helper/csrf';

export { client };

/**
 * @brief Sets the base URL of the generated backend client from `BACKEND_ROOT_URI`.
 * @throws Error if `BACKEND_ROOT_URI` is not configured.
 */
function configureClient(): void {
    const backendUrl: string | undefined = env['BACKEND_ROOT_URI'];

    if (!backendUrl) {
        throw new Error('BACKEND_ROOT_URI is not configured');
    }

    client.setConfig({
        baseUrl: backendUrl
    });
}

/**
 * @brief A `fetch` bound to `event` for calls to the backend. Forwarding the browser's
 * cookies to the backend is already handled by SvelteKit's `event.fetch`; this
 * additionally replays the backend's `Set-Cookie` response headers onto the
 * real response, which does not happen automatically for a cross-service call.
 * It also forwards the incoming request's `Accept-Language` header, which
 * `event.fetch` omits for cross-origin requests, unless the call sets one itself.
 * The `Origin` and `X-CSRF-Token` headers always are those of the incoming request, so
 * that the backend can tell whether the website sent it. A call can't set them itself.
 * Without them, `Origin` is `null` and `X-CSRF-Token` is omitted.
 * @param event the request event whose `fetch` and cookies are used
 * @returns a `fetch` that forwards these request headers to the backend and the backend's
 * `Set-Cookie` headers to the response
 */
export function backendFetch(event: RequestEvent): typeof fetch {
    configureClient();

    return async (input, init) => {
        const headers = new Headers(
            init?.headers ?? (input instanceof Request ? input.headers : undefined)
        );
        const acceptLanguage: string | null = event.request.headers.get('accept-language');
        if (acceptLanguage !== null && !headers.has('accept-language')) {
            headers.set('accept-language', acceptLanguage);
        }
        // `event.fetch` replaces a missing `Origin` with the origin of the website, which would make a
        // request of unknown origin look trustworthy. `null` is how browsers write an unknown origin.
        headers.set('origin', event.request.headers.get('origin') ?? 'null');
        const csrfToken: string | null = event.request.headers.get(CSRF_HEADER_NAME);
        if (csrfToken === null) {
            headers.delete(CSRF_HEADER_NAME);
        } else {
            headers.set(CSRF_HEADER_NAME, csrfToken);
        }

        // `event.fetch` ignores `init` when it gets a `Request`, which is what the generated
        // client passes, so the headers go into a new `Request` instead.
        const request = new Request(input instanceof Request ? input : new URL(input, event.url), {
            ...init,
            headers
        });
        const response = await event.fetch(request);

        for (const { name, value, ...options } of parseSetCookie(response)) {
            // `sameSite` is untyped as a plain `string` by the parser; safe to assert
            // here because the backend is the only source and always sends `lax`.
            event.cookies.set(name, value, {
                path: options.path ?? '/',
                ...options,
                sameSite: options.sameSite as 'lax' | 'strict' | 'none' | undefined
            });
        }

        return response;
    };
}
