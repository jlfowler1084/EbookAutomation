#Requires -Modules Pester
# EB-496 (stage 2, Unit 8): a cover that Joe chose for a book stays when the book is converted again.
#
# Before Calibre runs, Convert-ToKindle asks tools\cover_change.py chosen whether the book it is about to write into
# the Kindle folder has a chosen cover. On "use" that picture takes the place of page 1 (or of an EPUB's own cover) in
# the Kindle file, in the -ProduceEpub copy and in the copy under data\covers. A failed or slow answer never stops a
# conversion. Every book, cover and journal here is invented; no test reads the real work folder.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Get-EbookChosenCover (EB-496)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Python = (Get-Command python -ErrorAction SilentlyContinue).Source
            $script:Cfg = [pscustomobject]@{ paths = [pscustomobject]@{ python = $script:Python } }
            # A stand-in for tools\cover_change.py. It writes down what it was given, beside itself, then does as told.
            $script:Prelude = @'
import json, os, sys, time
from pathlib import Path
given, flags = {}, []
for value in sys.argv[2:]:
    if value.startswith("--") and "=" in value:
        key, _, rest = value.partition("=")
        given[key] = rest
    else:
        flags.append(value)
Path(__file__).with_suffix(".given.json").write_text(
    json.dumps({"command": sys.argv[1], "given": given, "flags": flags}), encoding="utf-8")
def write():
    Path(given["--to"]).write_bytes(b"the chosen picture")
def say(**line):
    print(json.dumps(line))
'@
            $script:Tool = {
                param($body)
                $p = Join-Path $TestDrive ("tool{0}.py" -f (Get-Random))
                Set-Content -LiteralPath $p -Value ($script:Prelude + "`n" + $body) -Encoding utf8
                $p
            }
            $script:Given = { param($tool) Get-Content -LiteralPath ([IO.Path]::ChangeExtension($tool, '.given.json')) -Raw | ConvertFrom-Json }
            $script:Use = 'write(); say(event="cover_chosen", use=True, by="name", source="noted", exit_code=0)'
        }
        BeforeEach {
            Mock Get-EbookConfig { $script:Cfg }
            $script:To = Join-Path $TestDrive ("to{0}.jpg" -f (Get-Random))
        }

        It 'hands out the picture the tool wrote' {
            $tool = & $script:Tool $script:Use
            $r = Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To -ToolPath $tool
            $r.Use | Should -BeTrue
            $r.Failed | Should -BeFalse
            $r.Reason | Should -BeNullOrEmpty
            [IO.File]::ReadAllText($script:To) | Should -Be 'the chosen picture'
            (& $script:Given $tool).command | Should -Be 'chosen'
        }

        It 'gives the tool each value exactly as it is' {
            $tool = & $script:Tool $script:Use
            $folder = (Join-Path $TestDrive 'My Kindle $(books)') + '\'
            # PowerShell reads curly quotes as quotes, so they are put in by their numbers.
            $name = '-Odd $(name) `tick` it' + [char]0x2019 + 's ' + [char]0x201C + 'quoted' + [char]0x201D + ' & 100% - A. Writer.kfx'
            $r = Get-EbookChosenCover -KindleDir $folder -Name $name -CopyTo $script:To -ToolPath $tool `
                -SourceSha256 ('ab' * 32) -SourceBringsCover
            $r.Use | Should -BeTrue
            $got = & $script:Given $tool
            $got.given.'--kindle-dir' | Should -BeExactly $folder
            $got.given.'--name' | Should -BeExactly $name
            $got.given.'--to' | Should -BeExactly $script:To
            $got.given.'--source-sha256' | Should -BeExactly ('ab' * 32)
            @($got.flags) | Should -Be @('--source-brings-cover')
        }

        It 'names no source it was not given, and no cover the source does not bring' {
            $tool = & $script:Tool $script:Use
            Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To -ToolPath $tool | Out-Null
            $got = & $script:Given $tool
            $got.given.PSObject.Properties.Name | Should -Not -Contain '--source-sha256'
            @($got.flags).Count | Should -Be 0
        }

        It 'reads the last line the tool prints' {
            $tool = & $script:Tool ('print("a library said something first")' + "`n" + $script:Use)
            (Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To -ToolPath $tool).Use | Should -BeTrue
        }

        It 'uses no cover when the tool says <reason> (a plain answer)' -ForEach @(
            @{ reason = 'no_record' }, @{ reason = 'other_source' }, @{ reason = 'source_has_cover' }, @{ reason = 'ambiguous' }
        ) {
            $tool = & $script:Tool "say(event='cover_chosen', use=False, reason='$reason', exit_code=0)"
            $r = Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To -ToolPath $tool
            $r.Use | Should -BeFalse
            $r.Reason | Should -Be $reason
            $r.Failed | Should -BeFalse
            Test-Path -LiteralPath $script:To | Should -BeFalse
        }

        It 'uses no cover and marks the answer as failed: <reason>' -ForEach @(
            @{ reason = 'picture_changed'; body = "say(event='cover_chosen', use=False, reason='picture_changed', exit_code=1); sys.exit(1)" }
            @{ reason = 'journal_unreadable'; body = "say(event='cover_change_refused', reason='journal_unreadable', exit_code=3); sys.exit(3)" }
            @{ reason = 'exit_3'; body = 'sys.exit(3)' }
            @{ reason = 'exit_1'; body = "say(event='cover_chosen', use=False, reason='The Title Of A Book', exit_code=1); sys.exit(1)" }
            @{ reason = 'exit_2'; body = 'write(); say(event="cover_chosen", use=True, exit_code=2); sys.exit(2)' }
            @{ reason = 'unparseable'; body = 'print("not json")' }
            @{ reason = 'unparseable'; body = '' }
            @{ reason = 'unparseable'; body = 'say(event="cover_chosen", use=True, exit_code=0)' }
            @{ reason = 'unparseable'; body = 'write(); say(event="cover_chosen", use="true", exit_code=0)' }
            @{ reason = 'unparseable'; body = "write(); say(event='cover_chosen', use=False, reason='The Title Of A Book', exit_code=0)" }
            @{ reason = 'unparseable'; body = "write(); say(event='cover_chosen', use=False, exit_code=0)" }
        ) {
            $tool = & $script:Tool $body
            $r = Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To -ToolPath $tool
            $r.Use | Should -BeFalse
            $r.Reason | Should -Be $reason
            $r.Failed | Should -BeTrue
            Test-Path -LiteralPath $script:To | Should -BeFalse     # also when the tool had written one
        }

        It 'stops a tool that runs too long, and leaves nothing of it' {
            $tool = & $script:Tool 'Path(__file__).with_suffix(".pid").write_text(str(os.getpid())); write(); time.sleep(30)'
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $r = Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To -ToolPath $tool -TimeoutSec 2
            $sw.Elapsed.TotalSeconds | Should -BeLessThan 15
            $r.Use | Should -BeFalse
            $r.Reason | Should -Be 'timeout'
            $r.Failed | Should -BeTrue
            Test-Path -LiteralPath $script:To | Should -BeFalse
            # The tool is stopped, with whatever started it: left running, it could write its picture later.
            $toolPid = [int](Get-Content -LiteralPath ([IO.Path]::ChangeExtension($tool, '.pid')) -Raw)
            $gone = $false
            foreach ($try in 1..50) {
                if (-not (Get-Process -Id $toolPid -ErrorAction SilentlyContinue)) { $gone = $true; break }
                Start-Sleep -Milliseconds 100
            }
            $gone | Should -BeTrue
        }

        It 'answers no_interpreter when there is no Python' {
            Mock Get-EbookConfig { [pscustomobject]@{ paths = [pscustomobject]@{ python = 'ebook-test-no-python' } } }
            $r = Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To
            $r.Use | Should -BeFalse
            $r.Reason | Should -Be 'no_interpreter'
            $r.Failed | Should -BeTrue
        }

        It 'never throws, whatever goes wrong before the tool runs' {
            Mock Get-EbookConfig { throw 'no settings' }
            $r = Get-EbookChosenCover -KindleDir $TestDrive -Name 'A Book.kfx' -CopyTo $script:To
            $r.Use | Should -BeFalse
            $r.Reason | Should -Be 'unparseable'
            $r.Failed | Should -BeTrue
        }
    }
}

Describe 'Convert-ToKindle and the chosen cover (EB-496)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:SavedRoot = $script:ModuleRoot
            $script:SavedTempDir = $script:TempDir
            $script:SavedWorkDir = $env:EBOOK_COVER_CHANGE_DIR
            $script:RealTool = Join-Path $script:ModuleRoot 'tools\cover_change.py'
            $script:RealChosen = (Get-Command Get-EbookChosenCover).ScriptBlock
            $script:Python = (Get-Command python -ErrorAction SilentlyContinue).Source
            # The module's root for these tests: the copy a conversion saves under data\covers lands here, not in the
            # repository. The extractor only has to be there; it is never run.
            $script:Root = Join-Path $TestDrive 'project'
            New-Item (Join-Path $script:Root 'tools') -ItemType Directory -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $script:Root 'tools\extract_tts_text.py') -Value '# a stand-in'
            $script:ModuleRoot = $script:Root
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
            # A stand-in for the Python program wherever the module calls it with the call operator: it makes the
            # picture of page 1, and keeps the script that writes the pattern database.
            function global:Invoke-EbChosenTestPython {
                if ($args.Count -ge 4 -and "$($args[0])" -like '*ebook_extract_cover*') {
                    [IO.File]::WriteAllText("$($args[3])", 'page one')
                    $global:EbChosenPageOne = "$($args[3])"
                    'Cover: 10x10, 1 KB'
                } elseif ($args.Count -ge 2 -and "$($args[0])" -eq '-c' -and "$($args[1])" -match 'add_conversion') {
                    $global:EbChosenDbScript = "$($args[1])"
                }
            }
        }
        AfterAll {
            $script:ModuleRoot = $script:SavedRoot
            $script:TempDir = $script:SavedTempDir
            $env:EBOOK_COVER_CHANGE_DIR = $script:SavedWorkDir
            Remove-Item function:global:Invoke-EbChosenTestPython -ErrorAction SilentlyContinue
            Remove-Variable -Name EbChosenPageOne, EbChosenDbScript -Scope Global -ErrorAction SilentlyContinue
        }

        BeforeEach {
            $script:Base = Join-Path $TestDrive ("run{0}" -f (Get-Random))
            $script:TempDir = Join-Path $script:Base 'temp'
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $script:Base 'kindle'
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            # One " - " in a file name is read as Author - Title; the book comes out as Title - Author.
            $script:InputPdf = Join-Path $script:Base 'Anne Miller - The Old Mill.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:InputEpub = Join-Path $script:Base 'Anne Miller - The Old Mill.epub'
            Set-Content -LiteralPath $script:InputEpub -Value 'epub stub'
            $script:OutName = 'The Old Mill - Anne Miller.kfx'
            $global:EbChosenPageOne = $null
            $global:EbChosenDbScript = $null
            $script:OwnCover = $null
            $script:EpubHasCover = $true
            $script:Extracts = $true
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:CalibreRuns = [System.Collections.Generic.List[object]]::new()
            $script:Asked = [System.Collections.Generic.List[object]]::new()
            $script:Answer = { param($to) [pscustomobject]@{ Use = $false; Reason = 'no_record'; Failed = $false } }
            $script:UseIt = {
                param($to)
                [IO.File]::WriteAllText($to, 'the chosen picture')
                [pscustomobject]@{ Use = $true; Reason = $null; Failed = $false }
            }
            $script:Cfg = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'Invoke-EbChosenTestPython'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
                quality_gate = $null
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $script:Logs.Add("[$Level] $Message") }
            Mock Resolve-PopplerBinDir { 'X:\poppler\bin' }
            Mock Get-EbookSourceRoute { [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 9; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false } }
            Mock Get-EbookChosenCover {
                $script:Asked.Add([pscustomobject]@{ KindleDir = $KindleDir; Name = $Name; CopyTo = $CopyTo; SourceSha256 = $SourceSha256
                                                     SourceBringsCover = [bool]$SourceBringsCover })
                & $script:Answer $CopyTo
            }
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($FilePath -eq $script:Calibre) {
                    # What Calibre was given, and what lay at the cover's path at that moment.
                    $run = [pscustomobject]@{ Args = $argText; Cover = $null; CoverText = $null; OwnCoverThere = $null }
                    if ($argText -match '--cover "([^"]+)"') {
                        $run.Cover = $Matches[1]
                        if (Test-Path -LiteralPath $run.Cover) { $run.CoverText = [IO.File]::ReadAllText($run.Cover) }
                    }
                    if ($script:OwnCover) { $run.OwnCoverThere = Test-Path -LiteralPath $script:OwnCover }
                    $script:CalibreRuns.Add($run)
                    if ($argText -match '^"[^"]+" "([^"]+)"') { Set-Content -LiteralPath $Matches[1] -Value 'a converted book' }
                } elseif ($script:Extracts -and $argText -match 'extract_tts_text\.py' -and $argText -match '--output-dir "([^"]+)"') {
                    $folder = $Matches[1]
                    Set-Content -LiteralPath (Join-Path $folder 'book_kindle.html') -Value '<html><body><h1>One</h1><img src="images/cover.jpg"/></body></html>'
                    if ($argText -match '--epub-html' -and $script:EpubHasCover) {
                        # The extractor of an EPUB says where the book's own cover lies: among the book's pictures.
                        New-Item (Join-Path $folder 'images') -ItemType Directory -Force | Out-Null
                        $script:OwnCover = Join-Path $folder 'images\cover.jpg'
                        [IO.File]::WriteAllText($script:OwnCover, 'the cover the EPUB brings')
                        Set-Content -LiteralPath $RedirectStandardOutput -Value (@{ cover_image = $script:OwnCover } | ConvertTo-Json -Compress)
                    } elseif ($argText -match '--epub-html') {
                        Set-Content -LiteralPath $RedirectStandardOutput -Value '{"chapters": 1}'    # an EPUB without a cover
                    }
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
        }

        It 'gives the book its chosen cover in place of page 1' {
            $script:Answer = $script:UseIt

            $result = Convert-ToKindle -InputFile $script:InputPdf -NoCache

            $result.Success | Should -BeTrue
            Split-Path $result.OutputPath -Leaf | Should -Be $script:OutName
            $script:CalibreRuns.Count | Should -Be 1
            $script:CalibreRuns[0].Cover | Should -Match '[\\/]ebook_chosen_cover_[0-9a-f]{15}\.jpg$'
            $script:CalibreRuns[0].CoverText | Should -Be 'the chosen picture'
            ($script:Logs -join "`n") | Should -Match 'Kindle: chosen cover used'
            ($script:Logs -join "`n") | Should -Match 'Kindle: using the chosen cover image'
            # Page 1 was made, and neither it nor the copy of the chosen picture is left.
            $global:EbChosenPageOne | Should -Not -BeNullOrEmpty
            Test-Path -LiteralPath $global:EbChosenPageOne | Should -BeFalse
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
            # The copy the conversion saves for the pattern database is the chosen cover too.
            [IO.File]::ReadAllText((Join-Path $script:Root 'data\covers\The Old Mill - Anne Miller.jpg')) | Should -Be 'the chosen picture'
        }

        It 'asks with the folder, the name of the file it will write and the source''s digest in small letters' {
            Mock Get-FileHash { [pscustomobject]@{ Hash = ('AB' * 32) } }

            Convert-ToKindle -InputFile $script:InputPdf -NoCache | Out-Null

            $script:Asked.Count | Should -Be 1
            $script:Asked[0].KindleDir | Should -Be $script:OutDir
            $script:Asked[0].Name | Should -BeExactly $script:OutName
            $script:Asked[0].SourceSha256 | Should -BeExactly ('ab' * 32)
            $script:Asked[0].SourceBringsCover | Should -BeFalse           # a PDF has only its first page
            $script:Asked[0].CopyTo | Should -Match '[\\/]ebook_chosen_cover_[0-9a-f]{15}\.jpg$'
        }

        It 'takes the source''s digest once, and the pattern database gets it as before' {
            Mock Get-FileHash { [pscustomobject]@{ Hash = ('AB' * 32) } }

            Convert-ToKindle -InputFile $script:InputPdf -NoCache | Out-Null

            Should -Invoke Get-FileHash -Times 1 -Exactly
            $global:EbChosenDbScript | Should -Match ([regex]::Escape("source_file_hash='" + ('AB' * 32) + "' or None"))
        }

        It 'asks by the name alone when the source''s digest cannot be taken' {
            Mock Get-FileHash { throw 'the file is held' }

            (Convert-ToKindle -InputFile $script:InputPdf -NoCache).Success | Should -BeTrue

            $script:Asked.Count | Should -Be 1
            $script:Asked[0].SourceSha256 | Should -BeNullOrEmpty
            $global:EbChosenDbScript | Should -Match ([regex]::Escape("source_file_hash='' or None"))
        }

        It 'takes the digest of the source by its literal name, also with square brackets in it' {
            # Read as a pattern, "[1]" is the figure 1: the file beside it would be hashed, or none at all.
            $bracket = Join-Path $script:Base 'Anne Miller - The Old Mill [1].pdf'
            Set-Content -LiteralPath $bracket -Value '%PDF-1.4 the one that is converted'
            Set-Content -LiteralPath (Join-Path $script:Base 'Anne Miller - The Old Mill 1.pdf') -Value '%PDF-1.4 the one beside it'
            $digest = (Get-FileHash -LiteralPath $bracket -Algorithm SHA256).Hash

            (Convert-ToKindle -InputFile $bracket -NoCache).Success | Should -BeTrue

            $script:Asked.Count | Should -Be 1
            $script:Asked[0].SourceSha256 | Should -BeExactly $digest.ToLowerInvariant()
            $global:EbChosenDbScript | Should -Match ([regex]::Escape("source_file_hash='$digest' or None"))
        }

        It 'keeps page 1 when no cover was chosen, and says so' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -NoCache

            $result.Success | Should -BeTrue
            $script:CalibreRuns[0].Cover | Should -Match '[\\/]ebook_cover_[^\\/]+\.jpg$'
            $script:CalibreRuns[0].CoverText | Should -Be 'page one'
            $script:Logs | Should -Contain '[] Kindle: chosen cover not used reason=no_record'
            ($script:Logs -join "`n") | Should -Match 'Kindle: using extracted cover image'
            @($script:Logs | Where-Object { $_ -match '^\[WARN\].*chosen cover' }).Count | Should -Be 0
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'keeps page 1 and warns once when the answer failed' {
            $script:Answer = { param($to) [pscustomobject]@{ Use = $false; Reason = 'picture_changed'; Failed = $true } }

            $result = Convert-ToKindle -InputFile $script:InputPdf -NoCache

            $result.Success | Should -BeTrue
            $script:CalibreRuns[0].CoverText | Should -Be 'page one'
            @($script:Logs | Where-Object { $_ -match 'chosen cover' }) | Should -Be @('[WARN] Kindle: chosen cover not used reason=picture_changed')
        }

        It 'gives the mail copy of -ProduceEpub the same cover' {
            $script:Answer = $script:UseIt

            (Convert-ToKindle -InputFile $script:InputPdf -NoCache -ProduceEpub).Success | Should -BeTrue

            $script:CalibreRuns.Count | Should -Be 2
            $script:CalibreRuns[1].Args | Should -Match '\.epub"'
            $script:CalibreRuns[1].Cover | Should -Be $script:CalibreRuns[0].Cover
            $script:CalibreRuns[1].CoverText | Should -Be 'the chosen picture'
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'does not ask for a book that goes into another folder' {
            $script:Answer = $script:UseIt
            $other = Join-Path $script:Base 'elsewhere'
            New-Item $other -ItemType Directory -Force | Out-Null

            (Convert-ToKindle -InputFile $script:InputPdf -OutputDir $other -NoCache).Success | Should -BeTrue

            $script:Asked.Count | Should -Be 0
            $script:CalibreRuns[0].CoverText | Should -Be 'page one'
            $script:Logs | Should -Contain '[] Kindle: chosen cover not asked for: the output folder is not the Kindle folder of the settings'
        }

        It 'reads an output folder given from the current location as PowerShell does, and asks with its full path' {
            Push-Location -LiteralPath $script:Base
            try {
                [Environment]::CurrentDirectory | Should -Not -Be $script:Base      # the process itself is somewhere else
                (Convert-ToKindle -InputFile $script:InputPdf -OutputDir '.\kindle\' -NoCache).Success | Should -BeTrue
            } finally {
                Pop-Location
            }

            $script:Asked.Count | Should -Be 1
            $script:Asked[0].KindleDir | Should -BeExactly $script:OutDir
        }

        It 'knows the Kindle folder of the settings in other letters and with a backslash at its end' {
            $script:Cfg.paths.kindle = $script:OutDir.ToUpperInvariant() + '\'

            (Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -NoCache).Success | Should -BeTrue

            $script:Asked.Count | Should -Be 1
        }

        It 'tells the tool that an EPUB brings a cover of its own, and leaves that file where the HTML links it' {
            $script:Answer = $script:UseIt

            (Convert-ToKindle -InputFile $script:InputEpub -NoCache).Success | Should -BeTrue

            $script:Asked.Count | Should -Be 1
            $script:Asked[0].SourceBringsCover | Should -BeTrue
            $script:CalibreRuns[0].CoverText | Should -Be 'the chosen picture'
            $script:CalibreRuns[0].OwnCoverThere | Should -BeTrue
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'does not say that an EPUB without a cover brings one, so its book gets the chosen cover' {
            $script:EpubHasCover = $false
            $script:Answer = $script:UseIt

            (Convert-ToKindle -InputFile $script:InputEpub -NoCache).Success | Should -BeTrue

            $script:Asked.Count | Should -Be 1
            $script:Asked[0].SourceBringsCover | Should -BeFalse
            $script:CalibreRuns[0].CoverText | Should -Be 'the chosen picture'
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'counts a source that Calibre converts as it is as bringing a cover: <case>' -ForEach @(
            @{ case = 'an EPUB given directly'; ending = 'epub'; direct = $true; extracts = $true }
            @{ case = 'an EPUB whose extraction gave nothing'; ending = 'epub'; direct = $false; extracts = $false }
            @{ case = 'a MOBI'; ending = 'mobi'; direct = $false; extracts = $true }
        ) {
            $script:Cfg.kindle.input_formats = @('pdf', 'epub', 'mobi', 'txt')
            $script:Extracts = $extracts
            $source = Join-Path $script:Base "Anne Miller - The Old Mill.$ending"
            Set-Content -LiteralPath $source -Value 'a book as it is'

            (Convert-ToKindle -InputFile $source -NoCache -DirectConversion:$direct).Success | Should -BeTrue

            $script:CalibreRuns[0].Args | Should -Match ([regex]::Escape('"' + $source + '"'))      # Calibre got the file itself
            $script:Asked.Count | Should -Be 1
            $script:Asked[0].SourceBringsCover | Should -BeTrue
        }

        It 'does not count <case> as bringing a cover' -ForEach @(
            @{ case = 'a text file'; ending = 'txt'; extracts = $true }
            @{ case = 'a PDF whose extraction gave nothing'; ending = 'pdf'; extracts = $false }
        ) {
            $script:Cfg.kindle.input_formats = @('pdf', 'epub', 'mobi', 'txt')
            $script:Extracts = $extracts
            $source = Join-Path $script:Base "Anne Miller - The Old Mill.$ending"
            Set-Content -LiteralPath $source -Value 'a book as it is'

            (Convert-ToKindle -InputFile $source -NoCache).Success | Should -BeTrue

            $script:CalibreRuns[0].Args | Should -Match ([regex]::Escape('"' + $source + '"'))
            $script:Asked.Count | Should -Be 1
            $script:Asked[0].SourceBringsCover | Should -BeFalse
        }

        It 'keeps the cover an EPUB brings when the tool says so' {
            $script:Answer = { param($to) [pscustomobject]@{ Use = $false; Reason = 'source_has_cover'; Failed = $false } }

            (Convert-ToKindle -InputFile $script:InputEpub -NoCache).Success | Should -BeTrue

            $script:CalibreRuns[0].Cover | Should -Be $script:OwnCover
            $script:CalibreRuns[0].CoverText | Should -Be 'the cover the EPUB brings'
            $script:Logs | Should -Contain '[] Kindle: chosen cover not used reason=source_has_cover'
        }

        It 'goes on with page 1 and one warning when the tool runs out of time' -Skip:(-not (Get-Command python -ErrorAction SilentlyContinue)) {
            $slow = Join-Path $TestDrive 'slow.py'
            Set-Content -LiteralPath $slow -Value 'import time; time.sleep(30)' -Encoding utf8
            $script:Slow = $slow
            Mock Get-EbookChosenCover {
                $script:Cfg.paths.python = $script:Python
                try {
                    & $script:RealChosen -KindleDir $KindleDir -Name $Name -CopyTo $CopyTo -SourceSha256 $SourceSha256 `
                        -ToolPath $script:Slow -TimeoutSec 2
                } finally { $script:Cfg.paths.python = 'Invoke-EbChosenTestPython' }
            }

            $result = Convert-ToKindle -InputFile $script:InputPdf -NoCache

            $result.Success | Should -BeTrue
            $script:CalibreRuns[0].CoverText | Should -Be 'page one'
            @($script:Logs | Where-Object { $_ -match 'chosen cover' }) | Should -Be @('[WARN] Kindle: chosen cover not used reason=timeout')
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'goes on with page 1 and one warning when there is no Python to ask' {
            Mock Get-EbookChosenCover {
                $script:Cfg.paths.python = 'ebook-test-no-python'
                try { & $script:RealChosen -KindleDir $KindleDir -Name $Name -CopyTo $CopyTo -SourceSha256 $SourceSha256 }
                finally { $script:Cfg.paths.python = 'Invoke-EbChosenTestPython' }
            }

            (Convert-ToKindle -InputFile $script:InputPdf -NoCache).Success | Should -BeTrue

            $script:CalibreRuns[0].CoverText | Should -Be 'page one'
            @($script:Logs | Where-Object { $_ -match 'chosen cover' }) | Should -Be @('[WARN] Kindle: chosen cover not used reason=no_interpreter')
        }

        Context 'with the real tool and a journal' {
            BeforeEach {
                # A work folder as a change of this book would leave it: one committed change, and its picture.
                $script:Work = Join-Path $script:Base 'cover-change'
                New-Item (Join-Path $script:Work 'pictures') -ItemType Directory -Force | Out-Null
                $env:EBOOK_COVER_CHANGE_DIR = $script:Work
                $bytes = [System.Text.Encoding]::UTF8.GetBytes('the picture Joe chose')
                $script:Digest = -join ([System.Security.Cryptography.SHA256]::HashData($bytes) | ForEach-Object { $_.ToString('x2') })
                $script:Stored = Join-Path $script:Work "pictures\$($script:Digest).jpg"
                [IO.File]::WriteAllBytes($script:Stored, $bytes)
                $script:Journal = Join-Path $script:Work 'journal.jsonl'
                $script:WriteJournal = {
                    $intent = [ordered]@{ kind = 'intent'; seq = 1; op = 'change'; folder = $script:OutDir; picture = $script:Digest
                                          files = @([ordered]@{ name = $script:OutName; original = ('11' * 32); after = ('22' * 32); size = 16; mtime_ns = 1 })
                                          record = [ordered]@{ kind = 'own_choice' } }
                    $lines = @(($intent | ConvertTo-Json -Compress -Depth 5), '{"kind": "commit", "seq": 1}')
                    [IO.File]::WriteAllText($script:Journal, (($lines -join "`n") + "`n"))
                }
                Mock Get-EbookChosenCover {
                    $script:Cfg.paths.python = $script:Python
                    try {
                        & $script:RealChosen -KindleDir $KindleDir -Name $Name -CopyTo $CopyTo -SourceSha256 $SourceSha256 `
                            -SourceBringsCover:$SourceBringsCover -ToolPath $script:RealTool
                    } finally { $script:Cfg.paths.python = 'Invoke-EbChosenTestPython' }
                }
            }

            It 'puts the chosen cover into the book, keeps the stored picture and notes the source' -Skip:(-not (Get-Command python -ErrorAction SilentlyContinue)) {
                & $script:WriteJournal
                $source = (Get-FileHash -LiteralPath $script:InputPdf -Algorithm SHA256).Hash.ToLowerInvariant()

                $result = Convert-ToKindle -InputFile $script:InputPdf -NoCache

                $result.Success | Should -BeTrue
                $script:CalibreRuns[0].Cover | Should -Match '[\\/]ebook_chosen_cover_[0-9a-f]{15}\.jpg$'
                $script:CalibreRuns[0].CoverText | Should -Be 'the picture Joe chose'
                ($script:Logs -join "`n") | Should -Match 'Kindle: chosen cover used'
                [IO.File]::ReadAllText($script:Stored) | Should -Be 'the picture Joe chose'
                @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
                $seen = @(Get-Content -LiteralPath $script:Journal | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object { $_.kind -eq 'seen' })
                $seen.Count | Should -Be 1
                $seen[0].name | Should -BeExactly $script:OutName
                $seen[0].source_sha256 | Should -BeExactly $source
            }

            It 'keeps an EPUB''s own cover until a conversion has shown that the EPUB is the book''s source' -Skip:(-not (Get-Command python -ErrorAction SilentlyContinue)) {
                & $script:WriteJournal

                (Convert-ToKindle -InputFile $script:InputEpub -NoCache).Success | Should -BeTrue

                $script:CalibreRuns[0].CoverText | Should -Be 'the cover the EPUB brings'
                $script:Logs | Should -Contain '[] Kindle: chosen cover not used reason=source_has_cover'
            }

            It 'keeps page 1 when the journal names no cover for the book, and makes no work folder' -Skip:(-not (Get-Command python -ErrorAction SilentlyContinue)) {
                Remove-Item -LiteralPath $script:Work -Recurse -Force

                (Convert-ToKindle -InputFile $script:InputPdf -NoCache).Success | Should -BeTrue

                $script:CalibreRuns[0].CoverText | Should -Be 'page one'
                $script:Logs | Should -Contain '[] Kindle: chosen cover not used reason=no_record'
                Test-Path -LiteralPath $script:Work | Should -BeFalse
            }

            It 'keeps page 1 and warns when the stored picture is not the one chosen' -Skip:(-not (Get-Command python -ErrorAction SilentlyContinue)) {
                & $script:WriteJournal
                [IO.File]::WriteAllText($script:Stored, 'something else')

                (Convert-ToKindle -InputFile $script:InputPdf -NoCache).Success | Should -BeTrue

                $script:CalibreRuns[0].CoverText | Should -Be 'page one'
                @($script:Logs | Where-Object { $_ -match 'chosen cover' }) | Should -Be @('[WARN] Kindle: chosen cover not used reason=picture_changed')
            }
        }
    }
}
