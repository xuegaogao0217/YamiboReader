<#
  一键获取 Edge 中 bbs.yamibo.com 的登录 Cookie
  优先用原 Edge 配置开调试端口；不允许时退回配置副本。
  结果写入 %APPDATA%\YamiboReader\config.json，并复制到剪贴板。
#>
param([switch]$NoPause)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$logPath = Join-Path $scriptDir "cookie-log.txt"
try { Start-Transcript -Path $logPath -Force | Out-Null } catch { }

function Finish($code) {
    Write-Host ""
    Write-Host "退出码: $code" -ForegroundColor DarkGray
    try { Stop-Transcript | Out-Null } catch { }
    if (-not $NoPause) { Read-Host "按回车关闭窗口" }
    exit $code
}

function Test-Port($port) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect("127.0.0.1", $port)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

function Wait-Port($port, $seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    $last = -1
    while ((Get-Date) -lt $deadline) {
        if (Test-Port $port) { return $true }
        $left = [int]($deadline - (Get-Date)).TotalSeconds
        if ($left -ne $last) {
            Write-Host "    等待调试端口 ${left}s..."
            $last = $left
        }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Get-CdpCookies($port) {
    $ver = Invoke-RestMethod -Uri "http://127.0.0.1:$port/json/version" -TimeoutSec 3
    $wsUrl = $ver.webSocketDebuggerUrl
    if (-not $wsUrl) { throw "没有 webSocketDebuggerUrl" }
    $ws = New-Object System.Net.WebSockets.ClientWebSocket
    $ct = [System.Threading.CancellationToken]::None
    $ws.ConnectAsync([Uri]$wsUrl, $ct).Wait(10000) | Out-Null
    if ($ws.State -ne [System.Net.WebSockets.WebSocketState]::Open) { throw "WebSocket 连接失败" }

    $payload = '{"id":1,"method":"Storage.getCookies"}'
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
    $seg = New-Object System.ArraySegment[byte] -ArgumentList @(,$bytes)
    $ws.SendAsync($seg, [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $ct).Wait(10000) | Out-Null

    $buffer = New-Object byte[] 2097152
    $deadline = (Get-Date).AddSeconds(25)
    while ((Get-Date) -lt $deadline) {
        $sb = New-Object System.Text.StringBuilder
        do {
            $segment = New-Object System.ArraySegment[byte] -ArgumentList @(,$buffer)
            $recv = $ws.ReceiveAsync($segment, $ct).Result
            if ($recv.Count -gt 0) {
                [void]$sb.Append([System.Text.Encoding]::UTF8.GetString($buffer, 0, $recv.Count))
            }
        } while (-not $recv.EndOfMessage)
        $text = $sb.ToString()
        if ($text) {
            try {
                $obj = $text | ConvertFrom-Json
                if ($obj.id -eq 1) {
                    $ws.Dispose()
                    return $obj.result.cookies
                }
            } catch { }
        }
    }
    $ws.Dispose()
    throw "没有拿到 Cookie 结果"
}

function Show-Domains($cookies) {
    $arr = @($cookies)
    Write-Host "Cookie 总数: $($arr.Count)"
    if ($arr.Count -eq 0) { return }
    $domains = $arr | ForEach-Object { $_.domain } | Sort-Object -Unique
    Write-Host ("域名: " + (($domains | Select-Object -First 25) -join ", "))
}

function Copy-EdgeProfile($userData, $srcCookies, $tmp) {
    New-Item -ItemType Directory -Force -Path (Join-Path $tmp "Default\Network") | Out-Null
    Copy-Item (Join-Path $userData "Local State") (Join-Path $tmp "Local State") -Force
    $pref = Join-Path $userData "Default\Preferences"
    if (Test-Path $pref) { Copy-Item $pref (Join-Path $tmp "Default\Preferences") -Force }
    $copied = $false
    for ($i = 0; $i -lt 8; $i++) {
        try {
            Copy-Item $srcCookies (Join-Path $tmp "Default\Network\Cookies") -Force
            $wal = $srcCookies + "-wal"
            if (Test-Path $wal) { Copy-Item $wal (Join-Path $tmp "Default\Network\Cookies-wal") -Force }
            $shm = $srcCookies + "-shm"
            if (Test-Path $shm) { Copy-Item $shm (Join-Path $tmp "Default\Network\Cookies-shm") -Force }
            $copied = $true
            break
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    if (-not $copied) { throw "Cookie 数据库被占用，无法复制（请手动关闭 Edge 后重试）" }
    return (Get-Item (Join-Path $tmp "Default\Network\Cookies")).Length
}

try {
    Write-Host "==> 定位 Edge" -ForegroundColor Cyan
    $edgeCandidates = @(
        "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    )
    $edge = $edgeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $edge) { throw "没有找到 Edge" }

    $userData = Join-Path $env:LOCALAPPDATA "Microsoft\Edge\User Data"
    $srcCookies = Join-Path $userData "Default\Network\Cookies"
    if (-not (Test-Path $srcCookies)) { throw "没有找到 Edge 的 Cookie 数据库" }

    Write-Host "==> 关闭 Edge（标签页会自动恢复）" -ForegroundColor Cyan
    Get-Process msedge -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 24; $i++) {
        if (-not (Get-Process msedge -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 500
    }
    Start-Sleep -Seconds 1

    $port = 9222
    $url = "https://bbs.yamibo.com/"
    $proc = $null
    $tmp = $null
    $cookies = $null

    # 方案 A：原配置
    Write-Host "==> 尝试用原 Edge 配置启动调试端口" -ForegroundColor Cyan
    $argsA = @(
        "--remote-debugging-port=$port",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        $url
    )
    $proc = Start-Process -FilePath $edge -ArgumentList $argsA -PassThru
    if (Wait-Port $port 8) {
        Write-Host "==> 通过调试协议读取 Cookie（原配置）" -ForegroundColor Cyan
        try {
            Start-Sleep -Seconds 2
            $cookies = Get-CdpCookies $port
            Show-Domains $cookies
        } catch {
            Write-Host "原配置读取失败: $($_.Exception.Message)" -ForegroundColor Yellow
            $cookies = $null
        }
    } else {
        Write-Host "原配置调试端口未开启（Edge 可能禁止默认配置调试），继续副本方案" -ForegroundColor Yellow
        try { taskkill /T /F /PID $proc.Id | Out-Null } catch { }
    }

    # 方案 B：配置副本
    $needB = (-not $cookies) -or (@($cookies | Where-Object { $_.domain -like "*yamibo.com" }).Count -eq 0)
    if ($needB) {
        if ($proc) { try { taskkill /T /F /PID $proc.Id | Out-Null } catch { } }
        Write-Host "==> 使用配置副本启动" -ForegroundColor Cyan
        $tmp = Join-Path $env:TEMP ("yamibo-cookie-" + [guid]::NewGuid().ToString("N"))
        $dbSize = Copy-EdgeProfile $userData $srcCookies $tmp
        Write-Host "复制的 Cookie 数据库大小: $dbSize 字节"
        Copy-Item (Join-Path $tmp "Default\Network\Cookies") (Join-Path $scriptDir "edge-cookies-copy.sqlite") -Force -ErrorAction SilentlyContinue

        $argsB = @(
            "--remote-debugging-port=$port",
            "--remote-allow-origins=*",
            "--user-data-dir=$tmp",
            "--no-first-run",
            "--no-default-browser-check",
            $url
        )
        $proc = Start-Process -FilePath $edge -ArgumentList $argsB -PassThru
        if (-not (Wait-Port $port 15)) {
            throw "副本方案调试端口没有起来（Edge 可能被策略限制）"
        }
        Write-Host "==> 通过调试协议读取 Cookie（配置副本）" -ForegroundColor Cyan
        Start-Sleep -Seconds 2
        $cookies = Get-CdpCookies $port
        Show-Domains $cookies
        $authNow = @($cookies | Where-Object { $_.name -eq "EeqY_2132_auth" })
        if ($authNow.Count -eq 0) {
            Write-Host "没有看到登录 auth，等待 3 秒后重试..." -ForegroundColor Yellow
            Start-Sleep -Seconds 3
            $cookies = Get-CdpCookies $port
            Show-Domains $cookies
        }
    }

    $yamibo = @($cookies | Where-Object { $_.domain -like "*yamibo.com" })
    if ($yamibo.Count -eq 0) {
        throw "浏览器里没有 bbs.yamibo.com 的 Cookie，请确认已登录（日志里有总数和域名）"
    }
    $auth = @($yamibo | Where-Object { $_.name -eq "EeqY_2132_auth" })
    if ($auth.Count -eq 0) {
        throw "没有拿到登录 auth Cookie（Edge 可能未登录或 Cookie 未落盘）。请重新登录 Edge 后再试，或手动从 DevTools 复制。"
    }

    $header = ($yamibo | ForEach-Object { "$($_.name)=$($_.value)" }) -join "; "
    $names = ($yamibo | ForEach-Object { $_.name }) -join ", "
    Write-Host "拿到 $($yamibo.Count) 个 Cookie：$names" -ForegroundColor Green

    [System.IO.File]::WriteAllText((Join-Path $scriptDir "cookie.txt"), $header,
        (New-Object System.Text.UTF8Encoding($false)))
    try { Set-Clipboard -Value $header } catch { }

    $cfgDir = Join-Path $env:APPDATA "YamiboReader"
    New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
    $cfgPath = Join-Path $cfgDir "config.json"
    $cfg = $null
    if (Test-Path $cfgPath) {
        try { $cfg = Get-Content -Raw -Encoding UTF8 $cfgPath | ConvertFrom-Json } catch { $cfg = $null }
    }
    if (-not $cfg) { $cfg = [pscustomobject]@{} }
    $cfg | Add-Member -MemberType NoteProperty -Name "cookie" -Value $header -Force
    $json = $cfg | ConvertTo-Json -Depth 6
    try { [System.IO.File]::WriteAllText($cfgPath, $json, (New-Object System.Text.UTF8Encoding($false))) } catch { Write-Host "写入配置失败: $_" -ForegroundColor Red }

    if ($proc) { try { taskkill /T /F /PID $proc.Id | Out-Null } catch { } }
    if ($tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }

    Write-Host ""
    Write-Host "完成！Cookie 已写入：" -ForegroundColor Green
    Write-Host "  $cfgPath"
    Write-Host "  $(Join-Path $scriptDir 'cookie.txt')"
    Write-Host "  并已复制到剪贴板" -ForegroundColor Green
    Finish 0
} catch {
    Write-Host ""
    Write-Host "出错：$($_.Exception.Message)" -ForegroundColor Red
    Write-Host $_.ScriptStackTrace -ForegroundColor DarkGray
    Write-Host "日志已保存到: $logPath" -ForegroundColor Yellow
    Finish 1
}
