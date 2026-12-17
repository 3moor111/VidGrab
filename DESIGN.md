---
name: VidGrab
description: Paste a link, get an MP4 or MP3. The link box is a boarding pass; the queue is a departures board.
colors:
  signal-yellow: "#F5C400"
  signal-yellow-hover: "#FFD633"
  ink-on-yellow: "#101214"
  ready-green: "#4CC38A"
  failed-red: "#FF6B5B"
  paper: "#EDEDEB"
  paper-dark: "#1B1D20"
  pass: "#FFFFFF"
  pass-dark: "#25282C"
  ink: "#101214"
  ink-dark: "#ECECEA"
  steel: "#5C6166"
  steel-dark: "#A4A9AE"
  select: "#DADCDF"
  select-dark: "#3A3F46"
  hover-paper: "#E2E3E1"
  hover-paper-dark: "#2E3236"
  error-text: "#B3261E"
  error-text-dark: "#FF8A80"
  focus: "#101214"
  focus-dark: "#F5C400"
  header: "#101214"
  header-dark: "#0B0C0E"
  header-text: "#F2F2F0"
  header-muted: "#A4A9AE"
  header-hover: "#1E2226"
  board: "#15181C"
  board-dark: "#0E1013"
  board-line: "#272B31"
  board-line-dark: "#1E2226"
  board-hover: "#1E2227"
  board-hover-dark: "#171A1E"
  board-lit: "#2E2A10"
  board-lit-dark: "#2A260E"
  board-text: "#ECEDEE"
  board-muted: "#9AA0A6"
  board-track: "#2C3036"
  line: "#DCDDD9"
  line-dark: "#373B41"
  line-strong: "#C4C6C8"
  line-strong-dark: "#4A4F56"
  field: "#F3F3F1"
  field-dark: "#1E2125"
  field-hover: "#EAEAE7"
  field-hover-dark: "#2A2E33"
  stage: "#0B0C0E"
  chrome: "#15181C"
  chrome-hover: "#262A30"
  chrome-track: "#3A3F46"
typography:
  wordmark:
    fontFamily: "Barlow Condensed SemiBold, Segoe UI"
    fontSize: "28px"
    fontWeight: 600
  number:
    fontFamily: "Barlow Condensed SemiBold, Segoe UI"
    fontSize: "22px"
    fontWeight: 600
  status:
    fontFamily: "Barlow Condensed SemiBold, Segoe UI"
    fontSize: "18px"
    fontWeight: 600
  label:
    fontFamily: "Barlow Condensed SemiBold, Segoe UI"
    fontSize: "13px"
    fontWeight: 600
  heading:
    fontFamily: "Barlow SemiBold, Segoe UI"
    fontSize: "18px"
    fontWeight: 600
  button:
    fontFamily: "Barlow SemiBold, Segoe UI"
    fontSize: "17px"
    fontWeight: 600
  entry:
    fontFamily: "Barlow, Segoe UI"
    fontSize: "17px"
    fontWeight: 400
  row-title:
    fontFamily: "Barlow Medium, Segoe UI"
    fontSize: "16px"
    fontWeight: 500
  control:
    fontFamily: "Barlow Medium, Segoe UI"
    fontSize: "15px"
    fontWeight: 500
  body:
    fontFamily: "Barlow, Segoe UI"
    fontSize: "15px"
    fontWeight: 400
  link:
    fontFamily: "Barlow Medium, Segoe UI"
    fontSize: "14px"
    fontWeight: 500
  small:
    fontFamily: "Barlow, Segoe UI"
    fontSize: "13px"
    fontWeight: 400
rounded:
  small: "7px"
  control: "10px"
  card: "14px"
  full: "9999px"
spacing:
  hair: "2px"
  xs: "6px"
  sm: "10px"
  md: "16px"
  lg: "24px"
  gutter: "28px"
components:
  pass:
    backgroundColor: "{colors.pass}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
    padding: "10px 16px"
  pass-action:
    backgroundColor: "{colors.signal-yellow}"
    textColor: "{colors.ink-on-yellow}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    width: "160px"
  pass-action-hover:
    backgroundColor: "{colors.signal-yellow-hover}"
  link-entry:
    backgroundColor: "{colors.field}"
    textColor: "{colors.ink}"
    typography: "{typography.entry}"
    rounded: "{rounded.control}"
  toggle:
    backgroundColor: "{colors.field}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    height: "34px"
  toggle-thumb:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.pass}"
    rounded: "{rounded.control}"
  switch-off:
    backgroundColor: "{colors.line-strong}"
    rounded: "{rounded.full}"
    size: "46px x 26px"
  switch-on:
    backgroundColor: "{colors.ink}"
    rounded: "{rounded.full}"
    size: "46px x 26px"
  select:
    backgroundColor: "{colors.field}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    height: "36px"
  select-hover:
    backgroundColor: "{colors.field-hover}"
  button-secondary:
    backgroundColor: "{colors.field}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    height: "40px"
  button-secondary-hover:
    backgroundColor: "{colors.field-hover}"
  text-button:
    textColor: "{colors.ink}"
    typography: "{typography.link}"
    rounded: "{rounded.small}"
    height: "30px"
  text-button-hover:
    backgroundColor: "{colors.hover-paper}"
  preview-card:
    backgroundColor: "{colors.pass}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
  preview-thumb:
    rounded: "{rounded.control}"
    size: "192px x 108px"
  player-stage:
    backgroundColor: "{colors.stage}"
  player-bar:
    backgroundColor: "{colors.chrome}"
    textColor: "{colors.board-text}"
    height: "84px"
  update-card:
    backgroundColor: "{colors.pass}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
  board:
    backgroundColor: "{colors.board}"
    textColor: "{colors.board-text}"
    rounded: "{rounded.card}"
  board-row-hover:
    backgroundColor: "{colors.board-hover}"
  board-row-lit:
    backgroundColor: "{colors.board-lit}"
  board-number-lit:
    backgroundColor: "{colors.signal-yellow}"
    textColor: "{colors.ink-on-yellow}"
    typography: "{typography.number}"
    rounded: "{rounded.small}"
    size: "46px x 34px"
  tab:
    backgroundColor: "{colors.header}"
    textColor: "{colors.header-muted}"
    typography: "{typography.row-title}"
    rounded: "{rounded.control}"
    height: "38px"
  tab-active:
    textColor: "{colors.header-text}"
---

# Design System: VidGrab

## Overview

**Creative North Star: "The Gate Board"**

VidGrab is a terminal you pass through, not a dashboard you live in. The link box is a boarding pass: one white card with a hairline edge, divided into segments (Link, Format, Quality, Playlist), with a yellow action block inset at the end. The queue below it is a departures board: a slate panel with hairline rows, condensed caps column heads, big flight-style row numbers and one-word statuses that flip into place letter by letter. Everything outside those two objects is paper.

The system is flat, softly rounded and printed. Depth comes from the contrast between paper, white card stock and the dark board, never from shadows. Corners are rounded on a three-step scale (cards 14, controls 10, small marks 7) so the app reads as modern without losing the airport palette. Yellow is the airport's alert colour: it marks the primary action, the current tab, and anything that has just changed. Green and red exist only on the board, as the board's own status lights. Density is calm: one pass, one save line, one board that fills the rest of the window.

The world holds in both appearances. In dark mode the paper and pass go charcoal, the ink goes off-white, and the board deepens rather than inverting; the board is always the darkest surface in the window.

**Key Characteristics:**
- Soft corners on a fixed scale: 14 (cards), 10 (controls), 7 (small marks).
- Two signature objects: the Pass and the dark Board; the in-app preview player sits between them when a link is pasted.
- One alert yellow, rationed to action, current place and change.
- Barlow for reading, Barlow Condensed caps for labels, statuses and numbers.
- No shadows; layering is paper, ticket, board.

## Colors

A grey-paper airport palette: neutral ground, white ticket stock, ink, a slate board, and one signal yellow.

### Primary
- **Signal Yellow** (signal-yellow): the Download action block, the active tab underline, the mark tile, the progress bar and active status text (a percentage, BOARDING, FINISHING), and the reversed number of a changed row. Hover lifts to Signal Yellow Bright (signal-yellow-hover). Text on yellow is always Ink On Yellow (ink-on-yellow) in both modes.

### Secondary
- **Ready Green** (ready-green): the READY status word on the board. Nowhere else.
- **Failed Red** (failed-red): the FAILED status word and the failure reason in that row's meta line. Nowhere else.

### Neutral
- **Paper** (paper / paper-dark): the window ground and the stage behind the pass and board.
- **Pass White** (pass / pass-dark): ticket stock for the Pass, preview stub, Settings panel, Select and off-state Toggle.
- **Ink** (ink / ink-dark): text, on-state Toggle thumb, on-state Switch track in light mode, checkbox fill.
- **Line** (line / line-dark) and **Line Strong** (line-strong / line-strong-dark): card borders and hairline dividers; Line Strong for control outlines, checkbox borders and the off Switch track.
- **Field** (field / field-dark), **Field Hover** (field-hover / field-hover-dark): the fill of the link entry, Selects and secondary buttons.
- **Stage** (#0B0C0E) and **Chrome** (#15181C, hover #262A30, track #3A3F46): the preview player's video ground and control bar, the same in both modes.
- **Steel** (steel / steel-dark): segment labels, hints, placeholder, counts, disabled Select.
- **Select Grey** (select / select-dark): hover row inside dropdown lists.
- **Paper Hover** (hover-paper / hover-paper-dark): hover fill for text buttons and off Toggle segments on paper.
- **Error Ink** (error-text / error-text-dark): errors on paper (the empty-link flash on the link focus line, an unreadable-link preview). This is the paper's error colour; Failed Red belongs to the board.
- **Focus** (focus / focus-dark): the 2px border of the link entry when it has focus; ink in light mode, yellow in dark.
- **Header Black** (header / header-dark), with Header Text (header-text), Header Muted (header-muted) and Header Hover (header-hover): the top bar and its tabs. Header text values are the same in both modes.
- **Board Slate** (board / board-dark), Board Line (board-line / board-line-dark), Board Hover (board-hover / board-hover-dark), Board Text (board-text), Board Muted (board-muted), Board Track (board-track): the departures board. The board stays dark in light mode.
- **Lit Row** (board-lit / board-lit-dark): a yellow-tinted slate that marks a changed row until the pointer visits it.

### Named Rules
**The Alert Yellow Rule.** Yellow means "act here", "you are here" or "this just changed". It is never decoration, never a background for content, and never a second accent beside another colour.

**The Board Lights Rule.** Green and red appear only on the Board, as status. Paper surfaces report errors in Error Ink, never in board red or green.

**The Always-Dark Board Rule.** The Board is the darkest surface in the window in both modes; it never inverts to a light table.

## Typography

**Display Font:** Barlow Condensed SemiBold (with Segoe UI fallback)
**Body Font:** Barlow, in Regular, Medium and SemiBold (with Segoe UI fallback)

**Character:** Barlow is the plain signage sans of the concourse; its condensed cut is the board itself: caps labels, flight numbers and status words. Fonts are bundled in vidgrab/webui/fonts (inside the page's own folder, the only folder the window can read) and registered privately at launch.

### Hierarchy
- **Wordmark** (Condensed SemiBold, 28px): "VidGrab" in the header only.
- **Number** (Condensed SemiBold, 22px): row numbers on the board, zero-padded (01, 02).
- **Status** (Condensed SemiBold, 18px, uppercase words): READY, FAILED, WAITING, BOARDING, FINISHING, CANCELLED, or a percentage.
- **Heading** (SemiBold, 18px): preview stub title, empty-board title.
- **Button** (SemiBold, 17px): the Pass action block.
- **Entry** (Regular, 17px): the link entry.
- **Row Title / Tab** (Medium, 16px): board row titles, header tabs.
- **Control** (Medium, 15px): Toggle, Select, outline button, settings row titles.
- **Body** (Regular, 15px): checkbox text, empty-board body, preview meta, size column.
- **Link** (Medium, 14px, underlined): text buttons (Paste, Change, Retry, Show in folder).
- **Small** (Regular, 13px): meta lines, hints, counts, save path.
- **Label** (Condensed SemiBold, 13px, uppercase): pass segment labels, board column heads, board titles.

### Named Rules
**The Printed Caps Rule.** Uppercase appears only in Barlow Condensed, and only where a real pass or board prints it: field labels, column heads, the board's name, status words. Running text and buttons stay in sentence case.

## Layout

A single window (1080 x 700 default, 900 x 600 minimum) with a 62px header bar and a paper body inset by a 28px gutter (24px top and bottom). Each view stacks top to bottom: the Pass at full width, then a save line, then the Board, which expands to fill all remaining height. Settings is one Pass-styled panel of rows separated by Hairlines, with an about line beneath.

Pass segments carry 16px side and 10px vertical padding; the Link segment takes the spare width, the action block is fixed at 168px. Board columns share one spec between heads and rows (number 80, title flexible, status 140, size 90, actions 250, scaled with the window's DPI), so heads always sit over their columns, including when the scrollbar appears. Vertical rhythm between blocks is 10 to 18px; settings rows use 24px side and 16px vertical padding. Layouts are built left to right today; keep segments and columns as ordered lists so a right-to-left mirror needs no new structure.

## Elevation & Depth

Flat. There are no shadows anywhere. Depth is tonal and material: paper ground, white card stock with a Line border, and the dark board set into the page. State is shown by fill (lit row, reversed number, ink Toggle thumb), not by lift.

### Named Rules
**The Card Stock Rule.** Raise a surface by making it a card (white fill, 1px Line border, radius 14) or a board (slate fill), never by adding a shadow.

## Shapes

Three radii, from `vidgrab/theme.py`: R_CARD 14 (Pass, Board panel, preview card, Settings panel, update card, Welcome), R_CTL 10 (entry, Select, buttons, Toggle, tabs), R_SMALL 7 (text buttons, the lit number chip, the mark tile). The Switch track is a full pill. Dividers are 1px Hairlines in Line; the old dashed perforation is retired. Tk's canvas does not anti-alias, so every rounded shape and icon is drawn with Pillow at 4x and downsampled (`rounded_image`, `icon`, `round_corners`); never draw a curve with raw canvas primitives. Icons (play, pause, volume, expand, chevrons, close, arrow-down) are drawn, not font glyphs.

## Motion

Every animation goes through `theme.Animator` / `ColorFade`, which jump to the end state when Windows animation effects are off. A 1ms system timer (`fine_timer`) is held while the app runs so frames land evenly. Durations: hover colour fades 120 to 160ms, Switch 200ms, preview card open 320ms, player expand 420ms (ease-out-expo), collapse 260ms, update card slide 420ms, new-row lit fade 600ms. The launch intro plays the logo in, holds on a loading line while the window builds behind it, then rolls up; the main screen is never visible before the intro starts.

## Components

### Pass (signature)
The boarding pass. White card, 1px Line border, radius 14. Content is a row of segments, each headed by a condensed caps label in Steel, divided by Hairlines. The final column is the action block.
- **Action block:** Signal Yellow fill, Ink On Yellow text in Button type, 160px wide, radius 10, inset inside the card; hover to Signal Yellow Bright.
- **Link segment:** Field-filled entry with a 2px border that fades from Field to Focus on focus, and flashes Error Ink for 0.9s when Download is pressed with no link. The underlined Paste text button sits at its right.

### Preview card and player
Pasting a link slides a card open under the Pass: a rounded 192 x 108 thumbnail with a yellow play badge, Heading title, Small meta and details, and a Field "Watch preview" button. Watch grows the thumbnail into the player beside the details (stage left, details right); the board moves below while watching, and "Hide preview" shrinks it back. The player (`vidgrab/preview.py`) is libmpv drawn into a Tk frame: Stage ground, Chrome bar with a full-width seek row on top (track, buffered and played lines, a knob that swells on hover), then play (yellow circle), time, volume, speed and quality chips and fullscreen. It starts at 720p or the best below it. Keys: Space, Left/Right 5s, F, M, Esc. Streams that libmpv can't play show "This video won't stream here. You can still download it." on the poster.

### Update card
A small card that slides in at the bottom right when an update is found, never a system dialog: yellow tile with a drawn arrow, "VidGrab X is ready", a What's new list, Update now / Later. The same card shows the confirm step when downloads are running, a progress bar with percentage while the update downloads, Installing, and a Try again state on failure.

### Toggle
A segmented Field-coloured track, radius 10, 34px tall; an Ink thumb slides to the chosen segment and the labels cross-fade. Used for Format (MP4 video / MP3 audio).

### Switch
On/off settings use a pill Switch: Line Strong track when off, Ink (light) or Signal Yellow (dark) when on, white knob sliding over 200ms.

### Select
Field-filled, radius 10, 36px tall, current value in Control type with a drawn chevron at the right; Field Hover on hover. Opens a dropdown list with Select Grey hover. Disabled: value and chevron turn Steel.

### Buttons
- **Primary:** only the Pass action block (and Update now on the update card). One per view.
- **Secondary:** Field fill, radius 10, ink Control text, Field Hover on hover (Choose files, Watch preview, Later).
- **Text button:** transparent, underlined Link type in ink, Paper Hover fill on hover, radius 7; on the board it uses Board Text and Board Hover.

### Checkbox
20px, radius 6, Line Strong border, ink fill with pass-white check when on, Steel on hover.

### Navigation
Header bar in Header Black: the 30 px mark (ui.Mark) plus the wordmark on the left; Download / Settings as text tabs on the right in Row Title type. Inactive tabs are Header Muted, hover Header Hover; the current tab goes Header Text with a 3px Signal Yellow underline that slides between tabs. Tabs are 38px rounded hover targets.

**The mark.** A play triangle turned to point down into a tray bar: "play" and "save to your PC" in one shape, which is the whole product. Ink (#101214) on a Signal Yellow tile with R_SMALL corners. It is drawn, never a bitmap or font glyph: `ui.Mark` in the header, `tools/make_icon.py` for `vidgrab/assets/icon.ico` (window, taskbar and .exe icon). Both use the same unit-square geometry: triangle (0.24, 0.17) (0.76, 0.17) (0.50, 0.62), tray 0.24–0.76 x 0.72–0.82. Change one, change both.

### Board (signature)
The departures board. A paper header line (board name in Label caps, live counts in Small Steel, Clear finished on the right), then a slate panel with condensed caps column heads (NO., TITLE, STATUS, SIZE, ACTIONS) in Board Muted over a hairline. The list scrolls; its scrollbar appears only when rows overflow. Empty state: Heading title and Body hint in board text on the slate.

### BoardRow
Number (Number type, Board Muted), title (Row Title, Board Text) with a Small meta line (format badge and detail), a 3px Signal Yellow progress bar on Board Track while active, status word (Status type, coloured by state), size, and text-button actions. Title and meta are fitted to the title column's measured width and end in an ellipsis; they never wrap or push the status column. Rows are separated by a 1px Board Line. Rows rerank in place by status: failed, active, waiting, ready, cancelled.
- **Lit:** when a row finishes or fails after being on the board, its fill fades to Lit Row and its number is printed in reverse on a rounded Signal Yellow chip. It stays lit until the pointer enters the row. New rows arrive lit and fade to slate; hover fades to Board Hover; the progress bar eases between values.

### FlapLabel
The status word settles letter by letter like a split-flap: 7 frames at 32ms, random A-Z and 0-9 glyphs resolving left to right. Only alphabetic changes animate; percentages update directly. The animation is skipped when Windows animation effects are off.

## Do's and Don'ts

### Do:
- **Do** use the three radii (14 / 10 / 7) from `theme.py` for every new surface and control, drawn anti-aliased with Pillow.
- **Do** build new input surfaces as Pass segments: condensed caps label, Hairline between segments, at most one yellow action block at the end.
- **Do** show new transient UI (updates, previews) inside the window as cards, never as system dialogs or separate windows.
- **Do** show new job types on a Board with the shared column spec, status words in Barlow Condensed caps, and the lit-row change mark.
- **Do** put text on yellow in Ink On Yellow (#101214) in both modes.
- **Do** define every new colour as a (light, dark) pair and check readable contrast in both.
- **Do** respect the Windows animation-effects setting for any new motion.
- **Do** cut long text in fixed columns with an ellipsis fitted to the measured width, never by wrapping.

### Don't:
- **Don't** invent new radii, or draw curves with raw (jagged) Tk canvas arcs.
- **Don't** change the palette: yellow, paper, ink and the slate board are the app's identity.
- **Don't** add drop shadows; depth is paper, ticket and board.
- **Don't** use yellow for decoration, secondary buttons or body backgrounds.
- **Don't** use green or red off the Board; paper errors use Error Ink.
- **Don't** lighten the Board into a table in light mode.
- **Don't** use a font glyph for a chevron or other UI mark; draw it.
