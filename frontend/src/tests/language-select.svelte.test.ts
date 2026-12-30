import { afterEach } from 'vitest';
import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';
import { vi } from 'vitest';
import { render } from 'vitest-browser-svelte';

const { goto, mockPage } = vi.hoisted(() => ({
    goto: vi.fn(),
    mockPage: {
        url: new URL('https://example.com/imprint'),
        data: {}
    }
}));

vi.mock('$app/navigation', () => ({ goto }));
vi.mock('$app/state', () => ({ page: mockPage }));

import LanguageSelect from '$lib/elements/switch/LanguageSelect.svelte';

async function chooseGerman(): Promise<Headers> {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    const screen = await render(LanguageSelect, { props: { languageTag: 'en' } });

    await screen.getByLabelText('Language selector').click();
    await screen.getByRole('button', { name: 'Deutsch' }).click();
    await vi.waitFor(() => {
        expect(goto).toHaveBeenCalledOnce();
    });

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith('/language', expect.anything());
    return new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
}

describe('LanguageSelect', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        goto.mockReset();
    });

    it('sends the CSRF token of a logged-in user', async () => {
        mockPage.data = { user: { csrfToken: 'token' } };

        expect((await chooseGerman()).get('x-csrf-token')).toBe('token');
    });

    it('sends no CSRF token if nobody is logged in', async () => {
        mockPage.data = { user: null };

        expect((await chooseGerman()).has('x-csrf-token')).toBe(false);
    });
});
