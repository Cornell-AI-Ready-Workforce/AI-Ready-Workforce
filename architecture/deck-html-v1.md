# HTML deck v1

Status: canonical | Last verified: 2026-12-03

Styles:

- Slides use `overflow:auto` and title slides `justify-content:safe center`, so overflowing centered text stays reachable. This is interim choice A; the owner will decide the final shape on the board.

Deck text projection:

- Research segment inputs omit revisions whose content has been purged.

Deck creation and template:

- The production template is `app/resources/deck_template.html`, included in Python package data and the API image. API and frontend template fixtures must match that resource byte for byte.
