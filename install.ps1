# csw installer for Windows. Running it again updates csw.
#   Without cloning:  irm https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.ps1 | iex
#   With the proxy:   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Marcejr117/claude-code-switcher/main/install.ps1))) -WithProxy
#   From a clone:     .\install.ps1 [-WithProxy]
# Only ASCII here: Windows PowerShell misreads the accents of a script without a BOM, and with one irm | iex fails.
# -WithProxy also installs the official claude-code-proxy build (needed for Codex and Cursor accounts).
param([switch]$WithProxy, [string]$Ref = 'main')
& {  # a scope of its own: with iex, what it sets would stay in the user's terminal
$ProgressPreference = 'SilentlyContinue'  # Invoke-WebRequest is far slower with the progress bar

$binDir = Join-Path $HOME '.local\bin'
$dataDir = Join-Path $HOME '.local\share\csw'
$temp = Join-Path ([IO.Path]::GetTempPath()) "csw-install-$PID"

# The py launcher avoids the Microsoft Store python.exe stub.
$ErrorActionPreference = 'Continue'  # a Python too old writes an error, and the next one is tried
$python = $null
foreach ($candidate in @(@('py', '-3'), @('python'))) {
    if (Get-Command $candidate[0] -ErrorAction SilentlyContinue) {
        $exe = & $candidate[0] @($candidate[1..9] | Where-Object { $_ }) -c 'import sys, tomllib; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe) { $python = $exe.Trim(); break }
    }
}
$ErrorActionPreference = 'Stop'
if (-not $python) { throw 'csw necesita Python 3.11 o posterior. Para instalarlo: winget install Python.Python.3.12' }
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Write-Warning 'No encuentro Claude Code, y csw lo necesita: https://claude.com/claude-code'
}

# .NET unzips and hashes: Windows PowerShell started from PowerShell 7 cannot use Expand-Archive nor Get-FileHash.
Add-Type -AssemblyName System.IO.Compression.FileSystem
try {
    New-Item -ItemType Directory -Force $binDir, $dataDir, $temp | Out-Null
    $here = $PSScriptRoot
    if (-not $here -or -not (Test-Path (Join-Path $here 'csw'))) {
        # Run through irm | iex: fetch the repository instead of a clone.
        $zip = Join-Path $temp 'csw.zip'
        Invoke-WebRequest "https://github.com/Marcejr117/claude-code-switcher/archive/refs/heads/$Ref.zip" -OutFile $zip -UseBasicParsing
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $temp)
        $here = (Get-ChildItem $temp -Directory | Select-Object -First 1).FullName
    }

    # The modules first: csw loads them as it runs, and sessions already open may call it right now.
    Copy-Item (Join-Path $here 'modules\*.py') $dataDir -Force
    # cmd and PowerShell start it through csw.cmd; Git Bash, by its first line.
    $csw = [IO.File]::ReadAllText((Join-Path $here 'csw')) -replace '^#![^\n]*', "#!/usr/bin/env -S `"$($python -replace '\\', '/')`""
    [IO.File]::WriteAllText((Join-Path $binDir 'csw'), $csw)
    Set-Content (Join-Path $binDir 'csw.cmd') "@`"$python`" `"%~dp0csw`" %*" -Encoding ASCII
    foreach ($old in 'hot.py', 'shared.py', 'deepseek_compat.py', 'csw.ps1') {  # left by earlier versions
        Remove-Item (Join-Path $dataDir $old) -Force -ErrorAction SilentlyContinue
    }
    # Skills that ship with csw (e.g. /delegar); other skills in that folder are left alone.
    $skills = Join-Path $HOME '.claude\skills'
    New-Item -ItemType Directory -Force $skills | Out-Null
    Copy-Item (Join-Path $here 'contrib\skills\*') $skills -Recurse -Force
    Write-Host "csw instalado en $binDir (Python: $python)"

    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (($userPath -split ';') -notcontains $binDir) {
        [Environment]::SetEnvironmentVariable('Path', "$binDir;$userPath", 'User')
        Write-Host "$binDir queda en el PATH: abre una terminal nueva para usar csw."
    }
    $env:Path = "$binDir;$env:Path"

    if ($WithProxy) {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'amd64' }
        $asset = "claude-code-proxy-windows-$arch.zip"
        $base = 'https://github.com/raine/claude-code-proxy/releases/latest/download'
        Invoke-WebRequest "$base/$asset" -OutFile (Join-Path $temp $asset) -UseBasicParsing
        # Served as application/octet-stream: read it as a file, .Content would be bytes.
        $sums = Join-Path $temp 'proxy.sha256'
        Invoke-WebRequest "$base/claude-code-proxy-windows-$arch.sha256" -OutFile $sums -UseBasicParsing
        $expected = ((Get-Content $sums -Raw).Trim() -split '\s+')[0]
        $bytes = [IO.File]::ReadAllBytes((Join-Path $temp $asset))
        $actual = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)) -replace '-'
        if ($actual -ne $expected) { throw "El hash de $asset no coincide con el publicado; no se instala el proxy" }
        [IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $temp $asset), (Join-Path $temp 'proxy'))
        $target = Join-Path $binDir 'claude-code-proxy.exe'
        if (Test-Path $target) {
            # A running proxy locks its exe, but Windows lets it be renamed.
            Move-Item $target "$target.old$PID" -Force
        }
        Copy-Item (Get-ChildItem (Join-Path $temp 'proxy') -Recurse -Filter 'claude-code-proxy.exe' | Select-Object -First 1).FullName $target
        Write-Host "claude-code-proxy instalado ($(& $target --version)). csw lo arranca cuando hace falta."
    }

    & (Join-Path $binDir 'csw.cmd') init
    Remove-Item (Join-Path $binDir 'claude-code-proxy.exe.old*') -Force -ErrorAction SilentlyContinue  # init stopped it
} finally {
    Remove-Item -Recurse -Force $temp -ErrorAction SilentlyContinue
}

Write-Host ''
Write-Host 'Listo. Abre Claude Code como siempre (claude); con /model eliges el modelo de cualquiera de tus cuentas.'
Write-Host '  csw add <proveedor> <nombre>  otra cuenta: claude, codex, deepseek, glm, orcarouter o cursor'
Write-Host '  csw                           tus cuentas y lo que puedes hacer con ellas'
Write-Host '  csw help                      la ayuda completa'
}
