#Requires -Modules Pester
# EB-475: the mail's subject and the attachment's name came from the file name alone, read as "Author - Title".
# Convert-ToKindle names its files "Title - Author", so every converted book was mailed with the two swapped. The
# book's own details now come first; the file name is read only when the file does not name its title.
# Nothing is mailed here: Start-Process is mocked, and the server and the Python named below do not exist.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Send-ToKindle -Email' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:SavedTempDir = $script:TempDir
            $script:Bin = Join-Path $TestDrive 'calibre'
            New-Item $script:Bin -ItemType Directory -Force | Out-Null
            foreach ($exe in 'ebook-convert.exe', 'calibredb.exe', 'calibre-debug.exe') {
                Set-Content -LiteralPath (Join-Path $script:Bin $exe) -Value 'stub'
            }
            $env:EBOOK_TEST_MAIL_WORD = 'not-a-password'
        }
        AfterAll {
            $script:TempDir = $script:SavedTempDir
            Remove-Item Env:EBOOK_TEST_MAIL_WORD -ErrorAction SilentlyContinue
        }

        BeforeEach {
            $script:Base = Join-Path $TestDrive ('run{0}' -f (Get-Random))
            $script:TempDir = Join-Path $script:Base 'temp'
            $script:OutDir = Join-Path $script:Base 'kindle'
            New-Item $script:TempDir, $script:OutDir -ItemType Directory -Force | Out-Null
            $script:Own = @{}       # file name -> the details the file holds; a file not named here cannot be read
            $script:Mail = $null    # the arguments of email_to_kindle.py
            $script:Lookup = $null  # the arguments of pattern_db.py get-metadata
            $script:Made = $null    # the arguments of ebook-convert
            $script:MailEnd = @{ Exit = 0; Answer = '{"success": true, "file": "x.epub", "size_mb": 0.1, "method": "direct"}' }
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Cfg = [pscustomobject]@{
                paths           = [pscustomobject]@{ calibre = (Join-Path $script:Bin 'ebook-convert.exe'); python = 'ebook-test-no-python'; ghostscript = $null; logs = $TestDrive }
                kindle_delivery = [pscustomobject]@{
                    enabled = $true; calibre_library = $TestDrive; delete_from_library_after_send = $false
                    email   = [pscustomobject]@{
                        kindle_address = 'nobody@example.invalid'; smtp_server = 'mail.example.invalid'; smtp_port = 1
                        smtp_user = 'nobody'; smtp_app_password_env = 'EBOOK_TEST_MAIL_WORD'; convert_subject = $false; max_email_size_mb = 25
                    }
                }
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Send-EbookNotification { }
            Mock Get-Process { }
            Mock Export-EbookOpf {
                # It gets a copy under a neutral name; the copy's text says which book it is.
                $held = $script:Own[(Get-Content -LiteralPath $Path -Raw).Trim()]
                if (-not $held) { return }
                $esc = { param($s) [Security.SecurityElement]::Escape($s) }
                $xml = '<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                if ($held.Title) { $xml += "<dc:title>$(& $esc $held.Title)</dc:title>" }
                foreach ($a in $held.Authors) { $xml += "<dc:creator role=`"aut`">$(& $esc $a)</dc:creator>" }
                [IO.File]::WriteAllText($OpfPath, "$xml</metadata></package>")
            }
            Mock Start-Process {
                $argText = "$ArgumentList"
                $exit = 0
                if ($argText -match 'email_to_kindle\.py') {
                    $script:Mail = $argText
                    $exit = $script:MailEnd.Exit
                    [IO.File]::WriteAllText($RedirectStandardOutput, $script:MailEnd.Answer)
                }
                elseif ($argText -match 'pattern_db\.py" get-metadata') { $script:Lookup = $argText }
                elseif ($FilePath -like '*ebook-convert.exe') {
                    $script:Made = $argText
                    $null = $argText -match '^"[^"]+" "([^"]+)"'
                    $target = $Matches[1]
                    [IO.File]::WriteAllText($target, [IO.Path]::GetFileName($target))
                    # The new book holds what it is told, or else what the source held (Calibre's own rule).
                    $title = if ($argText -match '--title "([^"]*)"') { $Matches[1] } else { 'Unknown' }
                    $names = if ($argText -match '--authors "([^"]*)"') { $Matches[1] } else { 'Unknown' }
                    $script:Own[[IO.Path]::GetFileName($target)] = @{ Title = $title; Authors = @($names) }
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = $exit; Id = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            function New-Book([string]$Name) {
                $path = Join-Path $script:OutDir $Name
                Set-Content -LiteralPath $path -Value $Name
                $path
            }
            function Get-MailTitle { if ($script:Mail -match '--book-title "([^"]*)"') { $Matches[1] } }
        }

        It 'mails a converted book under its own title and author' {
            $book = New-Book 'The Long Road - Ann Smith.epub'
            $script:Own['The Long Road - Ann Smith.epub'] = @{ Title = 'The Long Road'; Authors = @('Ann Smith') }
            Send-ToKindle -InputFile $book -Email
            Get-MailTitle | Should -Be 'The Long Road - Ann Smith'
            $script:Lookup | Should -Match '--title "The Long Road" --author "Ann Smith"'
        }

        It 'keeps what the file name had to leave out: a colon, two authors, letters outside ASCII' {
            $book = New-Book 'Water Wells and Rivers - Zoe Muller.epub'
            $script:Own['Water Wells and Rivers - Zoe Muller.epub'] = @{ Title = 'Water: Wells & Rivers'; Authors = @('Zoë Müller', 'Ann Smith') }
            Send-ToKindle -InputFile $book -Email
            Get-MailTitle | Should -Be 'Water: Wells & Rivers - Zoë Müller & Ann Smith'
        }

        It 'does not let a quotation mark in the title end the argument' {
            $book = New-Book 'The Good Book.epub'
            $script:Own['The Good Book.epub'] = @{ Title = 'The "Good" Book'; Authors = @('Ann Smith') }
            Send-ToKindle -InputFile $book -Email
            Get-MailTitle | Should -Be "The 'Good' Book - Ann Smith"
            $script:Mail | Should -Match '--password-env-var "EBOOK_TEST_MAIL_WORD"'
        }

        It 'reads a <Name> file name as before when the file does not say (<Why>)' -TestCases @(
            @{ Name = 'libgen'; Why = 'cannot be read'; Own = $null }
            @{ Name = 'libgen'; Why = 'title Unknown'; Own = @{ Title = 'Unknown'; Authors = @('Unknown') } }
            @{ Name = 'libgen'; Why = 'no title'; Own = @{ Title = ''; Authors = @('Ann Smith') } }
        ) {
            param($Name, $Why, $Own)
            $file = 'Ann Smith - The Long Road (1999, Some Press) - libgen.li.epub'
            $book = New-Book $file
            if ($Own) { $script:Own[$file] = $Own }
            Send-ToKindle -InputFile $book -Email
            Get-MailTitle | Should -Be 'The Long Road - Ann Smith'
        }

        It 'mails the title alone when the file names no author' {
            $book = New-Book 'The Long Road.epub'
            $script:Own['The Long Road.epub'] = @{ Title = 'The Long Road'; Authors = @('Unknown') }
            Send-ToKindle -InputFile $book -Email
            Get-MailTitle | Should -Be 'The Long Road'
        }

        It 'still reads the file name of a PDF, whose own details are often junk' {
            $file = 'Ann Smith - The Long Road (1999, Some Press) - libgen.li.pdf'
            $book = New-Book $file
            $script:Own[$file] = @{ Title = 'scan0001.tif'; Authors = @('Administrator') }
            Send-ToKindle -InputFile $book -Email -EmailFormat PDF
            Get-MailTitle | Should -Be 'The Long Road - Ann Smith'
        }

        It 'gives an EPUB made from <From> the details of the KFX' -TestCases @(
            @{ From = 'the kept HTML of a KFX'; Html = $true }, @{ From = 'a KFX alone'; Html = $false }
        ) {
            param($From, $Html)
            $book = New-Book 'The Long Road - Ann Smith.kfx'
            $script:Own['The Long Road - Ann Smith.kfx'] = @{ Title = 'The Long Road'; Authors = @('Ann Smith') }
            if ($Html) {
                $kept = Join-Path $script:OutDir '.intermediates'
                New-Item $kept -ItemType Directory | Out-Null
                Set-Content -LiteralPath (Join-Path $kept 'The Long Road - Ann Smith_kindle.html') -Value '<html></html>'
            }
            Send-ToKindle -InputFile $book -Email
            $script:Made | Should -Match '--title "The Long Road" --authors "Ann Smith"'
            Get-MailTitle | Should -Be 'The Long Road - Ann Smith'
        }

        It 'returns $true, and nothing else, for a book that was mailed (EB-481)' {
            $answer = @(Send-ToKindle -InputFile (New-Book 'The Long Road.epub') -Email)
            $answer.Count | Should -Be 1
            $answer[0] | Should -BeExactly $true
        }

        It 'still throws when the mail script fails' {
            $script:MailEnd = @{ Exit = 3; Answer = '{"success": false, "error": "recipient_rejected"}' }
            { Send-ToKindle -InputFile (New-Book 'The Long Road.epub') -Email } | Should -Throw 'Email delivery failed*'
        }

        It 'returns $false, with a warning, when the mail script does not say the mail was sent (<Case>)' -TestCases @(
            @{ Case = 'nothing said'; Answer = '' }, @{ Case = 'not JSON'; Answer = '{broken' }, @{ Case = 'it says no'; Answer = '{"success": false}' }
        ) {
            param($Case, $Answer)
            $script:MailEnd = @{ Exit = 0; Answer = $Answer }
            Send-ToKindle -InputFile (New-Book 'The Long Road.epub') -Email | Should -BeExactly $false
            @($script:Logs | Where-Object { $_ -like '*[[]WARN]*' }).Count | Should -Be 1
        }

        # A mail needs neither the device nor the Calibre library. It always went out with Calibre open, but the log asked
        # for Calibre to be closed.
        It 'mails with no error when <Case>' -TestCases @(@{ Case = 'Calibre is open' }, @{ Case = 'the Calibre library is missing' }) {
            param($Case)
            if ($Case -eq 'Calibre is open') { Mock Get-Process { [pscustomobject]@{ Name = 'calibre' } } }
            else { $script:Cfg.kindle_delivery.calibre_library = Join-Path $TestDrive 'no such library' }
            Send-ToKindle -InputFile (New-Book 'The Long Road.epub') -Email | Should -BeExactly $true
            $script:Mail | Should -Not -BeNullOrEmpty
            @($script:Logs | Where-Object { $_ -like '*[[]ERROR]*' }).Count | Should -Be 0
        }

        It 'starts nothing and returns $false when <Case>' -TestCases @(
            @{ Case = 'delivery is disabled' }, @{ Case = 'no address is set' }, @{ Case = 'the password is not set' }
        ) {
            param($Case)
            switch ($Case) {
                'delivery is disabled' { $script:Cfg.kindle_delivery.enabled = $false }
                'no address is set' { $script:Cfg.kindle_delivery.email.kindle_address = '' }
                'the password is not set' { $script:Cfg.kindle_delivery.email.smtp_app_password_env = 'EBOOK_TEST_NO_SUCH_WORD' }
            }
            Send-ToKindle -InputFile (New-Book 'The Long Road.epub') -Email | Should -BeExactly $false
            Should -Invoke Start-Process -Times 0 -Exactly
        }

        It 'returns $false for a kind of file that cannot be mailed' {
            Send-ToKindle -InputFile (New-Book 'The Long Road.azw3') -Email | Should -BeExactly $false
            $script:Mail | Should -BeNullOrEmpty
        }

        It 'leaves nothing behind in the temp folder' {
            $book = New-Book 'The Long Road - Ann Smith.epub'
            $script:Own['The Long Road - Ann Smith.epub'] = @{ Title = 'The Long Road'; Authors = @('Ann Smith') }
            Send-ToKindle -InputFile $book -Email
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }
    }
}

Describe 'Get-EbookOwnDetails with the installed Calibre' {
    BeforeDiscovery { $noCalibre = -not (Test-Path -LiteralPath 'C:\Program Files\Calibre2\ebook-meta.exe') }

    InModuleScope EbookAutomation -Parameters @{ NoCalibre = $noCalibre } {
        param($NoCalibre)
        BeforeAll {
            $script:SavedTempDir = $script:TempDir
            $script:TempDir = Join-Path $TestDrive 'temp'
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:Convert = 'C:\Program Files\Calibre2\ebook-convert.exe'
        }
        AfterAll { $script:TempDir = $script:SavedTempDir }
        BeforeEach {
            Mock Get-EbookConfig { [pscustomobject]@{ paths = [pscustomobject]@{ calibre = $script:Convert; logs = $TestDrive } } }
            Mock Write-EbookLog { }
        }

        It 'reads them letter for letter, and leaves no file behind' -Skip:$NoCalibre {
            $page = Join-Path $TestDrive 'page.html'
            Set-Content -LiteralPath $page -Value '<html><body><p>Words.</p></body></html>'
            $book = Join-Path $TestDrive 'Water Wells - Zoe Muller.epub'
            & $script:Convert $page $book --title 'Water: Wells & Rivers' --authors 'Zoë Müller & Ann Smith' *> $null
            $own = Get-EbookOwnDetails -Path $book
            $own.Title | Should -Be 'Water: Wells & Rivers'
            $own.Authors | Should -Be 'Zoë Müller & Ann Smith'
            @(Get-ChildItem $script:TempDir).Name | Should -BeNullOrEmpty
        }

        It 'gives nothing for a file that holds no details: Calibre would take them from the file name' -Skip:$NoCalibre {
            $book = Join-Path $TestDrive 'Ann Smith - The Long Road.epub'
            Set-Content -LiteralPath $book -Value 'not a book'
            Get-EbookOwnDetails -Path $book | Should -BeNullOrEmpty
        }
    }
}

# EB-496: tools/book_own_cover.py reads a book's own details by the same rule. tests/test_book_own_cover.py reads
# the same OPF files, and expected.json says what each of the two gives.
Describe 'Get-EbookOwnDetails on the OPF files it shares with Python (EB-496)' {
    BeforeDiscovery {
        $expected = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'fixtures\own_details\expected.json') -Raw -Encoding utf8 |
            ConvertFrom-Json
        $cases = @($expected.PSObject.Properties | ForEach-Object { @{ Name = $_.Name; Want = $_.Value.powershell } })
    }

    InModuleScope EbookAutomation -Parameters @{ Cases = $cases } {
        param($Cases)
        BeforeAll {
            $script:SavedTempDir = $script:TempDir
            $script:TempDir = Join-Path $TestDrive 'temp'
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:Fixtures = Join-Path $PSScriptRoot 'fixtures\own_details'
        }
        AfterAll { $script:TempDir = $script:SavedTempDir }

        It 'gives what expected.json says for <Name>' -TestCases $Cases {
            param($Name, $Want)
            $script:Fixture = Join-Path $script:Fixtures $Name
            Mock Write-EbookLog { }
            Mock Export-EbookOpf {
                # Calibre makes a title from the file name, with "_" read as a space.
                $stem = [IO.Path]::GetFileNameWithoutExtension($Path) -replace '_', ' '
                $xml = [IO.File]::ReadAllText($script:Fixture).Replace('COPY-NAME-HERE', $stem)
                [IO.File]::WriteAllText($OpfPath, $xml)
            }
            $book = Join-Path $TestDrive 'book.kfx'
            Set-Content -LiteralPath $book -Value 'invented'

            $own = Get-EbookOwnDetails -Path $book

            Should -Invoke Export-EbookOpf -Times 1 -Exactly
            Should -Invoke Write-EbookLog -Times 0 -Exactly
            if ($null -eq $Want) {
                $own | Should -BeNullOrEmpty
            } else {
                $own.Title | Should -BeExactly $Want.title
                $own.Authors | Should -BeExactly $Want.authors
            }
        }
    }
}
