package com.tripassistant.app.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.tripassistant.app.domain.model.AppMode
import com.tripassistant.app.domain.model.AppTab
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.TravelBottomBar
import com.tripassistant.app.ui.components.TravelTopBar
import com.tripassistant.app.ui.screens.BriefScreen
import com.tripassistant.app.ui.screens.BudgetScreen
import com.tripassistant.app.ui.screens.EditScreen
import com.tripassistant.app.ui.screens.HomeScreen
import com.tripassistant.app.ui.screens.MemoryScreen
import com.tripassistant.app.ui.screens.OverviewScreen
import com.tripassistant.app.ui.screens.PendingDeleteScreen
import com.tripassistant.app.ui.screens.ProgressScreen
import com.tripassistant.app.ui.screens.SettingsScreen
import com.tripassistant.app.ui.screens.VersionsScreen
import com.tripassistant.app.ui.theme.TravelAssistantTheme

@Composable
fun TravelAssistantApp(viewModel: AppViewModel) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val deleteInFlight by viewModel.deleteInFlight.collectAsStateWithLifecycle()
    val navController = rememberNavController()
    val snackbarHostState = remember { SnackbarHostState() }
    val backStackEntry by navController.currentBackStackEntryAsState()
    val route = backStackEntry?.destination?.route ?: AppRoutes.HOME
    val rootRoutes = setOf(AppRoutes.HOME, AppRoutes.MEMORIES, AppRoutes.SETTINGS)
    val selectedTab = when (route) {
        AppRoutes.MEMORIES -> AppTab.MEMORIES
        AppRoutes.SETTINGS -> AppTab.SETTINGS
        else -> AppTab.TRIPS
    }
    val title = when (route) {
        AppRoutes.HOME -> "行野"
        AppRoutes.BRIEF -> "旅行简报"
        AppRoutes.PROGRESS -> "规划任务"
        AppRoutes.OVERVIEW -> "行程总览"
        AppRoutes.BUDGET -> "预算与证据"
        AppRoutes.EDIT -> "调整对比"
        AppRoutes.VERSIONS -> "版本历史"
        AppRoutes.MEMORIES -> "长期记忆"
        AppRoutes.SETTINGS -> "数据与设置"
        else -> "行野"
    }

    LaunchedEffect(Unit) {
        viewModel.events.collect { event ->
            when (event) {
                is UiEvent.Navigate -> {
                    navController.navigate(event.route) {
                        launchSingleTop = true
                    }
                }
                is UiEvent.Toast -> snackbarHostState.showSnackbar(event.message)
            }
        }
    }
    LaunchedEffect(state.globalMessage) {
        val message = state.globalMessage
        if (message != null) {
            snackbarHostState.showSnackbar(message)
            viewModel.clearMessage()
        }
    }

    if (!state.initialized) {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator()
        }
        return
    }
    if (state.isDeleteBlocked) {
        PendingDeleteScreen(
            state = state,
            deleting = deleteInFlight,
            onRetry = viewModel::retryPendingDelete,
        )
        return
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = MaterialTheme.colorScheme.background,
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        topBar = {
            TravelTopBar(
                title = title,
                mode = state.mode,
                connection = state.connection,
                canNavigateBack = route !in rootRoutes,
                onBack = {
                    if (!navController.popBackStack()) {
                        navController.navigate(AppRoutes.HOME) {
                            launchSingleTop = true
                        }
                    }
                },
                onModeClick = {
                    navController.navigate(AppRoutes.SETTINGS) {
                        launchSingleTop = true
                    }
                },
            )
        },
        bottomBar = {
            if (route in rootRoutes) {
                TravelBottomBar(
                    selected = selectedTab,
                    onSelect = { tab ->
                        navController.navigate(tab.route) {
                            popUpTo(navController.graph.findStartDestination().id) {
                                saveState = true
                            }
                            launchSingleTop = true
                            restoreState = true
                        }
                    },
                )
            }
        },
        snackbarHost = { SnackbarHost(snackbarHostState) },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            NavHost(
                navController = navController,
                startDestination = AppRoutes.HOME,
                modifier = Modifier.fillMaxSize(),
            ) {
                composable(AppRoutes.HOME) {
                    HomeScreen(
                        state = state,
                        onPlanNew = { navController.navigate(AppRoutes.BRIEF) },
                        onOpenOverview = { navController.navigate(AppRoutes.OVERVIEW) },
                        onOpenBudget = { navController.navigate(AppRoutes.BUDGET) },
                        onOpenEdit = { navController.navigate(AppRoutes.EDIT) },
                        onOpenVersions = { navController.navigate(AppRoutes.VERSIONS) },
                        onOpenMemories = { navController.navigate(AppRoutes.MEMORIES) },
                        onOpenRag = { navController.navigate(AppRoutes.BUDGET) },
                    )
                }
                composable(AppRoutes.BRIEF) {
                    BriefScreen(
                        brief = state.brief,
                        errorBanner = state.errorBanner,
                        onBriefChange = viewModel::updateBrief,
                        onParseNaturalLanguage = viewModel::parseNaturalLanguageBrief,
                        onSubmit = viewModel::submitPlan,
                    )
                }
                composable(AppRoutes.PROGRESS) {
                    ProgressScreen(
                        task = state.activeTask,
                        pendingAnswers = state.pendingClarifications,
                        mode = state.mode,
                        errorBanner = state.errorBanner,
                        connectionMessage = state.connectionInfo.message,
                        onAnswerChange = viewModel::updateClarification,
                        onSubmitClarification = viewModel::submitClarification,
                        onCancel = viewModel::cancelTask,
                        onRetry = viewModel::retryTask,
                        onOpenOverview = {
                            navController.navigate(AppRoutes.OVERVIEW) {
                                launchSingleTop = true
                            }
                        },
                        onEditBrief = {
                            navController.navigate(AppRoutes.BRIEF) {
                                popUpTo(AppRoutes.HOME)
                                launchSingleTop = true
                            }
                        },
                    )
                }
                composable(AppRoutes.OVERVIEW) {
                    OverviewScreen(
                        trip = state.currentTrip,
                        onPlanNew = { navController.navigate(AppRoutes.BRIEF) },
                        onOpenBudget = { navController.navigate(AppRoutes.BUDGET) },
                        onOpenEdit = { navController.navigate(AppRoutes.EDIT) },
                        onOpenVersions = { navController.navigate(AppRoutes.VERSIONS) },
                    )
                }
                composable(AppRoutes.BUDGET) {
                    BudgetScreen(
                        trip = state.currentTrip,
                        ragStatus = state.ragStatus,
                        ragSearch = state.ragSearch,
                        errorBanner = state.errorBanner,
                        onSearchRag = viewModel::searchRag,
                        onRetryConnection = viewModel::retryConnection,
                        onSwitchDemo = { viewModel.switchMode(AppMode.DEMO) },
                    )
                }
                composable(AppRoutes.EDIT) {
                    EditScreen(
                        trip = state.currentTrip,
                        proposals = state.proposals,
                        mode = state.mode,
                        errorBanner = state.errorBanner,
                        onSubmitInstruction = viewModel::submitEditInstruction,
                        onConfirm = viewModel::confirmProposal,
                        onReject = viewModel::rejectProposal,
                        onRebase = viewModel::rebaseProposal,
                        onRestoreVersion = viewModel::restoreVersion,
                        onSimulateConflict = viewModel::simulateConcurrentVersion,
                        onOpenVersions = { navController.navigate(AppRoutes.VERSIONS) },
                    )
                }
                composable(AppRoutes.VERSIONS) {
                    VersionsScreen(
                        trip = state.currentTrip,
                        versions = state.versions,
                        onRestore = viewModel::restoreVersion,
                        onOpenEdit = { navController.navigate(AppRoutes.EDIT) },
                    )
                }
                composable(AppRoutes.MEMORIES) {
                    MemoryScreen(
                        memories = state.memories,
                        consent = state.memoryConsent,
                        searchState = state.memorySearch,
                        errorBanner = state.errorBanner,
                        onSetConsent = viewModel::setMemoryConsent,
                        onSearch = viewModel::searchMemories,
                        onAdd = viewModel::addMemory,
                        onEdit = viewModel::editMemory,
                        onDelete = viewModel::deleteMemory,
                        onClear = viewModel::clearMemories,
                    )
                }
                composable(AppRoutes.SETTINGS) {
                    SettingsScreen(
                        state = state,
                        onSwitchMode = viewModel::switchMode,
                        onSaveBaseUrl = viewModel::updateBaseUrl,
                        onRetryConnection = viewModel::retryConnection,
                        onOpenMemories = { navController.navigate(AppRoutes.MEMORIES) },
                        onResetIdentity = viewModel::clearAndResetIdentity,
                        onArmFailure = viewModel::armDemoFailure,
                        onSimulateConflict = {
                            viewModel.simulateConcurrentVersion()
                            navController.navigate(AppRoutes.EDIT)
                        },
                    )
                }
            }
            val overlayError = state.errorBanner
            if (overlayError != null && route in setOf(AppRoutes.HOME, AppRoutes.OVERVIEW, AppRoutes.VERSIONS)) {
                InfoBanner(
                    text = overlayError,
                    tone = BannerTone.ERROR,
                    modifier = Modifier
                        .align(Alignment.TopCenter)
                        .padding(horizontal = 18.dp, vertical = 8.dp),
                    actionLabel = if (state.mode == AppMode.LIVE) "重试" else null,
                    onAction = if (state.mode == AppMode.LIVE) viewModel::retryConnection else null,
                    secondaryActionLabel = if (state.mode == AppMode.LIVE) "切回演示" else "关闭",
                    onSecondaryAction = {
                        if (state.mode == AppMode.LIVE) viewModel.switchMode(AppMode.DEMO) else viewModel.clearBanner()
                    },
                )
            }
        }
    }

    if (state.showConsentPrompt) {
        AlertDialog(
            onDismissRequest = {},
            title = { Text("让行野记住你的旅行偏好？") },
            text = {
                Text(
                    "这是一次明确授权。开启后，偏好、语义约束与演示种子会保存在这台设备的匿名作用域中，供后续行程使用；你可以逐条查看、编辑、删除或清空。\n\n选择“仅本次会话”仍可使用全部规划、调整、RAG 与离线功能，不会保存长期记忆。",
                )
            },
            confirmButton = {
                TextButton(onClick = { viewModel.setMemoryConsent(true) }) {
                    Text("开启长期记忆")
                }
            },
            dismissButton = {
                TextButton(onClick = { viewModel.setMemoryConsent(false) }) {
                    Text("仅本次会话")
                }
            },
        )
    }
}
