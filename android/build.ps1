param(
    [ValidateSet("owner", "friend")]
    [string]$Edition = "owner",
    [string]$DefaultUrl = "",
    [string]$SdkRoot = $(if ($env:ANDROID_HOME) { $env:ANDROID_HOME } elseif ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "" }),
    [string]$JdkRoot = $(if ($env:JAVA_HOME) { $env:JAVA_HOME } else { "" }),
    [string]$BuildToolsVersion = "34.0.0",
    [string]$CompileSdk = "34",
    [string]$KeystorePath = $(if ($env:ANDROID_KEYSTORE_PATH) { $env:ANDROID_KEYSTORE_PATH } else { "" }),
    [string]$KeyAlias = $(if ($env:ANDROID_KEY_ALIAS) { $env:ANDROID_KEY_ALIAS } else { "anima" }),
    [string]$StorePass = $(if ($env:ANDROID_STORE_PASS) { $env:ANDROID_STORE_PASS } else { "animadebugpass" }),
    [string]$KeyPass = $(if ($env:ANDROID_KEY_PASS) { $env:ANDROID_KEY_PASS } else { "" })
)

$ErrorActionPreference = "Stop"

if (-not $SdkRoot -or -not (Test-Path $SdkRoot)) {
    throw "Please set ANDROID_HOME / ANDROID_SDK_ROOT or pass -SdkRoot."
}
if (-not $KeyPass) { $KeyPass = $StorePass }

$proj = Split-Path -Parent $MyInvocation.MyCommand.Path
$bt = Join-Path $SdkRoot "build-tools\$BuildToolsVersion"
$platformJar = Join-Path $SdkRoot "platforms\android-$CompileSdk\android.jar"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$manifestRaw = [System.IO.File]::ReadAllText((Join-Path $proj "AndroidManifest.xml"), $utf8NoBom)
$verCode = if ($manifestRaw -match 'android:versionCode="([^"]+)"') { $Matches[1] } else { "7" }
$baseVerName = if ($manifestRaw -match 'android:versionName="([^"]+)"') { $Matches[1] } else { "1.0.6" }

$isFriend = ($Edition -eq "friend")
if ($isFriend) {
    $build = Join-Path $proj "build_friend"
    $apkName = "AnimaCockpit_Friend.apk"
    $verName = "$baseVerName-friend"
    if (-not $DefaultUrl) { $DefaultUrl = "http://10.126.126.1:8199/anima-mobile" }
    $defaultPort = 8199
    $prefKey = "friend_server_url"
    $offlineTitle = '\u672a\u8fde\u4e0a Anima \u670d\u52a1'
    $offlineHint = '\u8bf7\u786e\u8ba4\u624b\u673a\u7aef\u7ec4\u7f51\u5df2\u5f00\u542f\u8fde\u63a5\uff0c\u4e14\u4e3b\u673a\u7aef\u670d\u52a1\u5728\u7ebf\u3002'
    $settingsTitle = 'Anima \u670b\u53cb\u7248\u8fde\u63a5\u8bbe\u7f6e'
    $settingsHint = '\u586b\u5165\u670b\u53cb\u4e13\u5c5e\u670d\u52a1\u5730\u5740\uff08\u7559\u7a7a\u4fdd\u5b58\u6062\u590d\u9ed8\u8ba4 ' + $DefaultUrl + '\uff09\uff1a'
} else {
    $build = Join-Path $proj "build"
    $apkName = "AnimaCockpit.apk"
    $verName = $baseVerName
    if (-not $DefaultUrl) { $DefaultUrl = "http://192.168.1.100:8188/anima-mobile" }
    $defaultPort = 8188
    $prefKey = "server_url"
    $offlineTitle = '\u672a\u8fde\u4e0a ComfyUI'
    $offlineHint = '\u8bf7\u786e\u8ba4\u7535\u8111\u7aef ComfyUI \u5df2\u542f\u52a8\u4e14\u5f00\u542f\u5c40\u57df\u7f51\u76d1\u542c\uff08--listen\uff09\uff0c\u624b\u673a\u4e0e\u7535\u8111\u5728\u540c\u4e00 Wi-Fi \u4e0b\u3002'
    $settingsTitle = 'Anima \u9a7e\u9a76\u8231\u8fde\u63a5\u8bbe\u7f6e'
    $settingsHint = '\u586b\u5165\u7535\u8111\u5c40\u57df\u7f51 IP \u6216\u5b8c\u6574\u5730\u5740\uff08\u5982 192.168.1.100 \u6216 http://192.168.1.100:8188/anima-mobile\uff09\uff1a'
}

$genJava = Join-Path $build "gen"
$classes = Join-Path $build "classes"
$dexOut = Join-Path $build "dex"

if ($JdkRoot -and (Test-Path $JdkRoot)) {
    $env:JAVA_HOME = $JdkRoot
    $env:Path = "$(Join-Path $JdkRoot 'bin');$env:Path"
}

Remove-Item $build -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $build, $genJava, $classes, $dexOut | Out-Null

$manifestFlavor = $manifestRaw `
    -replace 'android:versionCode="[^"]*"', ('android:versionCode="' + $verCode + '"') `
    -replace 'android:versionName="[^"]*"', ('android:versionName="' + $verName + '"')
$manifestOut = Join-Path $build "AndroidManifest.xml"
[System.IO.File]::WriteAllText($manifestOut, $manifestFlavor, $utf8NoBom)

$flavorDir = Join-Path $genJava "com\anima\cockpit"
New-Item -ItemType Directory -Force -Path $flavorDir | Out-Null
$flavorJava = @"
package com.anima.cockpit;

final class BuildFlavor {
    static final boolean IS_FRIEND_EDITION = $($isFriend.ToString().ToLower());
    static final String VERSION_NAME = "$verName";
    static final String DEFAULT_URL = "$DefaultUrl";
    static final int DEFAULT_PORT = $defaultPort;
    static final String PREF_KEY_SERVER_URL = "$prefKey";
    static final String OFFLINE_TITLE = "$offlineTitle";
    static final String OFFLINE_HINT = "$offlineHint";
    static final String SETTINGS_TITLE = "$settingsTitle";
    static final String SETTINGS_HINT = "$settingsHint";
}
"@
[System.IO.File]::WriteAllText((Join-Path $flavorDir "BuildFlavor.java"), $flavorJava, $utf8NoBom)

Write-Host "[1/6] Compiling resources with aapt2 ($Edition)..."
& (Join-Path $bt "aapt2.exe") compile --dir (Join-Path $proj "res") -o (Join-Path $build "res.zip")
if ($LASTEXITCODE -ne 0) { throw "aapt2 compile failed" }

Write-Host "[2/6] Linking APK & generating R.java..."
& (Join-Path $bt "aapt2.exe") link `
    -I $platformJar `
    --manifest $manifestOut `
    --java $genJava `
    --min-sdk-version 24 `
    --target-sdk-version 34 `
    -o (Join-Path $build "unaligned.apk") `
    (Join-Path $build "res.zip")
if ($LASTEXITCODE -ne 0) { throw "aapt2 link failed" }

Write-Host "[3/6] Compiling Java sources..."
$javaFiles = @(Get-ChildItem (Join-Path $proj "src"), $genJava -Recurse -Filter "*.java" | ForEach-Object { $_.FullName })
& javac -encoding UTF-8 -source 1.8 -target 1.8 -Xlint:-deprecation `
    -classpath $platformJar `
    -d $classes `
    @javaFiles
if ($LASTEXITCODE -ne 0) { throw "javac failed" }

Write-Host "[4/6] Converting bytecode to classes.dex via d8..."
$classFiles = @(Get-ChildItem $classes -Recurse -Filter "*.class" | ForEach-Object { $_.FullName })
& (Join-Path $bt "d8.bat") --release --min-api 24 --lib $platformJar --output $dexOut @classFiles
if ($LASTEXITCODE -ne 0) { throw "d8 failed" }

Write-Host "[5/6] Packing classes.dex and aligning APK..."
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open((Join-Path $build "unaligned.apk"), [System.IO.Compression.ZipArchiveMode]::Update)
try {
    $entry = $zip.GetEntry("classes.dex")
    if ($entry) { $entry.Delete() }
    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, (Join-Path $dexOut "classes.dex"), "classes.dex", [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
} finally {
    $zip.Dispose()
}

& (Join-Path $bt "zipalign.exe") -p -f 4 (Join-Path $build "unaligned.apk") (Join-Path $build "aligned.apk")
if ($LASTEXITCODE -ne 0) { throw "zipalign failed" }

Write-Host "[6/6] Signing APK..."
if (-not $KeystorePath) {
    $KeystorePath = Join-Path $build "ephemeral-debug.jks"
}
if (-not (Test-Path $KeystorePath)) {
    & keytool -genkeypair -v `
        -keystore $KeystorePath `
        -alias $KeyAlias `
        -keyalg RSA -keysize 2048 -validity 10000 `
        -storepass $StorePass -keypass $KeyPass `
        -dname "CN=AnimaCockpit, O=Anima, C=CN"
    if ($LASTEXITCODE -ne 0) { throw "keytool failed" }
}

$finalApk = Join-Path $build $apkName
& (Join-Path $bt "apksigner.bat") sign `
    --v1-signing-enabled true `
    --v2-signing-enabled true `
    --v3-signing-enabled true `
    --ks $KeystorePath `
    --ks-key-alias $KeyAlias `
    --ks-pass "pass:$StorePass" `
    --key-pass "pass:$KeyPass" `
    --out $finalApk `
    (Join-Path $build "aligned.apk")
if ($LASTEXITCODE -ne 0) { throw "apksigner failed" }

& (Join-Path $bt "apksigner.bat") verify --verbose $finalApk
$apkItem = Get-Item $finalApk
Write-Host "BUILD_SUCCESS ($Edition): $($apkItem.FullName) ($([math]::Round($apkItem.Length / 1KB, 1)) KB)"
