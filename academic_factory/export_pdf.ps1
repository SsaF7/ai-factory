param(
    [Parameter(Mandatory = $true)][string]$Docx,
    [Parameter(Mandatory = $true)][string]$Pdf
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$word = $null
$document = $null
try {
    $word = New-Object -ComObject Word.Application
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    $fileName = $Docx
    $confirmConversions = $false
    $readOnly = $true
    $addToRecentFiles = $false
    $document = $word.Documents.Open([ref]$fileName, [ref]$confirmConversions, [ref]$readOnly, [ref]$addToRecentFiles)
    $document.ExportAsFixedFormat($Pdf, 17, $false, 0, 0, 1, 1, 0, $false)
}
finally {
    $noSave = 0
    try {
        if ($null -ne $document) { $document.Close([ref]$noSave) }
    }
    finally {
        if ($null -ne $word) { $word.Quit([ref]$noSave) }
    }
}
