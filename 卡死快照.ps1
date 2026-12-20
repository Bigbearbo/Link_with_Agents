# 中樞卡死快照（12-01 Claude；使用者：「寫個紀錄，下次看看什麼問題」）
# 看門狗判定卡死、關掉中樞之前呼叫：記下當下的系統狀態，存 logs\卡死紀錄\<時間>.txt
param([int]$HubPid, [string]$Out)
$ErrorActionPreference = 'SilentlyContinue'
$L = New-Object System.Collections.Generic.List[string]
$L.Add("時間：" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "　中樞 pid=$HubPid")

$o = Get-CimInstance Win32_OperatingSystem
$L.Add(("記憶體：總 {0} MB，可用 {1} MB（用 {2}%）；分頁檔可用 {3} MB" -f [int]($o.TotalVisibleMemorySize/1024), [int]($o.FreePhysicalMemory/1024), [int](100 - 100*$o.FreePhysicalMemory/$o.TotalVisibleMemorySize), [int]($o.FreeSpaceInPagingFiles/1024)))
$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
$L.Add("CPU 總負載：$cpu%")
$m = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
$L.Add("每秒分頁讀入 Pages/sec：$($m.PagesPerSec)　硬分頁 PageReads/sec：$($m.PageReadsPerSec)")
foreach ($d in Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk) {
  $L.Add(("磁碟 {0}：忙 {1}%　佇列 {2}　讀 {3} KB/s　寫 {4} KB/s" -f $d.Name, $d.PercentDiskTime, $d.CurrentDiskQueueLength, [int]($d.DiskReadBytesPersec/1KB), [int]($d.DiskWriteBytesPersec/1KB)))
}

$p = Get-Process -Id $HubPid
if ($p) {
  $L.Add(("中樞程序：CPU 累計 {0:N1} 秒，工作集 {1} MB，優先 {2}，執行緒 {3}" -f $p.CPU, [int]($p.WorkingSet64/1MB), $p.PriorityClass, $p.Threads.Count))
  $L.Add("執行緒狀態：" + (($p.Threads | Group-Object ThreadState | ForEach-Object { "$($_.Name)=$($_.Count)" }) -join ' '))
  $L.Add("等待原因：" + (($p.Threads | Where-Object { $_.ThreadState -eq 'Wait' } | Group-Object WaitReason | ForEach-Object { "$($_.Name)=$($_.Count)" }) -join ' '))
  $c1 = $p.CPU; Start-Sleep -Seconds 3; $p.Refresh()
  $L.Add(("3 秒內中樞用掉 CPU {0:N2} 秒（接近 0＝整個停住在等東西；接近 3 以上＝在空轉算東西）" -f ($p.CPU - $c1)))
  $kids = Get-CimInstance Win32_Process -Filter "ParentProcessId=$HubPid"
  $L.Add("中樞子程序：" + (($kids | ForEach-Object { "$($_.ProcessId) $($_.Name)" }) -join '；'))
} else { $L.Add("中樞程序已不在") }

$L.Add("")
$L.Add("== 佔 CPU 前 8（累計秒）==")
Get-Process | Sort-Object CPU -Descending | Select-Object -First 8 | ForEach-Object { $L.Add(("{0,7} {1,-28} CPU {2,10:N0}  {3,6} MB" -f $_.Id, $_.ProcessName, $_.CPU, [int]($_.WorkingSet64/1MB))) }
$L.Add("== 佔記憶體前 8 ==")
Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 8 | ForEach-Object { $L.Add(("{0,7} {1,-28} {2,6} MB" -f $_.Id, $_.ProcessName, [int]($_.WorkingSet64/1MB))) }
$L.Add("python 程序數：" + (Get-Process python*).Count)

$L.Add("")
$L.Add("== 8765 連線狀態統計 ==")
$L.Add(((Get-NetTCPConnection -LocalPort 8765 | Group-Object State | ForEach-Object { "$($_.Name)=$($_.Count)" }) -join ' '))

$hs = Join-Path $PSScriptRoot 'logs\hub_stacks.txt'
if (Test-Path $hs) {
  $age = [int]((Get-Date) - (Get-Item $hs).LastWriteTime).TotalSeconds
  $L.Add("")
  $L.Add("== 中樞最後一份執行緒堆疊（$age 秒前寫的；堆疊傾印每 20 秒一次，超過 40 秒＝連傾印執行緒都停了，整個程序被凍住）==")
  Get-Content $hs -Encoding UTF8 | ForEach-Object { $L.Add($_) }
}
New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
$L | Out-File -FilePath $Out -Encoding utf8
