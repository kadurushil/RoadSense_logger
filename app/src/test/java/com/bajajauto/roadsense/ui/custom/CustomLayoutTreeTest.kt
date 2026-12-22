package com.bajajauto.roadsense.ui.custom

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CustomLayoutTreeTest {

    @Test
    fun snapTemplates_produceExpectedLeafCountsAndBlankSlotsWhenNotPreserving() {
        for (template in SnapTemplate.entries) {
            val root = CustomLayoutTreeOps.applySnapTemplate(
                template = template,
                existingRoot = DefaultCustomLayouts.camRadarChartPreset().root,
                preservePanels = false,
                idPrefix = "t"
            )
            assertEquals(
                "Template ${template.name} leaf count mismatch",
                template.panelCount,
                CustomLayoutTreeOps.countLeaves(root)
            )
            assertTrue(
                "Template ${template.name} should have no non-empty panels when preservePanels=false",
                CustomLayoutTreeOps.orderedPanels(root).isEmpty()
            )
            assertEquals(
                "Template ${template.name} must respect MAX_PANELS",
                true,
                CustomLayoutTreeOps.countLeaves(root) <= CustomLayoutTreeOps.MAX_PANELS
            )
        }
    }

    @Test
    fun snapTemplates_preservePanelsInOrderAndDeduplicateSingletons() {
        // Construct a synthetic root containing duplicate RADAR_BEV singletons to verify dedup
        val dirtyRoot = CustomLayoutNode.Split(
            id = "s0",
            direction = SplitDirection.HORIZONTAL,
            ratio = 0.5f,
            first = CustomLayoutNode.Split(
                id = "s1",
                direction = SplitDirection.VERTICAL,
                ratio = 0.5f,
                first = CustomLayoutNode.Leaf("l1", CustomPanelType.RADAR_BEV),
                second = CustomLayoutNode.Leaf("l2", CustomPanelType.RADAR_BEV)
            ),
            second = CustomLayoutNode.Leaf("l3", CustomPanelType.IMU_MINI)
        )

        val quad = CustomLayoutTreeOps.applySnapTemplate(
            template = SnapTemplate.FOUR_QUAD_GRID,
            existingRoot = dirtyRoot,
            preservePanels = true,
            idPrefix = "q"
        )
        assertEquals(4, CustomLayoutTreeOps.countLeaves(quad))
        assertEquals(
            listOf(CustomPanelType.RADAR_BEV, CustomPanelType.IMU_MINI),
            CustomLayoutTreeOps.orderedPanels(quad)
        )

        // Preserving 3 panels into a 2-panel template truncates cleanly to first 2
        val twoSplit = CustomLayoutTreeOps.applySnapTemplate(
            template = SnapTemplate.TWO_SPLIT_65_35,
            existingRoot = DefaultCustomLayouts.camRadarChartPreset().root,
            preservePanels = true,
            idPrefix = "ts"
        )
        assertEquals(2, CustomLayoutTreeOps.countLeaves(twoSplit))
        assertEquals(
            listOf(CustomPanelType.RADAR_BEV, CustomPanelType.CAMERA_HUD),
            CustomLayoutTreeOps.orderedPanels(twoSplit)
        )
        assertEquals(0.65f, (twoSplit as CustomLayoutNode.Split).ratio, 1e-4f)
    }

    @Test
    fun splitLeaf_enforcesMaxPanelCapAndHardwareSingletonGuard() {
        val start = DefaultCustomLayouts.radarChartPreset().root // 2 panels: RADAR_BEV, SIGNAL_CHART

        // Reject duplicate hardware singleton
        val rejectedSingleton = CustomLayoutTreeOps.splitLeaf(
            root = start,
            leafId = "rc_right",
            direction = SplitDirection.VERTICAL,
            newPanelType = CustomPanelType.RADAR_BEV
        )
        assertEquals(start, rejectedSingleton)

        // Split to 3 panels (allowed)
        val three = CustomLayoutTreeOps.splitLeaf(
            root = start,
            leafId = "rc_right",
            direction = SplitDirection.VERTICAL,
            newPanelType = CustomPanelType.IMU_MINI
        )
        assertEquals(3, CustomLayoutTreeOps.countLeaves(three))

        // Split to 4 panels (allowed, non-singleton repeat is fine)
        val four = CustomLayoutTreeOps.splitLeaf(
            root = three,
            leafId = "rc_left",
            direction = SplitDirection.VERTICAL,
            newPanelType = CustomPanelType.IMU_MINI
        )
        assertEquals(4, CustomLayoutTreeOps.countLeaves(four))
        val fourIds = collectNodeIds(four)
        assertEquals(7, fourIds.size) // 4 leaves + 3 splits
        assertEquals(fourIds.size, fourIds.toSet().size)

        // Attempt 5th panel (must be a no-op)
        val capped = CustomLayoutTreeOps.splitLeaf(
            root = four,
            leafId = "rc_left",
            direction = SplitDirection.HORIZONTAL,
            newPanelType = CustomPanelType.GNSS_MINI
        )
        assertEquals(four, capped)
    }

    @Test
    fun splitLeaf_generatesUniqueIdsEvenAfterMultipleSplits() {
        var root: CustomLayoutNode = CustomLayoutNode.Leaf("l0", CustomPanelType.RADAR_BEV)
        root = CustomLayoutTreeOps.splitLeaf(root, "l0", SplitDirection.HORIZONTAL, CustomPanelType.EMPTY)
        root = CustomLayoutTreeOps.splitLeaf(root, "l0", SplitDirection.VERTICAL, CustomPanelType.EMPTY)
        root = CustomLayoutTreeOps.splitLeaf(root, "l0", SplitDirection.HORIZONTAL, CustomPanelType.EMPTY)
        val ids = collectNodeIds(root)
        assertEquals(7, ids.size) // 4 leaves + 3 splits, all unique
        assertEquals(ids.size, ids.toSet().size)
    }

    @Test
    fun removeLeaf_promotesSiblingAndProtectsLastRootLeaf() {
        val single = CustomLayoutNode.Leaf("only", CustomPanelType.RADAR_BEV)
        assertEquals(single, CustomLayoutTreeOps.removeLeaf(single, "only"))

        val preset = DefaultCustomLayouts.camRadarChartPreset().root
        val afterRemove = CustomLayoutTreeOps.removeLeaf(preset, "crc_rad")
        assertEquals(2, CustomLayoutTreeOps.countLeaves(afterRemove))
        val rootSplit = afterRemove as CustomLayoutNode.Split
        assertEquals(CustomPanelType.CAMERA_HUD, (rootSplit.first as CustomLayoutNode.Leaf).panelType)
        assertEquals(CustomPanelType.SIGNAL_CHART, (rootSplit.second as CustomLayoutNode.Leaf).panelType)
    }

    @Test
    fun replaceLeaf_blocksDuplicateSingletonButAllowsSelfAndNonSingleton() {
        val root = DefaultCustomLayouts.radarChartPreset().root
        assertFalse(CustomLayoutTreeOps.canAssignPanel(root, "rc_right", CustomPanelType.RADAR_BEV))
        assertTrue(CustomLayoutTreeOps.canAssignPanel(root, "rc_left", CustomPanelType.RADAR_BEV))
        assertTrue(CustomLayoutTreeOps.canAssignPanel(root, "rc_right", CustomPanelType.CAMERA_HUD))

        val blocked = CustomLayoutTreeOps.replaceLeaf(root, "rc_right", CustomPanelType.RADAR_BEV)
        assertEquals(root, blocked)

        val replaced = CustomLayoutTreeOps.replaceLeaf(root, "rc_right", CustomPanelType.TELEMETRY_SUMMARY)
        assertEquals(
            CustomPanelType.TELEMETRY_SUMMARY,
            CustomLayoutTreeOps.findLeaf(replaced, "rc_right")?.panelType
        )
    }

    @Test
    fun updateSplitRatio_clampsToAllowedRange() {
        val root = DefaultCustomLayouts.radarChartPreset().root
        val tooLow = CustomLayoutTreeOps.updateSplitRatio(root, "rc_root", 0.02f) as CustomLayoutNode.Split
        assertEquals(CustomLayoutTreeOps.MIN_SPLIT_RATIO, tooLow.ratio, 1e-4f)

        val tooHigh = CustomLayoutTreeOps.updateSplitRatio(root, "rc_root", 0.99f) as CustomLayoutNode.Split
        assertEquals(CustomLayoutTreeOps.MAX_SPLIT_RATIO, tooHigh.ratio, 1e-4f)

        val normal = CustomLayoutTreeOps.updateSplitRatio(root, "rc_root", 0.62f) as CustomLayoutNode.Split
        assertEquals(0.62f, normal.ratio, 1e-4f)
    }

    @Test
    fun jsonRoundTrip_preservesBuiltInsAndCustomPresets() {
        val custom = CustomLayoutPreset(
            id = "user_test_1",
            name = "Drive Quad",
            isBuiltIn = false,
            root = CustomLayoutTreeOps.applySnapTemplate(
                template = SnapTemplate.FOUR_QUAD_GRID,
                existingRoot = DefaultCustomLayouts.camRadarChartPreset().root,
                preservePanels = true,
                idPrefix = "u1"
            )
        )
        val input = DefaultCustomLayouts.builtIns + custom
        val encoded = CustomLayoutJson.encodePresets(input)
        val decoded = CustomLayoutJson.decodePresets(encoded)

        assertEquals(input.size, decoded.size)
        val decodedCustom = decoded.firstOrNull { it.id == "user_test_1" }
        assertNotNull(decodedCustom)
        assertEquals(custom, decodedCustom)
    }

    @Test
    fun jsonDecode_sanitizesUnknownPanelTypesDuplicateSingletonsAndOutOfRangeRatios() {
        val raw = """
            {
              "schemaVersion": 1,
              "presets": [
                {
                  "id": "custom_dirty",
                  "name": "Dirty Layout",
                  "isBuiltIn": false,
                  "root": {
                    "kind": "split",
                    "id": "s1",
                    "direction": "HORIZONTAL",
                    "ratio": 0.95,
                    "first": { "kind": "leaf", "id": "l1", "panelType": "RADAR_BEV" },
                    "second": {
                      "kind": "split",
                      "id": "s2",
                      "direction": "VERTICAL",
                      "ratio": 0.05,
                      "first": { "kind": "leaf", "id": "l2", "panelType": "RADAR_BEV" },
                      "second": { "kind": "leaf", "id": "l3", "panelType": "FUTURE_UNKNOWN_PANEL" }
                    }
                  }
                }
              ]
            }
        """.trimIndent()

        val decoded = CustomLayoutJson.decodePresets(raw)
        // All 3 built-in presets must still be present
        for (builtIn in DefaultCustomLayouts.builtIns) {
            assertTrue(decoded.any { it.id == builtIn.id })
        }
        val dirty = decoded.first { it.id == "custom_dirty" }.root as CustomLayoutNode.Split
        assertEquals(CustomLayoutTreeOps.MAX_SPLIT_RATIO, dirty.ratio, 1e-4f)
        val right = dirty.second as CustomLayoutNode.Split
        assertEquals(CustomLayoutTreeOps.MIN_SPLIT_RATIO, right.ratio, 1e-4f)
        assertEquals(CustomPanelType.RADAR_BEV, (dirty.first as CustomLayoutNode.Leaf).panelType)
        assertEquals(CustomPanelType.EMPTY, (right.first as CustomLayoutNode.Leaf).panelType)
        assertEquals(CustomPanelType.EMPTY, (right.second as CustomLayoutNode.Leaf).panelType)
    }

    @Test
    fun jsonDecode_fallsBackToBuiltInsOnCorruptOrBlankInput() {
        assertEquals(DefaultCustomLayouts.builtIns, CustomLayoutJson.decodePresets(null))
        assertEquals(DefaultCustomLayouts.builtIns, CustomLayoutJson.decodePresets(""))
        assertEquals(DefaultCustomLayouts.builtIns, CustomLayoutJson.decodePresets("{not valid json!!!"))
        assertEquals(DefaultCustomLayouts.builtIns, CustomLayoutJson.decodePresets("{\"schemaVersion\":1}"))
    }

    private fun collectNodeIds(node: CustomLayoutNode): List<String> = when (node) {
        is CustomLayoutNode.Leaf -> listOf(node.id)
        is CustomLayoutNode.Split -> listOf(node.id) + collectNodeIds(node.first) + collectNodeIds(node.second)
    }
}
