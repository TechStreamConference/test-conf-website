import { readdirSync } from 'node:fs';
import path from 'node:path';

import { describe } from 'vitest';
import { expect } from 'vitest';
import { iso6393 } from 'iso-639-3';
import { it } from 'vitest';

import { LANGUAGE_LIKE_ROUTES } from '$lib/helper/language-like-routes';
import { looksLikeLanguageCode } from '$lib/helper/language-code';

const ROUTES_DIRECTORY = path.resolve(import.meta.dirname, '../routes');

const LANGUAGE_CODES: ReadonlySet<string | undefined> = new Set(
    iso6393.flatMap((language) => [language.iso6391, language.iso6393])
);

/**
 * @brief Finds the names of the top-level routes. The directory of a route group, such as `(group)`, is not
 * part of the URL, so the routes inside of it are top-level routes, too.
 * @param directory the directory to search.
 * @returns the names of the routes.
 */
function findTopLevelRoutes(directory: string): string[] {
    return readdirSync(directory, { withFileTypes: true })
        .filter((entry) => entry.isDirectory())
        .flatMap(({ name }) =>
            name.startsWith('(') ? findTopLevelRoutes(path.join(directory, name)) : [name]
        );
}

describe('top-level routes', () => {
    const routes = findTopLevelRoutes(ROUTES_DIRECTORY);

    it('are found', () => {
        expect(routes).toContain('login');
    });

    it('are listed in LANGUAGE_LIKE_ROUTES if they look like a language code', () => {
        expect([...LANGUAGE_LIKE_ROUTES].sort()).toEqual(
            routes.filter(looksLikeLanguageCode).sort()
        );
    });

    it('do not have the name of a real language, because they would hide it', () => {
        expect(routes.filter((route) => LANGUAGE_CODES.has(route.toLowerCase()))).toEqual([]);
    });
});
