import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';
import { vi } from 'vitest';

import { localizeHref } from '$lib/helper/language-url';
import { stripLanguagePrefix } from '$lib/helper/language-url';
import { withLanguagePrefix } from '$lib/helper/language-url';

vi.mock('$lib/helper/language-like-routes', () => ({ LANGUAGE_LIKE_ROUTES: new Set(['faq']) }));

describe('stripLanguagePrefix', () => {
    it.each([
        ['/de/imprint', 'de', '/imprint'],
        ['/de', 'de', '/'],
        ['/de/', 'de', '/'],
        ['/fr/imprint', 'fr', '/imprint'],
        ['/DE-at/imprint', 'de-at', '/imprint'],
        ['/de/faq', 'de', '/faq']
    ])('splits %s', (path, languageCode, pathname) => {
        expect(stripLanguagePrefix(path)).toEqual({ languageCode, pathname });
    });

    it.each(['/', '/imprint', '/imprint/de', '/faq', '/faq/de'])(
        'finds no language in %s',
        (path) => {
            expect(stripLanguagePrefix(path)).toEqual({ languageCode: undefined, pathname: path });
        }
    );
});

describe('withLanguagePrefix', () => {
    it('adds the language prefix to a path without one', () => {
        expect(withLanguagePrefix('/imprint', 'de')).toBe('/de/imprint');
        expect(withLanguagePrefix('/', 'de')).toBe('/de');
        expect(withLanguagePrefix('/faq', 'de')).toBe('/de/faq');
    });

    it('replaces an existing language prefix', () => {
        expect(withLanguagePrefix('/de/imprint', 'en')).toBe('/en/imprint');
        expect(withLanguagePrefix('/fr/imprint', 'de')).toBe('/de/imprint');
    });
});

describe('localizeHref', () => {
    it('adds the language prefix of the current path to an internal link', () => {
        expect(localizeHref('/events', '/de/imprint')).toBe('/de/events');
    });

    it('leaves an internal link unchanged if the current path has no language prefix', () => {
        expect(localizeHref('/events', '/imprint')).toBe('/events');
    });

    it.each(['https://example.com', '//example.com', 'mailto:mail@example.com', '#top'])(
        'leaves %s unchanged',
        (href) => {
            expect(localizeHref(href, '/de/imprint')).toBe(href);
        }
    );
});
