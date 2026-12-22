package com.bajajauto.roadsense.ui.custom

import androidx.compose.runtime.Immutable

/**
 * Panel types available inside the Foxglove-style Custom Cockpit Card (Plan #138).
 *
 * Hardware singletons ([isHardwareSingleton] = true) own a dedicated Android HWC2
 * `SurfaceView` / `GLSurfaceView` plane and are capped at 1 instance per layout so
 * concurrent hardware surfaces stay `<= 3` (1 Camera + 2 GL).
 */
enum class CustomPanelType(
    val title: String,
    val shortLabel: String,
    val description: String,
    val isHardwareSingleton: Boolean,
    val sourceTabName: String?
) {
    EMPTY(
        title = "Empty Slot",
        shortLabel = "Empty",
        description = "Tap to place a panel here",
        isHardwareSingleton = false,
        sourceTabName = null
    ),
    RADAR_BEV(
        title = "Radar 3D / 2D BEV",
        shortLabel = "Radar",
        description = "Mirrors Radar tab OpenGL ES 3.0 plot & layers",
        isHardwareSingleton = true,
        sourceTabName = "RADAR"
    ),
    SIGNAL_CHART(
        title = "Live Signal Chart",
        shortLabel = "Chart",
        description = "Mirrors Chart tab signals, layout & time window",
        isHardwareSingleton = true,
        sourceTabName = "CHART"
    ),
    CAMERA_HUD(
        title = "Camera + Radar HUD",
        shortLabel = "Camera",
        description = "Mirrors Camera viewfinder, Vision & Radar overlay",
        isHardwareSingleton = true,
        sourceTabName = "CAMERA"
    ),
    TELEMETRY_SUMMARY(
        title = "ADAS & Ego Telemetry",
        shortLabel = "Telem",
        description = "Compact FCW/ACC, ego speed & custom tracker ms",
        isHardwareSingleton = false,
        sourceTabName = "RADAR"
    ),
    IMU_MINI(
        title = "IMU Attitude & Gyro",
        shortLabel = "IMU",
        description = "Live pitch, roll, yaw, accel & gyro rates",
        isHardwareSingleton = false,
        sourceTabName = "IMU"
    ),
    GNSS_MINI(
        title = "GNSS Speed & Fix",
        shortLabel = "GNSS",
        description = "Ground speed, SVs, accuracy & coordinates",
        isHardwareSingleton = false,
        sourceTabName = "GNSS"
    ),
    CAN_MINI(
        title = "VCU CAN & CANedge",
        shortLabel = "CAN",
        description = "Vehicle speed, yaw, brake/gear & CANedge status",
        isHardwareSingleton = false,
        sourceTabName = "CANEDGE"
    );

    companion object {
        fun fromNameOrEmpty(name: String?): CustomPanelType {
            if (name.isNullOrBlank()) return EMPTY
            return entries.firstOrNull { it.name == name } ?: EMPTY
        }
    }
}

enum class SplitDirection {
    HORIZONTAL, // Side-by-side (Row)
    VERTICAL    // Stacked top/bottom (Column)
}

/**
 * Immutable binary split-tree node representing a disjoint multi-panel layout.
 */
@Immutable
sealed interface CustomLayoutNode {
    val id: String

    @Immutable
    data class Leaf(
        override val id: String,
        val panelType: CustomPanelType
    ) : CustomLayoutNode

    @Immutable
    data class Split(
        override val id: String,
        val direction: SplitDirection,
        val ratio: Float = 0.5f,
        val first: CustomLayoutNode,
        val second: CustomLayoutNode
    ) : CustomLayoutNode
}

@Immutable
data class CustomLayoutPreset(
    val id: String,
    val name: String,
    val root: CustomLayoutNode,
    val isBuiltIn: Boolean = false
)

/**
 * Windows 11 Snap-style visual layout templates (2, 3, and 4 panels).
 */
enum class SnapTemplate(
    val label: String,
    val panelCount: Int
) {
    TWO_SPLIT_50_50("50 / 50", 2),
    TWO_SPLIT_65_35("65 / 35", 2),
    TWO_STACKED("Top / Bot", 2),
    THREE_LEFT_TWO_RIGHT("1L + 2R", 3),
    THREE_TWO_LEFT_ONE_RIGHT("2L + 1R", 3),
    THREE_COLUMNS("3 Cols", 3),
    THREE_TWO_TOP_ONE_BOT("2T + 1B", 3),
    FOUR_QUAD_GRID("2×2 Grid", 4)
}

object DefaultCustomLayouts {
    const val PRESET_RADAR_CHART_ID = "builtin_radar_chart"
    const val PRESET_CAM_RADAR_CHART_ID = "builtin_cam_radar_chart"
    const val PRESET_RADAR_TELEM_ID = "builtin_radar_telem"

    fun radarChartPreset(): CustomLayoutPreset = CustomLayoutPreset(
        id = PRESET_RADAR_CHART_ID,
        name = "Radar + Chart",
        isBuiltIn = true,
        root = CustomLayoutNode.Split(
            id = "rc_root",
            direction = SplitDirection.HORIZONTAL,
            ratio = 0.55f,
            first = CustomLayoutNode.Leaf("rc_left", CustomPanelType.RADAR_BEV),
            second = CustomLayoutNode.Leaf("rc_right", CustomPanelType.SIGNAL_CHART)
        )
    )

    fun camRadarChartPreset(): CustomLayoutPreset = CustomLayoutPreset(
        id = PRESET_CAM_RADAR_CHART_ID,
        name = "Cam+Rad+Ch",
        isBuiltIn = true,
        root = CustomLayoutNode.Split(
            id = "crc_root",
            direction = SplitDirection.HORIZONTAL,
            ratio = 0.45f,
            first = CustomLayoutNode.Leaf("crc_cam", CustomPanelType.CAMERA_HUD),
            second = CustomLayoutNode.Split(
                id = "crc_right",
                direction = SplitDirection.VERTICAL,
                ratio = 0.55f,
                first = CustomLayoutNode.Leaf("crc_rad", CustomPanelType.RADAR_BEV),
                second = CustomLayoutNode.Leaf("crc_chart", CustomPanelType.SIGNAL_CHART)
            )
        )
    )

    fun radarTelemPreset(): CustomLayoutPreset = CustomLayoutPreset(
        id = PRESET_RADAR_TELEM_ID,
        name = "Radar + Telem",
        isBuiltIn = true,
        root = CustomLayoutNode.Split(
            id = "rt_root",
            direction = SplitDirection.HORIZONTAL,
            ratio = 0.65f,
            first = CustomLayoutNode.Leaf("rt_rad", CustomPanelType.RADAR_BEV),
            second = CustomLayoutNode.Split(
                id = "rt_right",
                direction = SplitDirection.VERTICAL,
                ratio = 0.50f,
                first = CustomLayoutNode.Leaf("rt_imu", CustomPanelType.IMU_MINI),
                second = CustomLayoutNode.Leaf("rt_can", CustomPanelType.CAN_MINI)
            )
        )
    )

    val builtIns: List<CustomLayoutPreset> = listOf(
        radarChartPreset(),
        camRadarChartPreset(),
        radarTelemPreset()
    )

    fun builtInById(id: String): CustomLayoutPreset? = builtIns.firstOrNull { it.id == id }
}
