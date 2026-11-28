# Alpeak brand

Name **Alpeak** (domain alpeak.ai). Look: **Snowfield**, chosen 2026-11-27: snow white, granite
ink and a glacier-lake teal, with a granite + meltwater-teal dark theme. Calm and clean rather
than "hardcore gym".

## Colours

The app's tokens live at the top of `apps/web/src/styles.css`; everything else uses them.

| Role | Light | Dark |
|---|---|---|
| Background (snow / granite) | `#f4f7f9` | `#0f161b` |
| Card | `#ffffff` | `#172128` |
| Lines | `#dde5ec` | `#26333c` |
| Text | `#10202b` | `#e9f0f3` |
| Secondary text | `#566877` | `#93a3ae` |
| Accent (lake / meltwater) | `#0e5e74` | `#5cc4cf` |
| Accent text and links | `#0e6f84` | `#7dd3dc` |

## Type

Headings: **Bricolage Grotesque** (`@fontsource-variable/bricolage-grotesque`, bundled so it
works offline), via `--font-display`. Text: the phone's system face.

## Mark

A peak that is also an "A"; its crossbar is the snowline. White on lake teal. On a 100×100 box:

```svg
<path d="M22 72 L50 28 L78 72" fill="none" stroke="#fff" stroke-width="9"
      stroke-linejoin="round" stroke-linecap="round"/>
<path d="M35.5 55 L64.5 55" stroke="#fff" stroke-width="6.5" stroke-linecap="round"/>
```

`apps/web/public/icon.svg` is the rounded version (favicon). The PWA icons, the Android
launcher icons (adaptive background `#0E5E74` + white foreground inside the safe zone), the iOS
app icon and the splash screens (snow background, mark in the centre) were all rendered from it.
The wordmark is "alpeak" in lower case, Bricolage Grotesque Bold.
