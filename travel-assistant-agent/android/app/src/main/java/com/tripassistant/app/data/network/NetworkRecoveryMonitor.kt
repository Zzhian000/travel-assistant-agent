package com.tripassistant.app.data.network

import android.annotation.SuppressLint
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network

interface NetworkRecoveryMonitor {
    fun start(onAvailable: () -> Unit)
    fun stop()
}

object NoOpNetworkRecoveryMonitor : NetworkRecoveryMonitor {
    override fun start(onAvailable: () -> Unit) = Unit
    override fun stop() = Unit
}

class AndroidNetworkRecoveryMonitor(context: Context) : NetworkRecoveryMonitor {
    private val connectivity = context.applicationContext.getSystemService(ConnectivityManager::class.java)
    private var callback: ConnectivityManager.NetworkCallback? = null

    @SuppressLint("MissingPermission")
    override fun start(onAvailable: () -> Unit) {
        if (callback != null) return
        val next = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                onAvailable()
            }
        }
        runCatching { connectivity.registerDefaultNetworkCallback(next) }
            .onSuccess { callback = next }
    }

    override fun stop() {
        val active = callback ?: return
        callback = null
        runCatching { connectivity.unregisterNetworkCallback(active) }
    }
}
