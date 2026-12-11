#Requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
<#
.SYNOPSIS
    Pester tests for Resolve-PopplerBinDir (SCRUM-331, SCRUM-332).

.DESCRIPTION
    Resolve-PopplerBinDir is internal to the EbookAutomation module (not
    Export-ModuleMember-ed), so the tests run via InModuleScope. Search order:
    the configured paths.poppler value, the legacy tools\poppler folder, then
    pdftoppm on PATH, accepted only when pdfinfo sits in the same folder.

    PATH is swapped per test for a TestDrive folder and restored afterwards, so
    the PATH cases exercise real Get-Command resolution. Each test builds its
    own fixtures because Pester removes TestDrive items when a block ends.
    Paths use Join-Path segments and the fake binary is marked executable off
    Windows, so the file also runs on Linux/macOS PS7.
    Run with:
        Invoke-Pester -Path tests/Resolve-PopplerBinDir.Tests.ps1
#>

BeforeAll {
    $modulePath = Join-Path $PSScriptRoot '..' 'module' 'EbookAutomation.psm1'
    Import-Module $modulePath -Force

    function New-FakePoppler {
        param([Parameter(Mandatory)][string]$Directory, [switch]$WithPdfInfo)
        [string[]]$exeNames = if ($IsLinux -or $IsMacOS) { 'pdftoppm' } else { 'pdftoppm.exe' }
        if ($WithPdfInfo) { $exeNames += if ($IsLinux -or $IsMacOS) { 'pdfinfo' } else { 'pdfinfo.exe' } }
        New-Item -ItemType Directory -Path $Directory -Force | Out-Null
        foreach ($exeName in $exeNames) {
            $exe = New-Item -ItemType File -Path (Join-Path $Directory $exeName) -Force
            # Not chmod: PATH is already swapped out when fixtures are built.
            if ($IsLinux -or $IsMacOS) {
                [System.IO.File]::SetUnixFileMode($exe.FullName, [System.IO.UnixFileMode]'UserRead, UserWrite, UserExecute')
            }
        }
        return (Get-Item -LiteralPath $Directory).FullName
    }

    function Invoke-Resolver {
        param([string]$ConfiguredPath, [string]$LegacyRoot)
        InModuleScope EbookAutomation -Parameters @{ Cfg = $ConfiguredPath; Legacy = $LegacyRoot } {
            param($Cfg, $Legacy)
            Resolve-PopplerBinDir -ConfiguredPath $Cfg -LegacyRoot $Legacy
        }
    }
}

Describe 'Resolve-PopplerBinDir' {
    BeforeEach {
        $script:savedPath = $env:PATH
        $case = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
        $emptyPathDir = Join-Path $case 'empty-path'
        New-Item -ItemType Directory -Path $emptyPathDir -Force | Out-Null
        $env:PATH = $emptyPathDir
        $missingLegacy = Join-Path $case 'no-legacy-here'
    }

    AfterEach {
        $env:PATH = $script:savedPath
    }

    It 'prefers the configured root and descends to its nested bin dir' {
        $cfgBin = New-FakePoppler (Join-Path $case 'cfg' 'poppler-25.07.0' 'Library' 'bin')
        $legacy = Join-Path $case 'legacy'
        New-FakePoppler (Join-Path $legacy 'Library' 'bin') | Out-Null
        $env:PATH = New-FakePoppler (Join-Path $case 'onpath')

        Invoke-Resolver -ConfiguredPath (Join-Path $case 'cfg') -LegacyRoot $legacy |
            Should -Be $cfgBin
    }

    It 'returns a configured bin dir that holds pdftoppm directly' {
        $cfgBin = New-FakePoppler (Join-Path $case 'cfg-bin')

        Invoke-Resolver -ConfiguredPath $cfgBin -LegacyRoot $missingLegacy | Should -Be $cfgBin
    }

    It 'uses the legacy tools\poppler folder when nothing is configured' {
        $legacy = Join-Path $case 'legacy'
        $legacyBin = New-FakePoppler (Join-Path $legacy 'Release-25' 'poppler-25' 'Library' 'bin')

        Invoke-Resolver -ConfiguredPath '' -LegacyRoot $legacy | Should -Be $legacyBin
    }

    It 'falls back to pdftoppm on PATH when paths.poppler is empty and no legacy folder exists (SCRUM-331)' {
        $pathBin = New-FakePoppler (Join-Path $case 'onpath') -WithPdfInfo
        $env:PATH = $pathBin

        Invoke-Resolver -ConfiguredPath '' -LegacyRoot $missingLegacy | Should -Be $pathBin
    }

    It 'falls through to PATH when the configured folder has no pdftoppm' {
        $emptyCfg = Join-Path $case 'cfg-empty'
        New-Item -ItemType Directory -Path $emptyCfg -Force | Out-Null
        $pathBin = New-FakePoppler (Join-Path $case 'onpath') -WithPdfInfo
        $env:PATH = $pathBin

        Invoke-Resolver -ConfiguredPath $emptyCfg -LegacyRoot $missingLegacy | Should -Be $pathBin
    }

    It 'returns $null when pdftoppm is on PATH but pdfinfo is not in the same folder (SCRUM-332)' {
        $pathBin = New-FakePoppler (Join-Path $case 'onpath')
        $env:PATH = $pathBin

        Invoke-Resolver -ConfiguredPath '' -LegacyRoot $missingLegacy | Should -BeNullOrEmpty
    }

    It 'returns the PATH folder when pdftoppm and pdfinfo are both there (SCRUM-332)' {
        $pathBin = New-FakePoppler (Join-Path $case 'onpath') -WithPdfInfo
        $env:PATH = $pathBin

        Invoke-Resolver -ConfiguredPath '' -LegacyRoot $missingLegacy | Should -Be $pathBin
    }

    It 'returns $null when pdftoppm is nowhere to be found' {
        Invoke-Resolver -ConfiguredPath '' -LegacyRoot $missingLegacy | Should -BeNullOrEmpty
    }
}

Describe 'Poppler call sites use Resolve-PopplerBinDir (SCRUM-332)' {
    BeforeAll {
        # Convert-ToTTS drives python through Start-Process; capture the argument
        # string instead of running it. Resolve-PopplerBinDir is mocked in module
        # scope, so the result below can only come from the resolver.
        function Invoke-TtsCapture {
            param([string]$ResolverResult)
            InModuleScope EbookAutomation -Parameters @{ Result = $ResolverResult; Root = $TestDrive } {
                param($Result, $Root)
                Mock Get-EbookConfig {
                    [pscustomobject]@{
                        paths = [pscustomobject]@{
                            python = 'python'; balabolka_txt = $Root; tesseract = ''
                            poppler = 'cfg-poppler-sentinel'; calibre = (Join-Path $Root 'no-calibre')
                        }
                        tts = [pscustomobject]@{ input_formats = @('pdf'); output_suffix = '_tts.txt' }
                    }
                }
                Mock Write-EbookLog {}
                Mock Resolve-PopplerBinDir { $Result }
                $script:captured = @()
                Mock Start-Process {
                    $script:captured += $ArgumentList
                    [pscustomobject]@{ HasExited = $true; ExitCode = 0 } |
                        Add-Member -MemberType ScriptMethod -Name WaitForExit -Value {} -PassThru
                }
                Convert-ToTTS -InputFile (Join-Path $Root 'book.pdf') -OutputDir $Root | Out-Null
                Should -Invoke Resolve-PopplerBinDir -Times 1 -Exactly -ParameterFilter {
                    $ConfiguredPath -eq 'cfg-poppler-sentinel'
                }
                return ($script:captured | Where-Object { $_ -match 'extract_tts_text' })
            }
        }
    }

    It 'Convert-ToTTS passes the resolver result as --poppler-path' {
        $dir = Join-Path $TestDrive 'resolved-bin'
        Invoke-TtsCapture -ResolverResult $dir | Should -BeLike "*--poppler-path `"$dir`"*"
    }

    It 'Convert-ToTTS passes no --poppler-path when the resolver returns $null' {
        Invoke-TtsCapture -ResolverResult $null | Should -Not -BeLike '*--poppler-path*'
    }
}
