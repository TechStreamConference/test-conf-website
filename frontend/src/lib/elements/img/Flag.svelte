<script lang="ts">
    import flagDe from 'flag-icons/flags/4x3/de.svg';
    import flagGb from 'flag-icons/flags/4x3/gb.svg';
    import flagUs from 'flag-icons/flags/4x3/us.svg';

    import type { FlagCode } from '$lib/helper/language-flag';

    /**
     * @brief Shows one flag. With `secondary`, it shows two flags instead, cut diagonally into each
     * other: `primary` fills the upper-left triangle, `secondary` the lower-right triangle.
     */
    interface Props {
        primary: FlagCode;
        secondary?: FlagCode | undefined;
        trigger?: boolean;
    }
    const { primary, secondary, trigger = false }: Props = $props();

    // Each flag is imported on its own, because the stylesheet of `flag-icons` contains all flags.
    const FLAG_IMAGES: Record<FlagCode, string> = {
        de: flagDe,
        gb: flagGb,
        us: flagUs
    };
</script>

<span class:combined={secondary !== undefined} class:trigger>
    <img src={FLAG_IMAGES[primary]} alt="" />
    {#if secondary !== undefined}
        <img src={FLAG_IMAGES[secondary]} alt="" />
    {/if}
</span>

<style>
    span {
        display: inline-block;
        position: relative;

        width: calc(4em / 3);
        height: 1em;
    }
    .trigger {
        font-size: 1.4rem;
    }

    img {
        position: absolute;
        inset: 0;

        width: 100%;
        height: 100%;
    }
    .trigger:not(.combined) img {
        border-radius: var(--border-radius);
    }
    .combined img:first-child {
        clip-path: polygon(0 0, 100% 0, 0 100%);
    }
    .combined img:last-child {
        clip-path: polygon(100% 0, 100% 100%, 0 100%);
    }
</style>
