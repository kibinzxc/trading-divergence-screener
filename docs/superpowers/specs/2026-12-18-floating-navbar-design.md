# Floating top bar (design, short)

**Intent.** The owner wanted a more modern navigation. Two options were mocked up side by side
(https://claude.ai/artifact/QBTToNthGZkX3oeuu75RWG, boards "Navbar A" and "Navbar B"); the owner
picked A, the floating top bar.

**Approaches.** A: a floating bar across the top (picked). B: a floating sidebar, about 240px wide,
which would make the 10-column Scan table scroll sideways on a laptop and squeeze an opened row's
levels and cards. An icon-only rail was set aside: it needs an icon per page and hides the names.

**Design.**
- The existing `header.topbar` becomes a rounded bar that stays 12px under the top edge while the
  page scrolls (`position: sticky`), on a translucent, blurred background with a border and shadow.
- The six page buttons sit in one segmented group; the active one is filled.
- Right side: the scan status (dot and label, as today) and a **Run Scan / Scan again** button that
  opens the Scan page and starts a scan from any page. It is disabled and renamed together with
  the Scan page's own button (`setRunBtns`).
- Phone (640px and narrower): logo and button on the first line, the page names on their own line
  that scrolls sideways; the status label is hidden there (the Scan page shows progress).
- Deviation from the mockup (my call): the bar shows the scan's live status ("Scanning... 40/120",
  "Done - 8 rows") rather than "Scanned 12 min ago"; the Scan page already shows the scan's age.

**Non-goals.** No change to any page's content, the Scan page's own button, or the colours.
