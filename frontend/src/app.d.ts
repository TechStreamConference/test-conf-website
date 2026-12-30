import type { MeResponseV1 } from '$gen/types.gen';

import type { LanguageTag } from '$lib/helper/language';
import type { Menu } from '$lib/helper/menus';

// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
declare global {
    namespace App {
        // interface Error {}
        interface Locals {
            languageTag?: string;
        }
        interface PageData {
            languageTag?: LanguageTag;
            // Whether `languageTag` is a fallback, because the requested language is not available.
            isLanguageFallback?: boolean;
            // `null` if nobody is logged in.
            user?: MeResponseV1 | null;
            headerMenu?: Menu;
            footerMenu?: Menu;
        }
        // interface PageState {}
        // interface Platform {}
    }
}

export {};
