import { readFileSync } from 'node:fs';
import path from 'node:path';

import { describe } from 'vitest';
import { expect } from 'vitest';
import { it } from 'vitest';

import { flagCodesForLanguage } from '$lib/helper/language-flag';

import { locales } from '$paraglide/runtime';

const FLAG_FILE = path.resolve(import.meta.dirname, '../lib/elements/img/Flag.svelte');

const CONDITION_CODE_PATTERN = /(?:primary|code) === '([a-z]{2})'/g;

/**
 * @brief The flag codes that the app actually needs, read from `flagCodesForLanguage` for every
 * configured UI language. This comes from production code, not from a list written in this test: the
 * test would otherwise only check itself, not the app.
 *
 * @returns the required flag codes
 */
function requiredFlagCodes(): string[] {
    const codes = new Set<string>();
    for (const locale of locales) {
        const { primary, secondary } = flagCodesForLanguage(locale);
        codes.add(primary);
        if (secondary !== undefined) {
            codes.add(secondary);
        }
    }
    return [...codes];
}

/**
 * @brief Counts how often each flag code appears in a `primary === '<code>'` or `code === '<code>'`
 * condition in `Flag.svelte`. `Flag` checks a flag code in two spots: once for a single flag, once in
 * `flagSpan` for a combined flag. A code needs a class in both spots to actually render everywhere.
 *
 * @returns how many times each found code appears
 */
function countConditionCodes(): Record<string, number> {
    const source = readFileSync(FLAG_FILE, 'utf-8');
    const counts: Record<string, number> = {};

    for (const [, code] of source.matchAll(CONDITION_CODE_PATTERN)) {
        if (code !== undefined) {
            counts[code] = (counts[code] ?? 0) + 1;
        }
    }

    return counts;
}

/**
 * @brief Finds every required flag code that does not appear exactly twice in `Flag.svelte`.
 * @param requiredCodes the flag codes that the app actually needs
 * @param counts how many times each found code appears
 * @returns one message per problem, e.g. `"'gb' appears 1 times"`
 */
function findCodeCountProblems(requiredCodes: string[], counts: Record<string, number>): string[] {
    const problems: string[] = [];
    for (const code of requiredCodes) {
        const count = counts[code] ?? 0;
        if (count !== 2) {
            problems.push(`'${code}' appears ${String(count)} times`);
        }
    }
    return problems;
}

describe('Flag classes', () => {
    it('checks every flag code the app needs, in both the single and the combined flag', () => {
        const problems = findCodeCountProblems(requiredFlagCodes(), countConditionCodes());

        expect(
            problems,
            `Wrong number of flag checks in Flag.svelte. Problems: ${problems.join(', ')}`
        ).toEqual([]);
    });
});
