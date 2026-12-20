# TV Commander Design Language

> One web page, served from a PC on the home network, that is the remote for every TV in the house.
> Used by one household: the owner on a desktop browser, everyone on their phones.

Source: extracted from `tvcommander/web/` (index.html, app.css, app.js, admin.js) on 2026-12-19, from the
authored CSS and the rendered page at desktop (1440 px) and phone (390 px) widths. The `Used` columns
count references in the stylesheet at extraction time. The page is plain HTML, CSS and JavaScript with
no build step, so every token here is a CSS custom property in `app.css`.

## 1. Visual Theme

**Theme statement:** calm, dark, instrument.

**Character:** It should feel like a good universal remote sitting on a dark coffee table: quiet
surfaces, one blue accent, and controls that are obviously buttons. State (on, standby, off) is the
only thing allowed to be colourful. Nothing decorative competes with the D-pad.

**References:** the Roku and Google TV phone remotes (big D-pad, thumb-first), Home Assistant
dashboards (state at a glance), GitHub's dark theme (tonal surfaces, a lighter accent for text and a
deeper one for filled buttons), a physical TV remote (grouping: navigate, then volume, then playback).

**Design read:** home-network utility · one household, phone first · calm instrument · system-UI dark.

---

## 2. Color Palette

Dark only (`color-scheme: dark`). Depth comes from four surface tones, not from shadows.

### Neutral scale (surfaces and text)
| Token | Value | Usage | Used |
|-------|-------|-------|------|
| `--bg` | #0b0e14 | Page background; the inside of inputs, logs and code blocks | 4 |
| `--panel` | #121722 | Sidebar, panels, modal | 5 |
| `--panel-2` | #192132 | Resting controls: buttons, keys, tiles, cards inside a panel | 17 |
| `--panel-3` | #212b40 | Hover, selected tab, slider track, OK button | 14 |
| `--line` | #263046 | Borders and dividers of panels, cards, buttons and keys | 30 |
| `--line-field` | #5d6a85 | The edge of a field you type or choose in (3:1 or better on every surface) | new |
| `--muted` | #8b97ad | Secondary text, labels, captions (5.5:1 or better on every surface) | 32 |
| `--text` | #e8ecf3 | Primary text and icons (12:1 or better) | 7 |
| `--lift` | rgba(255,255,255,.06) | A faint highlight on a raised surface | new |
| `--scrim` | rgba(4,6,10,.7) | The dimmed page behind a dialog | new |

### Brand scale
| Token | Value | Usage | Used |
|-------|-------|-------|------|
| `--accent` | #4f8cff | Accent text, icons, focus ring, selected outlines, slider fill | 21 |
| `--accent-fill` | #2b66d9 | Background of filled primary buttons (white text reads 5.2:1) | new |
| `--accent-fill-hover` | #326fe3 | Hover of filled primary buttons (white text reads 4.65:1) | new |
| `--accent-ink` | #ffffff | Text on `--accent-fill` | 1 |
| `--accent-soft` | rgba(79,140,255,.16) | Selected row, pressed key, banner background | 10 |
| `--accent-line` | rgba(79,140,255,.45) | Border of a selected or tinted accent surface | new |

### Semantic colors
| Role | Token | Value | Usage | Used |
|------|-------|-------|-------|------|
| Success / on | `--on` | #2fd39a | TV is on, connection ready, success toast edge | 5 |
| Warning / standby | `--standby` | #ffb547 | Standby, not paired yet, medium findings | 6 |
| Error / danger | `--danger` | #ff5d5d | Failed commands, destructive buttons, high findings, muted indicator | 10 |
| Neutral / off | `--off` | #6b778c | TV is off or unreachable (dots only, never text) | 1 |
| Info | `--accent` | #4f8cff | "New" markers, tips | — |

Each state colour has a `-soft` token (the colour at 15 % opacity, for tinted backgrounds) and, except
`--off`, a `-line` token (45 %, for tinted borders): `--on-soft`, `--on-line`, `--standby-soft`,
`--standby-line`, `--off-soft`, `--danger-soft`, `--danger-line`.

The four coloured remote keys copy a physical remote and are used nowhere else: `--key-red` #e5484d,
`--key-green` #30a46c, `--key-yellow` #f5d90a, `--key-blue` #3e63dd.

---

## 3. Typography

**Font families:**
- Everything: `"Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, Roboto, sans-serif`
- Mono (addresses, codes, logs): `ui-monospace, "Cascadia Mono", Consolas, monospace`

System fonts only: the page must load instantly from a PC on the LAN and work offline.

**Type scale** (base 14 px, line height 1.45):
| Token | Size | Weight | Line height | Usage |
|-------|------|--------|-------------|-------|
| `--fs-micro` | 11px | 600 | 1.2 | Key captions, uppercase labels (VOL, CH, table headers) |
| `--fs-small` | 12px | 400 / 600 | 1.4 | Captions, help text, status lines, chips, badges |
| `--fs-dense` | 13px | 400 | 1.45 | Tables, fact lists, log lines |
| `--fs-base` | 14px | 400 / 600 | 1.45 | Body, buttons, inputs, tabs |
| `--fs-subhead` | 15px | 700 | 1.3 | Section titles inside a panel, number keys |
| `--fs-title` | 18px | 700 | 1.3 | Brand, modal title |
| `--fs-display` | 24px | 700 | 1.2 | Page heading (the TV's name); 20px on phones |

**Weights:** 400 body, 600 controls and labels, 700 headings. Nothing in between: the fallback fonts
on phones only have a few weights and round the rest unpredictably.

Text inputs are 16 px on touch screens (`--fs-touch-input`) so iOS does not zoom the page when one is focused.

---

## 4. Components

| Component | Purpose | Key variants |
|-----------|---------|-------------|
| Button `.btn` | Actions in panels, dialogs, toolbars | default, `.primary`, `.danger`, `.ghost`, `.icon`, `.small-btn` |
| Link button `.link` | Low-weight inline action | — |
| Input `.input` | Text, textarea, select | `.mono`, `.code-input` (pairing codes) |
| Key `.key` | A remote button: icon over a small caption | default, `.slim`, `.big`, `.num`, `.color`, `.wide`; pressed, disabled |
| D-pad `.dpad` | Up, down, left, right around OK | hold a direction to repeat |
| Rocker `.rocker` | Volume and channel up / down pair | hold to repeat |
| Slider `input[type=range]` | Exact volume; numeric TV settings | disabled |
| Key row `.remote-row` | A row of keys on the remote and on All TVs | four across; `.two`, `.three`, `.media` (five) |
| Power switch `.power-switch` | Explicit Off and On for one TV (Rest and On for a console) | current state highlighted; waiting |
| TV row `.tv-row` | One TV in the list: status dot, name, what's on. Also the All TVs row | current; chip form on phones |
| Status dot `.dot` | Power state | `.on`, `.standby`, off |
| All TVs row `.group-row` | One TV on the All TVs page: tick box `.tick`, name and state `.row-open` (opens the TV), power switch | with a `.problem` line when a command failed there |
| Block `.block` | A titled group of controls inside a section | `.card` when it stands on the page background |
| Chip `.chip` | Small labelled fact | `.ok`, `.err` |
| Banner `.banner` | Something needs doing before the TV works (pairing), connection lost | with action button |
| Tabs `.tabs` | Sections of one TV (`.tv-tabs`), sections of the admin panel | top strip that wraps; icon over label on tablets; bottom bar on phones |
| Segmented picker `.tool-pick` | Choose one of several small options | — |
| App tile `.app-tile` | Open an app | `.current` |
| Input button `.input-btn` | Switch to an HDMI input | `.current` |
| Setting `.setting` | One TV setting | choice (select), range (slider), action (button) |
| Fact list `dl.facts` | Label and value pairs | — |
| Connection row `.conn` | One way of talking to a TV, with Pair / Unpair | ready, not paired, offline |
| Tip `.tip` | Setup advice | — |
| Placeholder `.placeholder` | Loading, empty and error states of a list | with retry button |
| Modal `.modal` | Confirmations, add a TV, pairing steps | wait, code entry, confirm |
| Toast `.toast` | Result of an action | `.ok`, `.err` |
| Admin card `.a-card` | A block of facts or a tool result | — |
| Stat `.stat` | One number with a caption | — |
| Severity badge `.sev` | Finding level | `.high`, `.medium`, `.ok`, `.new` |
| Table `.a-table` | Network devices, connections, ports | inside `.table-wrap` for horizontal scroll |
| Progress `.bar` | Network scan progress | — |
| Output `pre.out`, `.log-lines` | Raw text from tools and the log | — |
| Screen frame `.screen-frame` | A picture of what the TV shows | with message overlay |
| What's on `.whats-on` | Stands in for the screen frame on a TV that cannot send a picture: what is playing, over its artwork | `.plain` (no artwork: a short banner), `.off` |
| Status chip `.wo-chip` | One live value with its name above it (power, input, volume, each connection) | |
| Status groups `.wo-groups` | Everything the TV reports, read-only, as `.facts` lists under `.section-title` headings | |
| Poster `.poster` | One Plex title: 2:3 picture, title, one line under it | progress bar `.poster-bar` (part-watched), watched tick `.poster-seen`; a season card is named by the season |
| Poster grid `.poster-grid` | Plex titles, auto-fill min 112 px (96 px on phones) | |
| Episode row `.ep-row` | One episode of a season: 16:9 still, name, length and how far in, summary | summary hidden on phones |
| Plex bar `.plex-bar` | The library picker (`.tool-pick`: Home and each library with its count) beside the search field | search takes its own line on phones |
| Plex filters `.plex-filters` | Above a library: Sort by, a Filters button (with how many are on) that opens genre, age rating, decade, picture and Unwatched, and Clear filters | open on wide screens and closed on phones at first, then as left; kept per library in the browser |
| Plex sign-in `.plex-link` | The plex.tv/link code, big and spaced, while the hub waits for it | |

The Plex section browses with a breadcrumb (`.plex-crumb`: library / show / season) rather than a
second level of tabs, and picking a movie or an episode opens the one play dialog (picture, summary,
Resume and Play from the start). It shows only on TVs with the `play_video` cap (Google Cast).

Patterns built from these: the TV list, the TV header (name, state, what's on, power), the remote,
the tabbed panel (Remote, Apps, Plex, Announce, Screen, Settings), the pairing flow (banner, then dialog
steps), the All TVs page, the one Add a TV dialog (find TVs, or add one by its IP address), the admin panel.

---

## 5. Layout

**Grid:** app shell of a 300 px sidebar and a fluid main column (max content width 1240 px). A TV's
page is a 340 px remote column beside a fluid tabbed panel. Lists inside panels use auto-fill grids
(app tiles min 104 px, inputs min 170 px, settings min 220 px, admin cards min 320 px).

**Spacing base unit:** 4 px.

| Token | Value | Typical use |
|-------|-------|-------------|
| `--sp-1` | 4px | Icon to caption, tight stacks |
| `--sp-2` | 8px | Gaps between controls in a row, key grid gaps |
| `--sp-3` | 12px | Padding inside controls and rows |
| `--sp-4` | 16px | Padding inside panels, gaps between groups |
| `--sp-5` | 20px | Gap between the remote and the panel |
| `--sp-6` | 24px | Page padding on desktop |
| `--sp-10` | 40px | Space under the last block of a page |

**Breakpoints:**
| Name | Width | Notes |
|------|-------|-------|
| Desktop | 1141 px and up | Sidebar, remote column and panel side by side |
| Tablet | 761–1140 px | Sidebar stays; the remote becomes the first tab of the panel |
| Phone | 760 px and down | Sidebar becomes one strip that scrolls sideways: the TVs, then Add a TV and Admin panel. Tabs become a fixed bottom bar |

The 1140 px edge is written twice and must match: `@media (max-width: 1140px)` in `app.css` and `narrow` in `app.js`.

**Sizes:**
| Token | Value | Usage |
|-------|-------|-------|
| `--control` | 40px | Height of buttons, fields and tabs |
| `--control-sm` | 36px | Height of the pills: the power switch, the admin tool picker |
| `--control-xs` | 32px | Height of small buttons in a table, and of the colour keys |
| `--tap` | 44px | The smallest thing a thumb has to hit |
| `--side` | 300px | Sidebar width |
| `--remote` | 340px | Remote column width |
| `--page` | 1240px | Widest the content gets |
| `--tabbar` | 60px | Height of the phone's bottom tab bar |

**Density mode:** compact with a mouse. On a touch screen (`pointer: coarse`) the three `--control`
sizes all become `--tap`, so every control is at least 44 px tall. Give a new control its height from
one of those tokens and it follows this rule without being listed anywhere.

**Radius scale:**
| Token | Value | Usage |
|-------|-------|-------|
| `--r-xs` | 6px | Checkbox, port tag, colour keys |
| `--r-sm` | 10px | Buttons, inputs, tabs, toasts |
| `--r-md` | 14px | Panels, cards, keys, tiles, list rows, modal |
| `--r-lg` | 24px | The remote body |
| `--r-full` | 999px | Pills, chips, rockers, round buttons |

---

## 6. Depth

**Elevation scale:**
| Token | Value | Usage |
|-------|-------|-------|
| none | — | Everything in the page flow; depth is the surface tone (`--bg` < `--panel` < `--panel-2` < `--panel-3`) |
| `--shadow` | 0 10px 30px rgba(0,0,0,.35) | Things that float: the remote body, modal, toasts |
| `--well` | inset 0 2px 10px rgba(0,0,0,.35) | The D-pad well only |

**Layering order (z-index):**
- Page content: 0
- Phone bottom tab bar and connection banner: 20
- Modal: 50
- Toasts: 60 (bottom right; at the top on phones, where the keys are under the thumb)

---

## 7. Do's and Don'ts

### Do
- Lead every TV with three facts: which TV, whether it is on, what is on it.
- Put one thing in one place: one power control, one settings page per TV, one way to add a TV.
- Hide a control the TV cannot do when the whole section is unsupported; disable (dim) a single key
  inside a section so the remote keeps its shape.
- Say what happened in a toast in the TV's terms: "Opening Netflix", "Switched to HDMI 2".
- Use colour only for state: green on, amber standby or needs attention, red failed or destructive.
- Keep protocol names (webOS, Cast, DLNA, ADB) inside Settings › Connections and the admin panel.
- Give every list its three states: loading, empty with a way forward, error with a retry.
- Keep the remote usable with one thumb: D-pad and Back / Home within reach, 44 px targets.

### Don't
- Don't add a second button for something that already has one (power, inputs, scanning).
- Don't use the same label for two different things ("Scan network" finds TVs in one place and audits
  the whole network in another; "Info" is a remote key and was also a tab).
- Don't put setup tasks (finding TVs, adding by IP address, pairing details) ahead of everyday control.
- Don't hide a household feature behind a mode: controlling several TVs is a page, not a checkbox trick.
- Don't add new hex values or font sizes in a rule; add or reuse a token.
- Don't use a toggle whose effect depends on state the page may have wrong. Power is explicit: Off, On.
- Don't show raw errors ("Request failed (500)") without saying what to try.
- Don't animate anything that is not feedback for a press or a change of state.

---

## 8. Responsive

**Strategy:** one page, three shapes. The phone is the primary remote, so on a phone every section of
a TV is one tap away on a bottom bar and the D-pad sits in the lower half of the screen.

**Key adaptations:**
| Element | Phone (≤ 760 px) | Tablet (761–1140 px) | Desktop (≥ 1141 px) |
|---------|------------------|----------------------|---------------------|
| TV list | One strip that scrolls sideways; the chosen TV is brought into sight | Sidebar | Sidebar |
| Remote | First tab ("Remote") | First tab ("Remote") | Always visible, left column |
| TV sections | Fixed bottom tab bar | Tab strip, icon over label | Tab strip above the panel |
| All TVs keys | Two across | Four across | Four across |
| Toasts | Top of the screen | Bottom right | Bottom right |
| Admin | Full page | Full page beside the sidebar | Full page beside the sidebar |
| Dialogs | Card with 16 px margins | Centred card | Centred card |
| Keyboard hint | Hidden (no hover) | Hidden on touch | Shown under the remote |

A tab strip that runs out of room wraps onto a second row. It never clips or hides a tab.

---

## 9. Agent Prompt Guide

**When generating UI for this project, agents must:**
- Use the tokens in Sections 2–6; never write a raw hex colour, pixel font size or radius in a rule.
- Check every decision against "calm, dark, instrument": if it draws the eye and is not state, remove it.
- Reuse a component from Section 4 before adding one, and add the new one to the table.
- Treat the Do's and Don'ts as hard rules.
- Keep it buildless: plain HTML, CSS and JS in `tvcommander/web/`, system fonts, inline SVG icons
  from the `ICONS` map in `app.js` (24 px grid, 2 px stroke, round caps).

**Invariants — never change these without updating this file:**
- A capability the TV lacks never shows as a working control (`caps`, `keys`, `media_keys` decide).
- Every command to a TV gives feedback: a pressed state at once, a toast if it fails.
- Power is always two explicit targets (Off, On), never a state-dependent toggle.
- Destructive actions (remove a TV, unpair) ask first, and Cancel is the default.
- The page works at 360 px wide and with a keyboard only; focus is always visible (2 px accent ring).
- `prefers-reduced-motion` turns off every animation and transition.
- Nothing a thumb hits is under 44 px on a touch screen.
- The keyboard focus survives a repaint: `paint()` puts it back on the same control. A press with the
  mouse or a finger hands the keyboard back to the remote, so Enter is OK again.
- A TV opens on the section that was used last, on any TV; a TV that lacks it opens on its first one.
- What differs between a TV and a console (words, whether it has a remote) lives in `KINDS` in `app.js`.

**Open questions / known gaps:**
- No light theme.
- Borders of panels and buttons (`--line`) are below 3:1 against their surfaces. Fields use `--line-field`, which is not.
- Tabs are not moved between with the arrow keys, because the arrows are the D-pad.
- Loading uses a spinner placeholder, not skeletons.
- App icons come from the TV; when it does not answer, tiles fall back to a coloured letter.

---

## 10. Motion

**Durations:** press 80 ms (scale to .94–.97) · state 150 ms (background, border) · toast in 180 ms · progress 300 ms.
**Easing:** browser default `ease`; toast uses `ease-out`.
**Signature transitions:** a key shrinks slightly and tints blue while pressed; toasts rise 8 px as they appear; spinners turn.
**Reduced motion:** honoured globally — all animations and transitions are removed.

---

## 11. Voice & Tone

**Voice:** plain, brief, household. It talks about TVs and what they are doing, not about protocols.

| Use | Avoid |
|-----|-------|
| TV | device, endpoint (except in the admin panel's network scan, where other devices appear) |
| Pair (Link, for a PlayStation) | authenticate, authorize, register |
| Turn on / Turn off | power cycle, toggle power |
| Find TVs, Add a TV | Scan network (that name belongs to the admin panel's whole-network scan) |
| Announce (the section); Speak / Show on screen (its two buttons) | TTS, notify, cast audio |
| Plex (the section); Play, Resume from 12:34, Play from the start | cast, stream, transcode (the footer may say "through Google Cast" once, to explain why it takes over the TV) |
| All TVs, ticked TVs | group control, selection |
| Inputs (HDMI 1) | sources |
| Not reachable | offline, error (when the TV is simply off) |

**Microcopy:** sentence case everywhere. Buttons are a verb or verb plus object ("Speak", "Add a TV",
"Find TVs"). Errors say what to do next ("Turn the TV on first"). Explain a technical term the
first time it appears, in a few words ("MAC address: lets TV Commander turn the TV on over the network").
Toasts are a short past or present phrase with no full stop ("Saved", "Opening Netflix").

---

## Drift found at extraction (2026-12-19)

What the stylesheet contained before it was normalised to the tokens above:

| Area | Found | Token scale |
|------|-------|-------------|
| Font sizes | 13 values: 11, 11.5, 12, 12.5, 13, 14, 15, 17, 18, 20, 22, 24, 26 px | 7 sizes |
| Font weights | 500, 560, 600, 620, 650, 700, 750 | 400, 600, 700 |
| Radii | 3, 5, 6, 9, 10, 11, 12, 13, 14, 18, 26, 32 px, 50 %, 999 px | 5 steps |
| Spacing | 2, 3, 4, 6, 7, 8, 10, 12, 14, 16, 18, 22, 26 px in gaps and padding | 4 px steps |
| Colours outside tokens | 16 raw hex values and 21 one-off `rgba()` tints | tokens only |
| Primary button | White on #4f8cff reads 3.2:1 | White on `--accent-fill` reads 5.2:1 |
