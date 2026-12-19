<!-- diagram-design-profile
name: Agentic App Bootstrap
slug: bootstrap-origin-dark
source-url: none
created: 2026-12-18
updated: 2026-12-18
notes: Uses the same dark diagram palette as the public playbook.
-->
# Style Guide

Use this style for Bootstrap documentation diagrams. Put the dot grid over the canvas gradient. Use bright blue on the key step or route. Keep the box fills solid so the labels stay readable.

## Tokens

### Semantic roles

| Role | Purpose | Dark |
| --- | --- | --- |
| `paper` | Canvas middle | `#0b111d` |
| `paper-2` | Box fill | `#131d2b` |
| `ink` | Primary text | `#eff4fb` |
| `ink-strong` | Text on strong blue | `#0b111d` |
| `muted` | Connectors | `#8197b5` |
| `soft` | Secondary text | `#aebcd0` |
| `rule` | Dot grid | `#293b53` |
| `rule-solid` | Box outline | `#586d88` |
| `accent` | Key step and route | `#69b2ff` |
| `accent-tint` | Selected box fill | `#142a43` |
| `link` | External connection | `#69b2ff` |

Set the canvas gradient from `#152237` at the upper left through `#0b111d` to `#080d16` at the lower right. Use a 20 px grid with 0.75 px radius dots. Keep normal text at 4.5:1 contrast or higher. Keep essential connections and outlines at 3:1 or higher against their backgrounds.

## Typography

| Role | Family |
| --- | --- |
| Title | Archivo |
| Node name | Archivo |
| Sublabel | Archivo |
| Eyebrow | IBM Plex Mono |
| Arrow label | IBM Plex Mono |
| Callout | Archivo |

### Font source

Font source: web. Use Archivo for titles and names. Use IBM Plex Mono for commands and short technical labels. The export script draws label outlines so GitHub can display them without loading fonts. Edit text in the HTML source. [Font licenses](diagram-font-licenses.txt)
