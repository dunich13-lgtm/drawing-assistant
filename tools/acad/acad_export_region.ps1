# Read-only for the client drawing: copies everything that lies fully inside a model-space window into a NEW drawing
# (Wblock), opens that copy, saves it as AutoCAD 2018 DXF and closes it. The open (client) drawing is never changed
# or saved. Used by tools/ee_export.py to cut one floor plan / facade / section out of a sheet for the EE engine.
# Usage: & tools\acad\acad_export_region.ps1 -X0 265000 -X1 269000 -Y0 127000 -Y1 131500 -Out 'C:\...\L00.dxf' [-DocName '*.dwg']
param([Parameter(Mandatory)][double]$X0, [Parameter(Mandatory)][double]$X1, [Parameter(Mandatory)][double]$Y0,
      [Parameter(Mandatory)][double]$Y1, [Parameter(Mandatory)][string]$Out, [string]$DocName)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'AcadCommon.ps1')

# AutoCAD answers "busy" (RPC_E_CALL_REJECTED) while it opens / saves: wait and try again, a limited number of times
function Invoke-Acad([scriptblock]$Call, [string]$What) {
    for ($i = 1; $i -le 40; $i++) {
        try { $r = & $Call; return ,$r } catch {
            if ($_.Exception.HResult -ne -2147418111 -and "$($_.Exception.Message)" -notmatch 'RPC_E_CALL_REJECTED|0x80010001') { throw }
            Start-Sleep -Milliseconds 500
        }
    }
    throw "AutoCAD stayed busy during: $What"
}

$doc = Get-AcadDoc $DocName
$acad = $doc.Application
$name = 'EE_EXPORT_' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$ss = $doc.SelectionSets.Add($name)        # (a collection: not passed through Invoke-Acad, which would unroll it)
$tmpDwg = [IO.Path]::ChangeExtension($Out, '.tmp.dwg')
try {
    $p1 = [double[]]@($X0, $Y0, 0.0); $p2 = [double[]]@($X1, $Y1, 0.0)
    # a window selection only sees what is on screen: zoom to the window (view only, nothing in the drawing changes)
    Invoke-Acad { $acad.ZoomWindow($p1, $p2) } 'zoom' | Out-Null
    Invoke-Acad { $ss.Select(0, $p1, $p2) } 'select' | Out-Null          # 0 = window: entities fully inside
    Invoke-Acad { $acad.ZoomPrevious() } 'zoom back' | Out-Null
    $n = $ss.Count
    if ($n -eq 0) { throw "nothing inside the window" }
    if (Test-Path $tmpDwg) { Remove-Item $tmpDwg -Force }
    Invoke-Acad { $doc.Wblock($tmpDwg, $ss) } 'wblock' | Out-Null    # a new file; the client drawing is unchanged
} finally {
    try { $ss.Delete() } catch { }
}
$copy = $null; for ($i = 0; $i -lt 40 -and -not $copy; $i++) { try { $copy = $acad.Documents.Open($tmpDwg, $false) } catch { Start-Sleep -Milliseconds 500 } }; if (-not $copy) { throw "could not open the copy $tmpDwg" }
try {
    if (Test-Path $Out) { Remove-Item $Out -Force }
    Invoke-Acad { $copy.SaveAs($Out, 65) } 'save as DXF' | Out-Null      # 65 = acR2018_dxf (AutoCAD 2018 DXF)
} finally {
    Invoke-Acad { $copy.Close($false) } 'close the copy' | Out-Null
    Invoke-Acad { $doc.Activate() } 'back to the drawing' | Out-Null
}
Remove-Item $tmpDwg -Force -ErrorAction SilentlyContinue
if (-not (Test-Path $Out)) { throw "no DXF written: $Out" }
"OK $n entities -> $Out"
