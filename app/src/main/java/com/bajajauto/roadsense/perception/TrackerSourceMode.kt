package com.bajajauto.roadsense.perception

/**
 * Live radar tracker display source for the OpenGL ES 3.0 BEV & Camera AR viewfinders (Plan #134).
 *
 * Raw UART (`radar_raw_stream.bin`) and framed TI packets (`radar_frames.bin`) are NEVER modified
 * regardless of the active display mode.
 */
enum class TrackerSourceMode(
    val shortLabel: String,
    val fullLabel: String
) {
    /** Default: render hardware onboard TLV 3 tracks only (0% custom tracker CPU). */
    ONBOARD("Onb", "Onboard TLV3"),

    /** Render shared C++17 Dual-Path custom tracks (D* cyan dynamic + S* amber static). */
    CUSTOM("Cust", "Custom C++17"),

    /** Overlay Custom C++17 tracks alongside Onboard TLV 3 tracks for live A/B comparison. */
    DUAL("Dual", "Dual A/B");

    val needsCustomEngine: Boolean
        get() = this != ONBOARD

    fun next(): TrackerSourceMode {
        val all = entries
        return all[(ordinal + 1) % all.size]
    }
}
