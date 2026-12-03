param([switch]$Version2)
$ErrorActionPreference = 'Stop'
$base = (Read-Host 'Folio proxy base URL (ending in /proxy/PROJECT_ID)').TrimEnd('/')
if ($base -notmatch '^https://[^/]+/proxy/[^/?#]+$') { throw 'Expected HTTPS Folio proxy base URL, without endpoint path.' }
Read-Host 'Copy the Folio project key, then press Enter (do not paste)' | Out-Null
$key = ([string](Get-Clipboard -Raw)).Trim()
if ($key -cnotmatch '^[A-Za-z0-9_-]{43}$') { Remove-Variable key -ErrorAction SilentlyContinue; throw 'Expected a 43-character Folio key.' }
Write-Host "Key format OK: $($key.Length) characters"
try {
    $cases = if ($Version2) { @(@{Method='GET'; Path='/users/1'; Body=$null}) } else {
        @(@{Method='GET';Path='/posts/1';Body=$null}, @{Method='GET';Path='/posts/2';Body=$null}, @{Method='GET';Path='/posts/101';Body=$null}, @{Method='POST';Path='/posts';Body=@{userId=1;title='Folio proxy demo';body='New test publication'}}, @{Method='PATCH';Path='/posts/1';Body=@{title='Updated via Folio'}})
    }
    foreach ($c in $cases) {
        $argsCurl = @('-sS','--max-time','25','-X',$c.Method,'-H',"X-Folio-Proxy-Key: $key",'-H','Accept: application/json','-w',"`nHTTP %{http_code} | %{time_total} s`n")
        $tmp = $null
        try {
            if ($null -ne $c.Body) {
                $tmp=[System.IO.Path]::GetTempFileName()
                [System.IO.File]::WriteAllText($tmp,($c.Body | ConvertTo-Json -Compress),[System.Text.UTF8Encoding]::new($false))
                $argsCurl += @('-H','Content-Type: application/json','--data-binary',"@$tmp")
            }
            Write-Host "`n$($c.Method) $($c.Path)"
            & curl.exe @argsCurl ($base+$c.Path)
            if ($LASTEXITCODE -ne 0) { Write-Warning "curl exit code: $LASTEXITCODE" }
        } finally { if ($tmp) { Remove-Item -LiteralPath $tmp -Force } }
    }
} finally { Remove-Variable key,argsCurl -ErrorAction SilentlyContinue }
