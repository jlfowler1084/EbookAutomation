#Requires -Modules Pester
# EB-514: the clean-up pass (tools/fix_engine.py) ended with an error on two books, and nothing in the log said so; in
# five others it broke 899 links between a reference and its note, which no check saw, because the checks ended at the
# extractor. A failed pass is now a warning, and the HTML that Calibre is given is looked at last of all.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Get-EbookNoteLinkFault' {
    InModuleScope EbookAutomation {
        BeforeAll { $script:Fixture = Join-Path $PSScriptRoot 'fixtures\note_links_with_faults.html' }

        It 'finds what note_link_faults of the harness finds (tests/test_eb514_clean_up_pass.py asks it the same)' {
            $fault = Get-EbookNoteLinkFault -HtmlPath $script:Fixture
            $fault.Dead -join ' ' | Should -BeExactly 'endnote_2 noteref_7'
            $fault.Doubled -join ' ' | Should -BeExactly 'footnote_3'
        }

        It 'finds nothing in a book without notes, and nothing where there is no file' {
            $page = Join-Path $TestDrive 'plain.html'
            Set-Content -LiteralPath $page -Value '<html><body><h1 id="heading_1">One</h1><p><a href="#page_4">4</a></p></body></html>'
            foreach ($path in $page, (Join-Path $TestDrive 'none.html')) {
                $fault = Get-EbookNoteLinkFault -HtmlPath $path
                $fault.Dead.Count | Should -Be 0
                $fault.Doubled.Count | Should -Be 0
            }
        }
    }
}

Describe 'Convert-ToKindle says when the clean-up pass fails and when a note link leads nowhere' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
            $script:Good = '<html><body><h1>One</h1><p>text<sup><a id="noteref_1" href="#endnote_1">1</a></sup></p>' +
                           '<p><a id="endnote_1"></a><a href="#noteref_1">1.</a> Abbot, 12.</p></body></html>'
        }

        BeforeEach {
            $script:TempDir = Join-Path $TestDrive ("tmp{0}" -f (Get-Random))
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $TestDrive ("out{0}" -f (Get-Random))
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            $script:InputPdf = Join-Path $TestDrive 'Some Book - Some Author.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Extracted = $script:Good
            # What the clean-up pass does: its exit code, and what it makes of the HTML ($null: nothing).
            $script:CleanUp = @{ ExitCode = 0; Html = $null }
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
                $code = 0
                if ($argText -match 'extract_tts_text\.py' -and $argText -match '--output-dir "([^"]+)"') {
                    Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value $script:Extracted
                } elseif ($argText -match 'fix_engine\.py" --input "([^"]+)"') {
                    $code = $script:CleanUp.ExitCode
                    if ($script:CleanUp.Html) { Set-Content -LiteralPath $Matches[1] -Value $script:CleanUp.Html }
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = $code }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            Mock Invoke-CalibreStep {
                $target = if ($ArgumentList -match '^"[^"]+" "([^"]+)"') { $Matches[1] } else { $null }
                if ($target) { Set-Content -LiteralPath $target -Value "made by $Step" }
                [pscustomobject]@{ ExitCode = 0; TimedOut = $false; Seconds = 1.0; Stopped = @() }
            }
        }

        It 'says nothing when the pass runs through and every note link has its target' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            $log = $script:Logs -join "`n"
            $log | Should -Not -Match 'clean-up pass'
            $log | Should -Not -Match 'note link'
        }

        It 'warns when the pass ends with an error, and still makes the book' {
            $script:CleanUp.ExitCode = 1
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            $script:Logs -join "`n" | Should -Match '(?m)^\[WARN\] Kindle: the clean-up pass failed \(exit 1\); the book goes on without its corrections$'
        }

        It 'warns when a note link leads nowhere in the HTML that Calibre is given' {
            $script:CleanUp.Html = $script:Good.Replace('<a id="endnote_1"></a>', '')
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            $script:Logs -join "`n" | Should -Match '(?m)^\[WARN\] Kindle: note links in the HTML for Calibre: 1 lead nowhere \(endnote_1\), 0 ids stand twice$'
        }

        It 'warns when an id stands twice, and names no more than three' {
            $script:CleanUp.Html = $script:Good.Replace('</body>',
                (1..5 | ForEach-Object { "<p><a id=`"endnote_$_`"></a><a id=`"endnote_$_`"></a></p>" }) -join '')
            $null = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $script:Logs -join "`n" | Should -Match '(?m)^\[WARN\] Kindle: note links in the HTML for Calibre: 0 lead nowhere, 5 ids stand twice \(endnote_1, endnote_2, endnote_3, \.\.\.\)$'
        }
    }
}
