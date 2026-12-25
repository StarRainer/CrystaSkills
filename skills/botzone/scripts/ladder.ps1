# Read-only entry point for Windows. Keep account writes out of this command.
[CmdletBinding()]
param(
    [ValidateSet('doctor', 'opponents')]
    [string]$Mode = 'opponents',
    [string]$Game,
    [ValidatePattern('^[0-9a-f]{24}$')]
    [string]$BotId,
    [ValidatePattern('^[0-9a-f]{24}$')]
    [string]$AuthorId,
    [ValidatePattern('^[0-9a-f]{24}$')]
    [string]$VersionId,
    [ValidateSet('highest', 'lowest', 'above', 'below')]
    [string]$Strategy,
    [ValidatePattern('^[0-9a-f]{24}$')]
    [string]$Opponent
)
$ErrorActionPreference = 'Stop'
if ($Game -and $BotId) { throw 'Specify either Game or BotId.' }
if ($Opponent -and $Strategy) { throw 'Specify either Opponent or Strategy.' }

# Skip Windows Store execution aliases. Prefer the bundled runtime in Codex.
$node = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
$python = $null
if ($node -and (Get-Item -LiteralPath $node.Source).Directory.Parent.Parent) {
    $candidate = Join-Path (Get-Item -LiteralPath $node.Source).Directory.Parent.Parent.FullName 'python\python.exe'
    if (Test-Path -LiteralPath $candidate -PathType Leaf) { $python = $candidate }
}
if (-not $python) {
    $python = Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\python.exe' } |
        Select-Object -First 1 -ExpandProperty Source
}
if (-not $python) { throw 'Python 3.9+ required. See references/usage.md.' }

$arguments = @('-I', '-S', '-B', '-X', 'utf8')
if ($Mode -eq 'doctor') {
    $arguments += (Join-Path $PSScriptRoot 'doctor.py')
} else {
    $arguments += @((Join-Path $PSScriptRoot 'ladder.py'), 'opponents')
}
if ($Game) { $arguments += "--game=$Game" }
if ($BotId) { $arguments += $BotId }
if ($AuthorId) { $arguments += "--author-id=$AuthorId" }
if ($VersionId) { $arguments += "--version-id=$VersionId" }
if ($Strategy) { $arguments += "--strategy=$Strategy" }
if ($Opponent) { $arguments += "--opponent=$Opponent" }
& $python @arguments
exit $LASTEXITCODE
