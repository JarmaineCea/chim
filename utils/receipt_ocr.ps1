# Windows PowerShell 5.1. Image bytes come only from stdin.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and
    $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1
} | Select-Object -First 1
function Wait-Operation($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$memory = [IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($memory)
$memory.Position = 0
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
$decoder = Wait-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
if ([long]$decoder.PixelWidth * $decoder.PixelHeight -gt 16000000) { exit 2 }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
if (!$engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
$transform = [Windows.Graphics.Imaging.BitmapTransform]::new()
$maxScale = if ($decoder.PixelWidth -lt 320) { 6.0 } else { 3.0 }
$scale = [Math]::Min($maxScale, [Math]::Min(3600.0, [Windows.Media.Ocr.OcrEngine]::MaxImageDimension) / [Math]::Max($decoder.PixelWidth, $decoder.PixelHeight))
$transform.ScaledWidth = $decoder.PixelWidth * $scale
$transform.ScaledHeight = $decoder.PixelHeight * $scale
$operation = $decoder.GetSoftwareBitmapAsync(
    [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
    [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore, $transform,
    [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation,
    [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)
$bitmap = Wait-Operation $operation ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
# Keep normalized positions so the scanner can distinguish a status bar
# clock from a payment timestamp in the receipt itself.
$lines = @(foreach ($line in $result.Lines) {
    $words = @($line.Words)
    if (!$words.Count) { continue }
    $box = $words[0].BoundingRect
    [PSCustomObject]@{
        text = $line.Text
        x = $box.X / $bitmap.PixelWidth
        y = $box.Y / $bitmap.PixelHeight
    }
})
$scan = @{ lines = $lines; ratio = $bitmap.PixelHeight / $bitmap.PixelWidth }
[Console]::WriteLine((ConvertTo-Json -InputObject $scan -Depth 4 -Compress))
