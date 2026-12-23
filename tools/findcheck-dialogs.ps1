# Windows CI only (windows-test-build.yml, "Find files check"): answers the two Windows pickers
# that VidGrab's library opens during the check, the way a person would. The first picker is
# Find files' folder picker: the moved folder is typed in and Select Folder pressed. The second
# is a row's Find file: the renamed file is typed in and Open pressed. A picture of each picker
# is saved next to VidGrab's own pictures before it is answered.
param(
  [Parameter(Mandatory = $true)][int]$AppPid,
  [Parameter(Mandatory = $true)][string]$Folder,
  [Parameter(Mandatory = $true)][string]$File,
  [Parameter(Mandatory = $true)][string]$Shots,
  [int]$Seconds = 170
)
$ErrorActionPreference = "Continue"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms, System.Drawing
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$log = Join-Path $Shots "dialogs.txt"
function Say($t) { Add-Content -LiteralPath $log -Value ("{0:HH:mm:ss} {1}" -f (Get-Date), $t); Write-Host $t }

function Shot($name, $el) {
  try {
    $r = $el.Current.BoundingRectangle
    $bmp = New-Object System.Drawing.Bitmap ([int]$r.Width), ([int]$r.Height)
    [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen([int]$r.X, [int]$r.Y, 0, 0, $bmp.Size)
    $bmp.Save((Join-Path $Shots "shot-$name.jpg"), [System.Drawing.Imaging.ImageFormat]::Jpeg)
  } catch { Say "picture failed: $_" }
}

function Dialogs {
  $cond = New-Object System.Windows.Automation.PropertyCondition($AE::ProcessIdProperty, $AppPid)
  $out = @()
  foreach ($w in $AE::RootElement.FindAll($TS::Children, $cond)) {
    # the picker is a top-level #32770 window, or a #32770 child of VidGrab's window
    if ($w.Current.ClassName -eq "#32770") { $out += $w; continue }
    $c2 = New-Object System.Windows.Automation.PropertyCondition($AE::ClassNameProperty, "#32770")
    foreach ($d in $w.FindAll($TS::Children, $c2)) { $out += $d }
  }
  return $out
}

Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetForegroundWindow(System.IntPtr h);'
function Keys($text) { return ($text -replace '([+^%~(){}\[\]])', '{$1}') }

function Answer($dlg, $text) {
  # The name box has the keyboard focus when a picker opens (the caret is in it), so the path
  # is typed the way a person types it: into the focused box, then Enter.
  $h = [IntPtr]$dlg.Current.NativeWindowHandle
  $null = [W.U]::SetForegroundWindow($h)
  try { $dlg.SetFocus() } catch { }
  Start-Sleep -Milliseconds 300
  $edits = $dlg.FindAll($TS::Descendants, (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)))
  Say "name boxes seen: $($edits.Count)"
  foreach ($e in $edits) {
    if ($e.Current.AutomationId -in @("1148", "1152") -or $e.Current.Name -match "name|Folder") {
      try { $e.SetFocus(); Start-Sleep -Milliseconds 200 } catch { }
      break
    }
  }
  if ($text) {
    [System.Windows.Forms.SendKeys]::SendWait("^a")
    [System.Windows.Forms.SendKeys]::SendWait((Keys $text))
    Start-Sleep -Milliseconds 400
  }
  Say "pressing Enter"
  [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
  return $true
}

$answered = 0
$end = (Get-Date).AddSeconds($Seconds)
while ($answered -lt 2 -and (Get-Date) -lt $end) {
  if (-not (Get-Process -Id $AppPid -ErrorAction SilentlyContinue)) { Say "VidGrab has closed"; break }
  $d = @(Dialogs) | Select-Object -First 1
  if ($d) {
    Start-Sleep -Milliseconds 1200          # let it finish drawing
    $what = if ($answered -eq 0) { $Folder } else { $File }
    Say "picker $($answered + 1): '$($d.Current.Name)'"
    Shot ("picker-" + ($answered + 1)) $d
    if (Answer $d $what) { $answered++ }
    Start-Sleep -Seconds 2
    # still open: a folder typed in can open it instead of picking it; press the button again
    $again = @(Dialogs) | Select-Object -First 1
    if ($again -and $answered -eq 1 -and $what -eq $Folder) {
      Say "folder picker still open: pressing Select Folder again"
      $null = Answer $again ""
    }
  }
  Start-Sleep -Milliseconds 300
}
Say "answered $answered picker(s)"
