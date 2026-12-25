param(
    [Parameter(Mandatory = $true)]
    [string]$PropertiesFile,

    [Parameter(Mandatory = $true)]
    [string]$ApiBaseUrl
)

$ErrorActionPreference = "Stop"
$androidRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not (Test-Path -LiteralPath $PropertiesFile -PathType Leaf)) {
    throw "Release signing properties file was not found: $PropertiesFile"
}

$uri = [uri]$ApiBaseUrl
if (
    $uri.Scheme -ne "https" -or
    [string]::IsNullOrWhiteSpace($uri.Host) -or
    $uri.UserInfo -ne "" -or
    $uri.Query -ne "" -or
    $uri.Fragment -ne ""
) {
    throw "ApiBaseUrl must be an absolute HTTPS URL without credentials, query, or fragment."
}

if (-not $env:JAVA_HOME) {
    $studioJbr = "D:\Andriod Studio\jbr"
    if (Test-Path -LiteralPath $studioJbr) {
        $env:JAVA_HOME = $studioJbr
    } else {
        throw "JAVA_HOME is not set and Android Studio JBR was not found."
    }
}

if (-not $env:ANDROID_HOME) {
    $sdkCandidates = @(
        "$env:LOCALAPPDATA\Android\Sdk",
        "D:\Android\Sdk"
    )
    $detectedSdk = $sdkCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $detectedSdk) {
        throw "ANDROID_HOME is not set and no Android SDK was detected."
    }
    $env:ANDROID_HOME = $detectedSdk
}
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
foreach ($name in @(
    "TRAVEL_RELEASE_STORE_FILE",
    "TRAVEL_RELEASE_STORE_PASSWORD",
    "TRAVEL_RELEASE_KEY_ALIAS",
    "TRAVEL_RELEASE_KEY_PASSWORD"
)) {
    Remove-Item -Path "Env:$name" -ErrorAction SilentlyContinue
}
$env:TRAVEL_RELEASE_PROPERTIES = (Resolve-Path -LiteralPath $PropertiesFile).Path
$env:TRAVEL_API_BASE_URL = $ApiBaseUrl.Trim()

Push-Location $androidRoot
try {
    & ".\gradlew.bat" clean verifyReleaseSigningConfig assembleRelease --no-daemon
    if ($LASTEXITCODE -ne 0) {
        throw "Gradle release build failed with exit code $LASTEXITCODE."
    }

    $apkPath = Join-Path $androidRoot "app\build\outputs\apk\release\app-release.apk"
    if (-not (Test-Path -LiteralPath $apkPath -PathType Leaf)) {
        throw "Signed release APK was not produced: $apkPath"
    }

    $buildToolsRoot = Join-Path $env:ANDROID_HOME "build-tools"
    $apksigner = Get-ChildItem -LiteralPath $buildToolsRoot -Directory |
        Sort-Object Name -Descending |
        ForEach-Object { Join-Path $_.FullName "apksigner.bat" } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
    if (-not $apksigner) {
        throw "apksigner.bat was not found under $buildToolsRoot."
    }

    & $apksigner verify --verbose --print-certs $apkPath
    if ($LASTEXITCODE -ne 0) {
        throw "apksigner verification failed with exit code $LASTEXITCODE."
    }

    $hash = Get-FileHash -LiteralPath $apkPath -Algorithm SHA256
    Write-Output "APK=$apkPath"
    Write-Output "SHA256=$($hash.Hash)"
} finally {
    Pop-Location
}

