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
  board-hover: "#22262B"
  board-hover-dark: "#1A1D21"
  board-lit: "#2E2A10"
  board-lit-dark: "#2A260E"
  board-text: "#ECEDEE"
  board-muted: "#9AA0A6"
  board-track: "#2C3036"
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
  none: "0px"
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
    rounded: "{rounded.none}"
    padding: "10px 16px"
  pass-action:
    backgroundColor: "{colors.signal-yellow}"
    textColor: "{colors.ink-on-yellow}"
    typography: "{typography.button}"
    rounded: "{rounded.none}"
    width: "168px"
  pass-action-hover:
    backgroundColor: "{colors.signal-yellow-hover}"
  toggle-on:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.pass}"
    typography: "{typography.control}"
    rounded: "{rounded.none}"
    height: "30px"
  toggle-off:
    backgroundColor: "{colors.pass}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.none}"
    height: "30px"
  toggle-off-hover:
    backgroundColor: "{colors.hover-paper}"
  select:
    backgroundColor: "{colors.pass}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.none}"
    height: "34px"
  button-outline:
    backgroundColor: "{colors.pass}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.none}"
    height: "34px"
  text-button:
    textColor: "{colors.ink}"
    typography: "{typography.link}"
    rounded: "{rounded.none}"
    height: "30px"
  text-button-hover:
    backgroundColor: "{colors.hover-paper}"
  board:
    backgroundColor: "{colors.board}"
    textColor: "{colors.board-text}"
    rounded: "{rounded.none}"
  board-row-lit:
    backgroundColor: "{colors.board-lit}"
  board-number-lit:
    backgroundColor: "{colors.signal-yellow}"
    textColor: "{colors.ink-on-yellow}"
    typography: "{typography.number}"
    size: "46px x 34px"
  tab:
    backgroundColor: "{colors.header}"
    textColor: "{colors.header-muted}"
    typography: "{typography.row-title}"
    height: "56px"
  tab-active:
    textColor: "{colors.header-text}"
---

# Design System: VidGrab

## Overview

**Creative North Star: "The Gate Board"**

VidGrab is a terminal you pass through, not a dashboard you live in. The link box is a boarding pass: one white ticket with a 2px ink edge, cut into perforated segments (Link, Format, Quality, Playlist), with a solid yellow action block torn off the end. The queue below it is a departures board: a slate panel with hairline rows, condensed caps column heads, big flight-style row numbers and one-word statuses that flip into place letter by letter. Everything outside those two objects is paper.

The system is flat, square and printed. Depth comes from the contrast between paper, white ticket stock and the dark board, never from shadows or rounding. Yellow is the airport's alert colour: it marks the primary action, the current tab, and anything that has just changed. Green and red exist only on the board, as the board's own status lights. Density is calm: one pass, one save line, one board that fills the rest of the window.

The world holds in both appearances. In dark mode the paper and pass go charcoal, the ink goes off-white, and the board deepens rather than inverting; the board is always the darkest surface in the window.

**Key Characteristics:**
- Square corners on every surface, control and indicator.
- Two signature objects: the perforated Pass and the dark Board.
- One alert yellow, rationed to action, current place and change.
- Barlow for reading, Barlow Condensed caps for labels, statuses and numbers.
- No shadows; layering is paper, ticket, board.

## Colors

A grey-paper airport palette: neutral ground, white ticket stock, ink, a slate board, and one signal yellow.

### Primary
- **Signal Yellow** (signal-yellow): the Download/Convert action block, the active tab underline, the mark tile, the progress bar and active status text (a percentage, BOARDING, FINISHING), and the reversed number of a changed row. Hover lifts to Signal Yellow Bright (signal-yellow-hover). Text on yellow is always Ink On Yellow (ink-on-yellow) in both modes.

### Secondary
- **Ready Green** (ready-green): the READY status word on the board. Nowhere else.
- **Failed Red** (failed-red): the FAILED status word and the failure reason in that row's meta line. Nowhere else.

### Neutral
- **Paper** (paper / paper-dark): the window ground and the stage behind the pass and board.
- **Pass White** (pass / pass-dark): ticket stock for the Pass, preview stub, Settings panel, Select and off-state Toggle.
- **Ink** (ink / ink-dark): text, the 2px ticket border, perforations, on-state Toggle block, checkbox fill.
- **Steel** (steel / steel-dark): segment labels, hints, placeholder, counts, disabled Select.
- **Select Grey** (select / select-dark): hover row inside dropdown lists.
- **Paper Hover** (hover-paper / hover-paper-dark): hover fill for text buttons and off Toggle segments on paper.
- **Error Ink** (error-text / error-text-dark): errors on paper (the empty-link flash on the link focus line, an unreadable-link preview). This is the paper's error colour; Failed Red belongs to the board.
- **Focus Line** (focus / focus-dark): the 2px line under the link entry when it has focus; ink in light mode, yellow in dark.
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

**Character:** Barlow is the plain signage sans of the concourse; its condensed cut is the board itself: caps labels, flight numbers and status words. Fonts are bundled in vidgrab/assets/fonts and registered privately at launch.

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

A single window (1080 x 700 default, 900 x 600 minimum) with a 62px header bar and a paper body inset by a 28px gutter (24px top and bottom). Each view stacks top to bottom: the Pass at full width, then a save line, then the Board, which expands to fill all remaining height. Convert follows the same stack; Settings is one Pass-styled panel of rows separated by horizontal perforations, with an about line beneath.

Pass segments carry 16px side and 10px vertical padding; the Link segment takes the spare width, the action block is fixed at 168px. Board columns share one spec between heads and rows (number 80, title flexible, status 140, size 90, actions 250, scaled with the window's DPI), so heads always sit over their columns, including when the scrollbar appears. Vertical rhythm between blocks is 10 to 18px; settings rows use 24px side and 16px vertical padding. Layouts are built left to right today; keep segments and columns as ordered lists so a right-to-left mirror needs no new structure.

## Elevation & Depth

Flat. There are no shadows anywhere. Depth is tonal and material: paper ground, white ticket stock outlined in 2px ink, and the dark board set into the page. State is shown by fill (lit row, reversed number, ink-block Toggle), not by lift.

### Named Rules
**The Ticket Stock Rule.** Raise a surface by making it a ticket (white fill, 2px ink border) or a board (slate fill), never by adding a shadow.

## Shapes

Square corners throughout: every frame, button, Toggle, Select, checkbox, progress bar and indicator is set to radius 0. Edges are 2px ink borders on tickets and 1px hairlines on the board. The perforation is a 2px dashed rule (5 on, 4 off) in ink, vertical between pass segments and horizontal between settings rows. The chevron on a Select is drawn as a 2px mitred stroke, not a font glyph.

## Components

### Pass (signature)
The boarding pass. White ticket, 2px ink border, square corners. Content is a row of segments, each headed by a condensed caps label in Steel, divided by vertical perforations. The final column is the action block.
- **Action block:** Signal Yellow fill, Ink On Yellow text in Button type, 168px wide, inset 2px inside the border; hover to Signal Yellow Bright.
- **Link segment:** borderless entry on pass white with a 2px focus line beneath (pass white at rest, Focus Line when focused, Error Ink flash for 0.9s when Download is pressed with no link). The underlined Paste text button sits at its right.
- **Preview stub:** a second, smaller ticket under the pass (160 x 90 thumbnail, Heading title, Small meta), shown after a paste.

### Toggle
Joined segments inside an ink frame. The chosen segment is printed in reverse (ink block, pass-white text); the others are pass white with ink text and Paper Hover on hover. 30px tall. Used for Format (MP4 video / MP3 audio) and for every on/off setting.

### Select
Pass-white field, 34px tall, current value in Control type with a drawn 2px chevron at the right. Opens a dropdown list on pass white with Select Grey hover. Disabled: value and chevron turn Steel.

### Buttons
- **Primary:** only the Pass action block. One per view.
- **Outline:** pass white, 2px ink border, ink Control text, Paper Hover on hover (Choose files).
- **Text button:** transparent, underlined Link type in ink, Paper Hover fill on hover; on the board it uses Board Text and Board Hover.

### Checkbox
20px square, 2px ink border, ink fill with pass-white check when on, Steel on hover.

### Navigation
Header bar in Header Black: the 30 px mark (ui.Mark) plus the wordmark on the left; Download / Convert / Settings as text tabs on the right in Row Title type. Inactive tabs are Header Muted, hover Header Hover; the current tab goes Header Text with a 4px Signal Yellow underline.

**The mark.** A play triangle turned to point down into a tray bar: "play" and "save to your PC" in one shape, which is the whole product. Ink (#101214) on a square Signal Yellow tile, no rounding, like every corner in the app. It is drawn, never a bitmap or font glyph: `ui.Mark` in the header, `tools/make_icon.py` for `vidgrab/assets/icon.ico` (window, taskbar and .exe icon). Both use the same unit-square geometry: triangle (0.24, 0.17) (0.76, 0.17) (0.50, 0.62), tray 0.24–0.76 x 0.72–0.82. Change one, change both.

### Board (signature)
The departures board. A paper header line (board name in Label caps, live counts in Small Steel, Clear finished on the right), then a slate panel with condensed caps column heads (NO., TITLE, STATUS, SIZE, ACTIONS) in Board Muted over a hairline. The list scrolls; its scrollbar appears only when rows overflow. Empty state: Heading title and Body hint in board text on the slate.

### BoardRow
Number (Number type, Board Muted), title (Row Title, Board Text) with a Small meta line (format badge and detail), a 3px Signal Yellow progress bar on Board Track while active, status word (Status type, coloured by state), size, and text-button actions. Title and meta are fitted to the title column's measured width and end in an ellipsis; they never wrap or push the status column. Rows are separated by a 1px Board Line. Rows rerank in place by status: failed, active, waiting, ready, cancelled.
- **Lit:** when a row finishes or fails after being on the board, its fill goes Lit Row and its number is printed in reverse (Signal Yellow block, Ink On Yellow digits). It stays lit until the pointer enters the row.

### FlapLabel
The status word settles letter by letter like a split-flap: 7 frames at 32ms, random A-Z and 0-9 glyphs resolving left to right. Only alphabetic changes animate; percentages update directly. The animation is skipped when Windows animation effects are off.

## Do's and Don'ts

### Do:
- **Do** keep every corner square (radius 0), including new controls.
- **Do** build new input surfaces as Pass segments: condensed caps label, perforation between segments, at most one yellow action block at the end.
- **Do** show new job types on a Board with the shared column spec, status words in Barlow Condensed caps, and the lit-row change mark.
- **Do** put text on yellow in Ink On Yellow (#101214) in both modes.
- **Do** define every new colour as a (light, dark) pair and check readable contrast in both.
- **Do** respect the Windows animation-effects setting for any new motion.
- **Do** cut long text in fixed columns with an ellipsis fitted to the measured width, never by wrapping.

### Don't:
- **Don't** use rounded corners, pills or soft cards.
- **Don't** add drop shadows; depth is paper, ticket and board.
- **Don't** use yellow for decoration, secondary buttons or body backgrounds.
- **Don't** use green or red off the Board; paper errors use Error Ink.
- **Don't** lighten the Board into a table in light mode.
- **Don't** use a font glyph for a chevron or other UI mark; draw it.
