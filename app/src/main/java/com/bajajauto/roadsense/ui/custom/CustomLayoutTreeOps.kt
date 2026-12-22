package com.bajajauto.roadsense.ui.custom

/**
 * Pure, immutable binary split-tree operations for the Custom Cockpit Card (Plan #138).
 * Enforces max 4 panels and hardware singleton caps (at most 1 Camera, 1 Radar, 1 Chart).
 */
object CustomLayoutTreeOps {
    const val MAX_PANELS: Int = 4
    const val MIN_SPLIT_RATIO: Float = 0.20f
    const val MAX_SPLIT_RATIO: Float = 0.80f

    fun clampRatio(ratio: Float): Float = ratio.coerceIn(MIN_SPLIT_RATIO, MAX_SPLIT_RATIO)

    fun countLeaves(node: CustomLayoutNode): Int = when (node) {
        is CustomLayoutNode.Leaf -> 1
        is CustomLayoutNode.Split -> countLeaves(node.first) + countLeaves(node.second)
    }

    fun usedSingletonTypes(node: CustomLayoutNode): Set<CustomPanelType> {
        val result = mutableSetOf<CustomPanelType>()
        fun walk(n: CustomLayoutNode) {
            when (n) {
                is CustomLayoutNode.Leaf -> if (n.panelType.isHardwareSingleton) result.add(n.panelType)
                is CustomLayoutNode.Split -> {
                    walk(n.first)
                    walk(n.second)
                }
            }
        }
        walk(node)
        return result
    }

    fun containsPanelType(node: CustomLayoutNode, type: CustomPanelType): Boolean = when (node) {
        is CustomLayoutNode.Leaf -> node.panelType == type
        is CustomLayoutNode.Split -> containsPanelType(node.first, type) || containsPanelType(node.second, type)
    }

    /** Returns non-EMPTY panels in visual left-to-right, top-to-bottom traversal order. */
    fun orderedPanels(node: CustomLayoutNode): List<CustomPanelType> {
        val list = mutableListOf<CustomPanelType>()
        fun walk(n: CustomLayoutNode) {
            when (n) {
                is CustomLayoutNode.Leaf -> if (n.panelType != CustomPanelType.EMPTY) list.add(n.panelType)
                is CustomLayoutNode.Split -> {
                    walk(n.first)
                    walk(n.second)
                }
            }
        }
        walk(node)
        return list
    }

    fun findLeaf(node: CustomLayoutNode, leafId: String): CustomLayoutNode.Leaf? = when (node) {
        is CustomLayoutNode.Leaf -> if (node.id == leafId) node else null
        is CustomLayoutNode.Split -> findLeaf(node.first, leafId) ?: findLeaf(node.second, leafId)
    }

    /**
     * Checks whether [candidate] can be assigned to [targetLeafId] without creating a
     * duplicate hardware singleton (`CAMERA_HUD`, `RADAR_BEV`, or `SIGNAL_CHART`).
     */
    fun canAssignPanel(
        root: CustomLayoutNode,
        targetLeafId: String,
        candidate: CustomPanelType
    ): Boolean {
        if (!candidate.isHardwareSingleton) return true
        val existing = findLeaf(root, targetLeafId)
        if (existing?.panelType == candidate) return true
        return candidate !in usedSingletonTypes(root)
    }

    /**
     * Instantiates one of the 8 Windows 11 Snap-style templates.
     * When [preservePanels] is true, existing non-empty panels fill slots in order (deduplicating
     * hardware singletons); any remaining slots become [CustomPanelType.EMPTY].
     */
    fun applySnapTemplate(
        template: SnapTemplate,
        existingRoot: CustomLayoutNode?,
        preservePanels: Boolean,
        idPrefix: String = "snap"
    ): CustomLayoutNode {
        val slots = MutableList(template.panelCount) { CustomPanelType.EMPTY }
        if (preservePanels && existingRoot != null) {
            val seenSingletons = mutableSetOf<CustomPanelType>()
            var slotIdx = 0
            for (panel in orderedPanels(existingRoot)) {
                if (slotIdx >= slots.size) break
                if (panel.isHardwareSingleton && !seenSingletons.add(panel)) continue
                slots[slotIdx++] = panel
            }
        }
        var seq = 0
        fun leaf(idx: Int) = CustomLayoutNode.Leaf("${idPrefix}_l${++seq}", slots[idx])
        fun split(dir: SplitDirection, ratio: Float, a: CustomLayoutNode, b: CustomLayoutNode) =
            CustomLayoutNode.Split("${idPrefix}_s${++seq}", dir, clampRatio(ratio), a, b)

        return when (template) {
            SnapTemplate.TWO_SPLIT_50_50 ->
                split(SplitDirection.HORIZONTAL, 0.50f, leaf(0), leaf(1))

            SnapTemplate.TWO_SPLIT_65_35 ->
                split(SplitDirection.HORIZONTAL, 0.65f, leaf(0), leaf(1))

            SnapTemplate.TWO_STACKED ->
                split(SplitDirection.VERTICAL, 0.50f, leaf(0), leaf(1))

            SnapTemplate.THREE_LEFT_TWO_RIGHT ->
                split(
                    SplitDirection.HORIZONTAL,
                    0.50f,
                    leaf(0),
                    split(SplitDirection.VERTICAL, 0.50f, leaf(1), leaf(2))
                )

            SnapTemplate.THREE_TWO_LEFT_ONE_RIGHT ->
                split(
                    SplitDirection.HORIZONTAL,
                    0.50f,
                    split(SplitDirection.VERTICAL, 0.50f, leaf(0), leaf(1)),
                    leaf(2)
                )

            SnapTemplate.THREE_COLUMNS ->
                split(
                    SplitDirection.HORIZONTAL,
                    0.33f,
                    leaf(0),
                    split(SplitDirection.HORIZONTAL, 0.50f, leaf(1), leaf(2))
                )

            SnapTemplate.THREE_TWO_TOP_ONE_BOT ->
                split(
                    SplitDirection.VERTICAL,
                    0.55f,
                    split(SplitDirection.HORIZONTAL, 0.50f, leaf(0), leaf(1)),
                    leaf(2)
                )

            SnapTemplate.FOUR_QUAD_GRID ->
                split(
                    SplitDirection.HORIZONTAL,
                    0.50f,
                    split(SplitDirection.VERTICAL, 0.50f, leaf(0), leaf(2)),
                    split(SplitDirection.VERTICAL, 0.50f, leaf(1), leaf(3))
                )
        }
    }

    /** Generates a unique node ID not already present in [root]. */
    private fun nextUniqueId(root: CustomLayoutNode, prefix: String): String {
        val existing = mutableSetOf<String>()
        fun walk(n: CustomLayoutNode) {
            existing.add(n.id)
            if (n is CustomLayoutNode.Split) {
                walk(n.first)
                walk(n.second)
            }
        }
        walk(root)
        var counter = 1
        while ("${prefix}_$counter" in existing) {
            counter++
        }
        return "${prefix}_$counter"
    }

    /**
     * Splits [leafId] into two halves along [direction], placing [newPanelType] in the second half.
     * No-op if [MAX_PANELS] is already reached or if [newPanelType] violates singleton caps.
     */
    fun splitLeaf(
        root: CustomLayoutNode,
        leafId: String,
        direction: SplitDirection,
        newPanelType: CustomPanelType = CustomPanelType.EMPTY
    ): CustomLayoutNode {
        if (countLeaves(root) >= MAX_PANELS) return root
        if (newPanelType.isHardwareSingleton && newPanelType in usedSingletonTypes(root)) return root
        val splitId = nextUniqueId(root, "sp")
        val newLeafId = nextUniqueId(root, "lf")

        fun replace(node: CustomLayoutNode): CustomLayoutNode = when (node) {
            is CustomLayoutNode.Leaf -> {
                if (node.id == leafId) {
                    CustomLayoutNode.Split(
                        id = splitId,
                        direction = direction,
                        ratio = 0.50f,
                        first = node,
                        second = CustomLayoutNode.Leaf(id = newLeafId, panelType = newPanelType)
                    )
                } else {
                    node
                }
            }
            is CustomLayoutNode.Split -> node.copy(
                first = replace(node.first),
                second = replace(node.second)
            )
        }
        return replace(root)
    }

    /**
     * Removes [leafId] and promotes its sibling. No-op when only 1 leaf remains.
     */
    fun removeLeaf(root: CustomLayoutNode, leafId: String): CustomLayoutNode {
        if (countLeaves(root) <= 1) return root
        fun prune(node: CustomLayoutNode): CustomLayoutNode? = when (node) {
            is CustomLayoutNode.Leaf -> if (node.id == leafId) null else node
            is CustomLayoutNode.Split -> {
                val left = prune(node.first)
                val right = prune(node.second)
                when {
                    left == null -> right
                    right == null -> left
                    else -> node.copy(first = left, second = right)
                }
            }
        }
        return prune(root) ?: root
    }

    /**
     * Replaces the panel assigned to [leafId]. No-op if [newPanelType] violates singleton caps.
     */
    fun replaceLeaf(
        root: CustomLayoutNode,
        leafId: String,
        newPanelType: CustomPanelType
    ): CustomLayoutNode {
        if (!canAssignPanel(root, leafId, newPanelType)) return root
        fun update(node: CustomLayoutNode): CustomLayoutNode = when (node) {
            is CustomLayoutNode.Leaf -> if (node.id == leafId) node.copy(panelType = newPanelType) else node
            is CustomLayoutNode.Split -> node.copy(
                first = update(node.first),
                second = update(node.second)
            )
        }
        return update(root)
    }

    /** Updates the split ratio for [splitId], clamped strictly to `[MIN_SPLIT_RATIO, MAX_SPLIT_RATIO]`. */
    fun updateSplitRatio(
        root: CustomLayoutNode,
        splitId: String,
        newRatio: Float
    ): CustomLayoutNode {
        val clamped = clampRatio(newRatio)
        fun update(node: CustomLayoutNode): CustomLayoutNode = when (node) {
            is CustomLayoutNode.Leaf -> node
            is CustomLayoutNode.Split -> {
                if (node.id == splitId) {
                    node.copy(ratio = clamped)
                } else {
                    node.copy(first = update(node.first), second = update(node.second))
                }
            }
        }
        return update(root)
    }
}
