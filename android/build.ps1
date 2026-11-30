param(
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
$build = Join-Path $proj "build"
$genJava = Join-Path $build "gen"
$classes = Join-Path $build "classes"
$dexOut = Join-Path $build "dex"

if ($JdkRoot -and (Test-Path $JdkRoot)) {
    $env:JAVA_HOME = $JdkRoot
    $env:Path = "$(Join-Path $JdkRoot 'bin');$env:Path"
}

Remove-Item $build -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $build, $genJava, $classes, $dexOut | Out-Null

Write-Host "[1/6] Compiling resources with aapt2..."
& (Join-Path $bt "aapt2.exe") compile --dir (Join-Path $proj "res") -o (Join-Path $build "res.zip")
if ($LASTEXITCODE -ne 0) { throw "aapt2 compile failed" }

Write-Host "[2/6] Linking APK & generating R.java..."
& (Join-Path $bt "aapt2.exe") link `
    -I $platformJar `
    --manifest (Join-Path $proj "AndroidManifest.xml") `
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

$finalApk = Join-Path $build "AnimaCockpit.apk"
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
Write-Host "BUILD_SUCCESS: $($apkItem.FullName) ($([math]::Round($apkItem.Length / 1KB, 1)) KB)"
