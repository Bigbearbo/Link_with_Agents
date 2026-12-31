# 等三方討論中樞閒下來（兩位都沒在工作）再重啟，套用新版程式。
param([string]$HubArgs = "")
function Get-HubPy { Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'hub\.py' -and $_.Name -match 'python' } }
function Test-Busy {
    foreach ($h in @(Get-HubPy)) {
        $kids = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($h.ProcessId)" | Where-Object { $_.Name -match 'claude|codex|agy|antigravity|python' } | Where-Object { $_.CommandLine -notmatch '重實驗\.py|投件跑題\.py|Colab接著跑\.py|常駐解題\.py|獨立啟動\.py' }  # 11-21 22:4x：閒時驗收（重實驗.py，DETACHED、重開不會斷）跑好幾小時會讓重開一直等，不算忙  # 11-18：漏算 Gemini（agy）、輝達（python worker），重開時把它們砍斷了
        if ($kids) { return $true }
    }
    # 還在等終端機 Claude 回覆的接力（inbox 有、outbox 還沒有）也算忙：重開會把後面的 Gemini、輝達接力弄丟
    foreach ($f in @(Get-ChildItem (Join-Path $PSScriptRoot 'terminal\inbox') -Filter *.json -ErrorAction SilentlyContinue)) {
        $o = Join-Path $PSScriptRoot ("terminal\outbox\" + $f.BaseName + ".txt")
        if (-not (Test-Path $o) -and -not (Test-Path ($o + ".done"))) { return $true }
    }
    return $false
}
# 使用者 11-20 08:34：重開常把正在打的字吃掉 → ①同一時間只留一個等待者（原本連改幾次就排好幾個，重開好幾輪）
# ②真的要重開前，先寫倒數檔 60 秒，網頁讀到就顯示倒數；輸入框草稿網頁會自己存
$waitFlag = Join-Path $PSScriptRoot "restart-waiting.flag"
if ((Test-Path $waitFlag) -and ((Get-Date) - (Get-Item $waitFlag).LastWriteTime).TotalMinutes -lt 30) {
    Write-Output "已經有一個在等重開，這次併進去 $(Get-Date -Format HH:mm:ss)"; exit 0
}
Set-Content -Path $waitFlag -Value (Get-Date -Format s) -Encoding utf8
while ($true) {
    if (-not (Test-Busy)) {
        Start-Sleep 5
        if (-not (Test-Busy)) { break }
    }
    Start-Sleep 5
}
$cd = Join-Path $PSScriptRoot "restart-countdown.txt"
Set-Content -Path $cd -Value ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + 60) -Encoding ascii
Start-Sleep 60
Remove-Item $cd, $waitFlag -Force -ErrorAction SilentlyContinue
Set-Content -Path (Join-Path $PSScriptRoot "planned-restart.flag") -Value (Get-Date -Format s) -Encoding utf8  # 看門狗看到就不當陣亡通報
foreach ($h in @(Get-HubPy)) {
    $parent = $h.ParentProcessId
    Stop-Process -Id $h.ProcessId -Force -ErrorAction SilentlyContinue
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$parent"
    if ($p -and $p.Name -eq 'cmd.exe') { Stop-Process -Id $parent -Force -ErrorAction SilentlyContinue }
}
for ($i = 0; $i -lt 20; $i++) {  # 等舊程式放掉 8765 埠，否則新的會啟動失敗
    if (-not (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)) { break }
    Start-Sleep 1
}
Remove-Item (Join-Path $PSScriptRoot "__pycache__") -Recurse -Force -ErrorAction SilentlyContinue
# 權限等設定都存在 tg_state.json，不需要額外參數。
# 注意：這支腳本本身要用 Start-Process 獨立啟動（不要放在 Claude 的背景工作裡），
# 否則背景工作結束時，它開出來的中樞會被一起關掉。
$sup = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'supervisor\.py' -and $_.CommandLine -notmatch ' stop' }
if ($sup -and -not (Test-Path (Join-Path $PSScriptRoot 'supervisor.pause'))) { Write-Output "看門狗會自動重開中樞 $(Get-Date -Format HH:mm:ss)"; exit 0 }
Start-Process cmd.exe -ArgumentList "/c `"$PSScriptRoot\開啟三方討論.cmd`" $HubArgs" -WorkingDirectory $PSScriptRoot
Write-Output "已重啟三方討論中樞 $(Get-Date -Format HH:mm:ss)"
