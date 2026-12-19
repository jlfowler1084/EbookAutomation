#Requires -Modules Pester
# EB-412: Convert-ToKindle -Title/-Author/-Year, and where the finished book opens.
#
# Convert-ToKindle runs for real against a TestDrive input; every external program is mocked.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Convert-ToKindle book details' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
        }

        BeforeEach {
            $script:TempDir = Join-Path $TestDrive ("tmp{0}" -f (Get-Random))
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $TestDrive ("out{0}" -f (Get-Random))
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            $script:InputPdf = Join-Path $TestDrive 'Scanned Name - Wrong Person.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:CalibreArgs = ''
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Html = '<html><body><h1>One</h1></body></html>'
            $cfgObject = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
                quality_gate = $null
            }
            $script:Cfg = $cfgObject
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $script:Logs.Add($Message) }
            Mock Resolve-PopplerBinDir { $null }
            # EB-394: the route helper would run the classifier with the stub interpreter; a PDF with a text layer.
            Mock Get-EbookSourceRoute { [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 9; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false } }
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($FilePath -eq $script:Calibre) {
                    $script:CalibreArgs = $argText
                    if ($argText -match '^"[^"]+" "([^"]+)"') { Set-Content -LiteralPath $Matches[1] -Value 'kfx stub' }
                } elseif ($argText -match 'extract_tts_text\.py' -and $argText -match '--output-dir "([^"]+)"') {
                    Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value $script:Html
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
        }

        It 'uses the given title, author and year instead of those in the file' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir `
                -Title 'The Old Mill' -Author 'Änne Müller' -Year 1870
            $result.Success | Should -BeTrue
            $script:CalibreArgs | Should -Match '--title "The Old Mill"'
            $script:CalibreArgs | Should -Match '--authors "Änne Müller"'
            $script:CalibreArgs | Should -Match '--pubdate "1870-01-01"'
            Split-Path $result.OutputPath -Leaf | Should -Be 'The Old Mill - Änne Müller.kfx'
        }

        It 'changes only what was given' {
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -Author 'Änne Müller' | Out-Null
            $script:CalibreArgs | Should -Match '--authors "Änne Müller"'
            $named = Get-EbookMetadataFromFilename (Split-Path $script:InputPdf -Leaf)
            $named.Title | Should -Not -BeNullOrEmpty
            $script:CalibreArgs | Should -Match ([regex]::Escape("--title `"$($named.Title)`""))
        }

        It 'does not answer from an earlier conversion made under other details' {
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -Author 'Änne Müller' | Out-Null
            ($script:Logs -join "`n") | Should -Match 'cache BYPASSED'
        }

        It 'opens the book at the heading the OCR layout marked, even when that is a top-level one' {
            $script:Html = '<html><body><h1 id="a">Preface</h1><h1 id="b" class="start-reading">Introduction</h1><h1 id="c">Chapter I</h1><h2 id="d">First</h2></body></html>'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir | Out-Null
            $script:CalibreArgs | Should -Match ([regex]::Escape("--start-reading-at `"//*[@class='start-reading']`""))
            ([regex]::Matches($script:CalibreArgs, 'start-reading-at')).Count | Should -Be 1
        }

        It 'still opens other books at their first real level-2 heading' {
            $script:Html = '<html><body><h1>Part One</h1><h2>Preface</h2><h2>The River</h2></body></html>'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir | Out-Null
            $script:CalibreArgs | Should -Match 'The River'
        }
    }
}
