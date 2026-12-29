<script lang="ts">
    import { goto } from '$app/navigation';
    import { page } from '$app/state';

    import type { SwitchItem } from '$lib/elements/switch/switch-item';
    import { CSRF_HEADER_NAME } from '$lib/helper/csrf';
    import { i18n } from '$lib/helper/translate';
    import { flagCodesForLanguage } from '$lib/helper/language-flag';
    import { nativeLanguageName } from '$lib/helper/language-flag';
    import { withLanguagePrefix } from '$lib/helper/language-url';
    import Flag from '$lib/elements/img/Flag.svelte';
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
     * @brief Stores the chosen language and navigates to the URL of the current page in this language.
     * The browser does not reload, but the `load` functions run again, so that the texts change.
     * @param tag the newly selected language tag.
     */
    async function selectLanguage(tag: string): Promise<void> {
        selectedLanguageTag = tag;

        const headers = new Headers({ 'Content-Type': 'application/json' });
        // The backend needs the token to store the language of a logged-in user.
        const csrfToken = page.data.user?.csrfToken;
        if (csrfToken !== undefined) {
            headers.set(CSRF_HEADER_NAME, csrfToken);
        }

        await fetch('/language', {
            method: 'PUT',
            credentials: 'same-origin',
            headers,
            body: JSON.stringify({ language: tag })
        });

        // `resolve` only knows the paths of routes, which have no language prefix.
        // eslint-disable-next-line svelte/no-navigation-without-resolve
        await goto(withLanguagePrefix(page.url.pathname, tag) + page.url.search + page.url.hash, {
            invalidateAll: true,
            noScroll: true
        });
    }
</script>

{#snippet flagIcon(tag: string)}
    {@const flag = flagCodesForLanguage(tag)}
    <Flag primary={flag.primary} secondary={flag.secondary} />
{/snippet}
{#snippet triggerIcon()}
    {@const flag = flagCodesForLanguage(selectedLanguageTag ?? languageTag)}
    <Flag primary={flag.primary} secondary={flag.secondary} trigger={true} />
{/snippet}

<Switch
    {items}
    selected={selectedLanguageTag}
    onSelect={selectLanguage}
    {triggerIcon}
    aria-label={i18n(m.global_languageSelect_aria, languageTag)}
/>
