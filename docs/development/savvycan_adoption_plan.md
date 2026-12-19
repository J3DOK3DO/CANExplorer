# CEX-SC01 — SavvyCAN feature-adoption campaign (offline-first)

**Target:** `J3DOK3DO/CANExplorer` (baseline `a0a3d7ed0798e95544781d5b02bca36d70f05163`, v1.14.0).

**Reference:** `collin80/SavvyCAN`, `QT6WIP` at `39045e315d5993e406ddfce0295182cb221c87f9`.

**Project branch:** `feature/savvycan-analysis-phase1-20261219`.

## Objective

Adopt the *best missing workflows*, not wholesale duplicate SavvyCAN or replace
CANExplorer. Preserve CANExplorer's Python/PyQt architecture, existing CAN/CAN FD
support, diagnostics, DBCs, log handling, simulation, and MCP tools. Each feature
is a separate, reviewed implementation with provenance and regression coverage.

Both repository top-level LICENSE files are MIT, but third-party code, assets,
Qt modules and bundled dependencies can carry different licenses. Do not mass-copy
SavvyCAN's C++/Qt classes, vendored libraries, resources or UI. Reimplement
algorithms in Python where possible; attribute directly adapted code and
preserve any required source notices.

## Gap-based backlog for Codex

| Priority | SavvyCAN workflow | CANExplorer baseline | Deliverable |
| --- | --- | --- | --- |
| P0 | Frame bisection: first N, percentage, bus, ID range, complements | Display filters but no dedicated offline bisector located | Read-only `core/logs/bisect.py` and unit tests (initial core **implemented**); GUI, export, large-file performance pending |
| P1 | Detailed two-log payload/bit comparison | `core/logs/compare.py` already compares IDs, cycles, payloads, signals | Add *only* missing byte-value distribution, ranked bit-difference evidence and report export |
| P1 | State/range search across time | Existing search, trace conditions, reverse timeline | Cross-message transition/state search and event-window export |
| P1 | DBC side-by-side comparison | Existing DBC editor/converter | Diff field placement, scales, units, multiplexors, counter/checksum definitions with reviewable report |
| P1 | Signal graph exploration | Existing signal plots and pinned dashboard | Improve navigation to candidate signals, multi-bus comparison and cursor-linked raw trace |
| P2 | Dashboard workspaces | Existing dashboard and saved workspace | Add any demonstrably missing reusable widgets without duplicating current ones |
| P2 | Event annotations / log notes | Existing markers and media sync | Reusable event tags, synchronized commentary and comparison bookmarks if gaps confirmed |
| P2 | Discrete/range-state viewers | Existing state tracker/reverse analysis | Add missing min/max state-change and value-frequency views, verified against CAN FD |
| P2 | Sniffer and byte/bit changes | Existing identifier overview and reverse bit statistics | UX enhancements for identifying FD 0–64-byte changes and auto-ranked candidates |
| P2 | CAN FD trace fidelity | CAN FD already supported on other adapters | Regression tests for timestamps, BRS, ESI, 11/29-bit IDs and multibus import/export |
| Separate | TOPDON RLink J2534 CAN FD | Current J2534 04.04 backend is classic CAN only | Feasibility investigation of actual installed driver/API. No claimed TOPDON FD support until proven |

## First vertical slice: read-only offline bisector

Added `can_explorer/core/logs/bisect.py`, with `BisectSpec` and
`bisect_frames`. The selector preserves original message objects, ordering,
timestamps, payload bytes and FD attributes; it does not transmit, open an
interface, or modify the input. Added focused unit tests including 64-byte FD
payloads, BRS and extended identifiers.

**Remaining for Codex in P0:**
1. Inspect `core/trace/trace_store.py`, `core/logs/canxl_logs.py`, existing
   import/export, and GUI architecture before choosing an integration point.
2. Offer an offline *preview* (matching/complement counts) and explicit export
   of the selected subset, without destructive replacement of the source log.
3. Support already-captured CAN FD traffic across multiple channels. Preserve
   flags, original timestamps and every byte of the 64-byte payload.
4. Support million-frame traces without material UI stalls or high-memory copies;
   if necessary add streaming selection for sequential log readers.
5. Add integration tests with real python-can `Message` objects and round-trip
   relevant log formats. Maintain reproducible fixtures and benchmark results.
6. Confirm GUI and CLI tool actions cannot write to a real bus, change ECU
   communication, clear DTCs, or modify vehicle safety settings.

## Engineering controls

- Work in the dedicated branch; never directly edit `master` or openpilot.
- Offline-only for this campaign: **no CAN/CAN FD transmit, no Panda safety
  changes, no ECU programming, no UDS CommunicationControl, no DTC clearing**.
- A simulated or recorded message is not evidence that a radar object feed
  exists on the physical Honda Accord 11G.
- Treat CAN FD via TOPDON as unverified until driver API, protocol,
  passivity/side effects, timing and acceptance criteria are independently checked.
- Run focused pytest, full relevant CANExplorer tests, static checks, and CI.
  Keep failures and unexecuted tests explicit; independently review any future
  hardware-facing changes.
- Keep one PR per meaningful feature area. Do not merge on unit tests alone.

## Suggested next Codex instruction

> Continue CEX-SC01 in `J3DOK3DO/CANExplorer` at
> `feature/savvycan-analysis-phase1-20261219`. Audit the implemented
> `core/logs/bisect.py` and tests first, then finish the first vertical
> slice with a read-only GUI preview and offline file export. Reuse existing
> trace/log abstractions; avoid replacing existing features. Preserve all
> CAN FD attributes, source log integrity, and source/license notices.
> Run relevant tests, document evidence, and open a small reviewable PR.
> Do not perform live CAN transmission, UDS commands or active car testing.
