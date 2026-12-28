# FTC CAD workspace

The model is the focus. The project switcher, camera reset, change review and measurements
each have a stable place. A split hexagonal collar is the app mark. A drawing of the
two-hole plate connects the first prompt to the kind of part a student can ask for.

## Colour and type

The system appearance selects the palette in `app/src/App.css`. Both themes use the same roles.

| Role | Dark | Light |
| --- | --- | --- |
| Shell | `#0b0e13` | `#dfe5ed` |
| Canvas | `#171c25` | `#edf1f6` |
| Perspective grid | `#607895` | `#8698b1` |
| Panel | `#14171e` | `#fafbfd` |
| Raised surface | `#1b1f28` | `#ffffff` |
| Input | `#10131a` | `#ffffff` |
| Text / secondary text | `#f0f3fa` / `#adb8c9` | `#182232` / `#465468` |
| Control edge | `#7c899d` | `#667386` |
| Accent / ink on accent | `#64e3c1` / `#092821` | `#006c59` / `#ffffff` |
| Selected row | `#173833` | `#d3f3eb` |
| Low balance / failure | `#ffbf69` / `#ff99a4` | `#844500` / `#ad293a` |

Mint identifies primary actions, selections and focus. Text and symbols carry the meaning.
Panel dividers use quieter strokes than inputs. The model keeps its authored colours.
The grid still fades with distance. Only the viewer background and grid colours changed.

Segoe UI Variable leads the system font stack. Body text is 13 px, secondary text 12,
panel and project headings 14–15, dialog headings 17 and the welcome heading 19.
Cascadia Mono and system monospace fallbacks set measurements, ranks, scores and codes.
Numbers use tabular spacing. Codes are 23 px with extra tracking.

Spacing starts at 4 px. Controls use 6–8 px gaps, panels have 10 px gutters and 14 px
inner padding, and dialogs use 20 px side insets. Corners are 7 px on buttons, 9–10 px
on grouped controls and 12 px on panels. Floating menus and sheets cast short shadows.

## Workspace

- The 54 px top bar holds identity, project and version, pending work, updates, server,
  Team, Settings and STEP export. The joined message yields space first. On narrow
  screens, concurrent notices stack and the version can sit below the project name.
- The upper left disclosure lists parts in the model on screen. Wide windows show
  dimensions alongside the names. In compact windows, tabbing to the open disclosure
  reveals all dimensions. Tab again to scroll the list with the arrow keys. Fit stays
  opposite the list. Mouse instructions sit flat against the grid until the first turn.
- The right panel takes 27% of the width, bounded at 280 and 430 px. The conversation
  scrolls above the composer. User prompts align right. Steps and helper reports fold
  into their own lines. The decision area groups changes, measured facts and actions.
- The model picker uses a speed segment, a ranked list and a plan breakdown. The usage
  summary stays visible during scrolling. Size, part and hole counts and current usage
  share the bottom line.

- In a robot project the parts library takes the assistant's place while it is open, so the 3D
  view shows each part as it comes and At stays usable. Search and vendor stay on top, only the
  list scrolls, and parts on their way have a fixed place at the foot, so no row moves under the
  pointer. While the library is closed, the same block stands under the 3D view. The list is one
  Tab stop; the arrow keys go through it and up into the search.

## People and dialogs

Team occupies the viewport while the surrounding workspace remains visible. Mentors see
a detail pane beside the roster from 1240 × 640 up. In smaller windows it sits below
the roster. Other members see names, positions and the approval explanation. A check,
a left rule and a tinted background identify the selected row.

Native modal dialogs are 440 px wide. The title and actions stay outside the scrolling
body. Position choices include the description in the click target. Settings groups
the current identity and device actions, with updates below. Removal confirmations
use the failure colour and keep the existing safe focus target.

## Small windows and input

At 911 × 480 the top bar is 44 px and the status line starts at 30 px. Gutters shrink
to 6 px. The drawing and Team share a 631 × 406 region with a single-line status bar.
The assistant keeps its heading and the message editor starts at one line. Long jobs,
people lists, validation messages and model choices scroll within their regions.

Keyboard focus gets a 2 px outline, inset at clipping boundaries. Arrow keys still move
through native radio groups and the Team list. Icon-only actions retain their names and
titles. Unavailable actions stay focusable with a reason and ignore activation.
Escape and focus return retain the existing dialog rules, including the required name
on first start. Reduced motion stops the progress sweep and brief step fades.
