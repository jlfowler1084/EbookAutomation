#Requires -Modules Pester
# EB-481: Send-ToKindle logged an error and returned nothing when no Kindle was connected, so Invoke-EbookPipeline took
# every USB send that did not throw for a success. It now returns $true only for a book that was sent.
# No device and no Calibre here: Start-Process is mocked by a library that behaves as calibredb does (a book it already
# holds is not added again, and no ID is printed for it).

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Send-ToKindle by USB' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:SavedTempDir = $script:TempDir
            $script:Bin = Join-Path $TestDrive 'calibre'
            New-Item $script:Bin -ItemType Directory -Force | Out-Null
            foreach ($exe in 'ebook-convert.exe', 'calibredb.exe', 'calibre-debug.exe') {
                Set-Content -LiteralPath (Join-Path $script:Bin $exe) -Value 'stub'
            }
        }
        AfterAll { $script:TempDir = $script:SavedTempDir }

        BeforeEach {
            $script:Base = Join-Path $TestDrive ('usb{0}' -f (Get-Random))
            $script:TempDir = Join-Path $script:Base 'temp'
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:Library = [ordered]@{}   # book ID -> file
            $script:NextId = 1
            $script:Sent = [System.Collections.Generic.List[string]]::new()
            $script:Started = [System.Collections.Generic.List[string]]::new()
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Device = @{ Exit = 0; Answer = '{"success": true, "title": "T", "format": "KFX", "device": "Test Kindle"}' }
            $script:NoDevice = @{ Exit = 2; Answer = '{"success": false, "error": "no_device"}' }
            $script:Cfg = [pscustomobject]@{
                paths           = [pscustomobject]@{ calibre = (Join-Path $script:Bin 'ebook-convert.exe'); python = 'ebook-test-no-python'; logs = $TestDrive }
                kindle_delivery = [pscustomobject]@{ enabled = $true; calibre_library = $TestDrive; delete_from_library_after_send = $true }
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Send-EbookNotification { }
            Mock Get-Process { }
            Mock Start-Process {
                $argText = "$ArgumentList"
                $script:Started.Add("$(Split-Path $FilePath -Leaf) $argText")
                $exit = 0; $answer = ''
                if ($FilePath -like '*calibredb.exe' -and $argText -match '^add "([^"]+)"') {
                    $file = $Matches[1]
                    if ($file -in @($script:Library.Values)) { $answer = " $file" }
                    else { $id = $script:NextId++; $script:Library["$id"] = $file; $answer = "Added book ids: $id" }
                }
                elseif ($FilePath -like '*calibredb.exe' -and $argText -match '^remove (\d+)') { $script:Library.Remove($Matches[1]) }
                elseif ($FilePath -like '*calibre-debug.exe') {
                    $null = $argText -match '--book-id (\d+)'
                    $id = $Matches[1]
                    $exit = $script:Device.Exit; $answer = $script:Device.Answer
                    if ($exit -eq 0) {
                        $script:Sent.Add($script:Library[$id])
                        if ($argText -match '--delete-after') { $script:Library.Remove($id) }
                    }
                }
                if ($RedirectStandardOutput) { [IO.File]::WriteAllText($RedirectStandardOutput, $answer) }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = $exit; Id = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            function New-Book([string]$Name) {
                $path = Join-Path $script:Base $Name
                Set-Content -LiteralPath $path -Value $Name
                $path
            }
        }

        It 'returns $true, and nothing else, for a book that was sent' {
            $book = New-Book 'The Long Road - Ann Smith.kfx'
            $answer = @(Send-ToKindle -InputFile $book)
            $answer.Count | Should -Be 1
            $answer[0] | Should -BeExactly $true
            $script:Sent | Should -Be @($book)
        }

        It 'answers for each book it is given' {
            $books = (New-Book 'One.kfx'), (Join-Path $script:Base 'Not there.kfx'), (New-Book 'Three.kfx')
            @($books | Send-ToKindle) | Should -Be @($true, $false, $true)
        }

        It 'returns $false when no Kindle is connected' {
            $script:Device = $script:NoDevice
            $answer = @(Send-ToKindle -InputFile (New-Book 'The Long Road - Ann Smith.kfx'))
            $answer.Count | Should -Be 1
            $answer[0] | Should -BeExactly $false
            @($script:Logs | Where-Object { $_ -like '*[[]ERROR]*No Kindle device detected*' }).Count | Should -Be 1
        }

        It 'can send the book at the next try, after one without a Kindle (delete_from_library_after_send <Delete>)' -TestCases @(
            @{ Delete = $true }, @{ Delete = $false }
        ) {
            param($Delete)
            $script:Cfg.kindle_delivery.delete_from_library_after_send = $Delete
            $book = New-Book 'The Long Road - Ann Smith.kfx'
            $connected = $script:Device
            $script:Device = $script:NoDevice
            Send-ToKindle -InputFile $book | Should -BeExactly $false
            $script:Library.Count | Should -Be 0
            $script:Device = $connected
            Send-ToKindle -InputFile $book | Should -BeExactly $true
        }

        It 'returns $false when the transfer fails, and takes the book out of the library' {
            $script:Device = @{ Exit = 5; Answer = '{"success": false, "error": "x"}' }
            Send-ToKindle -InputFile (New-Book 'The Long Road - Ann Smith.kfx') | Should -BeExactly $false
            $script:Library.Count | Should -Be 0
        }

        It 'returns $false, and logs no success, when the helper ends without saying the book was sent (<Case>)' -TestCases @(
            @{ Case = 'nothing said'; Answer = '' }
            @{ Case = 'not JSON'; Answer = '{broken' }
            @{ Case = 'it says no'; Answer = '{"success": false, "error": "x"}' }
        ) {
            param($Case, $Answer)
            $script:Device = @{ Exit = 0; Answer = $Answer }
            Send-ToKindle -InputFile (New-Book 'The Long Road - Ann Smith.kfx') | Should -BeExactly $false
            @($script:Logs | Where-Object { $_ -like '*[[]SUCCESS]*' }).Count | Should -Be 0
            @($script:Logs | Where-Object { $_ -like '*[[]WARN]*' }).Count | Should -Be 1
        }

        It 'returns $false when Calibre gives the book no ID' {
            $book = New-Book 'The Long Road - Ann Smith.kfx'
            $script:Library['7'] = $book
            Send-ToKindle -InputFile $book | Should -BeExactly $false
            $script:Sent.Count | Should -Be 0
        }

        # 'return' in a begin block ends that block, not the function: these checks logged an error and the send went on.
        It 'starts nothing and returns $false when <Case>' -TestCases @(
            @{ Case = 'Calibre is open' }, @{ Case = 'delivery is disabled' }, @{ Case = 'the settings have no delivery section' }
            @{ Case = 'the Calibre library is missing' }, @{ Case = 'calibredb is missing' }
        ) {
            param($Case)
            switch ($Case) {
                'Calibre is open' { Mock Get-Process { [pscustomobject]@{ Name = 'calibre' } } }
                'delivery is disabled' { $script:Cfg.kindle_delivery.enabled = $false }
                'the settings have no delivery section' { $script:Cfg.kindle_delivery = $null }
                'the Calibre library is missing' { $script:Cfg.kindle_delivery.calibre_library = Join-Path $TestDrive 'no such library' }
                'calibredb is missing' { $script:Cfg.paths.calibre = Join-Path $TestDrive 'elsewhere\ebook-convert.exe' }
            }
            Send-ToKindle -InputFile (New-Book 'The Long Road - Ann Smith.kfx') | Should -BeExactly $false
            $script:Started.Count | Should -Be 0
        }

        It 'starts nothing and returns $false under -WhatIf' {
            Send-ToKindle -InputFile (New-Book 'The Long Road - Ann Smith.kfx') -WhatIf | Should -BeExactly $false
            $script:Started.Count | Should -Be 0
        }

        It 'sends a file whose name holds square brackets' {
            $book = New-Book 'The Long Road [2nd edition] - Ann Smith.kfx'
            Send-ToKindle -InputFile $book | Should -BeExactly $true
            $script:Sent | Should -Be @($book)
        }
    }
}
