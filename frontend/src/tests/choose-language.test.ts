import type { Cookies } from '@sveltejs/kit';

import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';
import { vi } from 'vitest';

import { LANGUAGE_COOKIE_NAME } from '$lib/helper/language-cookie.server';

import { PUT } from '../routes/language/+server';

function createEvent(body: string) {
    const cookies = { set: vi.fn() } as unknown as Cookies;
    const request = new Request('https://example.com/language', { method: 'PUT', body });
    return { event: { cookies, request } as unknown as Parameters<typeof PUT>[0], cookies };
}

describe('PUT /language', () => {
    it('stores a UI language in the cookie', async () => {
        const { event, cookies } = createEvent(JSON.stringify({ language: 'de' }));

        const response = await PUT(event);

        expect(response.status).toBe(204);
        expect(cookies.set).toHaveBeenCalledExactlyOnceWith(
            LANGUAGE_COOKIE_NAME,
            'de',
            expect.anything()
        );
    });

    it.each(['{"language":"fr"}', '{"language":1}', '{}', 'null', 'not json', ''])(
        'rejects the body %j',
        async (body) => {
            const { event, cookies } = createEvent(body);

            await expect(PUT(event)).rejects.toMatchObject({ status: 400 });
            expect(cookies.set).not.toHaveBeenCalled();
        }
    );
});
