# Plan: Chronological CANedge2 Pulls, Unified Sync Counters & LiveMetricsBar ETA

> **ID:** `118_plan_canedge_chronological_sync_and_eta_progress`  
> **Scope:** `CanedgeSyncPlanner.kt`, `CanedgeIngestionManager.kt`, `CanedgeFile.kt`, `SensorReadinessEvaluator.kt`, `TopSessionHeader.kt`, `CanedgeDashboardCard.kt`  
> **Goal:** Make CANedge2 `.MF4` downloads chronological, eliminate synced-vs-total count mismatches, add an accurate dual-level queue + file progress bar, and surface cumulative remaining ETA inside `LiveMetricsBar` during active CAN sync.

---

## 1. Root Causes Found in Codebase

1. **Reverse download order in idle pool pre-sync ([`CanedgeSyncPlanner.selectIdlePoolCandidates`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/canedge/ingestion/CanedgeSyncPlanner.kt)):**
   - Sorted candidates descending (`compareByDescending { folderName }.thenByDescending { seq }`), causing chunks to pull backwards (`45 -> 44 -> ... -> 21`).
   - Also, when a pending stopped session deferred during `UNVERIFIED_OFFSET_CALIBRATION_GRACE_MS` (`75s`), `idlePoolCandidates` pulled the newest 25 chunks backwards first, then `planSessionChunks` queued `01..20, 46, 47` ascending afterwards.
2. **Mismatched `synced / total` denominators ([`CanedgeIngestionManager.runSyncPass`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/canedge/ingestion/CanedgeIngestionManager.kt)):**
   - Before/during downloads, `updateStatsSnapshot` left `targetScopeFiles` and `poolSyncedFiles` stale until the entire `for (rf in filesToDownload)` loop finished.
   - At pass completion, `targetScopeFiles = allStableRemote.size` counted up to `10` historical folders when pending, while `poolSyncedFiles` counted against `scannedFiles` (including open chunks), and `SensorReadinessEvaluator` rendered a third off-by-1 ratio (`(queueCompletedFiles + 1) / queueTotalFiles`, e.g. `1/25` then jumping to `1/22`).
3. **Per-file-only progress & ETA ([`downloadFileWithRetry`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/canedge/ingestion/CanedgeIngestionManager.kt), [`CanedgeDashboardCard.kt`](file:///c:/Users/rakadu1.AHEAD/AndroidStudioProjects/RoadSense/app/src/main/java/com/bajajauto/roadsense/ui/screens/CanedgeDashboardCard.kt)):**
   - Speed and `etaSeconds` were reset per individual ~2.5 MB file, showing `ETA ~1s` repeatedly even when 40+ files remained.
   - `CanedgeLiveTransferCard` lacked an overall queue progress bar, and `LiveMetricsBar` did not display sync ETA.

---

## 2. Planned Implementation

### A. Planner Changes (`CanedgeSyncPlanner.kt`)
1. **Chronological `selectIdlePoolCandidates`:**
   - Retain the exact anti-thrash selection (top `maxFiles` newest closed files across top `maxFolders` newest folders so `maxFiles < MAX_POOL_FILES`), then sort the selected slice **chronologically ascending** (`folderName`, `sequence`, `name`) before returning.
2. **Deterministic Unified Queue Merge (`mergeChronologicalQueue`):**
   - Sort `pendingSessions` chronologically by `startTimeWallMs`, keep `prioritySessionFiles` sorted ascending (`folderName, seq, name`), then append any remaining `idlePoolCandidates` chronologically without duplicates.
3. **Pure Scope & ETA Math Helpers:**
   - `computeScopeSummary(scopeFiles, localSizesByName)`: returns exact `(targetFiles, syncedFiles, totalBytes, syncedBytes)` from ONE shared `scopeFiles` list (`orderedCandidates`) so `syncedFiles + remainingFiles == targetFiles` always holds.
   - `computeRemainingEtaSeconds(remainingBytes, speedBps, remainingFiles, avgFileBytes)`: computes queue-wide ETA in seconds using exact remaining queue bytes divided by EMA transfer speed (with average file-size fallback when size metadata is absent).
   - `formatCompactEta(etaSeconds)` & `formatReadableEta(etaSeconds)`: formats `42s`, `1m45s`, `1h05m` cleanly for HUD and dashboard cards.

### B. Ingestion State & Live Per-File Updates (`CanedgeFile.kt`, `CanedgeIngestionManager.kt`)
1. Extend `CanedgeSyncStats` cleanly with `queueBytesTransferred`, `queueTotalBytes`, `scopeSyncedBytes`, `scopeTotalBytes`, and computed `overallProgress` (`0f..1f` byte-weighted over the scope, falling back to file counts).
2. In `CanedgeIngestionManager.runSyncPass`:
   - Compute `ScopeSummary` on `orderedCandidates` **before** entering the download loop and push initial `targetScopeFiles`, `poolSyncedFiles`, `queueTotalFiles`, `queueTotalBytes`, `scopeTotalBytes`, `scopeSyncedBytes`, `sessionTargetFiles`, and `currentSessionFiles` immediately.
   - Maintain a **cross-file EMA speed** across the entire pass (`emaSpeedBps`, `alpha = 0.30`) rather than resetting per file.
   - Inside `downloadFileWithRetry`, update `queueBytesTransferred`, `scopeSyncedBytes`, smoothed speed, and **total remaining `etaSeconds`** every ~350 ms.
   - Immediately upon each completed file (`completedQueue++`), increment `poolSyncedFiles`, `queueCompletedFiles`, and `currentSessionFiles` (when the file belongs to a pending session) and update `etaSeconds` for remaining files.
   - Update `post-pass` stats using the exact same `orderedCandidates` scope so numbers never jump denominators mid-sync or at completion.

### C. Live Metrics Bar, Header Pill & Transfer Console UI (`SensorReadinessEvaluator.kt`, `LiveMetricsBar.kt`, `TopSessionHeader.kt`, `CanedgeDashboardCard.kt`)
1. **`SensorReadinessEvaluator.evaluateCan(stats)` (feeds `LiveMetricsBar` CAN pill):**
   - Uses unified `doneFiles / totalFiles` (`poolSyncedFiles / targetScopeFiles` when scoped, else `queueCompletedFiles / queueTotalFiles`) and `overallProgress`.
   - When `etaSeconds > 0`, formats `fullValue` as `"$pct% $done/$total ~$eta"` and `compactValue` as `"$done/$total ~$eta"` so ETA remains visible in both Landscape and compact Portrait `LiveMetricsBar` layouts.
   - Verify Portrait `LiveMetricsBar` pixel fitting (`useFullCan` check) cleanly falls back from `fullValue` to `compactValue` without touching `ACC` or `CPU`.
2. **`TopSessionHeader.resolveCockpitStatusPill`:**
   - Displays `"CAN SYNC $pct% ~$eta"` using `overallProgress`.
3. **`CanedgeDashboardCard.kt`:**
   - Upgrade `CanedgeLiveTransferCard` with:
     - **Primary Overall Queue Progress Bar:** synced/total files, overall `%`, total transferred vs remaining MB, EMA speed, and queue-wide `ETA ~...`.
     - **Secondary Active-Chunk Bar:** filename, chunk `%`, chunk MB, and `4.dp` chunk progress bar.
   - Upgrade `CanedgeMetricsRow` (`TARGET SCOPE`, `SYNC STATUS`, `THIS SESSION`) with single-line reflow-safe text and live ETA in `SYNC STATUS` while transferring.

---

## 3. Verification Plan
- Expand `CanedgeSyncPlannerTest.kt` to test:
  - Chronological ascending order of `selectIdlePoolCandidates` alongside the anti-thrash invariant.
  - `computeScopeSummary` (`synced + remaining == total`), `mergeChronologicalQueue`, and `computeRemainingEtaSeconds` / `formatCompactEta`.
- Expand `SensorReadinessEvaluatorTest.kt` to test `LiveMetricsBar` CAN pill strings with unified synced/total counts and compact ETA formatting.
- Run `./gradlew testDebugUnitTest` cleanly using Android Studio JBR per `gemini.md`.
