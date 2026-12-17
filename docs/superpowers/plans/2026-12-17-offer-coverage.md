# Offer coverage implementation plan

> **For agentic workers:** Use executing-plans to implement each step.

**Goal:** Check all available sizes of both phones and compare verified offers per listing.

**Architecture:** Run the same Python collectors on both schedules. Keep cloud delivery in the workflow and feed a compact, notification-free local result to independent delivery actions.

**Tech Stack:** Python, unittest, curl_cffi, scheduled actions.

---

- [ ] Test `tracker.py` with `test_tracker.py`: `assert storage_of('512 GB') == '512GB'`, reject mixed capacities and wrong phones. Pass the selected capacity through catalogue results and alerts.
- [ ] Test `discovery.discover(DIRECT_ITEMS)` in `test_discovery.py` for linked variants, duplicates and failed discovery. Retain seeds. Expand Croma and Fynd searches and Samsung group parsing.
- [ ] Test `offers.enrich(row, html)` in `test_offers.py` for restricted offers, eligible cards, caps, fees and the December 5 net of 108804. Apply once per verified listing, recording missing evidence.
- [ ] Test channel suppression independently. Run `uv run --with curl_cffi python3 -m unittest` and `uv run --with curl_cffi python3 tracker.py --local` with no sends. Compare store, capacity and stock counts. Verify both schedules and dry-run the remote workflow before checking delivery configuration.
