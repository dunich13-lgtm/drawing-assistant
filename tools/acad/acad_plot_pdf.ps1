# Plots a DRAWING COPY to PDF at a true scale (default 1:100), the way an architect would: opens the given DWG/DXF
# (pass a copy - it is closed WITHOUT saving), sets its model layout to "DWG To PDF.pc3", extents, the smallest ISO
# sheet the drawing fits on at that scale, and plots to -Out. Used to make test PDFs (spec 001, acceptance test).
# Usage: & tools\acad\acad_plot_pdf.ps1 -Drawing 'C:\tmp\Plan_+0.00.dxf' -Out 'C:\tmp\Plan_+0.00.pdf' [-Scale 100]
#        [-Window x0,y0,x1,y1]  drawing units; use when the extents are wrong (e.g. a stray point far away)
param([Parameter(Mandatory)][string]$Drawing, [Parameter(Mandatory)][string]$Out, [int]$Scale = 100, [double[]]$Window)
$ErrorActionPreference = 'Stop'
$acad = [Runtime.InteropServices.Marshal]::GetActiveObject('AutoCAD.Application')
function Wait-Acad([scriptblock]$Call) {
    for ($i = 0; $i -lt 60; $i++) { try { $r = & $Call; return ,$r } catch { if ("$($_.Exception.Message)" -notmatch 'RPC_E_CALL_REJECTED|0x80010001') { throw }; Start-Sleep -Milliseconds 500 } }
    throw 'AutoCAD stayed busy'
}
$before = $acad.ActiveDocument
$doc = $null
for ($i = 0; $i -lt 40 -and -not $doc; $i++) { try { $doc = $acad.Documents.Open($Drawing, $true) } catch { Start-Sleep -Milliseconds 500 } }
if (-not $doc) { throw "could not open $Drawing" }
try {
    $lay = $null                                                      # a just-opened drawing answers after a moment
    for ($i = 0; $i -lt 60 -and -not $lay; $i++) { try { $lay = $doc.Layouts.Item('Model') } catch { }; if (-not $lay) { Start-Sleep -Milliseconds 500 } }
    if (-not $lay) { throw "the model layout of $Drawing did not answer" }
    Wait-Acad { $lay.ConfigName = 'DWG To PDF.pc3' } | Out-Null
    Wait-Acad { $lay.RefreshPlotDeviceInfo() } | Out-Null
    # extents stored in a DXF can be stale (copies written by tools): zoom to extents so AutoCAD recomputes them
    Wait-Acad { $doc.Activate() } | Out-Null
    Wait-Acad { $acad.ZoomExtents() } | Out-Null
    # drawing extents in mm (units are mm in these test drawings) -> sheet size needed at 1:Scale
    if ($Window) { $mn = @($Window[0], $Window[1]); $mx = @($Window[2], $Window[3]) }
    else { $mn = $doc.GetVariable('EXTMIN'); $mx = $doc.GetVariable('EXTMAX') }
    $w = ($mx[0] - $mn[0]) / $Scale + 40; $h = ($mx[1] - $mn[1]) / $Scale + 40
    $long = [Math]::Max($w, $h); $short = [Math]::Min($w, $h)
    $names = @($lay.GetCanonicalMediaNames())
    $sheets = @(@('A4', 297, 210), @('A3', 420, 297), @('A2', 594, 420), @('A1', 841, 594), @('A0', 1189, 841))
    $pick = $null
    foreach ($s in $sheets) {
        if ($long -le $s[1] -and $short -le $s[2]) {
            $pick = $names | Where-Object { $_ -match "ISO_full_bleed_$($s[0])_" } | Select-Object -First 1
            if ($pick) { break }
        }
    }
    if (-not $pick) { $pick = $names | Where-Object { $_ -match 'ISO_full_bleed_A0_' } | Select-Object -First 1 }
    Wait-Acad { $lay.CanonicalMediaName = $pick } | Out-Null
    Wait-Acad { $lay.PaperUnits = 1 } | Out-Null                       # millimetres
    if ($Window) {
        $p1 = New-Object 'double[]' 2; $p1[0] = $Window[0]; $p1[1] = $Window[1]
        $p2 = New-Object 'double[]' 2; $p2[0] = $Window[2]; $p2[1] = $Window[3]
        Wait-Acad { $lay.SetWindowToPlot($p1, $p2) } | Out-Null
        Wait-Acad { $lay.PlotType = 4 } | Out-Null                     # window
    } else { Wait-Acad { $lay.PlotType = 1 } | Out-Null }               # extents
    Wait-Acad { $lay.UseStandardScale = $false } | Out-Null
    Wait-Acad { $lay.SetCustomScale(1.0, [double]$Scale) } | Out-Null  # 1 mm paper = Scale mm model
    Wait-Acad { $lay.CenterPlot = $true } | Out-Null
    $doc.SetVariable('BACKGROUNDPLOT', 0)
    if (Test-Path $Out) { Remove-Item $Out -Force }
    $ok = Wait-Acad { $doc.Plot.PlotToFile($Out) }
} finally {
    Wait-Acad { $doc.Close($false) } | Out-Null                         # never saved
    if ($before) { try { $before.Activate() } catch { } }
}
if (-not (Test-Path $Out)) { throw "no PDF written: $Out" }
"OK $Drawing -> $Out (1:$Scale, $pick)"
