package com.tripassistant.app

import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.lifecycle.viewmodel.compose.viewModel
import com.tripassistant.app.ui.AppViewModel
import com.tripassistant.app.ui.TravelAssistantApp
import com.tripassistant.app.ui.theme.TravelAssistantTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT),
        )
        setContent {
            TravelAssistantTheme {
                val viewModel: AppViewModel = viewModel()
                TravelAssistantApp(viewModel)
            }
        }
    }
}
