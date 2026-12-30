import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';

import { looksLikeLanguageCode } from '$lib/helper/language-code';

describe('looksLikeLanguageCode', () => {
    it.each(['de', 'deu', 'DE', 'De', 'de-AT', 'de-at', 'es-419', 'xx'])('accepts %j', (text) => {
        expect(looksLikeLanguageCode(text)).toBe(true);
    });

    it.each([
        '',
        'd',
        'imprint',
        'login',
        'en_AT',
        'en-',
        '-en',
        'en-A',
        'en-AUT',
        'en-41',
        'en-US-x',
        'e1',
        'dé',
        ' de',
        'de\n'
    ])('rejects %j', (text) => {
        expect(looksLikeLanguageCode(text)).toBe(false);
    });
});
