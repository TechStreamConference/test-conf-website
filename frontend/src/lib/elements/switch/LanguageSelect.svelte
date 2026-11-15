<script lang="ts">
    import { goto } from '$app/navigation';
    import { page } from '$app/state';

    import type { SwitchItem } from '$lib/elements/switch/switch-item';
    import { i18n } from '$lib/helper/translate';
    import { normalizeLanguageTag } from '$lib/helper/translate';
    import { nativeLanguageName } from '$lib/helper/language-flag';
    import { withLanguagePrefix } from '$lib/helper/language-url';
    import Switch from '$lib/elements/switch/Switch.svelte';

    import { locales } from '$paraglide/runtime';
    import { m } from '$paraglide/messages';

    interface Props {
        languageTag: string;
    }
    const { languageTag }: Props = $props();

    // True if `languageTag` is a fallback.
    // We need this because a real choice of `en` looks the same as a fallback to `en`.
    const isLanguageFallback = $derived(page.data.isLanguageFallback ?? false);

    // No option is marked as selected for a fallback, since the visitor did not actually choose it.
    let selectedLanguageTag: string | undefined = $derived(
        isLanguageFallback ? undefined : languageTag
    );

    const items: SwitchItem<string>[] = locales.map((tag) => ({
        value: tag,
        label: nativeLanguageName(tag),
        icon: flagIcon
    }));

    /**
     * @brief Stores the chosen language in a cookie, then soft-navigates to its localized URL (e.g. `/de`):
     * the browser does not reload, but `load` functions run again so texts update to the new language.
     * @param tag the newly selected language tag.
     */
    async function selectLanguage(tag: string): Promise<void> {
        selectedLanguageTag = tag;

        await fetch('/language', {
            method: 'PUT',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ language: tag })
        });

        // There is no fixed SvelteKit route for a language-prefixed path to resolve against: a hook
        // strips the prefix again before the path reaches the router.
        // eslint-disable-next-line svelte/no-navigation-without-resolve
        await goto(withLanguagePrefix(page.url.pathname, tag) + page.url.search, {
            invalidateAll: true,
            noScroll: true
        });
    }
</script>

{#snippet flagIcon(tag: string)}
    {@const normalized = normalizeLanguageTag(tag)}
    <span
        class:fi={true}
        class:fi-de={normalized === 'de'}
        class:fi-gb={normalized === 'en'}
        aria-hidden="true"
    ></span>
{/snippet}
{#snippet triggerIcon()}
    {@const normalized = normalizeLanguageTag(selectedLanguageTag ?? languageTag)}
    <span
        class:fi={true}
        class:fi-de={normalized === 'de'}
        class:fi-gb={normalized === 'en'}
        class:trigger-flag={true}
        aria-hidden="true"
    ></span>
{/snippet}

<Switch
    {items}
    selected={selectedLanguageTag}
    onSelect={selectLanguage}
    {triggerIcon}
    aria-label={i18n(m.global_languageSelect_aria, languageTag)}
/>

<style>
    .trigger-flag {
        border-radius: var(--border-radius);
        font-size: 1.4rem;
    }
</style>
