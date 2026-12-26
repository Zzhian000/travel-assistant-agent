import java.net.URI
import java.util.Properties
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.gradle.api.GradleException

fun buildConfigString(value: String): String =
    "\"${value.replace("\\", "\\\\").replace("\"", "\\\"")}\""

fun normalizedApiBaseUrl(raw: String, requireHttps: Boolean): String {
    val trimmed = raw.trim().trimEnd('/')
    val uri = runCatching { URI(trimmed) }.getOrElse {
        throw GradleException("Invalid API base URL: expected http(s)://host[/path]")
    }
    val allowedSchemes = if (requireHttps) setOf("https") else setOf("http", "https")
    if (uri.scheme?.lowercase() !in allowedSchemes || uri.host.isNullOrBlank()) {
        throw GradleException(
            if (requireHttps) {
                "Release TRAVEL_API_BASE_URL must be an absolute https:// URL"
            } else {
                "API base URL must use http:// or https:// and include a host"
            },
        )
    }
    if (uri.userInfo != null || uri.query != null || uri.fragment != null) {
        throw GradleException("API base URL must not contain credentials, query, or fragment")
    }
    val path = uri.path.orEmpty().trimEnd('/').ifBlank { "/api/v1" }
    val normalizedPath = if (path.endsWith("/api/v1")) path else "/api/v1"
    val port = if (uri.port > 0) ":${uri.port}" else ""
    return "${uri.scheme.lowercase()}://${uri.host.lowercase()}$port$normalizedPath"
}

val debugApiBaseUrl = normalizedApiBaseUrl(
    providers.gradleProperty("TRAVEL_DEBUG_BASE_URL")
        .orElse("http://10.0.2.2:8000/api/v1")
        .get(),
    requireHttps = false,
)
val releaseApiBaseUrlRaw = providers.gradleProperty("TRAVEL_API_BASE_URL")
    .orElse(providers.environmentVariable("TRAVEL_API_BASE_URL"))
    .orNull
    ?.takeIf { it.isNotBlank() }
val releaseApiBaseUrl = normalizedApiBaseUrl(
    releaseApiBaseUrlRaw ?: "https://travel-api.example.invalid/api/v1",
    requireHttps = true,
)

val releasePropertiesFile = providers.gradleProperty("TRAVEL_RELEASE_PROPERTIES")
    .orElse(providers.environmentVariable("TRAVEL_RELEASE_PROPERTIES"))
    .orNull
    ?.let { rawPath ->
        val candidate = file(rawPath)
        (if (candidate.isAbsolute) candidate else rootProject.file(rawPath)).also {
            if (!it.isFile) {
                throw GradleException("Release signing properties file does not exist: ${it.absolutePath}")
            }
        }
    }
val releaseProperties = Properties().apply {
    releasePropertiesFile?.inputStream()?.use { load(it) }
}

fun releaseSigningValue(
    gradleName: String,
    environmentName: String,
    propertyName: String,
): String? =
    providers.gradleProperty(gradleName)
        .orElse(providers.environmentVariable(environmentName))
        .orNull
        ?.takeIf { it.isNotBlank() }
        ?: releaseProperties.getProperty(propertyName)?.takeIf { it.isNotBlank() }

val releaseStorePath = releaseSigningValue(
    "TRAVEL_RELEASE_STORE_FILE",
    "TRAVEL_RELEASE_STORE_FILE",
    "storeFile",
)
val releaseStorePassword = releaseSigningValue(
    "TRAVEL_RELEASE_STORE_PASSWORD",
    "TRAVEL_RELEASE_STORE_PASSWORD",
    "storePassword",
)
val releaseKeyAlias = releaseSigningValue(
    "TRAVEL_RELEASE_KEY_ALIAS",
    "TRAVEL_RELEASE_KEY_ALIAS",
    "keyAlias",
)
val releaseKeyPassword = releaseSigningValue(
    "TRAVEL_RELEASE_KEY_PASSWORD",
    "TRAVEL_RELEASE_KEY_PASSWORD",
    "keyPassword",
)

val releaseSigningValues = listOf(
    releaseStorePath,
    releaseStorePassword,
    releaseKeyAlias,
    releaseKeyPassword,
)
val releaseSigningRequested = releaseSigningValues.any { !it.isNullOrBlank() }
val releaseSigningConfigured = releaseSigningValues.all { !it.isNullOrBlank() }
if (releaseSigningRequested && !releaseSigningConfigured) {
    throw GradleException(
        "Incomplete release signing configuration; provide TRAVEL_RELEASE_STORE_FILE, " +
            "TRAVEL_RELEASE_STORE_PASSWORD, TRAVEL_RELEASE_KEY_ALIAS and " +
            "TRAVEL_RELEASE_KEY_PASSWORD together",
    )
}
if (releaseSigningConfigured && releaseApiBaseUrlRaw == null) {
    throw GradleException(
        "Signed release requires TRAVEL_API_BASE_URL (an absolute https:// endpoint)",
    )
}
val releaseStoreFile = releaseStorePath?.let { path ->
    val candidate = file(path)
    val resolved = when {
        candidate.isAbsolute -> candidate
        releasePropertiesFile != null -> releasePropertiesFile.parentFile.resolve(path)
        else -> rootProject.file(path)
    }
    resolved.also {
        if (!it.isFile) {
            throw GradleException("Release keystore file does not exist: ${it.absolutePath}")
        }
    }
}

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    namespace = "com.tripassistant.app"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.tripassistant.app"
        minSdk = 26
        targetSdk = 37
        versionCode = 3
        versionName = "1.2.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        vectorDrawables.useSupportLibrary = true
    }

    signingConfigs {
        if (releaseSigningConfigured) {
            create("release") {
                storeFile = releaseStoreFile
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
                enableV1Signing = true
                enableV2Signing = true
                enableV3Signing = true
            }
        }
    }

    buildTypes {
        debug {
            buildConfigField("String", "DEFAULT_BASE_URL", buildConfigString(debugApiBaseUrl))
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            buildConfigField("String", "DEFAULT_BASE_URL", buildConfigString(releaseApiBaseUrl))
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            if (releaseSigningConfigured) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        resources.excludes += setOf(
            "/META-INF/{AL2.0,LGPL2.1}",
            "META-INF/INDEX.LIST",
            "META-INF/DEPENDENCIES",
        )
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }

    lint {
        abortOnError = true
        checkReleaseBuilds = true
        warningsAsErrors = false
    }
}

tasks.register("verifyReleaseSigningConfig") {
    group = "verification"
    description = "Fail unless formal Android release signing is fully configured."
    doLast {
        if (!releaseSigningConfigured) {
            throw GradleException(
                "Formal release signing is not configured. Set the four " +
                    "TRAVEL_RELEASE_* variables; unsigned release artifacts are not publishable.",
            )
        }
        if (releaseApiBaseUrlRaw == null) {
            throw GradleException(
                "Formal release requires TRAVEL_API_BASE_URL (an absolute https:// endpoint).",
            )
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2026.09.00"))
    implementation("androidx.activity:activity-compose:1.13.1")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.11.1")
    implementation("androidx.navigation:navigation-compose:2.10.2")
    implementation("androidx.datastore:datastore-preferences:1.3.0")

    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.11.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.13.0")
    implementation("com.squareup.okhttp3:okhttp:5.5.1")
    implementation("io.coil-kt.coil3:coil-compose:3.3.0")
    implementation("io.coil-kt.coil3:coil-network-okhttp:3.3.0")

    debugImplementation("androidx.compose.ui:ui-tooling")
    debugImplementation("androidx.compose.ui:ui-test-manifest")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.11.0")

    androidTestImplementation(platform("androidx.compose:compose-bom:2026.09.00"))
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
}
