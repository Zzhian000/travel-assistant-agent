package com.tripassistant.app.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.tripassistant.app.ui.components.BannerTone
import com.tripassistant.app.ui.components.InfoBanner
import com.tripassistant.app.ui.components.TravelTopBar
import com.tripassistant.app.ui.screens.BriefScreen
import com.tripassistant.app.ui.screens.BudgetScreen
import com.tripassistant.app.ui.screens.EditScreen
import com.tripassistant.app.ui.screens.HistoryScreen
import com.tripassistant.app.ui.screens.HomeScreen
import com.tripassistant.app.ui.screens.OverviewScreen
import com.tripassistant.app.ui.screens.PendingDeleteScreen
import com.tripassistant.app.ui.screens.ProgressScreen
import com.tripassistant.app.ui.screens.VersionsScreen

@Composable
fun TravelAssistantApp(viewModel: AppViewModel) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val deleteInFlight by viewModel.deleteInFlight.collectAsStateWithLifecycle()
    val navController = rememberNavController()
    val snackbarHostState = remember { SnackbarHostState() }
    val backStackEntry by navController.currentBackStackEntryAsState()
    val route = backStackEntry?.destination?.route ?: AppRoutes.HOME
    val title = when (route) {
        AppRoutes.HOME -> "行野"
        AppRoutes.BRIEF -> "旅行简报"
        AppRoutes.PROGRESS -> "规划任务"
        AppRoutes.OVERVIEW -> "行程总览"
        AppRoutes.BUDGET -> "预算与证据"
        AppRoutes.EDIT -> "调整对比"
        AppRoutes.VERSIONS -> "版本历史"
        AppRoutes.HISTORY -> "行程安排库"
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
            if (route != AppRoutes.HOME) {
                TravelTopBar(
                    title = title,
                    canNavigateBack = true,
                    onBack = {
                        if (!navController.popBackStack()) {
                            navController.navigate(AppRoutes.HOME) {
                                launchSingleTop = true
                            }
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
                        onStartNewTrip = {
                            viewModel.startNewTrip()
                            navController.navigate(AppRoutes.BRIEF)
                        },
                        onOpenTrip = { tripId ->
                            viewModel.openHistoryTrip(tripId)
                            navController.navigate(AppRoutes.OVERVIEW)
                        },
                        onOpenHistory = { navController.navigate(AppRoutes.HISTORY) },
                    )
                }
                composable(AppRoutes.HISTORY) {
                    HistoryScreen(
                        history = state.tripHistory,
                        onOpenTrip = { tripId ->
                            viewModel.openHistoryTrip(tripId)
                            navController.navigate(AppRoutes.OVERVIEW)
                        },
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
                        onPlanNew = {
                            viewModel.startNewTrip()
                            navController.navigate(AppRoutes.BRIEF)
                        },
                        onOpenBudget = { navController.navigate(AppRoutes.BUDGET) },
                        onOpenEdit = { navController.navigate(AppRoutes.EDIT) },
                        onOpenVersions = { navController.navigate(AppRoutes.VERSIONS) },
                    )
                }
                composable(AppRoutes.BUDGET) {
                    BudgetScreen(
                        trip = state.currentTrip,
                        errorBanner = state.errorBanner,
                        onRetryConnection = viewModel::retryConnection,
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
            }
            val overlayError = state.errorBanner
            if (overlayError != null && route in setOf(AppRoutes.HOME, AppRoutes.OVERVIEW, AppRoutes.VERSIONS)) {
                InfoBanner(
                    text = overlayError,
                    tone = BannerTone.ERROR,
                    modifier = Modifier
                        .align(Alignment.TopCenter)
                        .padding(horizontal = 18.dp, vertical = 8.dp),
                    actionLabel = "重试",
                    onAction = viewModel::retryConnection,
                    secondaryActionLabel = "关闭",
                    onSecondaryAction = viewModel::clearBanner,
                )
            }
        }
    }
}
