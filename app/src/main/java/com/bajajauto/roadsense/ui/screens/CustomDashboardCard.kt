package com.bajajauto.roadsense.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DashboardCustomize
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Fullscreen
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Save
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.SwapHoriz
import androidx.compose.material.icons.filled.VerticalSplit
import androidx.compose.material.icons.filled.HorizontalSplit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.bajajauto.roadsense.ui.CockpitTab
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.custom.CustomLayoutNode
import com.bajajauto.roadsense.ui.custom.CustomLayoutTreeOps
import com.bajajauto.roadsense.ui.custom.CustomPanelType
import com.bajajauto.roadsense.ui.custom.SnapTemplate
import com.bajajauto.roadsense.ui.custom.SplitDirection
import com.bajajauto.roadsense.ui.custom.panels.CustomPanelHost
import kotlin.math.roundToInt

private val TOOLBAR_BG = Color(0xFF0D1117)
private val HAIRLINE_COLOR = Color(0xFF1F2A38)
private val GHOST_CYAN = Color(0xFF00E5FF)

/**
 * Foxglove-style customizable multi-panel cockpit tab (Plan #138).
 *
 * - Drive Mode (`isEditMode = false`): Zero-chrome live views mirroring main-tab settings,
 *   thin 2 dp non-draggable hairlines so bumpy drives never shift layouts.
 * - Edit Mode (`isEditMode = true`): 12 dp draggable cyan ghost-line resize handles (commits
 *   ratio only on drag release to prevent 60 Hz SurfaceView flicker), per-panel action bar
 *   (`Swap`, `Config`, `Split H`, `Split V`, `Remove`), Windows 11 Snap Layout visual picker,
 *   and named preset saving.
 *
 * IMPORTANT: The split tree container background MUST stay transparent so `CAMERA_HUD` leaves
 * punch cleanly through to `MainActivity`'s persistent `AutoFitSurfaceView`.
 */
@Composable
fun CustomDashboardCard(
    viewModel: RadarViewModel,
    isCurrentTabProvider: () -> Boolean,
    onJumpToTab: (CockpitTab) -> Unit,
    modifier: Modifier = Modifier
) {
    val presets by viewModel.customLayouts.collectAsState()
    val activePreset by viewModel.activeCustomLayout.collectAsState()
    val isLandscape = LocalConfiguration.current.orientation == android.content.res.Configuration.ORIENTATION_LANDSCAPE

    var isEditMode by rememberSaveable { mutableStateOf(false) }
    var showSnapPicker by remember { mutableStateOf(false) }
    var showSaveDialog by remember { mutableStateOf(false) }
    var pickingLeafId by remember { mutableStateOf<String?>(null) }

    Column(modifier = modifier.fillMaxSize()) {
        // Slim 30 dp control strip (opaque dark bar above transparent camera-safe tree)
        Surface(
            color = TOOLBAR_BG,
            modifier = Modifier
                .fillMaxWidth()
                .height(32.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
                modifier = Modifier
                    .fillMaxSize()
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 6.dp)
            ) {
                for (preset in presets) {
                    val selected = preset.id == activePreset.id
                    CustomToolbarChip(
                        label = preset.name,
                        selected = selected,
                        selectedBg = Color(0xFF0E3A4A),
                        selectedFg = GHOST_CYAN,
                        onClick = { viewModel.selectCustomLayout(preset.id) }
                    )
                }

                CustomToolbarIconChip(
                    icon = Icons.Default.DashboardCustomize,
                    label = "Layouts",
                    selected = false,
                    onClick = { showSnapPicker = true }
                )

                CustomToolbarIconChip(
                    icon = Icons.Default.Edit,
                    label = if (isEditMode) "Done" else "Edit",
                    selected = isEditMode,
                    selectedBg = Color(0xFF4A2E00),
                    selectedFg = Color(0xFFFFD54F),
                    onClick = { isEditMode = !isEditMode }
                )

                if (isEditMode) {
                    CustomToolbarIconChip(
                        icon = Icons.Default.Save,
                        label = "Save As",
                        selected = false,
                        onClick = { showSaveDialog = true }
                    )
                    CustomToolbarIconChip(
                        icon = Icons.Default.Refresh,
                        label = "Reset",
                        selected = false,
                        onClick = { viewModel.resetActiveCustomLayout() }
                    )
                    if (!activePreset.isBuiltIn) {
                        CustomToolbarIconChip(
                            icon = Icons.Default.Delete,
                            label = "Del",
                            selected = false,
                            unselectedFg = Color(0xFFFF8A80),
                            onClick = { viewModel.deleteCustomLayout(activePreset.id) }
                        )
                    }
                }

                CustomToolbarIconChip(
                    icon = Icons.Default.Fullscreen,
                    label = "Full",
                    selected = false,
                    onClick = { viewModel.setCustomFullScreen(true) }
                )
            }
        }

        // Transparent split-tree container (leaves supply their own opaque backgrounds except CAMERA_HUD)
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            CustomSplitTreeView(
                root = activePreset.root,
                node = activePreset.root,
                isEditMode = isEditMode,
                isLandscape = isLandscape,
                isFullscreen = false,
                isTabActive = isCurrentTabProvider(),
                viewModel = viewModel,
                onPickPanelForLeaf = { leafId -> pickingLeafId = leafId },
                onJumpToTab = onJumpToTab,
                modifier = Modifier.fillMaxSize()
            )
        }
    }

    if (showSnapPicker) {
        SnapTemplatePickerDialog(
            onDismiss = { showSnapPicker = false },
            onSelectTemplate = { template, preserve ->
                viewModel.applyCustomSnapTemplate(template, preserve)
                showSnapPicker = false
                isEditMode = true
            }
        )
    }

    if (showSaveDialog) {
        SaveCustomPresetDialog(
            defaultName = "Custom ${presets.count { !it.isBuiltIn } + 1}",
            onDismiss = { showSaveDialog = false },
            onSave = { name ->
                viewModel.saveCustomLayoutAs(name)
                showSaveDialog = false
            }
        )
    }

    pickingLeafId?.let { leafId ->
        PanelTypePickerDialog(
            root = activePreset.root,
            targetLeafId = leafId,
            onDismiss = { pickingLeafId = null },
            onSelect = { panelType ->
                viewModel.replaceCustomPanel(leafId, panelType)
                pickingLeafId = null
            }
        )
    }
}

/**
 * Recursive binary split-tree renderer shared by both [CustomDashboardCard] and `FullscreenCustomCockpit`.
 * Keeps root transparent so `CAMERA_HUD` leaves reveal the underlying `AutoFitSurfaceView`.
 */
@Composable
fun CustomSplitTreeView(
    root: CustomLayoutNode,
    node: CustomLayoutNode,
    isEditMode: Boolean,
    isLandscape: Boolean,
    isFullscreen: Boolean,
    isTabActive: Boolean,
    viewModel: RadarViewModel,
    onPickPanelForLeaf: (leafId: String) -> Unit,
    onJumpToTab: (CockpitTab) -> Unit,
    modifier: Modifier = Modifier
) {
    when (node) {
        is CustomLayoutNode.Leaf -> {
            val totalLeaves = CustomLayoutTreeOps.countLeaves(root)
            val canSplit = totalLeaves < CustomLayoutTreeOps.MAX_PANELS
            val canRemove = totalLeaves > 1
            Box(modifier = modifier.fillMaxSize()) {
                CustomPanelHost(
                    panelType = node.panelType,
                    viewModel = viewModel,
                    isLandscape = isLandscape,
                    isFullscreen = isFullscreen,
                    isTabActive = isTabActive,
                    onEmptySlotTap = { onPickPanelForLeaf(node.id) },
                    modifier = Modifier.fillMaxSize()
                )

                if (isEditMode) {
                    LeafEditOverlayHeader(
                        leaf = node,
                        canSplit = canSplit,
                        canRemove = canRemove,
                        onSwap = { onPickPanelForLeaf(node.id) },
                        onOpenConfig = node.panelType.sourceTabName?.let { tabName ->
                            CockpitTab.entries.firstOrNull { it.name == tabName }?.let { tab ->
                                { onJumpToTab(tab) }
                            }
                        },
                        onSplitHorizontal = { viewModel.splitCustomPanel(node.id, SplitDirection.HORIZONTAL) },
                        onSplitVertical = { viewModel.splitCustomPanel(node.id, SplitDirection.VERTICAL) },
                        onRemove = { viewModel.removeCustomPanel(node.id) },
                        modifier = Modifier.align(Alignment.TopCenter)
                    )
                }
            }
        }

        is CustomLayoutNode.Split -> {
            val density = LocalDensity.current
            val handleThicknessDp = if (isEditMode) 12.dp else 2.dp
            var isDragging by remember(node.id) { mutableStateOf(false) }
            var previewRatio by remember(node.id) { mutableFloatStateOf(node.ratio) }

            BoxWithConstraints(modifier = modifier.fillMaxSize()) {
                val totalPx = with(density) {
                    if (node.direction == SplitDirection.HORIZONTAL) maxWidth.toPx() else maxHeight.toPx()
                }.coerceAtLeast(1f)
                val firstWeight = node.ratio.coerceIn(
                    CustomLayoutTreeOps.MIN_SPLIT_RATIO,
                    CustomLayoutTreeOps.MAX_SPLIT_RATIO
                )
                val secondWeight = (1f - firstWeight).coerceAtLeast(0.05f)

                if (node.direction == SplitDirection.HORIZONTAL) {
                    Row(modifier = Modifier.fillMaxSize()) {
                        CustomSplitTreeView(
                            root = root,
                            node = node.first,
                            isEditMode = isEditMode,
                            isLandscape = isLandscape,
                            isFullscreen = isFullscreen,
                            isTabActive = isTabActive,
                            viewModel = viewModel,
                            onPickPanelForLeaf = onPickPanelForLeaf,
                            onJumpToTab = onJumpToTab,
                            modifier = Modifier
                                .weight(firstWeight)
                                .fillMaxHeight()
                        )

                        SplitResizeHandle(
                            direction = SplitDirection.HORIZONTAL,
                            isEditMode = isEditMode,
                            isDragging = isDragging,
                            thicknessDp = handleThicknessDp,
                            splitId = node.id,
                            committedRatio = firstWeight,
                            totalSpanPx = totalPx,
                            onDragStart = {
                                previewRatio = firstWeight
                                isDragging = true
                            },
                            onDragRatio = { r -> previewRatio = r },
                            onDragEnd = { finalRatio ->
                                isDragging = false
                                previewRatio = finalRatio
                                viewModel.resizeCustomSplit(node.id, finalRatio)
                            },
                            onDragCancel = {
                                isDragging = false
                            }
                        )

                        CustomSplitTreeView(
                            root = root,
                            node = node.second,
                            isEditMode = isEditMode,
                            isLandscape = isLandscape,
                            isFullscreen = isFullscreen,
                            isTabActive = isTabActive,
                            viewModel = viewModel,
                            onPickPanelForLeaf = onPickPanelForLeaf,
                            onJumpToTab = onJumpToTab,
                            modifier = Modifier
                                .weight(secondWeight)
                                .fillMaxHeight()
                        )
                    }
                } else {
                    Column(modifier = Modifier.fillMaxSize()) {
                        CustomSplitTreeView(
                            root = root,
                            node = node.first,
                            isEditMode = isEditMode,
                            isLandscape = isLandscape,
                            isFullscreen = isFullscreen,
                            isTabActive = isTabActive,
                            viewModel = viewModel,
                            onPickPanelForLeaf = onPickPanelForLeaf,
                            onJumpToTab = onJumpToTab,
                            modifier = Modifier
                                .weight(firstWeight)
                                .fillMaxWidth()
                        )

                        SplitResizeHandle(
                            direction = SplitDirection.VERTICAL,
                            isEditMode = isEditMode,
                            isDragging = isDragging,
                            thicknessDp = handleThicknessDp,
                            splitId = node.id,
                            committedRatio = firstWeight,
                            totalSpanPx = totalPx,
                            onDragStart = {
                                previewRatio = firstWeight
                                isDragging = true
                            },
                            onDragRatio = { r -> previewRatio = r },
                            onDragEnd = { finalRatio ->
                                isDragging = false
                                previewRatio = finalRatio
                                viewModel.resizeCustomSplit(node.id, finalRatio)
                            },
                            onDragCancel = {
                                isDragging = false
                            }
                        )

                        CustomSplitTreeView(
                            root = root,
                            node = node.second,
                            isEditMode = isEditMode,
                            isLandscape = isLandscape,
                            isFullscreen = isFullscreen,
                            isTabActive = isTabActive,
                            viewModel = viewModel,
                            onPickPanelForLeaf = onPickPanelForLeaf,
                            onJumpToTab = onJumpToTab,
                            modifier = Modifier
                                .weight(secondWeight)
                                .fillMaxWidth()
                        )
                    }
                }

                // Cyan ghost preview line rendered strictly during drag (zero SurfaceView mutation)
                if (isDragging) {
                    val ghostPx = (previewRatio * totalPx).roundToInt()
                    if (node.direction == SplitDirection.HORIZONTAL) {
                        Box(
                            modifier = Modifier
                                .offset { IntOffset(ghostPx - 1, 0) }
                                .width(3.dp)
                                .fillMaxHeight()
                                .background(GHOST_CYAN)
                        )
                    } else {
                        Box(
                            modifier = Modifier
                                .offset { IntOffset(0, ghostPx - 1) }
                                .height(3.dp)
                                .fillMaxWidth()
                                .background(GHOST_CYAN)
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun SplitResizeHandle(
    direction: SplitDirection,
    isEditMode: Boolean,
    isDragging: Boolean,
    thicknessDp: androidx.compose.ui.unit.Dp,
    splitId: String,
    committedRatio: Float,
    totalSpanPx: Float,
    onDragStart: () -> Unit,
    onDragRatio: (Float) -> Unit,
    onDragEnd: (Float) -> Unit,
    onDragCancel: () -> Unit
) {
    val bg = when {
        isDragging -> GHOST_CYAN.copy(alpha = 0.35f)
        isEditMode -> Color(0xFF162534)
        else -> HAIRLINE_COLOR
    }
    val gripColor = if (isDragging) GHOST_CYAN else Color(0xFF4DD0E1).copy(alpha = 0.75f)
    val baseModifier = if (direction == SplitDirection.HORIZONTAL) {
        Modifier
            .width(thicknessDp)
            .fillMaxHeight()
    } else {
        Modifier
            .height(thicknessDp)
            .fillMaxWidth()
    }

    val latestCommittedRatio by rememberUpdatedState(committedRatio)
    val latestTotalSpanPx by rememberUpdatedState(totalSpanPx)
    val latestOnDragStart by rememberUpdatedState(onDragStart)
    val latestOnDragRatio by rememberUpdatedState(onDragRatio)
    val latestOnDragEnd by rememberUpdatedState(onDragEnd)
    val latestOnDragCancel by rememberUpdatedState(onDragCancel)

    val dragModifier = if (isEditMode) {
        Modifier.pointerInput(splitId, direction) {
            var accumRatio = latestCommittedRatio
            detectDragGestures(
                onDragStart = {
                    accumRatio = latestCommittedRatio
                    latestOnDragStart()
                },
                onDragCancel = { latestOnDragCancel() },
                onDragEnd = { latestOnDragEnd(accumRatio) },
                onDrag = { change, dragAmount ->
                    change.consume()
                    val span = latestTotalSpanPx.coerceAtLeast(1f)
                    val deltaPx = if (direction == SplitDirection.HORIZONTAL) dragAmount.x else dragAmount.y
                    accumRatio = CustomLayoutTreeOps.clampRatio(accumRatio + deltaPx / span)
                    latestOnDragRatio(accumRatio)
                }
            )
        }
    } else {
        Modifier
    }

    Box(
        contentAlignment = Alignment.Center,
        modifier = baseModifier
            .background(bg)
            .then(dragModifier)
    ) {
        if (isEditMode) {
            Box(
                modifier = if (direction == SplitDirection.HORIZONTAL) {
                    Modifier
                        .width(2.dp)
                        .height(34.dp)
                        .background(gripColor, RoundedCornerShape(1.dp))
                } else {
                    Modifier
                        .height(2.dp)
                        .width(34.dp)
                        .background(gripColor, RoundedCornerShape(1.dp))
                }
            )
        }
    }
}

@Composable
private fun LeafEditOverlayHeader(
    leaf: CustomLayoutNode.Leaf,
    canSplit: Boolean,
    canRemove: Boolean,
    onSwap: () -> Unit,
    onOpenConfig: (() -> Unit)?,
    onSplitHorizontal: () -> Unit,
    onSplitVertical: () -> Unit,
    onRemove: () -> Unit,
    modifier: Modifier = Modifier
) {
    Surface(
        color = Color(0xFF0A1018).copy(alpha = 0.88f),
        border = BorderStroke(1.dp, GHOST_CYAN.copy(alpha = 0.45f)),
        shape = RoundedCornerShape(bottomStart = 6.dp, bottomEnd = 6.dp),
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = 2.dp)
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(2.dp),
            modifier = Modifier
                .fillMaxWidth()
                .height(26.dp)
                .padding(horizontal = 6.dp)
        ) {
            Text(
                text = leaf.panelType.shortLabel,
                color = GHOST_CYAN,
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                softWrap = false,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )

            MiniEditIconBtn(Icons.Default.SwapHoriz, "Swap Panel", onClick = onSwap)
            if (onOpenConfig != null) {
                MiniEditIconBtn(Icons.Default.Settings, "Configure in main tab", onClick = onOpenConfig)
            }
            if (canSplit) {
                MiniEditIconBtn(Icons.Default.HorizontalSplit, "Split Side-by-Side", onClick = onSplitHorizontal)
                MiniEditIconBtn(Icons.Default.VerticalSplit, "Split Top/Bottom", onClick = onSplitVertical)
            }
            if (canRemove) {
                MiniEditIconBtn(Icons.Default.Close, "Remove Panel", tint = Color(0xFFFF8A80), onClick = onRemove)
            }
        }
    }
}

@Composable
private fun MiniEditIconBtn(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    contentDescription: String,
    tint: Color = Color(0xFFE0E0E0),
    onClick: () -> Unit
) {
    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier
            .size(22.dp)
            .clickable(onClick = onClick)
    ) {
        Icon(
            imageVector = icon,
            contentDescription = contentDescription,
            tint = tint,
            modifier = Modifier.size(14.dp)
        )
    }
}

@Composable
fun SnapTemplatePickerDialog(
    onDismiss: () -> Unit,
    onSelectTemplate: (SnapTemplate, preservePanels: Boolean) -> Unit
) {
    var preservePanels by remember { mutableStateOf(true) }
    val groups = listOf(
        "2 Panels" to SnapTemplate.entries.filter { it.panelCount == 2 },
        "3 Panels" to SnapTemplate.entries.filter { it.panelCount == 3 },
        "4 Panels" to SnapTemplate.entries.filter { it.panelCount == 4 }
    )

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF101620),
        title = {
            Text(
                text = "Snap Layouts",
                color = Color.White,
                fontSize = 15.sp,
                fontWeight = FontWeight.Bold
            )
        },
        text = {
            Column(
                verticalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.verticalScroll(rememberScrollState())
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { preservePanels = !preservePanels }
                ) {
                    Checkbox(
                        checked = preservePanels,
                        onCheckedChange = { preservePanels = it }
                    )
                    Text(
                        text = "Keep currently placed panels",
                        color = Color(0xFFCFD8DC),
                        fontSize = 12.sp,
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f)
                    )
                }

                for ((header, templates) in groups) {
                    Text(
                        text = header,
                        color = GHOST_CYAN,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState())
                    ) {
                        for (tpl in templates) {
                            Surface(
                                color = Color(0xFF161F2B),
                                shape = RoundedCornerShape(8.dp),
                                border = BorderStroke(1.dp, Color(0xFF2C3E52)),
                                modifier = Modifier
                                    .width(74.dp)
                                    .clickable { onSelectTemplate(tpl, preservePanels) }
                            ) {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(4.dp),
                                    modifier = Modifier.padding(6.dp)
                                ) {
                                    SnapWireframePreview(
                                        template = tpl,
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .height(34.dp)
                                    )
                                    Text(
                                        text = tpl.label,
                                        color = Color(0xFFECEFF1),
                                        fontSize = 9.sp,
                                        fontWeight = FontWeight.SemiBold,
                                        maxLines = 1,
                                        softWrap = false
                                    )
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text("Close", maxLines = 1, softWrap = false)
            }
        }
    )
}

@Composable
private fun SnapWireframePreview(
    template: SnapTemplate,
    modifier: Modifier = Modifier
) {
    Canvas(modifier = modifier) {
        val gap = 2.dp.toPx()
        val w = size.width
        val h = size.height
        val cr = CornerRadius(2.dp.toPx(), 2.dp.toPx())
        val fill = Color(0xFF1F3B52)
        val stroke = Stroke(width = 1.dp.toPx())
        val strokeColor = Color(0xFF4DD0E1)

        fun pane(x: Float, y: Float, pw: Float, ph: Float) {
            drawRoundRect(color = fill, topLeft = Offset(x, y), size = Size(pw, ph), cornerRadius = cr)
            drawRoundRect(color = strokeColor, topLeft = Offset(x, y), size = Size(pw, ph), cornerRadius = cr, style = stroke)
        }

        when (template) {
            SnapTemplate.TWO_SPLIT_50_50 -> {
                val pw = (w - gap) / 2f
                pane(0f, 0f, pw, h)
                pane(pw + gap, 0f, pw, h)
            }
            SnapTemplate.TWO_SPLIT_65_35 -> {
                val lw = (w - gap) * 0.65f
                pane(0f, 0f, lw, h)
                pane(lw + gap, 0f, w - lw - gap, h)
            }
            SnapTemplate.TWO_STACKED -> {
                val ph = (h - gap) / 2f
                pane(0f, 0f, w, ph)
                pane(0f, ph + gap, w, ph)
            }
            SnapTemplate.THREE_LEFT_TWO_RIGHT -> {
                val pw = (w - gap) / 2f
                val ph = (h - gap) / 2f
                pane(0f, 0f, pw, h)
                pane(pw + gap, 0f, pw, ph)
                pane(pw + gap, ph + gap, pw, ph)
            }
            SnapTemplate.THREE_TWO_LEFT_ONE_RIGHT -> {
                val pw = (w - gap) / 2f
                val ph = (h - gap) / 2f
                pane(0f, 0f, pw, ph)
                pane(0f, ph + gap, pw, ph)
                pane(pw + gap, 0f, pw, h)
            }
            SnapTemplate.THREE_COLUMNS -> {
                val pw = (w - 2 * gap) / 3f
                pane(0f, 0f, pw, h)
                pane(pw + gap, 0f, pw, h)
                pane(2 * (pw + gap), 0f, pw, h)
            }
            SnapTemplate.THREE_TWO_TOP_ONE_BOT -> {
                val pw = (w - gap) / 2f
                val th = (h - gap) * 0.55f
                pane(0f, 0f, pw, th)
                pane(pw + gap, 0f, pw, th)
                pane(0f, th + gap, w, h - th - gap)
            }
            SnapTemplate.FOUR_QUAD_GRID -> {
                val pw = (w - gap) / 2f
                val ph = (h - gap) / 2f
                pane(0f, 0f, pw, ph)
                pane(pw + gap, 0f, pw, ph)
                pane(0f, ph + gap, pw, ph)
                pane(pw + gap, ph + gap, pw, ph)
            }
        }
    }
}

@Composable
fun PanelTypePickerDialog(
    root: CustomLayoutNode,
    targetLeafId: String,
    onDismiss: () -> Unit,
    onSelect: (CustomPanelType) -> Unit
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF101620),
        title = {
            Text(
                text = "Select Panel",
                color = Color.White,
                fontSize = 15.sp,
                fontWeight = FontWeight.Bold
            )
        },
        text = {
            Column(
                verticalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.verticalScroll(rememberScrollState())
            ) {
                for (type in CustomPanelType.entries) {
                    val allowed = CustomLayoutTreeOps.canAssignPanel(root, targetLeafId, type)
                    val isCurrent = CustomLayoutTreeOps.findLeaf(root, targetLeafId)?.panelType == type
                    Surface(
                        color = when {
                            isCurrent -> Color(0xFF0E3A4A)
                            allowed -> Color(0xFF161F2B)
                            else -> Color(0xFF11151B)
                        },
                        shape = RoundedCornerShape(8.dp),
                        border = BorderStroke(
                            1.dp,
                            if (isCurrent) GHOST_CYAN else if (allowed) Color(0xFF2C3E52) else Color(0xFF1D242E)
                        ),
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable(enabled = allowed) { onSelect(type) }
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp)
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = type.title,
                                    color = if (allowed) Color.White else Color(0xFF607D8B),
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 1,
                                    softWrap = false,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Text(
                                    text = type.description,
                                    color = if (allowed) Color(0xFF90A4AE) else Color(0xFF455A64),
                                    fontSize = 9.5.sp,
                                    maxLines = 1,
                                    softWrap = false,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            if (!allowed) {
                                Surface(
                                    color = Color(0xFF2B2118),
                                    shape = RoundedCornerShape(4.dp)
                                ) {
                                    Text(
                                        text = "Active",
                                        color = Color(0xFFFFB74D),
                                        fontSize = 8.5.sp,
                                        fontWeight = FontWeight.Bold,
                                        maxLines = 1,
                                        softWrap = false,
                                        modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
                                    )
                                }
                            } else if (isCurrent) {
                                Surface(
                                    color = GHOST_CYAN.copy(alpha = 0.2f),
                                    shape = RoundedCornerShape(4.dp)
                                ) {
                                    Text(
                                        text = "Shown",
                                        color = GHOST_CYAN,
                                        fontSize = 8.5.sp,
                                        fontWeight = FontWeight.Bold,
                                        maxLines = 1,
                                        softWrap = false,
                                        modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp)
                                    )
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text("Cancel", maxLines = 1, softWrap = false)
            }
        }
    )
}

@Composable
fun SaveCustomPresetDialog(
    defaultName: String,
    onDismiss: () -> Unit,
    onSave: (String) -> Unit
) {
    var nameText by remember { mutableStateOf(defaultName) }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF101620),
        title = {
            Text(
                text = "Save Layout Preset",
                color = Color.White,
                fontSize = 15.sp,
                fontWeight = FontWeight.Bold
            )
        },
        text = {
            OutlinedTextField(
                value = nameText,
                onValueChange = { if (it.length <= 20) nameText = it },
                singleLine = true,
                label = { Text("Preset name", maxLines = 1, softWrap = false) },
                modifier = Modifier.fillMaxWidth()
            )
        },
        confirmButton = {
            Button(
                onClick = { onSave(nameText) },
                enabled = nameText.trim().isNotEmpty()
            ) {
                Text("Save", maxLines = 1, softWrap = false)
            }
        },
        dismissButton = {
            OutlinedButton(onClick = onDismiss) {
                Text("Cancel", maxLines = 1, softWrap = false)
            }
        }
    )
}

@Composable
private fun CustomToolbarChip(
    label: String,
    selected: Boolean,
    selectedBg: Color = Color(0xFF0E3A4A),
    selectedFg: Color = GHOST_CYAN,
    onClick: () -> Unit
) {
    Surface(
        color = if (selected) selectedBg else Color(0xFF161D26),
        contentColor = if (selected) selectedFg else Color(0xFFB0BEC5),
        shape = RoundedCornerShape(12.dp),
        border = if (selected) BorderStroke(1.dp, selectedFg.copy(alpha = 0.6f)) else null,
        modifier = Modifier
            .height(22.dp)
            .clickable(onClick = onClick)
    ) {
        Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 8.dp)) {
            Text(
                text = label,
                fontSize = 9.5.sp,
                fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                maxLines = 1,
                softWrap = false
            )
        }
    }
}

@Composable
private fun CustomToolbarIconChip(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    selected: Boolean,
    selectedBg: Color = Color(0xFF0E3A4A),
    selectedFg: Color = GHOST_CYAN,
    unselectedFg: Color = Color(0xFFCFD8DC),
    onClick: () -> Unit
) {
    Surface(
        color = if (selected) selectedBg else Color(0xFF1A222D),
        contentColor = if (selected) selectedFg else unselectedFg,
        shape = RoundedCornerShape(12.dp),
        border = if (selected) BorderStroke(1.dp, selectedFg.copy(alpha = 0.6f)) else BorderStroke(0.5.dp, Color(0xFF2D3947)),
        modifier = Modifier
            .height(22.dp)
            .clickable(onClick = onClick)
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(3.dp),
            modifier = Modifier.padding(horizontal = 7.dp)
        ) {
            Icon(
                imageVector = icon,
                contentDescription = label,
                modifier = Modifier.size(12.dp)
            )
            Text(
                text = label,
                fontSize = 9.5.sp,
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                softWrap = false
            )
        }
    }
}
