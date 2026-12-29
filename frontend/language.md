# Language Handling

How the website decides which language a page has. For the rules about translation keys, see [style.md](style.md).

## Two Kinds of Languages

- **UI languages** are the languages of buttons, menus and labels. Their texts are in `messages/*.json`. Today, these are German and English. A visitor can only choose one of them.
- **Content languages** are the languages of texts from the backend, such as events. Content can also exist in languages that are not UI languages.

## Which Language Wins?

The first one that exists is used:

1. **The language in the URL**, such as `/de/imprint`. It is only used for this request and never stored.
2. **The language that the visitor chose** in the language switcher. For logged-in users, it comes from the backend. For everyone else, it comes from the `language` cookie.
3. **The languages of the browser** (the `Accept-Language` header). There can be several. The backend tries them in order.

If the content does not exist in the requested language, the backend returns English. If there is no English version either, it returns another language that exists.

Notes:

- **The backend makes the decision.** The frontend sends the language from the URL or the `language` cookie as the `language` query parameter. It also forwards the session cookie and the `Accept-Language` header. The page then uses the language that the backend returns.
- **A chosen language replaces the languages of the browser.** For example: the URL asks for French, but there is no French text. Then the visitor gets English, even if the browser prefers German.
- **While there is a session cookie, the `language` cookie is ignored.** The backend knows the choice of a logged-in user.

## Language in the URL

The language in the URL is optional: `/imprint` and `/de/imprint` show the same page. There is no `[lang]` directory in `routes`, because `reroute` in `src/hooks.ts` removes the language before SvelteKit looks for the route.

- **The frontend does not know which languages exist.** It only checks if the first part of the path looks like a language code, such as `de` or `de-AT`. So `/xyz` shows the start page in the fallback language, not a 404 page.
- **Internal links keep the language of the current URL.** `Link` and `InlineLink` do this automatically. If the current URL has no language, they don't add one.
- **A route name can look like a language code**, such as `faq`. Then add it to `LANGUAGE_LIKE_ROUTES`, so that it is used as a route. Never use the code of a real language as the name of a top-level route. A test checks both rules.

## Choosing a Language

The language switcher sends `PUT /language`. This sets the `language` cookie. For logged-in users, it also stores the choice in the backend. Then the page opens under the URL with the new language, without a full reload.

If the page shows a fallback language, no language is marked as selected in the switcher.

## Rules for New Code

- **Backend calls that return translated content:** pass `query: getLanguageQuery(event)`. Without it, the language in the URL and in the `language` cookie has no effect. A test checks this.
- **UI texts:** use `i18n(m.some_key, languageTag)`, never `m.some_key()`. A test checks this, too.

## Adding a UI Language

1. Add the language to `locales` in `project.inlang/settings.json`, and add its texts in `messages/<language>.json`.
2. Run `just frontend-build` and commit the changes in `src/paraglide`.
3. Add a flag in `language-flag.ts` and, if the flag is new, in `Flag.svelte`. TypeScript reports an error if one is missing.
4. In the backend, add the language to `SUPPORTED_DISPLAY_LANGUAGES` and to `supported_display_languages.snapshot`, and add translations to the seed data. Tests fail if one of these is missing, or if the frontend and the backend have different languages.

Never remove a UI language: users may have chosen it. A test checks this.
