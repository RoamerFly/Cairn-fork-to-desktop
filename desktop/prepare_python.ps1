# Optional build step. Run before build.py on a clean Windows x64 build machine.
$ErrorActionPreference = 'Stop'
$base = Join-Path $PSScriptRoot 'build\inline'
$runtime = Join-Path $base 'python'
if (Test-Path -LiteralPath $runtime) { throw "Runtime already exists at $runtime" }
New-Item -ItemType Directory -Path $base -Force | Out-Null
$archive = Join-Path $base 'python.zip'
Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip' -OutFile $archive
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne '009D6BF7E3B2DDCA3D784FA09F90FE54336D5B60F0E0F305C37F400BF83CFD3B') {
    throw 'Unexpected Python archive digest'
}
Expand-Archive -LiteralPath $archive -DestinationPath $runtime
$exe = Join-Path $runtime 'python.exe'
if ((Get-AuthenticodeSignature -LiteralPath $exe).Status -ne 'Valid') { throw 'Invalid Python signature' }
$packages = Join-Path $runtime 'Lib\site-packages'
uv pip install --target $packages --python-version 3.11 --link-mode copy --only-binary :all: pydantic-monty==1.7.0 pillow==13.0.0 numpy==2.4.6 zxing-cpp==3.2.2 libarchive-c==5.3 typing_extensions==4.16.0 winrt-Windows.Foundation.Collections==4!10.0.28000.3231 winrt-Windows.Foundation==4!10.0.28000.3231 winrt-Windows.Globalization==4!10.0.28000.3231 winrt-Windows.Graphics.Imaging==4!10.0.28000.3231 winrt-Windows.Media.Ocr==4!10.0.28000.3231 winrt-Windows.Storage.Streams==4!10.0.28000.3231 winrt-runtime==4.2.1
if ($LASTEXITCODE) { throw 'Package installation failed' }
@('python311.zip', '.', 'Lib\site-packages', 'import site') | Set-Content -LiteralPath (Join-Path $runtime 'python311._pth') -Encoding ascii
& $exe -I -B -X utf8 -c 'import numpy, PIL, zxingcpp, pydantic_monty; from winrt.windows.media.ocr import OcrEngine'
if ($LASTEXITCODE) { throw 'Runtime verification failed' }
