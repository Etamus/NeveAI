# Optional project-local Windows x64 runtime. Never invoked by upload or tests.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$cache = Join-Path $root '.cache'
$target = Join-Path $cache 'legacy-office'
if (Test-Path -LiteralPath $target) { throw "Destination already exists: $target. No changes made." }
[void][IO.Directory]::CreateDirectory($cache)
$msi = Join-Path $cache ("legacy-download-" + [guid]::NewGuid().ToString('N') + ".msi")
$url = 'https://download.documentfoundation.org/libreoffice/stable/26.8.3/win/x86_64/LibreOffice_26.8.3_Win_x86-64.msi'
$sha = '0E6918C273EABBDBBD800EE0DACBBF130A14C13C2E4CEC861B06DD59E015BF94'
try {
    & curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' -o $msi $url
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $msi).Hash -ne $sha) {
        throw 'Pinned LibreOffice download unavailable or SHA-256 mismatch.'
    }
    if ((Get-AuthenticodeSignature -LiteralPath $msi).Status -ne 'Valid') { throw 'Invalid MSI signature.' }
    # /a extracts an administrative image; /i would install globally and must not be used.
    $proc = Start-Process msiexec.exe -WindowStyle Hidden -Wait -PassThru -ArgumentList @(
        '/a', ('"{0}"' -f $msi), '/qn', ('TARGETDIR="{0}"' -f $target))
    if ($proc.ExitCode -ne 0 -or !(Test-Path -LiteralPath "$target/program/soffice.bin") -or
        !(Test-Path -LiteralPath "$target/program/python.exe")) { throw 'Administrative extraction failed.' }
    $adminDatabase = Join-Path $target ([IO.Path]::GetFileName($msi))
    if (Test-Path -LiteralPath $adminDatabase) { Remove-Item -LiteralPath $adminDatabase }
    Write-Output "Private runtime: $target"
} finally {
    if (Test-Path -LiteralPath $msi) { Remove-Item -LiteralPath $msi }
}
