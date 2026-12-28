# Windows PowerShell 5.1 / PowerShell 7. Run from a permanent checkout.
[CmdletBinding()]
param(
    [switch]$Minimal, [switch]$NoPdf, [switch]$NoCanvas,
    [switch]$NoPath, [switch]$AllAgents, [switch]$Repair
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Use scripts/install.sh on Linux or macOS.' }
if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
    throw 'The bundled tools require Windows x64.'
}
function Find-ReviewPython {
    foreach ($candidate in @('py.exe', 'python.exe', 'python3.exe',
                             "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")) {
        $app = Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (!$app -or $app.Source -like '*\Microsoft\WindowsApps\python*.exe') { continue }
        $opts = @()
        if ($candidate -eq 'py.exe') { $opts = @('-3') }
        $result = & $app.Source @opts -c 'import sys,struct;print(sys.executable if sys.version_info >= (3,9) and struct.calcsize(chr(80)) == 8 else 0)'
        if ($LASTEXITCODE -eq 0 -and $result -and $result -ne '0') {
            return @{Exe=$app.Source; Options=$opts}
        }
    }
}
$py = Find-ReviewPython
if (!$py -and !$Minimal) {
    if (!(Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'Install Python 3.12 x64 with venv or enable WinGet, then rerun this command.'
    }
    Write-Host 'Installing per-user Python 3.12 via WinGet...'
    & winget.exe install --id Python.Python.3.12 --exact --source winget --scope user --silent --disable-interactivity --accept-source-agreements --accept-package-agreements
    $py = Find-ReviewPython
}
if (!$py) { throw 'Install Python 3.9+ x64 with venv, then rerun this command.' }
$opts = $py.Options
$flags = @()
foreach ($name in @('Minimal','NoPdf','NoCanvas','NoPath','AllAgents','Repair')) {
    if ($PSBoundParameters[$name]) { $flags += '--' + $name.ToLowerInvariant() }
}
& $py.Exe @opts -X utf8 -B "$PSScriptRoot\windows_setup.py" @flags
exit $LASTEXITCODE
