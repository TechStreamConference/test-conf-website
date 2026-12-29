# CLAUDE.md — Frontend

Guide for how to work in this repo (Frontend of TestConf).

## Environment

- This is a Nix environment. `nix develop` (run from the repo root) sets up a shell in which work and tests can be carried out.
- Within that shell, only `just` commands are run (no direct `pnpm`, `npm`, etc.).
- The available `just` commands are documented in [`../justfile`](../justfile). Check there to see which command fits which task (e.g. frontend check, frontend test, type generation, Storybook, E2E tests).

## Rules

1. **Ask before every command.** No `nix develop`, `just ...`, or other shell command is run without prior confirmation.
2. **Changes to the environment** (dependencies, config files such as `package.json`, `tsconfig.json`, `eslint.config.js`, the Nix flake, `justfile`, etc.) are only made after explicit confirmation.
3. **No git commits.** Committing is done by the user.
4. **Only implement changes that were discussed.** No scope creep, no extra refactoring or cleanup without agreement.
5. **Ask when unsure**, instead of guessing.
6. **EOF.** All files end with an empty line (a trailing `\n`).
7. **Accessibility** is extremely important. Check all (your) implementations against it.
8. **English** is used everywhere — in code as well as in comments and any other files. Use plain and simple American English targetting non-native speakers and do not assume too much existing knowledge, so everyone can easily unterstand it.
9. **`nocommit` markers.** When you add code that only exists for testing/debugging and must not be committed — or whenever you are unsure whether a change should stay as it is — put a `nocommit CLAUDE` marker in a comment (using the correct comment syntax for that file) right next to it. This keeps test-only code from sneaking into production. The `CLAUDE` suffix marks it as added by you, not by the user.
10. **style.md** defines the codestyle we're using in the project. Read it at the start of every session and apply it to your newly written code.
11. **No tabs.** Indentation always uses 4 space characters, never the tab character.
12. **One configurable story per component.** A component gets a single Storybook story. Make that story configurable (`args` and `argTypes` with controls, e.g. a select for the language or a radio for an enum) instead of writing one story per variant. Everything that can be changed through the props should be adjustable in the story.
13. **Alias imports inside `src`.** Everything is imported absolutely via an alias (e.g. `$lib/...`) whenever possible, not via a relative path (`./...`, `../...`). The only exception: inside the stories, the Svelte files that belong to the story itself (e.g. `./fixtures/LinkStory.svelte`) may be imported relatively. Follow the import order in `style.md`.
14. **Documentation.** A doc comment only explains the code it is attached to — not why it is called, which feature it belongs to, other global/background context or any context on information about how the decisions were made.

## Completion Workflow

Below is the frontend tests defined. Run them in exact that order, only after confirmation (see rule 1).
This tests do not need to be executed every time. Only bevore the user wants to commit.
Offer the execute them, when you think a big part is done. Do not decide that youreself.

Start by running `just frontend-suite` to run all commands at once.
Call the check commands on its own only when something failes to not run all commands again.

```bash
just frontend-fix
just frontend-check
just frontend-test
```
