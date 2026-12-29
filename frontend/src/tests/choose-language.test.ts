import type { Cookies } from '@sveltejs/kit';

import { beforeEach } from 'vitest';
import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';
import { vi } from 'vitest';

import { LANGUAGE_COOKIE_NAME } from '$lib/helper/language-cookie.server';

const { setDisplayLanguage } = vi.hoisted(() => ({ setDisplayLanguage: vi.fn() }));

vi.mock('$bff/v1/users.server', () => ({ setDisplayLanguage }));

import { PUT } from '../routes/language/+server';

const SESSION_COOKIE_NAME = '__Host-session';

function createEvent(body: string, hasSession = false) {
    const cookies = {
        get: (name: string) => (hasSession && name === SESSION_COOKIE_NAME ? 'token' : undefined),
        set: vi.fn()
    } as unknown as Cookies;
    const request = new Request('https://example.com/language', { method: 'PUT', body });
    return { event: { cookies, request } as unknown as Parameters<typeof PUT>[0], cookies };
}

describe('PUT /language', () => {
    beforeEach(() => {
        setDisplayLanguage.mockReset();
    });

    it('stores a UI language only in the cookie without a session', async () => {
        const { event, cookies } = createEvent(JSON.stringify({ language: 'de' }));

        const response = await PUT(event);

        expect(response.status).toBe(204);
        expect(cookies.set).toHaveBeenCalledExactlyOnceWith(
            LANGUAGE_COOKIE_NAME,
            'de',
            expect.anything()
        );
        expect(setDisplayLanguage).not.toHaveBeenCalled();
    });

    it.each([
        { name: 'stores the language', result: { ok: true }, status: 204 },
        { name: 'says the session expired', result: { ok: false, status: 401 }, status: 204 },
        { name: 'rejects the CSRF token', result: { ok: false, status: 403 }, status: 403 },
        { name: 'fails', result: { ok: false, status: 500 }, status: 500 }
    ])(
        'returns $status with a session if the backend $name, and always sets the cookie',
        async ({ result, status }) => {
            setDisplayLanguage.mockResolvedValue(result);
            const { event, cookies } = createEvent(JSON.stringify({ language: 'de' }), true);

            const response = await PUT(event);

            expect(response.status).toBe(status);
            expect(setDisplayLanguage).toHaveBeenCalledExactlyOnceWith(event, { language: 'de' });
            expect(cookies.set).toHaveBeenCalledExactlyOnceWith(
                LANGUAGE_COOKIE_NAME,
                'de',
                expect.anything()
            );
        }
    );

    it.each(['{"language":"fr"}', '{"language":1}', '{}', 'null', 'not json', ''])(
        'rejects the body %j',
        async (body) => {
            const { event, cookies } = createEvent(body, true);

            await expect(PUT(event)).rejects.toMatchObject({ status: 400 });
            expect(cookies.set).not.toHaveBeenCalled();
            expect(setDisplayLanguage).not.toHaveBeenCalled();
        }
    );
});
