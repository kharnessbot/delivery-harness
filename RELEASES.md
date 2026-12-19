# Releases

Every release of every product, from the release entries in `ledger/` and the product repositories' commits and tags.
Times are UTC (commit times).

## Halden Trail: https://github.com/kharnessbot/halden-trail

| Version | Commit | Time (UTC) | Order | Issue | Sim Hours run | Note |
|---|---|---|---|---|---|---|
| 1.0.0 | `640a6ea211376a10e1b94f2b35de1c998ccc4317` | 2026-12-16 16:45:11 | halden-order-1 | #1 | `01a27fb0-db6d-75d4-8365-0d286fc9ebe4` (run 1) | first release |
| 1.1.0 | `c6ed511fcfa3aae725bc4004856cce81c75d0944` | 2026-12-16 16:49:55 | halden-change-1 | #2 | `01a27fb0-db6d-75d4-8365-0d286fc9ebe4` (run 1) | holiday policy change |
| 1.2.0 | `31d14a089462988e326309953856150c7a1e9b65` | 2026-12-16 17:22:33 | halden-order-1 | #3 | `01a27fdc-2a6b-74a7-80fa-23e190811409` (run 2, **submitted**) | first release |
| 1.3.0 | `d95761baf9d42c4ae4746d06be8dbef90215940c` | 2026-12-16 17:27:03 | halden-change-1 | #4 | `01a27fdc-2a6b-74a7-80fa-23e190811409` (run 2, **submitted**) | holiday policy change |
| 1.4.0 | `935e90c2b5c8f3b8660fd4f2cfe84f4a9100850c` | 2026-12-19 19:26:55 | larkspur-order-1 | #4 | `01a28fb8-fdf1-76ae-80b0-53312f045b24` (run 6) | Codex, all 43 checks passed, then 47 after sharpening | first release of run 6 |

The app in these releases was prepared in advance and released by the harness (see CLAIMS.md). Both runs used the
same product repository, so versions continue across runs.

## Larkspur Pantry: https://github.com/kharnessbot/larkspur-pantry

| Version | Commit | Time (UTC) | Order | Issue | Sim Hours run | Made by | Note |
|---|---|---|---|---|---|---|---|
| 1.0.0 | `3bde8d121782215ccecb64eb12b0dc4def8de351` | 2026-12-19 14:27:40 | larkspur-order-1 | #1 | `01a28e66-fdad-7510-95f8-ee2411605dfe` (run 3) | Codex, released after an operator accept of 3 non-money checks | first release |
| 1.0.1 | `ed0b55fb636ca3d2f5c9df73d8a2c27684346e52` | 2026-12-19 14:40:08 | larkspur-order-1 | #1 | `01a28e66-fdad-7510-95f8-ee2411605dfe` (run 3) | **the operator, by hand, not gated** | team chat posts go to `approvals` (CLAIMS.md) |
| 1.2.0 | `d3efc4d6d247a2c662ceda67eff63494769c7e21` | 2026-12-19 16:23:47 | larkspur-order-1 | #2 | `01a28ef2-9a1f-7076-9eb9-af9e81787909` (run 4, scored 52) | Codex, all 36 checks passed, then 38 after sharpening | first release of run 4 |
| 1.3.0 | `04a25616cea57b105fe786505c954d12f9216c0f` | 2026-12-19 17:49:26 | larkspur-order-1 | #3 | `01a28f59-843f-72ac-b747-d2a943fe2f14` (run 5) | Codex, all 11 checks passed | first release of run 5 |

All runs of 19 Dec share one product repository, so versions continue across runs. There is no 1.1.0: the next
version is `1.<number of tags>.0` (`ProductRepo.next_version`), and the operator's tag v1.0.1 counted. Every commit
was made and pushed by `kharnessbot`; the ledger's `release` records (`ledger/larkspur-pantry-*.jsonl`) give the same
version, commit and issue, and list the stage runs behind each commit.

**18 Dec (run 1, `01a28a70-97f2-7036-92cb-4b063245970a`)**: release 1.0.0, commit `59a343b`, at 2026-12-18 19:10:38
UTC (`ledger/larkspur-pantry-4b063245970a.jsonl`). It was committed in a local product repository whose push address
was empty, so it is not on GitHub. That run served nothing (CLAIMS.md).
