#Requires -Modules Pester
# EB-444: the log line before the Calibre step said "Kindle: N images available for Calibre", N being the files in the
# images folder beside the HTML, not the pictures the book uses. It now gives both: the distinct pictures the HTML's
# <img> tags name, and the files in the folder. No book output changes.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Get-KindleImageCount' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Dir = Join-Path $TestDrive ("in{0}" -f (Get-Random))
            New-Item (Join-Path $script:Dir 'images') -ItemType Directory -Force | Out-Null
            $script:Html = Join-Path $script:Dir 'book_kindle.html'
        }

        It 'counts the distinct pictures the HTML names, and every file in the folder' {
            Set-Content -LiteralPath $script:Html -Encoding UTF8 -Value (
                '<html><body><figure><img src="images/img_001_00.png" alt=""/></figure>' +
                '<p>text</p><div class="book-image"><IMG alt="" SRC=''images/img_002_00.jpeg'' /></div>' +
                '<figure><img src="images/img_001_00.png" alt=""/></figure></body></html>')
            foreach ($name in 'img_001_00.png', 'img_002_00.jpeg', 'img_003_00.png', 'img_004_00.png', 'img_005_00.png') {
                Set-Content -LiteralPath (Join-Path $script:Dir "images\$name") -Value 'x'
            }
            $count = Get-KindleImageCount -HtmlPath $script:Html
            $count.Referenced | Should -Be 2
            $count.Files | Should -Be 5
        }

        It 'gives no pictures for an HTML without img tags, whatever the folder holds' {
            Set-Content -LiteralPath $script:Html -Value '<html><body><p>An image of the past.</p></body></html>'
            Set-Content -LiteralPath (Join-Path $script:Dir 'images\left_over.png') -Value 'x'
            $count = Get-KindleImageCount -HtmlPath $script:Html
            $count.Referenced | Should -Be 0
            $count.Files | Should -Be 1
        }

        It 'gives no files when there is no images folder' {
            Remove-Item -LiteralPath (Join-Path $script:Dir 'images') -Recurse -Force
            Set-Content -LiteralPath $script:Html -Value '<html><body><img src="images/a.png"/></body></html>'
            $count = Get-KindleImageCount -HtmlPath $script:Html
            $count.Referenced | Should -Be 1
            $count.Files | Should -Be 0
        }
    }
}

Describe 'Convert-ToKindle logs the pictures the book uses and the files beside it' {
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
            $script:InputPdf = Join-Path $TestDrive 'Some Book - Some Author.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            # What the extractor writes: the HTML, and the files of its images folder.
            $script:Extracted = @{
                Html  = '<html><body><h1>One</h1><figure><img src="images/img_001_00.png" alt=""/></figure></body></html>'
                Files = @('img_001_00.png', 'img_002_00.png', 'img_003_00.png')
            }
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
                    $dir = $Matches[1]
                    Set-Content -LiteralPath (Join-Path $dir 'book_kindle.html') -Value $script:Extracted.Html
                    if ($script:Extracted.Files) {
                        New-Item (Join-Path $dir 'images') -ItemType Directory -Force | Out-Null
                        foreach ($name in $script:Extracted.Files) { Set-Content -LiteralPath (Join-Path $dir "images\$name") -Value 'x' }
                    }
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            Mock Invoke-CalibreStep {
                $target = if ($ArgumentList -match '^"[^"]+" "([^"]+)"') { $Matches[1] } else { $null }
                if ($target) { Set-Content -LiteralPath $target -Value "made by $Step" }
                [pscustomobject]@{ ExitCode = 0; TimedOut = $false; Seconds = 1.0; Stopped = @() }
            }
        }

        It 'says how many pictures the HTML uses and how many files the folder holds' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            $log = $script:Logs -join "`n"
            $log | Should -Match '(?m)^\[INFO\] Kindle: pictures used by the HTML: 1; files in the images folder beside it: 3$'
            $log | Should -Not -Match 'images available for Calibre'
        }

        It 'says nothing of pictures for a book with none' {
            $script:Extracted = @{ Html = '<html><body><h1>One</h1><p>text</p></body></html>'; Files = @() }
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            ($script:Logs -join "`n") | Should -Not -Match 'pictures used by the HTML'
        }
    }
}
