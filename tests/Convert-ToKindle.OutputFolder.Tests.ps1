#Requires -Modules Pester
# EB-455: Convert-ToKindle never created its output folder. Without one (a fresh clone, a worktree, a new paths.kindle)
# it extracted the whole book, and then both Calibre steps failed. The stand-in for Calibre here fails as Calibre does
# when the folder of its output file is missing.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Convert-ToKindle and its output folder' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
        }

        BeforeEach {
            $script:Base = Join-Path $TestDrive ("run{0}" -f (Get-Random))
            New-Item $script:Base -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $script:Base 'output\kindle'
            $script:InputPdf = Join-Path $script:Base 'Some Book - Some Author.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Steps = [System.Collections.Generic.List[string]]::new()
            $script:Cfg = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
                quality_gate = $null
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Resolve-PopplerBinDir { $null }
            Mock Get-EbookSourceRoute { [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 9; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false } }
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($argText -match 'extract_tts_text\.py' -and $argText -match '--output-dir "([^"]+)"') {
                    Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value '<html><body><h1>One</h1></body></html>'
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            Mock Invoke-CalibreStep {
                $script:Steps.Add($Step)
                $target = if ($ArgumentList -match '^"[^"]+" "([^"]+)"') { $Matches[1] } else { $null }
                $code = 1
                if ($target -and [IO.Directory]::Exists([IO.Path]::GetDirectoryName($target))) {
                    [IO.File]::WriteAllText($target, "made by $Step"); $code = 0
                }
                [pscustomobject]@{ ExitCode = $code; TimedOut = $false; Seconds = 1.0; Stopped = @() }
            }
        }

        It 'creates the folder of paths.kindle, so the first Calibre step makes the KFX' {
            $result = Convert-ToKindle -InputFile $script:InputPdf
            $result.Success | Should -BeTrue
            @($script:Steps) | Should -Be @('KFX')
            [IO.Path]::GetDirectoryName($result.OutputPath) | Should -Be $script:OutDir
            Test-Path -LiteralPath $result.OutputPath | Should -BeTrue
        }

        It 'creates the folder named with -OutputDir, brackets in its name included' {
            $dir = Join-Path $script:Base 'new [2026] books\kindle'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $dir
            [IO.Directory]::Exists($dir) | Should -BeTrue
            @($script:Steps)[0] | Should -Be 'KFX'
        }

        It 'keeps what an existing folder holds' {
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $script:OutDir 'Other Book.kfx') -Value 'other'
            (Convert-ToKindle -InputFile $script:InputPdf).Success | Should -BeTrue
            Get-Content -LiteralPath (Join-Path $script:OutDir 'Other Book.kfx') | Should -Be 'other'
        }

        It 'fails the book with the reason, without running Calibre, when the folder cannot be made' {
            Set-Content -LiteralPath (Join-Path $script:Base 'output') -Value 'a file where the folder should be'
            $result = Convert-ToKindle -InputFile $script:InputPdf
            $result.Success | Should -BeFalse
            $script:Steps.Count | Should -Be 0
            ($script:Logs -join "`n") | Should -Match '(?m)^\[ERROR\] Kindle: cannot create the output folder .+output\\kindle'
        }
    }
}
