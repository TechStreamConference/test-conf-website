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
            // True if `languageTag` is a fallback the backend picked on its own, not a language the
            // visitor actually chose. A page sets this via its own page data, so it does not have to be
            // threaded through every layout component; read it via `page.data`, like `languageTag` itself.
            isLanguageFallback?: boolean;
            headerMenu?: Menu;
            footerMenu?: Menu;
        }
        // interface PageState {}
        // interface Platform {}
    }
}

export {};
