# The ONE tool for changing drawings in AutoCAD on the user's request (the pipeline itself stays read-only).
# Every new command or rule goes into THIS file; no separate scripts per job.
#
#   -Status                 open drawings, the active one, unsaved changes, number of objects
#   -Selection              what the user has selected in AutoCAD (handle, type, layer, geometry, box)
#   -Command '<text>'       AutoCAD command-line input, e.g. '_.STRETCH _C 0,0 10,10  50,0' or '_.LINE 0,0 100,0 '
#   -Lisp '(expr)'          one AutoLISP expression, e.g. '(command "_.MOVE" (handent "2A1") "" "0,0" "120,0")'
#   -Undo [-Steps n]        take back the last n changes made through this tool (default 1)
#   -DocName '<name>'       which drawing, when several are open (it must be the active tab for edits)
#
# Rules built in (spec: CLAUDE.md "AutoCAD"):
#   * one change = one undo step (UNDO BEGIN/END), so one Ctrl+Z or -Undo removes it completely;
#   * never saves, closes or exports: SAVE / QSAVE / SAVEAS / CLOSE / QUIT / PURGE / WBLOCK / ... are refused;
#   * it reports what changed (objects before / after, new objects, unsaved changes) after every edit;
#   * a command still waiting for input after the timeout is reported (the user presses Esc), never retried.
# Keep this file ASCII-only (Windows PowerShell 5.1 reads BOM-less files as ANSI).
param(
    [switch]$Status,
    [switch]$Selection,
    [string]$Command,
    [string]$Lisp,
    [switch]$Undo,
    [int]$Steps = 1,
    [string]$DocName,
    [int]$TimeoutSec = 60
)
. (Join-Path $PSScriptRoot 'AcadCommon.ps1')

# commands that save, close, export or change the file / the program: never run by this tool
$Forbidden = '(?i)(^|[\s"(_.+-])(q?save|saveas|saveall|close|closeall|quit|exit|purge|-?purge|wblock|-?wblock|export|-?export|recover|audit|etransmit|archive|netload|appload|securityoptions|options|vla-save|vla-saveas|vla-close|vl-file-delete|vl-file-rename)(?=$|[\s")])'

function Wait-Quiet($acad, $doc, [int]$sec) {
    $deadline = (Get-Date).AddSeconds($sec)
    while ((Get-Date) -lt $deadline) {
        try {
            if ($acad.GetAcadState().IsQuiescent -and [int]$doc.GetVariable('CMDACTIVE') -eq 0) { return $true }
        } catch { }                                   # RPC_E_CALL_REJECTED while AutoCAD works: wait
        Start-Sleep -Milliseconds 300
    }
    return $false
}

function Get-Count($doc) { [int]$doc.ModelSpace.Count }

function Get-LastHandles($doc, [int]$n) {
    $ms = $doc.ModelSpace; $c = $ms.Count; $out = @()
    for ($i = [Math]::Max(0, $c - $n); $i -lt $c; $i++) { $e = $ms.Item($i); $out += "$($e.Handle)`t$(Get-EntityRow $e)" }
    $out
}

function Send-Edit($doc, [string]$text) {
    # one undo group around the user's command. The command is sent EXACTLY as written: a space or newline is Enter
    # in AutoCAD, so the text itself must end the command ('_.LINE 0,0 100,0 ' - the last space ends LINE). No extra
    # Enter is added: an Enter on an empty prompt would REPEAT the last command.
    $doc.SendCommand("_.UNDO _BEGIN`n")
    $doc.SendCommand($text)
    $doc.SendCommand("_.UNDO _END`n")
}

$acad = Get-Acad

if ($Status) {
    $act = try { $acad.ActiveDocument.Name } catch { '' }
    "AutoCAD $($acad.Version) - idle: $($acad.GetAcadState().IsQuiescent)"
    foreach ($d in $acad.Documents) {
        $mark = if ($d.Name -eq $act) { '*' } else { ' ' }
        "$mark $($d.Name) | unsaved changes: $([int]$d.GetVariable('DBMOD') -ne 0) | objects: $($d.ModelSpace.Count) | $($d.FullName)"
    }
    exit 0
}

$doc = Get-AcadDoc $DocName

if ($Selection) {
    $ss = $doc.PickfirstSelectionSet
    if ($ss.Count -eq 0) { "Nothing is selected in $($doc.Name)."; exit 0 }
    "$($ss.Count) selected in $($doc.Name):"
    foreach ($e in $ss) { "$($e.Handle)`t$(Get-EntityRow $e -WithBox)" }
    exit 0
}

if (-not ($Command -or $Lisp -or $Undo)) { throw 'Give -Status, -Selection, -Command, -Lisp or -Undo.' }
if ($acad.ActiveDocument.Name -ne $doc.Name) { throw "Make '$($doc.Name)' the active drawing tab in AutoCAD first (edits run in the active drawing)." }
$text = if ($Undo) { "_.UNDO $Steps" } elseif ($Lisp) { $Lisp.Trim() + "`n" } else { $Command }
if (-not $Undo -and $text -match $Forbidden) { throw "Refused: '$($matches[2])' saves, closes, exports or changes settings - this tool never does that. The user does it in AutoCAD." }
if ($Lisp -and -not ($text.StartsWith('(') -and $text.TrimEnd().EndsWith(')'))) { throw '-Lisp takes one expression in parentheses.' }
if ($text.Length -gt 1800) { throw 'The input is too long for one AutoCAD command line (max 1800 characters): split it.' }

$before = Get-Count $doc
$dirty0 = [int]$doc.GetVariable('DBMOD') -ne 0
if ($Undo) { $doc.SendCommand("$text`n") } else { Send-Edit $doc $text }
if (-not (Wait-Quiet $acad $doc $TimeoutSec)) {
    "WAITING: AutoCAD is still in the command after $TimeoutSec s (it wants more input). Ask the user to press Esc in AutoCAD; then -Undo removes any part that was done."
    exit 2
}
$after = Get-Count $doc
"OK $(if ($Undo) { "undid $Steps change(s)" } else { 'done as one undo step' }) in $($doc.Name)"
"objects: $before -> $after | unsaved changes: $([int]$doc.GetVariable('DBMOD') -ne 0) (before: $dirty0) | the drawing is NOT saved"
if ($after -gt $before) { "new objects:"; Get-LastHandles $doc ($after - $before) }
