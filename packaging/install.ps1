# Sets up what Quickslop needs when it runs from its source code. Started by Install.bat.
# Everything it installs is in this folder. It skips whatever this PC already has.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # Unpacking is many times slower with the progress bar.
$here = $PSScriptRoot
$tools = if ($env:QUICKSLOP_TOOLS) { $env:QUICKSLOP_TOOLS } else { Join-Path $env:LOCALAPPDATA 'Quickslop' }
$failed = @()

function Get-File([string]$pattern) {
    $file = Get-ChildItem -LiteralPath $here -Filter $pattern | Select-Object -First 1
    if (-not $file) { throw "$pattern is missing. Unzip all of Quickslop-installers.zip, then run Install.bat again." }
    $file.FullName
}

function Test-Version([string]$program, [string[]]$arguments, [version]$least) {
    # The Microsoft Store puts a stand-in python.exe on new PCs, so ask for a real answer.
    try {
        $said = (& $program @arguments 2>$null) -join ''
        $said -match '(\d+\.\d+)' -and [version]$Matches[1] -ge $least
    } catch { $false }
}

function Install-Step([string]$name, [scriptblock]$have, [scriptblock]$install) {
    if (& $have) { Write-Host "$name is already here."; return }
    Write-Host "Installing $name..."
    try { & $install; Write-Host "$name is ready." }
    catch { Write-Host "$name didn't install: $($_.Exception.Message)" -ForegroundColor Yellow; $script:failed += $name }
}

function Expand-Into([string]$zip, [string]$target, [scriptblock]$pick) {
    $temp = Join-Path ([IO.Path]::GetTempPath()) ('quickslop-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    try {
        Expand-Archive -LiteralPath $zip -DestinationPath $temp
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        & $pick $temp | Copy-Item -Destination $target -Recurse -Force
    } finally { Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue }
}

function Start-Installer([string]$file, [string[]]$arguments) {
    $code = (Start-Process -FilePath $file -ArgumentList $arguments -Wait -PassThru).ExitCode
    if ($code -notin 0, 3010) { throw "its installer stopped with code $code" }
}

Install-Step 'Python' { (Test-Version 'python' @('--version') '3.10') -or (Test-Version 'py' @('-3', '--version') '3.10') } {
    Start-Installer (Get-File 'python-*.exe') @('/passive', 'PrependPath=1', 'Include_test=0')
}
Install-Step 'Node.js' { Test-Version 'node' @('--version') '20.0' } {
    Start-Installer 'msiexec.exe' @('/i', ('"' + (Get-File 'node-*.msi') + '"'), '/passive', '/norestart')
}
Install-Step 'ffmpeg' { Test-Path (Join-Path $tools 'tools\ffmpeg.exe') } {
    Expand-Into (Get-File 'ffmpeg-*.zip') (Join-Path $tools 'tools') {
        param($from) Get-ChildItem -Path (Join-Path $from '*\bin\*') | Where-Object Name -ne 'ffplay.exe'
    }
}
Install-Step 'The AI upscaler' { Test-Path (Join-Path $tools 'upscaler\realesrgan-ncnn-vulkan.exe') } {
    Expand-Into (Get-File 'realesrgan-*.zip') (Join-Path $tools 'upscaler') {
        param($from) Get-Item (Join-Path $from 'realesrgan-ncnn-vulkan.exe'), (Join-Path $from 'vcomp140.dll'), (Join-Path $from 'models')
    }
}

Write-Host ''
if ($failed) { Write-Host "Not installed: $($failed -join ', '). Run Install.bat again, or see REQUIREMENTS.md." -ForegroundColor Yellow; exit 1 }
Write-Host 'All set. Download the Quickslop code, then double-click "Start Quickslop.bat" in it.'
