import type { RequestEvent } from '@sveltejs/kit';
import type { Mock } from 'vitest';
import { beforeEach } from 'vitest';
import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';
import { vi } from 'vitest';

import { backendFetch } from '$bff/client';

vi.mock('$env/dynamic/private', () => ({
    env: { BACKEND_ROOT_URI: 'http://backend.test' }
}));

vi.mock('$gen/client.gen', () => ({
    client: { setConfig: vi.fn() }
}));

const BACKEND_URL = 'http://backend.test/v1/something';

interface FakeEvent {
    event: RequestEvent;
    fetchMock: Mock<typeof fetch>;
    setCookieMock: Mock;
}

function createEvent(
    incomingHeaders: Record<string, string>,
    backendResponse: Response = new Response(null)
): FakeEvent {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(backendResponse);
    const setCookieMock = vi.fn();
    const event = {
        request: new Request('http://frontend.test/', { headers: incomingHeaders }),
        fetch: fetchMock,
        cookies: { set: setCookieMock }
    } as unknown as RequestEvent;
    return { event, fetchMock, setCookieMock };
}

// Only the `Request` counts: `event.fetch` ignores `init` when it gets a `Request`.
function sentHeaders(fetchMock: Mock<typeof fetch>): Headers {
    const input = fetchMock.mock.calls[0]?.[0];
    expect(input).toBeInstanceOf(Request);
    return (input as Request).headers;
}

describe('backendFetch', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('should forward the incoming Accept-Language header to the backend', async () => {
        const { event, fetchMock } = createEvent({ 'accept-language': 'de-DE,de;q=0.9' });

        await backendFetch(event)(BACKEND_URL);

        expect(sentHeaders(fetchMock).get('accept-language')).toBe('de-DE,de;q=0.9');
    });

    it('should not set Accept-Language when the incoming request has none', async () => {
        const { event, fetchMock } = createEvent({});

        await backendFetch(event)(BACKEND_URL);

        expect(sentHeaders(fetchMock).has('accept-language')).toBe(false);
    });

    it('should keep an Accept-Language header set explicitly via init', async () => {
        const { event, fetchMock } = createEvent({ 'accept-language': 'de' });

        await backendFetch(event)(BACKEND_URL, { headers: { 'accept-language': 'fr' } });

        expect(sentHeaders(fetchMock).get('accept-language')).toBe('fr');
    });

    it('should keep an Accept-Language header set explicitly on a Request input', async () => {
        const { event, fetchMock } = createEvent({ 'accept-language': 'de' });
        const request = new Request(BACKEND_URL, { headers: { 'accept-language': 'fr' } });

        await backendFetch(event)(request);

        expect(sentHeaders(fetchMock).get('accept-language')).toBe('fr');
    });

    it('should preserve other headers from init and from a Request input', async () => {
        const first = createEvent({ 'accept-language': 'de' });
        await backendFetch(first.event)(BACKEND_URL, { headers: { authorization: 'Bearer a' } });
        expect(sentHeaders(first.fetchMock).get('authorization')).toBe('Bearer a');
        expect(sentHeaders(first.fetchMock).get('accept-language')).toBe('de');

        const second = createEvent({ 'accept-language': 'de' });
        const request = new Request(BACKEND_URL, { headers: { authorization: 'Bearer b' } });
        await backendFetch(second.event)(request);
        expect(sentHeaders(second.fetchMock).get('authorization')).toBe('Bearer b');
        expect(sentHeaders(second.fetchMock).get('accept-language')).toBe('de');
    });

    it('should forward the incoming Origin and X-CSRF-Token headers unchanged', async () => {
        const { event, fetchMock } = createEvent({
            origin: 'https://attacker.test',
            'x-csrf-token': 'token'
        });

        await backendFetch(event)(new Request(BACKEND_URL, { method: 'PUT' }));

        expect(sentHeaders(fetchMock).get('origin')).toBe('https://attacker.test');
        expect(sentHeaders(fetchMock).get('x-csrf-token')).toBe('token');
    });

    it('should not make up an Origin or a CSRF token that the incoming request lacks', async () => {
        const { event, fetchMock } = createEvent({});

        await backendFetch(event)(new Request(BACKEND_URL, { method: 'PUT' }));

        expect(sentHeaders(fetchMock).get('origin')).toBe('null');
        expect(sentHeaders(fetchMock).has('x-csrf-token')).toBe(false);
    });

    it('should not let a call replace the Origin of the incoming request', async () => {
        const { event, fetchMock } = createEvent({ origin: 'https://attacker.test' });

        await backendFetch(event)(BACKEND_URL, { headers: { origin: 'http://frontend.test' } });

        expect(sentHeaders(fetchMock).get('origin')).toBe('https://attacker.test');
    });

    it('should not let a call replace the CSRF token of the incoming request', async () => {
        const { event, fetchMock } = createEvent({ 'x-csrf-token': 'incoming-token' });

        await backendFetch(event)(BACKEND_URL, { headers: { 'x-csrf-token': 'other-token' } });

        expect(sentHeaders(fetchMock).get('x-csrf-token')).toBe('incoming-token');
    });

    it('should not let a call add a CSRF token that the incoming request lacks', async () => {
        const { event, fetchMock } = createEvent({});

        await backendFetch(event)(
            new Request(BACKEND_URL, { method: 'PUT', headers: { 'x-csrf-token': 'other-token' } })
        );

        expect(sentHeaders(fetchMock).has('x-csrf-token')).toBe(false);
    });

    it('should still replay the backend Set-Cookie headers onto the response', async () => {
        const backendResponse = new Response(null, {
            headers: { 'set-cookie': 'session=abc; Path=/; SameSite=lax' }
        });
        const { event, setCookieMock } = createEvent({}, backendResponse);

        await backendFetch(event)(BACKEND_URL);

        expect(setCookieMock).toHaveBeenCalledWith(
            'session',
            'abc',
            expect.objectContaining({ path: '/', sameSite: 'lax' })
        );
    });
});
