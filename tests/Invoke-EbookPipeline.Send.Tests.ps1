#Requires -Modules Pester
# EB-481: the pipeline looked for the Kindle file by the source file's name, but Convert-ToKindle names its file
# "Title - Author". Of 96 recorded conversions it found the right file for 5, none for 77, and for 14 a QA report whose
# name began the same way. A send that did not throw counted as OK, also without a Kindle.
#
# The pipeline runs for real against a TestDrive inbox. Convert-ToKindle is a stand-in that writes its files; nothing
# reaches a device, a mail server, Calibre or Python.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Invoke-EbookPipeline sends the file the converter made (EB-481)' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $root = Join-Path $TestDrive ("p{0}" -f (Get-Random))
            $script:Dirs = @{}
            foreach ($d in 'inbox', 'archive', 'txt', 'kindle', 'audio', 'processing', 'logs', 'calibre') {
                $script:Dirs[$d] = Join-Path $root $d
                New-Item $script:Dirs[$d] -ItemType Directory -Force | Out-Null
            }
            $script:Cfg = [pscustomobject]@{
                paths = [pscustomobject]@{
                    inbox = $script:Dirs.inbox; archive = $script:Dirs.archive; balabolka_txt = $script:Dirs.txt
                    kindle = $script:Dirs.kindle; audiobooks = $script:Dirs.audio; processing = $script:Dirs.processing
                    logs = $script:Dirs.logs; tesseract = $null; python = 'ebook-test-no-python'
                    calibre = (Join-Path $script:Dirs.calibre 'ebook-convert.exe')
                }
                tts               = [pscustomobject]@{ enabled = $false; input_formats = @('pdf', 'epub') }
                kindle            = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub') }
                mp3               = [pscustomobject]@{ enabled = $false }
                kindle_delivery   = [pscustomobject]@{ enabled = $true; auto_send = $false; calibre_library = $script:Dirs.calibre; delete_from_library_after_send = $true }
                archive_originals = $true
            }
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Sends = [System.Collections.Generic.List[object]]::new()
            $script:SendAnswer = { $true }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Send-EbookNotification { }
            Mock Test-EbookFile { [pscustomobject]@{ Valid = $true; Retry = $false; Reason = $null } }
            Mock Test-AlreadyProcessed { $false }
            Mock Add-ProcessedFile { }
            Mock Get-Process { }
            Mock Start-Process { throw 'nothing may be started here' }

            # Files are written in the order given, each one minute newer than the one before.
            $script:Clock = (Get-Date).AddHours(-1)
            function Add-Output([string]$Name) {
                $p = Join-Path $script:Dirs.kindle $Name
                Set-Content -LiteralPath $p -Value $Name
                $script:Clock = $script:Clock.AddMinutes(1)
                (Get-Item -LiteralPath $p).LastWriteTime = $script:Clock
                $p
            }
            $script:Convert = { @{ OutputPath = (Add-Output 'The Long Road - Ann Smith.kfx') } }
            Mock Convert-ToKindle {
                $made = & $script:Convert
                @{ Success = $true; OutputPath = $made.OutputPath; QualityScore = 90; QualityStatus = 'CLEAN'; Route = 'text'; RouteReason = 'text_layer' }
            }
            Mock Send-ToKindle {
                $script:Sends.Add([pscustomobject]@{ File = (Split-Path $InputFile -Leaf); Email = [bool]$Email })
                & $script:SendAnswer
            }
            Set-Content -LiteralPath (Join-Path $script:Dirs.inbox 'smith_road.pdf') -Value 'stub'
            function Get-Summary { @($script:Logs | Where-Object { $_ -match 'smith_road\.pdf  \|' })[-1] }
            function Get-Warnings { @($script:Logs | Where-Object { $_ -like '*[[]WARN]*' }) }
        }

        It 'sends the converted file by USB, though its name is not the source''s' {
            Invoke-EbookPipeline -SendToKindle
            $script:Sends.Count | Should -Be 1
            $script:Sends[0].File | Should -Be 'The Long Road - Ann Smith.kfx'
            $script:Sends[0].Email | Should -BeFalse
            Get-Summary | Should -Match 'USB: OK'
        }

        It 'sends no other file that begins with the source''s name' {
            $script:Convert = {
                $kfx = Add-Output 'The Long Road - Ann Smith.kfx'
                $null = Add-Output 'smith_road.alignment.json'
                $null = Add-Output 'smith_road_part_two - Ann Smith.kfx'
                @{ OutputPath = $kfx }
            }
            Invoke-EbookPipeline -SendToKindle
            $script:Sends.File | Should -Be @('The Long Road - Ann Smith.kfx')
        }

        It 'sends the Kindle file by USB and mails the EPUB beside it' {
            $script:Convert = {
                $kfx = Add-Output 'The Long Road - Ann Smith.kfx'
                $null = Add-Output 'The Long Road - Ann Smith.epub'
                @{ OutputPath = $kfx }
            }
            Invoke-EbookPipeline -SendToKindle -EmailToKindle
            ($script:Sends | Where-Object { -not $_.Email }).File | Should -Be 'The Long Road - Ann Smith.kfx'
            ($script:Sends | Where-Object { $_.Email }).File | Should -Be 'The Long Road - Ann Smith.epub'
            Get-Summary | Should -Match 'USB: OK  \|  Email: OK'
        }

        It 'warns, and reports the send as failed, when the converter names no file that is there (<Case>)' -TestCases @(
            @{ Case = 'no path'; Path = $null }, @{ Case = 'the file is gone'; Path = 'gone.kfx' }
        ) {
            param($Case, $Path)
            $script:Named = if ($Path) { Join-Path $script:Dirs.kindle $Path }
            $script:Convert = { @{ OutputPath = $script:Named } }
            Invoke-EbookPipeline -SendToKindle -EmailToKindle
            $script:Sends.Count | Should -Be 0
            Get-Summary | Should -Match 'USB: FAILED  \|  Email: FAILED'
            @(Get-Warnings | Where-Object { $_ -like '*Send to Kindle:*' }).Count | Should -Be 1
            @(Get-Warnings | Where-Object { $_ -like '*Email to Kindle:*' }).Count | Should -Be 1
        }

        It 'does not mail <Case>' -TestCases @(
            @{ Case = 'another book''s EPUB made in the meantime' }, @{ Case = 'an EPUB that begins with the source''s name' }
            @{ Case = 'an EPUB of an earlier conversion of the book' }
        ) {
            param($Case)
            $script:Case = $Case
            $script:Convert = {
                if ($script:Case -like 'an EPUB of an earlier*') { $null = Add-Output 'The Long Road - Ann Smith.epub' }
                $kfx = Add-Output 'The Long Road - Ann Smith.kfx'
                if ($script:Case -like 'another book*') {
                    (Get-Item -LiteralPath (Add-Output 'Another Book - Bob Jones.epub')).LastWriteTime = (Get-Date).AddMinutes(1)
                }
                if ($script:Case -like 'an EPUB that begins*') { $null = Add-Output 'smith_road_part_two - Ann Smith.epub' }
                @{ OutputPath = $kfx }
            }
            Invoke-EbookPipeline -EmailToKindle
            $script:Sends.Count | Should -Be 0
            Get-Summary | Should -Match 'Email: FAILED'
            @(Get-Warnings | Where-Object { $_ -like '*Email to Kindle:*' }).Count | Should -Be 1
        }

        It 'reports a book that was not sent as failed (<Case>)' -TestCases @(
            @{ Case = 'Send-ToKindle says no'; Answer = { $false } }
            @{ Case = 'Send-ToKindle says nothing'; Answer = { } }
            @{ Case = 'Send-ToKindle throws'; Answer = { throw 'no mail server' } }
        ) {
            param($Case, $Answer)
            $script:SendAnswer = $Answer
            $script:Convert = {
                $kfx = Add-Output 'The Long Road - Ann Smith.kfx'
                $null = Add-Output 'The Long Road - Ann Smith.epub'
                @{ OutputPath = $kfx }
            }
            Invoke-EbookPipeline -SendToKindle -EmailToKindle
            $script:Sends.Count | Should -Be 2
            Get-Summary | Should -Match 'USB: FAILED  \|  Email: FAILED'
            @(Get-Warnings).Count | Should -Be 2
        }

        It 'puts no answer of the send into its own output' {
            @(Invoke-EbookPipeline -SendToKindle) | Should -Not -Contain $true
        }
    }
}

Describe 'Invoke-EbookPipeline with the real Send-ToKindle (EB-481)' {
    InModuleScope EbookAutomation {
        It 'reports USB: <Expected> when <Case>' -TestCases @(
            @{ Case = 'no Kindle is connected'; Expected = 'FAILED'; Exit = 2; Answer = '{"success": false, "error": "no_device"}' }
            @{ Case = 'the book was sent'; Expected = 'OK'; Exit = 0; Answer = '{"success": true, "title": "T", "format": "KFX", "device": "Test Kindle"}' }
        ) {
            param($Case, $Expected, $Exit, $Answer)
            $root = Join-Path $TestDrive ("r{0}" -f (Get-Random))
            $dir = @{}
            foreach ($d in 'inbox', 'archive', 'txt', 'kindle', 'audio', 'processing', 'logs', 'calibre') {
                $dir[$d] = (New-Item (Join-Path $root $d) -ItemType Directory -Force).FullName
            }
            foreach ($exe in 'ebook-convert.exe', 'calibredb.exe', 'calibre-debug.exe') { Set-Content (Join-Path $dir.calibre $exe) 'stub' }
            $script:Kfx = Join-Path $dir.kindle 'The Long Road - Ann Smith.kfx'
            $script:Device = @{ Exit = $Exit; Answer = $Answer }
            $script:Added = $null
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Cfg = [pscustomobject]@{
                paths = [pscustomobject]@{
                    inbox = $dir.inbox; archive = $dir.archive; balabolka_txt = $dir.txt; kindle = $dir.kindle; audiobooks = $dir.audio
                    processing = $dir.processing; logs = $dir.logs; tesseract = $null; python = 'ebook-test-no-python'
                    calibre = (Join-Path $dir.calibre 'ebook-convert.exe')
                }
                tts = [pscustomobject]@{ enabled = $false; input_formats = @('pdf') }
                kindle = [pscustomobject]@{ enabled = $true; input_formats = @('pdf') }
                mp3 = [pscustomobject]@{ enabled = $false }
                kindle_delivery = [pscustomobject]@{ enabled = $true; auto_send = $false; calibre_library = $dir.calibre; delete_from_library_after_send = $true }
                archive_originals = $true
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $script:Logs.Add($Message) }
            Mock Send-EbookNotification { }
            Mock Test-EbookFile { [pscustomobject]@{ Valid = $true; Retry = $false; Reason = $null } }
            Mock Test-AlreadyProcessed { $false }
            Mock Add-ProcessedFile { }
            Mock Get-Process { }
            Mock Convert-ToKindle {
                Set-Content -LiteralPath $script:Kfx -Value 'book'
                @{ Success = $true; OutputPath = $script:Kfx; QualityScore = 90; QualityStatus = 'CLEAN'; Route = 'text'; RouteReason = 'text_layer' }
            }
            Mock Start-Process {
                $answer = ''; $exit = 0
                if ("$ArgumentList" -match '^add "([^"]+)"') { $script:Added = $Matches[1]; $answer = 'Added book ids: 1' }
                elseif ($FilePath -like '*calibre-debug.exe') { $answer = $script:Device.Answer; $exit = $script:Device.Exit }
                if ($RedirectStandardOutput) { [IO.File]::WriteAllText($RedirectStandardOutput, $answer) }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = $exit; Id = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            Set-Content -LiteralPath (Join-Path $dir.inbox 'smith_road.pdf') -Value 'stub'
            Invoke-EbookPipeline -SendToKindle
            $script:Added | Should -Be $script:Kfx
            @($script:Logs | Where-Object { $_ -match 'smith_road\.pdf  \|' })[-1] | Should -Match "USB: $Expected"
        }
    }
}
