import { afterEach } from 'vitest';
import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';
import { vi } from 'vitest';

import { decide_regional_settings_change } from '$lib/helper/regional_settings';
import { init_regional_settings } from '$lib/helper/regional_settings';
import { toReportableLocale } from '$lib/helper/regional_settings';

const RESOLVED_LOCALE = Intl.DateTimeFormat().resolvedOptions().locale;

describe('toReportableLocale', () => {
    it('canonicalizes a well-formed language', () => {
        expect(toReportableLocale('en-us')).toBe('en-US');
        expect(toReportableLocale('DE-de')).toBe('de-DE');
        expect(toReportableLocale('zh-hant-tw')).toBe('zh-Hant-TW');
    });

    it('keeps a well-formed language the browser has no data for', () => {
        expect(toReportableLocale('abc-123')).toBe('abc-123');
    });

    it('falls back to the resolved locale for a malformed language', () => {
        expect(toReportableLocale('en_US')).toBe(RESOLVED_LOCALE);
        expect(toReportableLocale('')).toBe(RESOLVED_LOCALE);
        expect(toReportableLocale('x')).toBe(RESOLVED_LOCALE);
    });

    it('keeps a canonical language of exactly 64 characters', () => {
        const language = 'en-x-' + 'abcdefg-'.repeat(7) + 'abc';
        expect(language).toHaveLength(64);
        expect(toReportableLocale(language)).toBe(language);
    });

    it('falls back to the resolved locale for a canonical language longer than 64 characters', () => {
        const language = 'en-x-' + 'abcdefg-'.repeat(7) + 'abcd';
        expect(language).toHaveLength(65);
        expect(toReportableLocale(language)).toBe(RESOLVED_LOCALE);
    });
});

describe('requests that change regional settings', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it('sends the CSRF token of the current user with the report', async () => {
        const fetchMock = vi
            .fn<typeof fetch>()
            .mockImplementation((_, init) =>
                Promise.resolve(
                    init?.method === 'PUT'
                        ? new Response(null, { status: 204 })
                        : Response.json({ csrfToken: 'token' })
                )
            );
        vi.stubGlobal('fetch', fetchMock);

        await init_regional_settings();

        const report = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT');
        expect(new Headers(report?.[1]?.headers).get('x-csrf-token')).toBe('token');
    });

    it('sends the given CSRF token with a decision', async () => {
        const fetchMock = vi
            .fn<typeof fetch>()
            .mockResolvedValue(new Response(null, { status: 204 }));
        vi.stubGlobal('fetch', fetchMock);

        await decide_regional_settings_change('id', { timezone: 'accept' }, 'token');

        expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('x-csrf-token')).toBe(
            'token'
        );
    });
});
