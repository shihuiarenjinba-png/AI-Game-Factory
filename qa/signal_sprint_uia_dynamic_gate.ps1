# Windows desktop UIA dynamic gate. Run in an INTERACTIVE Windows user session.
# This is deliberately fail-closed; CI without an unlocked desktop cannot certify UIA.
param([Parameter(Mandatory)][string]$ExePath,
      [Parameter(Mandatory)][string]$OutputPath)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$expected = @{
 EN = @('Start / Retry (R)','Undo (U)','Save (Ctrl+S)','Load (L)','日本語 (J)')
 JP = @('開始 / 再挑戦 (R)','1手戻す (U)','保存 (Ctrl+S)','読込 (L)','English (J)')
}
$receipt = [ordered]@{
 schema = 'signal-sprint-dynamic-uia-v2'
 source_head = '1a349faa41663c417c40710140a4d50c79b62b78'
 workflow_head = $null
 actions_run_id = $null
 executable_sha256 = $null
 evidence = @()
 status = 'HOLD'
 errors = @()
}
$process = $null
$oldProfile = $env:USERPROFILE
try {
 $workflowHead = [string]$env:GITHUB_SHA
 $actionsRunId = [string]$env:GITHUB_RUN_ID
 if ($workflowHead -cnotmatch '^[a-f0-9]{40}$') { throw 'UIA_WORKFLOW_HEAD_INVALID' }
 if ($actionsRunId -cnotmatch '^[1-9][0-9]*$') { throw 'UIA_ACTIONS_RUN_ID_INVALID' }
 $receipt.workflow_head = $workflowHead
 $receipt.actions_run_id = [long]$actionsRunId
 if (-not [Environment]::UserInteractive) { throw 'NO_INTERACTIVE_WINDOWS_DESKTOP' }
 if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) { throw 'EXE_MISSING' }
 $receipt.executable_sha256 = (Get-FileHash -LiteralPath $ExePath -Algorithm SHA256).Hash.ToLowerInvariant()
 # Every action starts from an isolated process to prevent state leakage.
 foreach ($language in @('EN','JP')) {
  foreach ($targetName in $expected[$language]) {
     # Per-case isolated user profile: the production save_path() resolves Path.home().
   $oldProfile = $env:USERPROFILE
   $caseHome = Join-Path ([IO.Path]::GetTempPath()) ('signal-sprint-uia-' + [guid]::NewGuid().ToString('N'))
   New-Item -ItemType Directory -Path (Join-Path $caseHome '.signal-sprint') -Force | Out-Null
   $fixture = @{ version=1; position=@(0,0); collected=@(); turns=30; status='LOST' }
   if ($targetName -match '^(Start|開始|Load|読込)') {
     $fixture | ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $caseHome '.signal-sprint/save.json') -Encoding UTF8
   }
   $env:USERPROFILE = $caseHome
   $process = Start-Process -FilePath (Resolve-Path $ExePath).Path -WorkingDirectory (Split-Path (Resolve-Path $ExePath).Path) -PassThru
   $window = $null
   for ($attempt=0; $attempt -lt 40; $attempt++) {
    Start-Sleep -Milliseconds 500
    $process.Refresh()
    if ($process.HasExited) { throw 'GUI_PROCESS_EXITED' }
    if ($process.MainWindowHandle -ne [IntPtr]::Zero) {
     $window = [System.Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
     if ($window.Current.Name -eq 'Signal Sprint | EN') { break }
    }
   }
   if ($null -eq $window -or $window.Current.Name -ne 'Signal Sprint | EN') { throw 'EN_WINDOW_NOT_FOUND' }
   $condition = [System.Windows.Automation.PropertyCondition]::new(
      [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
      [System.Windows.Automation.ControlType]::Button)
   function Get-Buttons($w) {
     $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants,$condition)
     $names = @($all | ForEach-Object { [string]$_.Current.Name })
     return [pscustomobject]@{ Controls=$all; Names=$names }
   }
   if ($language -eq 'JP') {
     $before = Get-Buttons $window
     $toggle = @($before.Controls | Where-Object { $_.Current.Name -ceq '日本語 (J)' })
     if ($toggle.Count -ne 1) { throw 'EN_TOGGLE_NOT_UNIQUE' }
     $p = $toggle[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
     $p.Invoke()
     Start-Sleep -Milliseconds 500
     if ($window.Current.Name -ne 'Signal Sprint | JP') { throw 'JP_TOGGLE_NO_STATE_TRANSITION' }
   }
   $buttons = Get-Buttons $window
   $observed = @($buttons.Names | Sort-Object)
   $wanted = @($expected[$language] | Sort-Object)
   if ($buttons.Controls.Count -ne 5 -or ($observed -join [char]0) -cne ($wanted -join [char]0)) {
     throw "BUTTON_EXACT_SET_MISMATCH:$language; observed=$($buttons.Names -join ',')"
   }
   $matches = @($buttons.Controls | Where-Object { $_.Current.Name -ceq $targetName })
   if ($matches.Count -ne 1) { throw "BUTTON_NOT_UNIQUE:$targetName" }
   # Start must genuinely transition from LOST, not simply redraw PLAYING.
   if ($targetName -match '^(Start|開始)') {
     $loadName = if ($language -eq 'EN') { 'Load (L)' } else { '読込 (L)' }
     $loadControl = @($buttons.Controls | Where-Object { $_.Current.Name -ceq $loadName })
     if ($loadControl.Count -ne 1) { throw 'SETUP_LOAD_CONTROL_MISSING' }
     $loadControl[0].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
     Start-Sleep -Milliseconds 400
     $preNodes = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants,
       [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object {
         [string]$_.Current.ControlType.ProgrammaticName + ':' + [string]$_.Current.Name
       })
     if (-not @($preNodes | Where-Object { $_ -match '^ControlType\.Text:(LOST|失敗)(\r?\n|$)' }).Count) {
       throw 'START_PRECONDITION_LOST_NOT_OBSERVED'
     }
   }
   $button = $matches[0]
   if ($button.Current.ControlType -ne [System.Windows.Automation.ControlType]::Button -or
       -not $button.Current.IsEnabled -or $button.Current.IsOffscreen) { throw "BUTTON_NOT_ACCESSIBLE:$targetName" }
   $pattern = $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
   $button.SetFocus()
   Start-Sleep -Milliseconds 100
   if (-not [System.Windows.Automation.AutomationElement]::FocusedElement.Equals($button)) { throw "FOCUS_FAILED:$targetName" }
   # Capture UIA-visible state before invoking; title alone is not game-state evidence.
   $beforeTitle = $window.Current.Name
   $beforeNodes = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants,
     [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object {
       [string]$_.Current.ControlType.ProgrammaticName + ':' + [string]$_.Current.Name
     })
   $pattern.Invoke()
   Start-Sleep -Milliseconds 400
   $afterTitle = $window.Current.Name
   $afterNodes = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants,
     [System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object {
       [string]$_.Current.ControlType.ProgrammaticName + ':' + [string]$_.Current.Name
     })
   $transition = ($beforeTitle -cne $afterTitle)
   $uiaStateChanged = (($beforeNodes -join [char]0) -cne ($afterNodes -join [char]0))
   $lostNodes = @($afterNodes | Where-Object {
     # Native STATIC status is localized: EN=LOST, JP=失敗.
     $_ -match '^ControlType\.Text:(?:LOST|失敗)(?:\r?\n|$)'
   })
   $receipt.evidence += [ordered]@{
     language=$language; name=$targetName; control_type='ControlType.Button'
     invoke_pattern=$true; focus=$true; invoked=$true
     title_before=$beforeTitle; title_after=$afterTitle
     title_transition=$transition; uia_tree_changed=$uiaStateChanged
     uia_before=$beforeNodes; uia_after=$afterNodes
     lost_uia_nodes=$lostNodes
     side_effect_verified=$false
   }
   # Fail closed on every Invoke: an unchanged UIA tree/title is not an action result.
   # The expected behavior must be observable, not merely an InvokePattern call.
   $isLanguage = ($targetName -in @('日本語 (J)','English (J)'))
   if ($isLanguage) {
     $expectedTitle = if ($language -eq 'EN') { 'Signal Sprint | JP' } else { 'Signal Sprint | EN' }
     $semanticOk = ($afterTitle -ceq $expectedTitle)
   } else {
     # Assert localized, operation-specific UIA status rather than arbitrary tree mutation.
     $statusText = @($afterNodes | Where-Object { $_ -like 'ControlType.Text:*' }) -join "`n"
     if ($targetName -match '^(Start|開始)') {
       $semanticOk = ($statusText -match 'ControlType\.Text:(PLAYING|プレイ中)(\r?\n|$)')
     } elseif ($targetName -match '^(Undo|1手戻す)') {
       $semanticOk = ($statusText -match '(No move to undo|戻せる手がありません)')
     } elseif ($targetName -match '^(Save|保存)') {
       $savePath = Join-Path $caseHome '.signal-sprint/save.json'
       if (-not (Test-Path -LiteralPath $savePath -PathType Leaf)) {
         throw 'SAVE_FILE_NOT_CREATED'
       }
       try {
         $saved = Get-Content -LiteralPath $savePath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
       } catch {
         throw 'SAVE_JSON_INVALID'
       }
       $actualKeys = @($saved.PSObject.Properties.Name | Sort-Object)
       $expectedKeys = @('collected','position','status','turns','version')
       if (($actualKeys -join [char]0) -cne ($expectedKeys -join [char]0)) {
         throw 'SAVE_JSON_FIELD_SET_MISMATCH'
       }
       if (-not ($saved.position -is [System.Array]) -or $saved.position.Count -ne 2 -or
           -not ($saved.collected -is [System.Array]) -or $saved.collected.Count -ne 0 -or
           $saved.version -isnot [int] -or $saved.version -ne 1 -or
           $saved.position[0] -isnot [int] -or $saved.position[0] -ne 0 -or
           $saved.position[1] -isnot [int] -or $saved.position[1] -ne 0 -or
           $saved.turns -isnot [int] -or $saved.turns -ne 0 -or
           $saved.status -isnot [string] -or $saved.status -cne 'PLAYING') {
         throw 'SAVE_JSON_STATE_MISMATCH'
       }
       $semanticOk = ($statusText -match '(Saved on this computer|このPCに保存しました)')
     
     } elseif ($targetName -match '^(Load|読込)') {
       $semanticOk = ($statusText -match 'ControlType\.Text:(LOST|失敗)(\r?\n|$)')
     } else { $semanticOk = $false }
   }
   $receipt.evidence[-1].side_effect_verified = [bool]$semanticOk
   if (-not $semanticOk) { throw "ACTION_SEMANTIC_STATE_NOT_OBSERVABLE:$language/$targetName" }
   Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
   $process = $null
   $env:USERPROFILE = $oldProfile
   Remove-Item -LiteralPath $caseHome -Recurse -Force -ErrorAction SilentlyContinue
  }
 }
 # LOST must be observed in the exact Load case, then Start must leave LOST
 # and expose the localized PLAYING state. Unrelated LOST nodes cannot satisfy this gate.
 foreach ($requiredLanguage in @('EN','JP')) {
   $loadName = if ($requiredLanguage -eq 'EN') { 'Load (L)' } else { '読込 (L)' }
   $loadEvidence = @($receipt.evidence | Where-Object {
     $_.language -ceq $requiredLanguage -and $_.name -ceq $loadName
   })
   if ($loadEvidence.Count -ne 1) { throw "LOAD_UIA_CASE_NOT_UNIQUE:$requiredLanguage" }
   $lostToken = if ($requiredLanguage -eq 'EN') { 'ControlType.Text:LOST' } else { 'ControlType.Text:失敗' }
   $loadLost = @($loadEvidence[0].lost_uia_nodes | Where-Object { [string]$_ -ceq $lostToken })
   if ($loadLost.Count -eq 0) { throw "LOST_UIA_NOT_OBSERVED:$requiredLanguage" }

   $startName = if ($requiredLanguage -eq 'EN') { 'Start / Retry (R)' } else { '開始 / 再挑戦 (R)' }
   $startEvidence = @($receipt.evidence | Where-Object {
     $_.language -ceq $requiredLanguage -and $_.name -ceq $startName
   })
   if ($startEvidence.Count -ne 1) { throw "START_UIA_CASE_NOT_UNIQUE:$requiredLanguage" }
   $startLostBefore = @($startEvidence[0].uia_before | Where-Object { [string]$_ -ceq $lostToken })
   $playingToken = if ($requiredLanguage -eq 'EN') { 'ControlType.Text:PLAYING' } else { 'ControlType.Text:プレイ中' }
   $startPlayingAfter = @($startEvidence[0].uia_after | Where-Object { [string]$_ -ceq $playingToken })
   $startLostAfter = @($startEvidence[0].uia_after | Where-Object { [string]$_ -ceq $lostToken })
   if ($startLostBefore.Count -eq 0) { throw "START_LOST_PRECONDITION_NOT_OBSERVED:$requiredLanguage" }
   if ($startPlayingAfter.Count -eq 0 -or $startLostAfter.Count -gt 0) {
     throw "START_LOST_TO_PLAYING_TRANSITION_NOT_OBSERVED:$requiredLanguage"
   }
 }
 if (@($receipt.evidence).Count -ne 10) { throw 'BILINGUAL_BUTTON_COVERAGE_INCOMPLETE' }
 $receipt.status = 'PASS'
} catch {
 if ($null -ne $oldProfile) { $env:USERPROFILE = $oldProfile }
 $receipt.errors += [string]$_.Exception.Message
} finally {
 if ($null -ne $process) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
 $folder = Split-Path -Parent $OutputPath
 if ($folder) { New-Item -ItemType Directory -Path $folder -Force | Out-Null }
 $receipt | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $OutputPath -Encoding UTF8
}
if ($receipt.status -eq 'PASS') { exit 0 }
exit 1
