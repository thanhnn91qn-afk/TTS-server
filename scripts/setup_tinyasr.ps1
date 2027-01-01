# Installs the speech-to-text engine (TinyASR by Telegram, Apache-2.0):
#   - models\tinyasr\<lang>.tzf  + silero_vad.onnx   (downloaded from Hugging Face)
#   - native\tinyasr.dll                             (built from the Rust source)
# The DLL is a plain file in the project folder, so another Windows PC only needs a
# copy of the project; Rust is required on the machine that builds it once.
param(
    [string[]]$Languages = @("vi"),
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # the progress bar makes downloads many times slower

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

$ModelsDir = Join-Path $Root "models\tinyasr"
$NativeDir = Join-Path $Root "native"
$Dll = Join-Path $NativeDir "tinyasr.dll"
$SourceDir = Join-Path $NativeDir "tinyasr-src"
$Repo = "https://github.com/dkaraush/tinyasr.git"
$HfModels = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/"

New-Item -ItemType Directory -Force -Path $ModelsDir, $NativeDir | Out-Null

function Expand-Gzip {
    param([string]$GzPath, [string]$OutPath)
    $source = [System.IO.File]::OpenRead($GzPath)
    try {
        $gzip = New-Object System.IO.Compression.GZipStream($source, [System.IO.Compression.CompressionMode]::Decompress)
        $output = [System.IO.File]::Create($OutPath)
        try { $gzip.CopyTo($output) } finally { $output.Dispose(); $gzip.Dispose() }
    } finally { $source.Dispose() }
}

function Get-Model {
    param([string]$Name, [string]$Target)
    if ((Test-Path $Target) -and -not $Force) {
        Write-Host "$([System.IO.Path]::GetFileName($Target)) already installed."
        return
    }
    $gz = "$Target.gz"
    Write-Host "Downloading $Name ..."
    Invoke-WebRequest -Uri ($HfModels + $Name) -OutFile $gz
    Expand-Gzip -GzPath $gz -OutPath $Target
    Remove-Item $gz -Force
    $size = [math]::Round((Get-Item $Target).Length / 1MB, 1)
    Write-Host "  -> $Target ($size MB)"
}

# Voice activity detection: every recognition needs it.
Get-Model -Name "silero_vad.onnx.gz" -Target (Join-Path $ModelsDir "silero_vad.onnx")

# One pack may cover several languages (en-ru-uk.tzf), so ask the Hub which file
# holds the language instead of hard-coding the list of 37 packs.
$packs = @()
try {
    $meta = Invoke-RestMethod -Uri "https://huggingface.co/api/models/TelegramMessenger/TinyASR"
    $packs = $meta.siblings.rfilename | Where-Object { $_ -like "models/*.tzf.gz" } |
        ForEach-Object { [System.IO.Path]::GetFileName($_) }
} catch {
    Write-Host "Could not list the packs on Hugging Face ($_). Falling back to <lang>.tzf.gz."
}

foreach ($language in $Languages) {
    $code = $language.Trim().ToLower()
    if (-not $code) { continue }

    $pack = "$code.tzf.gz"
    if ($packs.Count -gt 0) {
        $match = $packs | Where-Object {
            ($_ -replace "\.tzf\.gz$", "").Split("-") -contains $code
        } | Select-Object -First 1
        if ($match) {
            $pack = $match
        } else {
            Write-Host "No TinyASR pack covers '$code'. See https://huggingface.co/TelegramMessenger/TinyASR"
            continue
        }
    }

    $target = Join-Path $ModelsDir ($pack -replace "\.gz$", "")
    Get-Model -Name $pack -Target $target
}

# --- the native library ----------------------------------------------------

if ((Test-Path $Dll) -and -not $Force) {
    Write-Host "native\tinyasr.dll already present. Use -Force to rebuild it."
} else {
    $cargo = Get-Command cargo -ErrorAction SilentlyContinue
    $git = Get-Command git -ErrorAction SilentlyContinue
    if (-not $cargo -or -not $git) {
        Write-Host ""
        Write-Host "Cannot build native\tinyasr.dll on this machine:"
        if (-not $cargo) { Write-Host "  - Rust is missing. Install it from https://rustup.rs (then reopen PowerShell)." }
        if (-not $git) { Write-Host "  - git is missing. Install it from https://git-scm.com/download/win" }
        Write-Host "  Or copy native\tinyasr.dll from a PC where it was already built."
        Write-Host "  Text-to-speech keeps working without it; only /stt stays off."
        exit 1
    }

    if (-not (Test-Path (Join-Path $SourceDir "Cargo.toml"))) {
        if (Test-Path $SourceDir) { Remove-Item -Recurse -Force $SourceDir }
        # blob:none + sparse: the repo also carries 1.3 GB of models we do not need.
        Write-Host "Fetching the TinyASR source ..."
        & git clone --depth 1 --filter=blob:none --sparse $Repo $SourceDir
        if ($LASTEXITCODE -ne 0) { throw "git clone failed (exit $LASTEXITCODE)." }
        & git -C $SourceDir sparse-checkout set src include
        if ($LASTEXITCODE -ne 0) { throw "git sparse-checkout failed (exit $LASTEXITCODE)." }
    }

    # Upstream builds an rlib and a static library; ctypes needs a DLL.
    $manifest = Join-Path $SourceDir "Cargo.toml"
    $text = Get-Content $manifest -Raw
    if ($text -notmatch "cdylib") {
        $patched = $text -replace 'crate-type = \["rlib", "staticlib"\]', 'crate-type = ["rlib", "staticlib", "cdylib"]'
        if ($patched -eq $text) { throw "Could not add cdylib to $manifest (upstream changed its crate-type)." }
        Set-Content -Path $manifest -Value $patched -NoNewline
        Write-Host "Patched Cargo.toml to also build a cdylib."
    }

    Write-Host "Building tinyasr.dll (release) ..."
    Push-Location $SourceDir
    try {
        & cargo build --release --features c-api
        if ($LASTEXITCODE -ne 0) { throw "cargo build failed (exit $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }

    $built = Join-Path $SourceDir "target\release\tinyasr.dll"
    if (-not (Test-Path $built)) { throw "cargo finished but $built is missing." }
    Copy-Item $built $Dll -Force
    Write-Host "  -> $Dll"
}

Write-Host ""
Write-Host "Speech-to-text ready. Check it with: GET http://localhost:8000/stt/status"
