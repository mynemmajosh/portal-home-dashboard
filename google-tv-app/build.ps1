# Builds HomeDashboard-tv.apk without Android Studio or Gradle.
#
#   .\build.ps1 -Url http://192.168.1.10:8090 -Tools C:\path\to\tools
#
# -Tools must contain:  jdk\<jdk-17 folder>   bt\<build-tools 35 folder>   pf\<android-35 platform folder>
# (Temurin JDK 17 zip, build-tools_r35.0.1_windows.zip and platform-35_r02.zip from dl.google.com, unzipped.)
# -Url is the dashboard address the app opens; it can be changed later without rebuilding (see README).
param(
    [Parameter(Mandatory = $true)][string]$Url,
    [Parameter(Mandatory = $true)][string]$Tools,
    [string]$KeyStore = "$PSScriptRoot\signing\homedashboard.jks",
    [string]$Out = "$PSScriptRoot\HomeDashboard-tv.apk"
)
# Build tools print notes on stderr, so failures are detected by exit code ($LASTEXITCODE) instead
$ErrorActionPreference = "Continue"
Add-Type -AssemblyName System.Drawing

$jdk = (Get-ChildItem "$Tools\jdk" -Directory | Select-Object -First 1).FullName
$bt = (Get-ChildItem "$Tools\bt" -Directory | Select-Object -First 1).FullName
$androidJar = (Get-ChildItem "$Tools\pf" -Recurse -Filter android.jar | Select-Object -First 1).FullName
$env:JAVA_HOME = $jdk
$env:PATH = "$jdk\bin;$env:PATH"

$src = $PSScriptRoot
$work = Join-Path $env:TEMP "homedash-tv-build"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Force "$work\res\values", "$work\res\drawable", "$work\res\mipmap", "$work\gen", "$work\classes", "$work\dex" | Out-Null

# --- Resources: name, dashboard address, icons
$safeUrl = [System.Security.SecurityElement]::Escape($Url.TrimEnd('/'))
@"
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">Home Dashboard</string>
    <string name="default_url">$safeUrl</string>
</resources>
"@ | Set-Content "$work\res\values\strings.xml" -Encoding utf8

function New-Art([int]$w, [int]$h, [string]$path, [bool]$withText) {
    $bmp = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = "AntiAlias"; $g.TextRenderingHint = "AntiAliasGridFit"
    $bg = New-Object System.Drawing.Drawing2D.LinearGradientBrush (New-Object System.Drawing.Rectangle 0, 0, $w, $h), ([System.Drawing.Color]::FromArgb(255, 20, 40, 70)), ([System.Drawing.Color]::FromArgb(255, 8, 14, 26)), 45
    $g.FillRectangle($bg, 0, 0, $w, $h)
    # house outline
    $s = [Math]::Min($w, $h) * 0.55
    $cx = if ($withText) { $h * 0.55 } else { $w / 2 }
    $cy = $h / 2
    $pen = New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(255, 240, 180, 60)), ([Math]::Max(3, $s * 0.08))
    $pen.LineJoin = "Round"
    $roof = @((New-Object System.Drawing.PointF ($cx - $s / 2), ($cy - $s * 0.05)), (New-Object System.Drawing.PointF $cx, ($cy - $s / 2)), (New-Object System.Drawing.PointF ($cx + $s / 2), ($cy - $s * 0.05)))
    $g.DrawLines($pen, $roof)
    $g.DrawRectangle($pen, [float]($cx - $s * 0.36), [float]($cy - $s * 0.08), [float]($s * 0.72), [float]($s * 0.52))
    $g.FillRectangle((New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, 240, 180, 60))), [float]($cx - $s * 0.08), [float]($cy + $s * 0.14), [float]($s * 0.16), [float]($s * 0.3))
    if ($withText) {
        $f = New-Object System.Drawing.Font "Segoe UI", ($h * 0.17), ([System.Drawing.FontStyle]::Bold), ([System.Drawing.GraphicsUnit]::Pixel)
        $g.DrawString("Home", $f, [System.Drawing.Brushes]::White, [float]($h * 1.0), [float]($h * 0.22))
        $g.DrawString("Dashboard", $f, [System.Drawing.Brushes]::White, [float]($h * 1.0), [float]($h * 0.47))
    }
    $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
}
New-Art 320 180 "$work\res\drawable\banner.png" $true
New-Art 192 192 "$work\res\mipmap\ic_launcher.png" $false

# --- Compile resources, link manifest
$aapt2 = "$bt\aapt2.exe"
& $aapt2 compile --dir "$work\res" -o "$work\res.zip"; if ($LASTEXITCODE) { throw "aapt2 compile failed" }
& $aapt2 link -I $androidJar --manifest "$src\AndroidManifest.xml" --java "$work\gen" `
    --min-sdk-version 26 --target-sdk-version 34 --version-code 6 --version-name 1.3.2 `
    -o "$work\base.apk" "$work\res.zip"; if ($LASTEXITCODE) { throw "aapt2 link failed" }

# --- Java -> classes -> dex
$javaFiles = @(Get-ChildItem "$src\src", "$work\gen" -Recurse -Filter *.java | ForEach-Object { $_.FullName })
& javac -source 8 -target 8 -Xlint:-options -encoding UTF-8 -classpath $androidJar -d "$work\classes" @javaFiles
if ($LASTEXITCODE) { throw "javac failed" }
$classFiles = @(Get-ChildItem "$work\classes" -Recurse -Filter *.class | ForEach-Object { $_.FullName })
& "$bt\d8.bat" --release --min-api 26 --lib $androidJar --output "$work\dex" @classFiles
if ($LASTEXITCODE) { throw "d8 failed" }

# --- Add classes.dex to the APK, align, sign
Copy-Item "$work\base.apk" "$work\unsigned.apk"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open("$work\unsigned.apk", "Update")
[System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$work\dex\classes.dex", "classes.dex") | Out-Null
$zip.Dispose()
& "$bt\zipalign.exe" -f -p 4 "$work\unsigned.apk" "$work\aligned.apk"; if ($LASTEXITCODE) { throw "zipalign failed" }

if (-not (Test-Path $KeyStore)) {
    # A signing key made just for this app. Keep it: updates must be signed with the same key.
    New-Item -ItemType Directory -Force (Split-Path $KeyStore) | Out-Null
    $pw = [Convert]::ToBase64String((1..24 | ForEach-Object { Get-Random -Maximum 256 }))
    Set-Content "$KeyStore.pass" $pw -NoNewline -Encoding ascii
    & keytool -genkeypair -keystore $KeyStore -storepass $pw -keypass $pw -alias homedashboard `
        -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Home Dashboard TV" 2>&1 | Out-Null
    if ($LASTEXITCODE) { throw "keytool failed" }
}
$pw = Get-Content "$KeyStore.pass" -Raw
& "$bt\apksigner.bat" sign --ks $KeyStore --ks-pass "pass:$pw" --out $Out "$work\aligned.apk"
if ($LASTEXITCODE) { throw "apksigner failed" }
& "$bt\apksigner.bat" verify $Out; if ($LASTEXITCODE) { throw "apk verify failed" }
Remove-Item "$Out.idsig" -ErrorAction SilentlyContinue
"Built $Out ($([int]((Get-Item $Out).Length / 1KB)) KB) for $Url"
