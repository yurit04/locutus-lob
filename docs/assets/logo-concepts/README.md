# Logo concepts

Four variations on the current logo (`docs/assets/logo.webp`), drawn as SVG so they can be
refined exactly. Each SVG is self-contained (fonts subset and embedded).

![sheet](sheet.webp)

| File | Idea | Wordmark font |
|---|---|---|
| `logo-a-breathing-room.svg` | The current logo with a smaller emblem, lighter wordmark, padded name plate, more margin | Exo 2 Medium |
| `logo-b-ocular.svg` | Half-assimilated: plating, cables and circuit traces on the left of the ring; the mid price becomes an ocular implant with a laser across the spread | Orbitron SemiBold |
| `logo-c-queue.svg` | Every price level is a stack of resting orders; our order (cream) waits at the back of the best bid queue; segmented ring | Rajdhani SemiBold, caps |
| `logo-d-replay.svg` | Octagonal frame; faded earlier snapshots of the book behind the current one (replay); minimal type, no plate | Exo 2 Regular |

`generate.py FONT_DIR OUT_DIR` rebuilds them. It expects subset woff2 files of Exo 2, Orbitron,
Rajdhani (Medium, SemiBold) and Share Tech Mono (all SIL Open Font License, from
github.com/google/fonts).
