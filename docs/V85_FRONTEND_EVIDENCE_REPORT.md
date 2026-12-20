# V8.5 frontend evidence (M13)

M13 adds a Performance view to Studio and fixes the stale version label (V85-D10). The view
shows only figures the Studio server measures itself, each with a label that says where it
came from. It keeps the V8.4 visual identity: same tokens, panels, tables and badges.

## What the view shows

| Figure | Source | Label |
|---|---|---|
| p50, p90, p95, p99 request-to-decision time | `Client.observability().timings["request_classification"]`, recent population (at most 2,000) | Live, or Stale |
| p99.9 | Not shown. The SDK needs 10,000 observations in one population | Unavailable |
| Samples accepted, valid frames per second | Rolling rates (about one second) | Live, or Stale |
| Queue occupancy, high-water, dropped, discarded | SDK handoff queue, current generation | Live, or Stale |
| Data plane and capture engines | `data_planes()` and `capture_engines()` in the server process | Labelled "installed in this server" |
| Process CPU and RSS, capture stage timing, allocation and copy counts | Not measured by Studio | Listed as not measured |

Label rules:

- **Live**: the status call succeeded and the observation is at most 2 s old.
- **Stale**: the observation is older than that, or the last refresh failed and the page is
  showing the previous values.
- **Unavailable**: the value is missing. The page states why and never draws it as zero.

The SDK does not say which engine a session selected, so the view shows what `auto` would select
in the server process, labelled as such. Benchmark and recorded results are not loaded into
Studio, so the view has no "recorded" or "fixture" label. The simulator is already labelled as
`software_fixture` on the Acquisition view.

## Version label (V85-D10)

The status response now carries `software: {version, development}`, read from `pi/version.py`.
The sidebar, qualification panel, Configuration view and footer are filled from it. Studio no
longer states release or qualification status:

- for a release version it says that status is not reported by this interface;
- for a development version it says the build is unreleased and not qualified.

The package version is still 8.4.0. Setting a V8.5 development identity (for example
8.5.0.dev1) is a version-curation decision for the owner. The labels follow it with no change.

## Accessibility

- New nav button in the existing keyboard-operable nav, with `aria-current="page"`.
- Tables have `scope="col"` column headers and `scope="row"` row headers.
- The provenance line is a `role="status"` live region.
- Every label is text in the badge, not colour alone.
- No horizontal page overflow at 375 px or 1,280 px.

## Verification (local, 2026-12-20)

| Check | Result |
|---|---|
| `tests/browser/studio.py` (Chromium 1255, Playwright 1.65.2), including the new `test_performance_figures_are_labelled_and_version_is_real` and Performance in the keyboard/navigation test | 16 tests OK |
| `tests/browser/studio_research.py`, `tests/browser/dashboard.py` | 4 and 4 tests OK |
| `test_studio*.py` unit and HTTP tests, including `test_version_and_installed_engines_come_from_the_process` | 110 tests OK |
| ruff; pyright (repository configuration) | Clean; 0 errors |

The browser test checks these points:

- the version labels match `pi/version.py`;
- the p99.9 row is Unavailable;
- every badge is Live, Stale or Unavailable;
- no Unavailable value starts with 0;
- a failed refresh turns the handoff figures Stale and says the refresh failed;
- the page recovers when the server comes back.

Screenshots are kept outside the repository with the other V8.5 evidence (`m13/`):

| File | SHA-256 |
|---|---|
| `performance-1280.png` | `3a25eb27b5bb4f18eba8c1b44c129587be51b105fd7560d9dabfc4c39e3308aa` |
| `performance-375.png` | `89c277638b3fdc1545d7d096630e4d40273a0e852be046dc1052cab9d91c310c` |
| `census.json` (rendered values and header counts) | `b1c8c727c044cc73f60251a527d684cae37c90b7b45526a201461f5d96e3d814` |

Hosted runs of the browser suites are reported in the hosted CI report.
