param(
	[switch]$ValidateOnly,
	[switch]$DebugConsole,
	[string]$UpdateJob,
	[switch]$UpdateOnly
)

$ErrorActionPreference = 'Stop'

$LauncherDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $LauncherDir
$Backend = Join-Path $Root 'backend'
$VenvPy = Join-Path $Root 'backend\neveai\venv\Scripts\python.exe'
$VenvPyw = Join-Path $Root 'backend\neveai\venv\Scripts\pythonw.exe'
$WindowScript = Join-Path $Root 'neve_window.py'
$WindowIconPath = Join-Path $Root 'static\static\faviconbar.ico'
$LogDir = Join-Path $Root 'logs'
$LogPath = Join-Path $LogDir 'start-launcher.log'
$VersionPath = Join-Path $Root 'version.txt'
$InstallStatePath = Join-Path $LogDir 'install-state.txt'

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-StartLog {
	param([string]$Message)
	$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss.fff'
	Add-Content -LiteralPath $LogPath -Value "[$stamp] $Message"
}

function Get-NevePreparedUpdateJob([string]$ProjectRoot) {
	$updates = Join-Path $ProjectRoot 'backend\data\updates'
	if (-not (Test-Path -LiteralPath $updates -PathType Container)) { return $null }
	if ((Get-Item -LiteralPath $updates).Attributes -band [IO.FileAttributes]::ReparsePoint) { return $null }
	$candidates = @()
	foreach ($folder in @(Get-ChildItem -LiteralPath $updates -Directory -ErrorAction SilentlyContinue)) {
		if ($folder.Name -notmatch '^[0-9a-f]{32}$' -or ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
		try {
			$path = Join-Path $folder.FullName 'manifest.json'
			$file = Get-Item -LiteralPath $path -ErrorAction Stop
			if ($file.Length -gt 8MB) { continue }
			$prepared = ConvertFrom-Json ([IO.File]::ReadAllText($path,[Text.Encoding]::UTF8))
			if ($prepared.status -ne 'ready' -or $prepared.id -ne $folder.Name) { continue }
			if ([IO.Path]::GetFullPath([string]$prepared.root).TrimEnd('\') -ne [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')) { continue }
			$candidates += [pscustomobject]@{ Id=$folder.Name; Updated=$file.LastWriteTimeUtc }
		} catch { Write-StartLog "Manifesto de atualizacao ignorado: $($folder.Name)" }
	}
	$latest = $candidates | Sort-Object Updated -Descending | Select-Object -First 1
	if ($latest) { return [string]$latest.Id }
	return $null
}

function Quote-PsLiteral {
	param([string]$Value)
	return $Value.Replace("'", "''")
}

function Resolve-LogoPath {
	$candidates = @(
		(Join-Path $Root 'static\static\splash-dark.png'),
		(Join-Path $Root 'static\static\favicon.png'),
		(Join-Path $Root 'static\static\logo.png'),
		(Join-Path $Root 'build\static\favicon.png'),
		(Join-Path $Root 'backend\neveai\static\favicon.png')
	)

	foreach ($candidate in $candidates) {
		if (Test-Path -LiteralPath $candidate) {
			return $candidate
		}
	}

	return $null
}

function Pump-Ui {
	$frame = New-Object System.Windows.Threading.DispatcherFrame
	$callback = [System.Windows.Threading.DispatcherOperationCallback]{
		param($Frame)
		$Frame.Continue = $false
		return $null
	}
	[System.Windows.Threading.Dispatcher]::CurrentDispatcher.BeginInvoke(
		[System.Windows.Threading.DispatcherPriority]::Background,
		$callback,
		$frame
	) | Out-Null
	[System.Windows.Threading.Dispatcher]::PushFrame($frame)
}

function Show-Error {
	param([string]$Message)
	[System.Windows.MessageBox]::Show($Message, 'NeveAI', 'OK', 'Error') | Out-Null
}

Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type @'
using System;
using System.Runtime.InteropServices;

public static class NeveLauncherWindowIdentity
{
    private const uint WM_SETICON = 0x0080;
    private const int ICON_SMALL = 0;
    private const int ICON_BIG = 1;
    private const int ICON_SMALL2 = 2;
    private const uint IMAGE_ICON = 1;
    private const uint LR_LOADFROMFILE = 0x0010;
    private const uint LR_DEFAULTSIZE = 0x0040;

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    public static extern int SetCurrentProcessExplicitAppUserModelID(string appId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadImage(
        IntPtr instance,
        string name,
        uint type,
        int width,
        int height,
        uint loadFlags
    );

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    public static void ApplyIcon(IntPtr window, string iconPath)
    {
        IntPtr icon = LoadImage(
            IntPtr.Zero,
            iconPath,
            IMAGE_ICON,
            0,
            0,
            LR_LOADFROMFILE | LR_DEFAULTSIZE
        );
        if (icon == IntPtr.Zero) return;

        SendMessage(window, WM_SETICON, new IntPtr(ICON_BIG), icon);
        SendMessage(window, WM_SETICON, new IntPtr(ICON_SMALL), icon);
        SendMessage(window, WM_SETICON, new IntPtr(ICON_SMALL2), icon);
    }
}
'@

[NeveLauncherWindowIdentity]::SetCurrentProcessExplicitAppUserModelID('NeveAI.Startup') | Out-Null

$logoPath = Resolve-LogoPath
$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Width="430"
        Height="245"
        WindowStartupLocation="CenterScreen"
        WindowStyle="None"
        ResizeMode="NoResize"
        AllowsTransparency="True"
        Background="Transparent"
        Topmost="True"
        ShowInTaskbar="True"
        UseLayoutRounding="True"
        SnapsToDevicePixels="True">
    <Border Background="#171717"
            BorderBrush="#303030"
            BorderThickness="1"
            CornerRadius="14"
            Padding="30">
        <Grid>
            <Grid.RowDefinitions>
                <RowDefinition Height="*" />
                <RowDefinition Height="Auto" />
                <RowDefinition Height="Auto" />
                <RowDefinition Height="Auto" />
            </Grid.RowDefinitions>

            <StackPanel Grid.Row="0"
                        HorizontalAlignment="Center"
                        VerticalAlignment="Center"
                        Orientation="Vertical">
                <StackPanel HorizontalAlignment="Center"
                            Orientation="Horizontal"
                            Margin="0.5,0,0,0">
                    <Image x:Name="Logo"
                           Width="54"
                           Height="54"
                           Stretch="Uniform"
                           RenderOptions.BitmapScalingMode="HighQuality"
                           SnapsToDevicePixels="True" />
                    <TextBlock Text="NeveAI"
                               VerticalAlignment="Center"
                               Foreground="#F3F5F7"
                               FontSize="38"
                               FontWeight="SemiBold"
                               Margin="12,0,0,0" />
                </StackPanel>
            </StackPanel>

            <TextBlock x:Name="VersionText"
                       Grid.Row="1"
                       Text=""
                       HorizontalAlignment="Left"
                       Foreground="#C2C7CD"
                       FontSize="11"
                       Margin="0,0,0,4" />

            <Grid Grid.Row="2" Margin="0,0,0,10">
            <TextBlock x:Name="StatusText"
                       Text="Iniciando..."
                       HorizontalAlignment="Left"
                       Foreground="#A9B1BC"
                       FontSize="11.5"
                       Margin="0" />
            <TextBlock x:Name="UpdatePercentText"
                       Text="0%"
                       Visibility="Collapsed"
                       HorizontalAlignment="Right"
                       Foreground="#C2C7CD"
                       FontSize="12.5" />
            </Grid>

            <Grid Grid.Row="3">
                <ProgressBar x:Name="Progress"
                             Height="6"
                             Minimum="0"
                             Maximum="100"
                             Value="0"
                             Foreground="#F3F5F7"
                             Background="#303030"
                             BorderThickness="0">
                    <ProgressBar.Template>
                        <ControlTemplate TargetType="{x:Type ProgressBar}">
                            <Grid>
                                <Border x:Name="PART_Track"
                                        Background="{TemplateBinding Background}"
                                        CornerRadius="3" />
                                <Border x:Name="PART_Indicator"
                                        HorizontalAlignment="Left"
                                        Background="{TemplateBinding Foreground}"
                                        CornerRadius="3" />
                            </Grid>
                        </ControlTemplate>
                    </ProgressBar.Template>
                </ProgressBar>
            </Grid>
        </Grid>
    </Border>
</Window>
'@

$reader = New-Object System.Xml.XmlNodeReader ([xml]$xaml)
$window = [Windows.Markup.XamlReader]::Load($reader)
$logo = $window.FindName('Logo')
$versionText = $window.FindName('VersionText')
$statusText = $window.FindName('StatusText')
$updatePercentText = $window.FindName('UpdatePercentText')
$progressBar = $window.FindName('Progress')

if (Test-Path -LiteralPath $VersionPath) {
	$versionText.Text = (Get-Content -LiteralPath $VersionPath -Raw).Trim()
}

function Test-NeveInstallReady {
	$state = if (Test-Path -LiteralPath $InstallStatePath) {
		([string](Get-Content -LiteralPath $InstallStatePath -Raw -ErrorAction SilentlyContinue)).Trim()
	} else { '' }
	if ($state -notin @('done', 'idle')) {
		Write-StartLog "instalação indisponível: estado '$state'"
		return $false
	}

	. (Join-Path $LauncherDir 'runtime-validation.ps1')
	$health = Get-NeveRuntimeHealth $Root -RefreshStaleHost:(-not $ValidateOnly -and -not $UpdateJob)
	if (-not $health.Ok) {
		Write-StartLog ("Runtime invalido: " + ($health.Missing -join '; '))
		return $false
	}
	return $true
}

$automaticUpdate = $false
if (-not $ValidateOnly -and -not $UpdateJob) {
	$UpdateJob = Get-NevePreparedUpdateJob $Root
	$automaticUpdate = -not [string]::IsNullOrWhiteSpace($UpdateJob)
	if ($automaticUpdate) { Write-StartLog "Atualizacao preparada detectada: $UpdateJob" }
}
$installReady = Test-NeveInstallReady
if ($ValidateOnly) {
	if ($installReady) { exit 0 }
	exit 1
}

if (-not $installReady -and -not $UpdateJob) {
	$installer = Join-Path $LauncherDir 'instalar.vbs'
	if (-not (Test-Path -LiteralPath $installer)) {
		Write-StartLog '[FATAL] instalação incompleta e instalar.vbs não encontrado'
		exit 1
	}
	Write-StartLog 'instalação ausente ou incompleta; abrindo instalar.bat pelo launcher'
	Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\wscript.exe') `
		-ArgumentList @("`"$installer`"", '--page', 'install') `
		-WorkingDirectory $Root -WindowStyle Hidden | Out-Null
	exit 0
}

if (Test-Path -LiteralPath $WindowIconPath) {
	$window.Icon = [System.Windows.Media.Imaging.BitmapFrame]::Create([Uri]$WindowIconPath)
	$window.Add_SourceInitialized({
		$interop = New-Object System.Windows.Interop.WindowInteropHelper($window)
		[NeveLauncherWindowIdentity]::ApplyIcon($interop.Handle, $WindowIconPath)
	})
}

$window.Add_MouseLeftButtonDown({
	param($sender, $eventArgs)
	if ($eventArgs.ButtonState -eq 'Pressed') {
		try { $window.DragMove() } catch {}
	}
})

if ($logoPath) {
	$image = New-Object System.Windows.Media.Imaging.BitmapImage
	$image.BeginInit()
	$image.UriSource = [Uri]$logoPath
	$image.CacheOption = [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad
	$image.CreateOptions = [System.Windows.Media.Imaging.BitmapCreateOptions]::PreservePixelFormat
	$image.DecodePixelWidth = 336
	$image.EndInit()
	$image.Freeze()
	$crop = New-Object System.Windows.Int32Rect(54, 54, 228, 228)
	$croppedImage = New-Object System.Windows.Media.Imaging.CroppedBitmap($image, $crop)
	$croppedImage.Freeze()
	$logo.Source = $croppedImage
}

function Set-SplashProgress {
	param(
		[string]$Text,
		[int]$Value
	)
	$statusText.Text = $Text
	if ($UpdateJob) { $Value = [Math]::Max($Value, $progressBar.Value) }
	$progressBar.Value = [Math]::Max(0, [Math]::Min(100, $Value))
	if ($UpdateJob) { $updatePercentText.Text = "$([int]$progressBar.Value)%" }
	Pump-Ui
}

function Sync-UpdateManifestProgress($State) {
	# Download completion is not installation progress.
	if ($State.status -eq 'applying') {
		Set-SplashProgress ([string]$State.phase) ([Math]::Min(99, [int]$State.progress))
	} elseif ($State.status -eq 'completed') {
		Set-SplashProgress 'Atualização concluída' 100
	}
}

try {
	Write-StartLog "launcher started; root=$Root"
	$normalStatusForeground = $statusText.Foreground
	$normalStatusFontSize = $statusText.FontSize
	if ($UpdateJob) {
		$versionText.Visibility = 'Collapsed'
		$statusText.Text = 'Validando pacotes da atualização...'
		$statusText.FontSize = 12.5
		$statusText.Foreground = [Windows.Media.Brushes]::WhiteSmoke
		$updatePercentText.Visibility = 'Visible'
	}
	$window.Show()
	$window.Activate() | Out-Null

	if ($UpdateJob) {
		if ($UpdateJob -notmatch '^[0-9a-f]{32}$') { throw 'Atualizacao invalida.' }
		$applyScript = Join-Path $LauncherDir 'apply-update.ps1'
		$powerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
		$arguments = @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',"`"$applyScript`"",'-Root',"`"$Root`"",'-Job',$UpdateJob)
		$validation = Start-Process -FilePath $powerShell -ArgumentList ($arguments + @('-ValidateOnly')) -WindowStyle Hidden -PassThru
		$validationDeadline = [DateTime]::UtcNow.AddMinutes(10)
		while (-not $validation.HasExited) {
			if ([DateTime]::UtcNow -ge $validationDeadline) {
				Stop-Process -Id $validation.Id -Force -ErrorAction SilentlyContinue
				throw 'A validação dos pacotes excedeu o tempo disponível. A instalação não foi alterada.'
			}
			Pump-Ui; Start-Sleep -Milliseconds 40
		}
		if ($validation.ExitCode -ne 0) {
			if (-not $automaticUpdate) { throw 'Nao foi possivel validar os pacotes da atualizacao. A aplicacao atual foi preservada.' }
			Write-StartLog 'Pacote automatico invalido ou obsoleto; preservando a instalacao atual.'
			try {
				$failedPath = Join-Path $Root "backend\data\updates\$UpdateJob\manifest.json"
				$failedJob = ConvertFrom-Json ([IO.File]::ReadAllText($failedPath,[Text.Encoding]::UTF8))
				$failedJob.status = 'failed'
				$failedJob | Add-Member -NotePropertyName error -NotePropertyValue 'O pacote preparado esta invalido ou obsoleto. Prepare um novo download.' -Force
				[IO.File]::WriteAllText("$failedPath.tmp",($failedJob | ConvertTo-Json -Depth 24),[Text.UTF8Encoding]::new($false))
				Move-Item -LiteralPath "$failedPath.tmp" -Destination $failedPath -Force
			} catch { Write-StartLog "Nao foi possivel registrar o pacote invalido: $_" }
			$UpdateJob = $null
			$versionText.Visibility = 'Visible'
			$statusText.Foreground = $normalStatusForeground
			$statusText.FontSize = $normalStatusFontSize
			$updatePercentText.Visibility = 'Collapsed'
			if ($UpdateOnly) { $window.Close(); exit 1 }
		} else {
		. (Join-Path $LauncherDir 'process-ownership.ps1')
		foreach ($owned in @(Get-NeveProjectProcessIds $Root $PID @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue))) {
			Stop-Process -Id $owned -Force -ErrorAction SilentlyContinue
		}
		$manifestPath = Join-Path $Root "backend\data\updates\$UpdateJob\manifest.json"
		Set-SplashProgress 'Preparando instalação...' 0
		$process = Start-Process -FilePath $powerShell -ArgumentList $arguments -WindowStyle Hidden -PassThru
		while (-not $process.HasExited) {
			try {
				$state = ConvertFrom-Json ([IO.File]::ReadAllText($manifestPath,[Text.Encoding]::UTF8))
				Sync-UpdateManifestProgress $state
			} catch { Pump-Ui }
			Start-Sleep -Milliseconds 80
		}
		if ($process.ExitCode -ne 0) { throw 'A atualizacao nao foi concluida. Consulte logs\update.log; os mecanismos de recuperacao foram preservados.' }
		Set-SplashProgress 'Atualização concluída' 100
		if ($UpdateOnly) { $window.Close(); exit 0 }
		}
	}

	Set-SplashProgress 'Preparando ambiente...' 8

	if (-not (Test-Path -LiteralPath $VenvPy)) {
		throw 'Ambiente Python nao encontrado. Execute instalar.bat primeiro.'
	}
	if (-not (Test-Path -LiteralPath (Join-Path $Backend 'neveai\models\users.py'))) {
		throw 'Arquivos do backend incompletos. Execute instalar.bat para reparar a instalacao.'
	}
	if (-not (Test-Path -LiteralPath $WindowScript)) {
		throw 'Arquivo neve_window.py nao encontrado.'
	}

	Set-SplashProgress 'Encerrando processos anteriores...' 22
	$owners = @(
		Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue |
			Where-Object { $_.OwningProcess -and $_.OwningProcess -ne 0 } |
			Select-Object -ExpandProperty OwningProcess -Unique
	)
	. (Join-Path $LauncherDir 'process-ownership.ps1')
	$ownedProcesses = @(Get-NeveProjectProcessIds $Root $PID @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue))
	foreach ($owner in $owners) {
		if ($owner -notin $ownedProcesses) {
			throw "A porta 8080 esta ocupada por outro programa (PID $owner). Ele nao sera encerrado pelo NeveAI."
		}
		Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
	}

	Set-SplashProgress 'Iniciando backend...' 40
	if ($DebugConsole) {
		$backendQ = Quote-PsLiteral $Backend
		$venvPyQ = Quote-PsLiteral $VenvPy
		$backendCommand = "`$env:PYTHONIOENCODING='utf-8'; `$env:PYTHONPATH='$backendQ'; `$env:NEVE_USE_PUBLISHED_FRONTEND='1'; Set-Location -LiteralPath '$backendQ'; & '$venvPyQ' -m uvicorn neveai.main:app --host 0.0.0.0 --port 8080"
		$cmdStartCommand = 'start "NeveAI - Backend" /min /D "' + $Backend + '" powershell -NoProfile -ExecutionPolicy Bypass -Command "' + $backendCommand.Replace('"', '\"') + '"'
		Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', $cmdStartCommand) -WindowStyle Hidden -WorkingDirectory $Root | Out-Null
		Write-StartLog 'backend debug console started through cmd start /min'
	} else {
		$backendOutLog = Join-Path $LogDir 'backend.log'
		$backendErrorLog = Join-Path $LogDir 'backend-error.log'
		$previousPythonEncoding = $env:PYTHONIOENCODING
		$previousPythonPath = $env:PYTHONPATH
		$previousFrontendMode = $env:NEVE_USE_PUBLISHED_FRONTEND
		try {
			$env:PYTHONIOENCODING = 'utf-8'
			$env:PYTHONPATH = $Backend
			$env:NEVE_USE_PUBLISHED_FRONTEND = '1'
			$backendProcess = Start-Process -FilePath $VenvPy `
				-ArgumentList @('-m', 'uvicorn', 'neveai.main:app', '--host', '0.0.0.0', '--port', '8080') `
				-WorkingDirectory $Backend `
				-WindowStyle Hidden `
				-RedirectStandardOutput $backendOutLog `
				-RedirectStandardError $backendErrorLog `
				-PassThru
			Write-StartLog "backend started without console; pid=$($backendProcess.Id); stdout=$backendOutLog; stderr=$backendErrorLog"
		} finally {
			$env:PYTHONIOENCODING = $previousPythonEncoding
			$env:PYTHONPATH = $previousPythonPath
			$env:NEVE_USE_PUBLISHED_FRONTEND = $previousFrontendMode
		}
	}

	Set-SplashProgress 'Aguardando backend...' 52
	$start = [DateTime]::UtcNow
	while ($true) {
		try {
			$request = [System.Net.HttpWebRequest]::Create('http://127.0.0.1:8080/health')
			$request.Timeout = 500
			$request.Method = 'GET'
			$response = $request.GetResponse()
			$response.Close()
			break
		} catch {
			if ($backendProcess -and $backendProcess.HasExited) {
				throw "O backend encerrou durante a inicializacao (codigo $($backendProcess.ExitCode)). Consulte logs\backend-error.log."
			}
			$elapsed = ([DateTime]::UtcNow - $start).TotalSeconds
			if ($elapsed -gt 120) {
				throw 'Backend nao respondeu em 120 segundos.'
			}

			$progress = 52 + [int]([Math]::Min(42, ($elapsed / 120) * 42))
			$status = if ($elapsed -gt 10) { 'Carregando dependencias...' } else { 'Aguardando backend...' }
			Set-SplashProgress $status $progress
			Start-Sleep -Milliseconds 250
		}
	}

	Set-SplashProgress 'Abrindo NeveAI...' 100

	$pythonWindow = if (Test-Path -LiteralPath $VenvPyw) { $VenvPyw } else { $VenvPy }
	$readyFile = Join-Path $LogDir ("webview-ready-{0}.tmp" -f $PID)
	Remove-Item -LiteralPath $readyFile -Force -ErrorAction SilentlyContinue
	$previousReadyFile = $env:NEVE_WINDOW_READY_FILE
	try {
		$env:NEVE_WINDOW_READY_FILE = $readyFile
		$frontendProcess = Start-Process -FilePath $pythonWindow -ArgumentList @("`"$WindowScript`"") -WorkingDirectory $Root -PassThru
	} finally {
		$env:NEVE_WINDOW_READY_FILE = $previousReadyFile
	}

	$readyDeadline = [DateTime]::UtcNow.AddSeconds(90)
	while (-not (Test-Path -LiteralPath $readyFile) -and [DateTime]::UtcNow -lt $readyDeadline) {
		if ($frontendProcess.HasExited) { break }
		Pump-Ui
		Start-Sleep -Milliseconds 40
	}
	$frontendReady = Test-Path -LiteralPath $readyFile
	Remove-Item -LiteralPath $readyFile -Force -ErrorAction SilentlyContinue
	if (-not $frontendReady) { throw 'A janela WebView2 nao concluiu a abertura. Consulte logs\webview2-window.log e logs\webview2-launcher.log.' }

	$window.Close()
	$window = $null
	Write-StartLog "frontend window opened; launcher pid=$($frontendProcess.Id)"
} catch {
	Write-StartLog "[FATAL] $($_.Exception.Message)"
	if ($UpdateJob -match '^[0-9a-f]{32}$') {
		try {
			$path = Join-Path $Root "backend\data\updates\$UpdateJob\manifest.json"
			$jobState = ConvertFrom-Json ([IO.File]::ReadAllText($path,[Text.Encoding]::UTF8))
			if ($jobState.status -in @('restarting','applying')) {
				$jobState.status = 'failed'
				$jobState | Add-Member -NotePropertyName error -NotePropertyValue 'A atualizacao nao foi concluida. Consulte logs/update.log e tente novamente.' -Force
				[IO.File]::WriteAllText($path,($jobState | ConvertTo-Json -Depth 24),[Text.UTF8Encoding]::new($false))
			}
		} catch {}
	}
	if ($window) {
		$window.Close()
	}
	Show-Error $_.Exception.Message
}
