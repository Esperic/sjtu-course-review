[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Use scripts/uninstall.sh on Linux or macOS.' }
$root = $env:SJTU_COURSE_REVIEW_HOME
if (!$root) { $root = Join-Path $HOME '.sjtu-course-review' }
$state = Join-Path $root 'install-state.json'
if (!(Test-Path -LiteralPath $state)) { Write-Host 'No managed installation.'; exit 0 }
# Use a base interpreter so the private venv is not locked during removal.
$py = (Get-Content -LiteralPath $state -Raw -Encoding UTF8 | ConvertFrom-Json).python
if (!(Test-Path -LiteralPath $py -PathType Leaf)) { $py = 'python.exe' }
& $py -X utf8 -B "$PSScriptRoot\windows_setup.py" --uninstall
exit $LASTEXITCODE
