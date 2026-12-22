package com.bajajauto.roadsense.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandHorizontally
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkHorizontally
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.BookmarkAdd
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DashboardCustomize
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.BiasAlignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInParent
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.bajajauto.roadsense.recording.SessionLifecyclePhase
import com.bajajauto.roadsense.ui.CockpitTab
import com.bajajauto.roadsense.ui.RadarViewModel
import com.bajajauto.roadsense.ui.screens.CustomSplitTreeView
import com.bajajauto.roadsense.ui.screens.PanelTypePickerDialog
import com.bajajauto.roadsense.ui.screens.SnapTemplatePickerDialog
import kotlinx.coroutines.delay

/**
 * Edge-to-edge fullscreen view for the Foxglove-style Custom Cockpit (Plan #138).
 *
 * Keeps the root Box strictly transparent so `CAMERA_HUD` leaves reveal `MainActivity`'s
 * persistent `AutoFitSurfaceView` directly with zero drop in H.264 recording.
 */
@Composable
fun FullscreenCustomCockpit(
    viewModel: RadarViewModel,
    onJumpToTab: (CockpitTab) -> Unit,
    onExit: () -> Unit,
    modifier: Modifier = Modifier
) {
    BackHandler { onExit() }

    val presets by viewModel.customLayouts.collectAsState()
    val activePreset by viewModel.activeCustomLayout.collectAsState()
    val sessionLifecyclePhase by viewModel.sessionLifecyclePhase.collectAsState()
    val isRecording = sessionLifecyclePhase == SessionLifecyclePhase.RECORDING
    val isLandscape = LocalConfiguration.current.orientation == android.content.res.Configuration.ORIENTATION_LANDSCAPE

    var isEditMode by rememberSaveable { mutableStateOf(false) }
    var showSnapPicker by remember { mutableStateOf(false) }
    var pickingLeafId by remember { mutableStateOf<String?>(null) }
    var lastInteractionToken by remember { mutableIntStateOf(0) }
    var isPillExpanded by remember { mutableStateOf(true) }
    var pillBounds by remember { mutableStateOf(Rect.Zero) }

    // Auto-collapse Drive Mode pill to compact [EXIT | Bookmark] at TopStart after 15s of inactivity
    LaunchedEffect(lastInteractionToken, isEditMode, showSnapPicker, pickingLeafId) {
        isPillExpanded = true
        if (!isEditMode && !showSnapPicker && pickingLeafId == null) {
            delay(15_000L)
            isPillExpanded = false
        }
    }

    val showFullPill = isEditMode || isPillExpanded
    val horizontalBias by animateFloatAsState(
        targetValue = if (showFullPill) 0f else -1f,
        animationSpec = tween(durationMillis = 280),
        label = "pillHorizontalBias"
    )

    Box(
        modifier = modifier
            .fillMaxSize()
            .pointerInput(Unit) {
                awaitPointerEventScope {
                    while (true) {
                        val event = awaitPointerEvent(PointerEventPass.Initial)
                        val downChanges = event.changes.filter { it.pressed && !it.previousPressed }
                        if (downChanges.isNotEmpty()) {
                            val insidePill = downChanges.all { pillBounds.contains(it.position) }
                            // Tapping the collapsed pill lets the user hit EXIT or Bookmark without expanding it;
                            // touching anywhere else expands the pill and resets the 15s idle timer.
                            if (isPillExpanded || !insidePill) {
                                lastInteractionToken++
                                isPillExpanded = true
                            }
                        }
                    }
                }
            }
    ) {
        CustomSplitTreeView(
            root = activePreset.root,
            node = activePreset.root,
            isEditMode = isEditMode,
            isLandscape = isLandscape,
            isFullscreen = true,
            isTabActive = true,
            viewModel = viewModel,
            onPickPanelForLeaf = { leafId -> pickingLeafId = leafId },
            onJumpToTab = onJumpToTab,
            modifier = Modifier.fillMaxSize()
        )

        // Translucent floating pill:
        // - Drive Mode (expanded): TopCenter with all controls
        // - Drive Mode (idle 15s): collapses & slides to TopStart showing only EXIT + Bookmark
        // - Edit Mode: BottomCenter so top-row panel edit headers remain unobstructed
        Surface(
            color = Color.Black.copy(alpha = 0.65f),
            shape = RoundedCornerShape(18.dp),
            border = BorderStroke(1.dp, Color.White.copy(alpha = 0.14f)),
            modifier = Modifier
                .align(BiasAlignment(horizontalBias, if (isEditMode) 1f else -1f))
                .onGloballyPositioned { coords -> pillBounds = coords.boundsInParent() }
                .padding(
                    top = if (isEditMode) 0.dp else 6.dp,
                    bottom = if (isEditMode) 8.dp else 0.dp,
                    start = 8.dp,
                    end = 8.dp
                )
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
                modifier = Modifier
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 8.dp, vertical = 4.dp)
            ) {
                Surface(
                    color = Color(0xFF1E2530),
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier
                        .height(24.dp)
                        .clickable(onClick = onExit)
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(3.dp),
                        modifier = Modifier.padding(horizontal = 8.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "Exit Fullscreen Custom",
                            tint = Color.White,
                            modifier = Modifier.size(13.dp)
                        )
                        Text(
                            text = "EXIT",
                            color = Color.White,
                            fontSize = 9.5.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            softWrap = false
                        )
                    }
                }

                AnimatedVisibility(
                    visible = showFullPill,
                    enter = fadeIn(tween(200)) + expandHorizontally(tween(260)),
                    exit = fadeOut(tween(180)) + shrinkHorizontally(tween(260))
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(5.dp)
                    ) {
                        for (preset in presets) {
                            val selected = preset.id == activePreset.id
                            Surface(
                                color = if (selected) Color(0xFF0E3A4A) else Color(0xFF161D26),
                                shape = RoundedCornerShape(12.dp),
                                border = if (selected) BorderStroke(1.dp, Color(0xFF00E5FF).copy(alpha = 0.7f)) else null,
                                modifier = Modifier
                                    .height(24.dp)
                                    .clickable { viewModel.selectCustomLayout(preset.id) }
                            ) {
                                Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 7.dp)) {
                                    Text(
                                        text = preset.name,
                                        color = if (selected) Color(0xFF00E5FF) else Color(0xFFB0BEC5),
                                        fontSize = 9.5.sp,
                                        fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                        maxLines = 1,
                                        softWrap = false
                                    )
                                }
                            }
                        }

                        Surface(
                            color = Color(0xFF1A222D),
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier
                                .height(24.dp)
                                .clickable { showSnapPicker = true }
                        ) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(3.dp),
                                modifier = Modifier.padding(horizontal = 7.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Default.DashboardCustomize,
                                    contentDescription = "Layouts",
                                    tint = Color(0xFFCFD8DC),
                                    modifier = Modifier.size(12.dp)
                                )
                                Text(
                                    text = "Layouts",
                                    color = Color(0xFFCFD8DC),
                                    fontSize = 9.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 1,
                                    softWrap = false
                                )
                            }
                        }

                        Surface(
                            color = if (isEditMode) Color(0xFF4A2E00) else Color(0xFF1A222D),
                            shape = RoundedCornerShape(12.dp),
                            border = if (isEditMode) BorderStroke(1.dp, Color(0xFFFFD54F).copy(alpha = 0.7f)) else null,
                            modifier = Modifier
                                .height(24.dp)
                                .clickable { isEditMode = !isEditMode }
                        ) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(3.dp),
                                modifier = Modifier.padding(horizontal = 7.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Default.Edit,
                                    contentDescription = "Edit Layout",
                                    tint = if (isEditMode) Color(0xFFFFD54F) else Color(0xFFCFD8DC),
                                    modifier = Modifier.size(12.dp)
                                )
                                Text(
                                    text = if (isEditMode) "Done" else "Edit",
                                    color = if (isEditMode) Color(0xFFFFD54F) else Color(0xFFCFD8DC),
                                    fontSize = 9.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 1,
                                    softWrap = false
                                )
                            }
                        }
                    }
                }

                if (!isEditMode) {
                    Surface(
                        color = if (isRecording) Color(0xFF1E3A5F).copy(alpha = 0.85f) else Color(0xFF1A222D).copy(alpha = 0.7f),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .height(24.dp)
                            .clickable(enabled = isRecording) { viewModel.markEvent() }
                    ) {
                        Box(contentAlignment = Alignment.Center, modifier = Modifier.padding(horizontal = 6.dp)) {
                            Icon(
                                imageVector = Icons.Default.BookmarkAdd,
                                contentDescription = if (isRecording) "Bookmark Event" else "Bookmark (Idle)",
                                tint = if (isRecording) Color(0xFF80D8FF) else Color(0xFF546E7A),
                                modifier = Modifier.size(13.dp)
                            )
                        }
                    }
                }
            }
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
