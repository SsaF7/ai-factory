# Local launcher. Do not install packages or change the active environment.
$ErrorActionPreference = "Stop"
$candidates = @(
    (Join-Path $PSScriptRoot ".venv\Scripts\python.exe")
    (Join-Path $HOME ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe")
)
$systemPython = Get-Command python.exe -ErrorAction SilentlyContinue
if ($systemPython) { $candidates += $systemPython.Source }
Push-Location -LiteralPath $PSScriptRoot
try {
    foreach ($candidate in $candidates) {
        if (!(Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        & $candidate -B -c "import sys,importlib.util as u; sys.exit(not (sys.version_info >= (3,11) and all(u.find_spec(n) for n in ['docx','pypdf','pypdfium2'])))"
        if ($LASTEXITCODE -eq 0) {
            & $candidate -B -m academic_factory @args
            exit $LASTEXITCODE
        }
    }
    throw "Python 3.11+ required. Install requirements.txt in .venv."
} finally {
    Pop-Location
}
