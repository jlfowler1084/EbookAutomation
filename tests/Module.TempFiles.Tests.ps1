#Requires -Modules Pester
# EB-477: Convert-ToKindle named its work folder by the clock. Two conversions that started in the same second shared
# one folder; each took the first HTML file it found there, and one Kindle file came out with the other book's text.
# Other temp files of the module had one fixed name for every call. Now every temp name belongs to one call.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Temp files that belong to one call' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:SavedTempDir = $script:TempDir
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
        }
        AfterAll { $script:TempDir = $script:SavedTempDir }

        BeforeEach {
            $script:Base = Join-Path $TestDrive ("run{0}" -f (Get-Random))
            $script:TempDir = Join-Path $script:Base 'temp'
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $script:Base 'kindle'
            $script:Second = $null
            $script:SecondResult = $null
            $script:Read = @{}
            $script:Cfg = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
                quality_gate = $null
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { }
            Mock Resolve-PopplerBinDir { $null }
            Mock Get-EbookSourceRoute { [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 9; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false } }
            # The same second for every conversion of a test.
            Mock Get-Date { '20261223_093130' } -ParameterFilter { $Format -eq 'yyyyMMdd_HHmmss' }
            # The extractor writes the book's own text. While the first book is read, the second is converted whole.
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($argText -match 'extract_tts_text\.py' -and $argText -match '--input "([^"]+)"') {
                    $book = [IO.Path]::GetFileNameWithoutExtension($Matches[1])
                    $null = $argText -match '--output-dir "([^"]+)"'
                    $folder = $Matches[1]
                    Set-Content -LiteralPath (Join-Path $folder "${book}_kindle.html") -Value "<html><body><h1>$book</h1></body></html>"
                    if ($script:Second) {
                        $next = $script:Second
                        $script:Second = $null
                        $script:SecondResult = Convert-ToKindle -InputFile $next
                    }
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            Mock Invoke-CalibreStep {
                if ($ArgumentList -match '^"([^"]+)" "([^"]+)"') {
                    $source = $Matches[1]; $target = $Matches[2]
                    $script:Read[[IO.Path]::GetFileName($target)] = Get-Content -LiteralPath $source -Raw -ErrorAction SilentlyContinue
                    [IO.File]::WriteAllText($target, 'made')
                }
                [pscustomobject]@{ ExitCode = 0; TimedOut = $false; Seconds = 1.0; Stopped = @() }
            }
        }

        It 'gives two <Ext> books converted in the same second each its own text' -TestCases @(@{ Ext = 'pdf' }, @{ Ext = 'epub' }) {
            param($Ext)
            $first = Join-Path $script:Base "Alpha.$Ext"
            $script:Second = Join-Path $script:Base "Beta.$Ext"
            foreach ($f in $first, $script:Second) { Set-Content -LiteralPath $f -Value 'stub' }

            $result = Convert-ToKindle -InputFile $first -NoCache

            $result.Success | Should -BeTrue
            $script:SecondResult.Success | Should -BeTrue
            $script:Read[[IO.Path]::GetFileName($result.OutputPath)] | Should -Match '<h1>Alpha</h1>'
            $script:Read[[IO.Path]::GetFileName($script:SecondResult.OutputPath)] | Should -Match '<h1>Beta</h1>'
        }

        It 'leaves nothing of a converted <Ext> book in the temp folder' -TestCases @(@{ Ext = 'pdf' }, @{ Ext = 'epub' }) {
            param($Ext)
            $book = Join-Path $script:Base "Alpha.$Ext"
            Set-Content -LiteralPath $book -Value 'stub'
            (Convert-ToKindle -InputFile $book -NoCache).Success | Should -BeTrue
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'leaves nothing there either when the output folder cannot be made' {
            $book = Join-Path $script:Base 'Alpha.pdf'
            Set-Content -LiteralPath $book -Value 'stub'
            Set-Content -LiteralPath $script:OutDir -Value 'a file where the folder should be'
            (Convert-ToKindle -InputFile $book -NoCache).Success | Should -BeFalse
            @(Get-ChildItem $script:TempDir -Directory).Name | Should -BeNullOrEmpty
        }

        It 'returns another path on every call, no longer than the name by the clock was' {
            $paths = 1..50 | ForEach-Object { Get-EbookTempPath -Prefix 'ebook_kindle' }
            @($paths | Sort-Object -Unique).Count | Should -Be 50
            $paths[0] | Should -Be (Join-Path $script:TempDir (Split-Path $paths[0] -Leaf))
            (Split-Path $paths[0] -Leaf).Length | Should -Be 'ebook_kindle_20261223_093130'.Length
            Get-EbookTempPath -Prefix 'calibre_err' -Extension '.txt' | Should -Match '[\\/]calibre_err_[0-9a-f]{15}\.txt$'
        }
    }

    It 'has no temp name that is fixed, or that only the clock changes' {
        $psm1 = Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1'
        $lines = Get-Content -LiteralPath $psm1
        $lines.Count | Should -BeGreaterThan 5000
        $shared = foreach ($line in $lines) {
            if ($line -match 'Join-Path\s+\$script:TempDir\s+(''[^'']*''|"[^"$]*")\s*(\)|$)' -or
                $line -match '"\$script:TempDir[\\/][^"$]*"' -or
                ($line -match 'Join-Path\s+\$script:TempDir' -and $line -match 'Get-Date')) { $line.Trim() }
        }
        $shared | Should -BeNullOrEmpty
    }

    It 'asks for the temp folder in one place, so the check above sees every temp name (EB-475)' {
        # Send-ToKindle built six names with GetTempPath() itself. Four of them were fixed, and EB-477 missed them.
        $psm1 = Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1'
        $asks = Get-Content -LiteralPath $psm1 | Where-Object { $_ -match 'GetTempPath\(\)|\$env:(TEMP|TMP)\b' }
        @($asks).Count | Should -Be 1
        $asks | Should -Match '^\$script:TempDir\s*='
    }
}
