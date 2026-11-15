import { readFileSync } from 'node:fs';
import path from 'node:path';

import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';

import { locales } from '$paraglide/runtime';

const LANGUAGE_SELECT_FILE = path.resolve(
    import.meta.dirname,
    '../lib/elements/switch/LanguageSelect.svelte'
);

const SNIPPET_PATTERN = /\{#snippet (\w+)\([^)]*\)\}([\s\S]*?)\{\/snippet\}/g;
const CONDITION_CODE_PATTERN = /class:fi-\w+=\{\s*\w+\s*===\s*'([a-z]{2})'\s*\}/g;

/**
 * @brief Counts, for each `{#snippet ...}` in `LanguageSelect.svelte`, how often each country code
 * appears in a `class:fi-<anything>={... === '<code>'}` condition. The class name itself does not
 * matter here, only that the condition belongs to a `fi-` flag class.
 *
 * @returns for each snippet, how many times each found code appears
 */
function countConditionCodesBySnippet(): Record<string, Record<string, number>> {
    const source = readFileSync(LANGUAGE_SELECT_FILE, 'utf-8');
    const countsBySnippet: Record<string, Record<string, number>> = {};

    for (const [, name, body] of source.matchAll(SNIPPET_PATTERN)) {
        if (name === undefined || body === undefined) {
            continue;
        }

        const counts: Record<string, number> = {};
        for (const [, code] of body.matchAll(CONDITION_CODE_PATTERN)) {
            if (code !== undefined) {
                counts[code] = (counts[code] ?? 0) + 1;
            }
        }
        countsBySnippet[name] = counts;
    }

    return countsBySnippet;
}

/**
 * @brief Finds every snippet where a configured UI language's code does not appear exactly once.
 * @param countsBySnippet how many times each found code appears, per snippet
 * @returns one message per problem, e.g. `"flagIcon: 'gb' appears 0 times"`
 */
function findCodeCountProblems(countsBySnippet: Record<string, Record<string, number>>): string[] {
    const problems: string[] = [];
    for (const [name, counts] of Object.entries(countsBySnippet)) {
        for (const code of locales) {
            const count = counts[code] ?? 0;
            if (count !== 1) {
                problems.push(`${name}: '${code}' appears ${String(count)} times`);
            }
        }
    }
    return problems;
}

describe('LanguageSelect flag classes', () => {
    const countsBySnippet = countConditionCodesBySnippet();

    it('finds the icon snippets', () => {
        expect(Object.keys(countsBySnippet).length).toBeGreaterThan(0);
    });

    it('checks every configured UI language code exactly once, in every icon snippet', () => {
        const problems = findCodeCountProblems(countsBySnippet);

        expect(
            problems,
            `Wrong number of flag checks in LanguageSelect. Problems: ${problems.join(', ')}`
        ).toEqual([]);
    });
});
