# Selling Price Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Alert independently on S26 Ultra 256 GB selling prices of Rs. 1,20,999 or less across seven sites.

**Architecture:** Evaluate the combined cloud rows once. Share delivery and freshness checks with effective-price alerts, keeping separate formatting and delivery records.

**Tech Stack:** Python, unittest and GitHub Actions.

---

### Task 1: Check the listing rule

- [ ] Exercise `tracker.main()` in `test_selling_price.py` with all seven sites, prices 120999 and 121000, wrong variants, stale or unavailable stock and unknown fees. Mock both channels and state writes. Run `python3 -B -m unittest test_selling_price` and confirm failures for missing alerts.
- [ ] In `tracker.py`, filter on model, storage, stock, freshness and `PRICE_BOUNDS['S26 Ultra'][0] <= listed <= 120999`. Log site coverage and counts before the dry-run exit.

### Task 2: Deliver and verify

- [ ] Use a separate last-price map keyed by listing and channel. Test simultaneous effective and selling matches, retries, repeats, re-entry and dry runs in `test_selling_price.py`. Adjust `test_observations.py` to assert both deliveries for matching fallback data.
- [ ] Run `python3 -B -m unittest discover -q` and `DRY_RUN=true python3 -B tracker.py`. Expect passing tests and seven site summaries with no notifications or state writes. Verify the deployed workflow on GitHub Actions.
