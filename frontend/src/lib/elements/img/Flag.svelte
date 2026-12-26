<script lang="ts">
    /**
     * @brief Shows one `flag-icons` flag. With `secondary`, it shows two flags instead, cut diagonally
     * into each other: `primary` fills the upper-left triangle, `secondary` the lower-right triangle.
     */
    interface Props {
        primary: string;
        secondary?: string | undefined;
        trigger?: boolean;
    }
    const { primary, secondary, trigger = false }: Props = $props();
</script>

{#snippet flagSpan(code: string)}
    <span
        class:fi={true}
        class:fi-de={code === 'de'}
        class:fi-gb={code === 'gb'}
        class:fi-us={code === 'us'}
    ></span>
{/snippet}

{#if secondary === undefined}
    <span
        class:fi={true}
        class:fi-de={primary === 'de'}
        class:fi-gb={primary === 'gb'}
        class:fi-us={primary === 'us'}
        class:trigger-flag={trigger}
        aria-hidden="true"
    ></span>
{:else}
    <span
        class:fi={true}
        class:flag-combined={true}
        class:trigger-flag={trigger}
        aria-hidden="true"
    >
        {@render flagSpan(primary)}
        {@render flagSpan(secondary)}
    </span>
{/if}

<style>
    .trigger-flag {
        border-radius: var(--border-radius);
        font-size: 1.4rem;
    }

    .flag-combined .fi {
        position: absolute;
        inset: 0;
        width: 100%;
        height: 100%;
    }

    .flag-combined span:first-child {
        clip-path: polygon(0 0, 100% 0, 0 100%);
    }

    .flag-combined span:last-child {
        clip-path: polygon(100% 0, 100% 100%, 0 100%);
    }
</style>
