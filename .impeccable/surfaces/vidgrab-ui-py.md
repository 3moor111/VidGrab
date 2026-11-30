---
version: 1
slug: "vidgrab-ui-py"
primary_target: "vidgrab/ui.py"
related_targets: []
---

# VidGrab main window (Download / Convert / Settings)

Scope: the whole desktop window, Operate mode. Audience: public, non-technical Windows users; job: paste a link, get an MP4/MP3. Constraints: CustomTkinter only, native controls, future Arabic/RTL, light and dark appearance.

## Direction contract

THESIS: The queue is a departures board and the link box is a boarding pass. Refuses the category default of rounded grey cards with a blue accent and centered segmented tabs.

OWN-WORLD: Paper-grey ground (#EDEDEB), white pass (#FFFFFF) with dashed segment dividers and 2px ink (#101214) border, slate board (#15181C) with hairline rows, steel muted text, one alert yellow (#F5C400) reserved for change and the primary action; green READY, red FAILED only on the board. Barlow for UI, Barlow Condensed caps for labels, statuses and numbers. Square corners throughout.

STORY: User sees one pass to fill, pastes, presses Download; the row departs on the board, shows progress, flips to READY with Play and Folder, or FAILED with the reason and Retry.

FIRST VIEWPORT: Ink header bar: VidGrab wordmark left, Download / Convert / Settings text tabs right with yellow underline. Below on paper: the pass full width (LINK segment with Paste, FORMAT, QUALITY, PLAYLIST, black-on-yellow DOWNLOAD block). Preview stub under the pass after paste. Save-to line. Then the board filling the rest: NO., TITLE, STATUS, SIZE, ACTIONS.

FORM: challenger "Gate Board" (catalog vernacular-ephemera-boarding-pass-and-gate-board), chosen by the user over the dealt lead; seed:697f78df88527180. Signature move: rows rerank by status in place (attention, active, waiting, ready), a changed row stays lit yellow until the pointer visits it, and status words flip letter by letter like a split-flap.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
