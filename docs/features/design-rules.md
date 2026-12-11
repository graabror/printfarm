# Design rules

The look follows Apple's design principles, adapted to a web app: "calm in the hall". What the app should look and feel like for the operators is in [direction.md](../direction.md). The reviews from 2026-11-24 and 2026-11-25 are in the Git history.

## The rules

- **The wall is the product.** Other pages are helpers to the wall and look just as calm.
- **Colour only for status.** Neutral surfaces; strong colour only for error and finished. One accent for actions, and "finished" is not the action colour.
- **Type:** only the system font, a fixed scale in rem that follows the browser's text size, tabular numbers in data, no all caps, monospace only for technical values.
- **Shape:** two radii (12 px for surfaces, 8 px for controls). Shadow only on layers above something (sheet, menu, message).
- **Motion** only in response to an action, and `prefers-reduced-motion` is respected.
- **One action per place:** one safe action on a tile, the rest in the panel; the safe choice is the default in dialogs; "Undo" instead of a warning where possible.
- **Light and dark** both look good; the theme choice is System, Light, Dark or Custom per device. Custom colours are worked out by `app/domain/palette.py`, which keeps them to the same contrast rules (see tiles-and-control.md, "Own colours").
- **Text:** short help texts, names people recognise, a next step on empty pages, the same text keys in all languages, and missing data shown as unknown.

## Enforced by tests

`tests/test_design.py` fails when a change breaks the rules: system font, monospace only for technical values, no all caps, tabular numbers, no emoji as icons, shared line icons, two radii, shadow only on layers, colours only as tokens with a dark variant, WCAG AA contrast in light and dark (AAA for muted text on the wall and with "more contrast"), 44 px touch targets, reduced motion, aligned language files, **always the 24-hour clock**, short help texts, a six-step type scale, a bottom tab bar on phones, a labelled panel dialog that moves focus, and the fit-to-screen wall showing everything at once.
