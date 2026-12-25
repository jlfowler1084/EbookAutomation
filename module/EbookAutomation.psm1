# =============================================================================
#  EbookAutomation.psm1  v1.1.0
#  Automated PDF/EPUB -> TTS text + Kindle conversion pipeline
#
#  CHANGE LOG (v1.1.0 -- 2026-03-17):
#    - Module moved from scripts\ to module\ subfolder
#    - Convert-ToTTS / Convert-ToKindle: -OutputDir is now optional (defaults
#      from settings.json paths.balabolka_txt / paths.kindle)
#    - Invoke-EbookPipeline: TTS output routes to balabolka_txt, not audiobooks
#    - Install-EbookScheduledTask: paths updated for module\ subfolder
#    - Convert-BriefToYouTube: uses paths.episodes (was paths.youtube)
#    - Initialize-EbookAutomation: creates all new folders from settings.json
# =============================================================================

#region -- Module-level setup ------------------------------------------------

$script:ModuleRoot = if ($env:EBOOK_AUTOMATION_ROOT) { $env:EBOOK_AUTOMATION_ROOT } else { $PSScriptRoot | Split-Path }   # project root (one level up from module\)
$script:TempDir    = if ($env:TEMP) { $env:TEMP } else { [System.IO.Path]::GetTempPath().TrimEnd([System.IO.Path]::DirectorySeparatorChar) }
$script:Config     = $null

function Get-EbookConfig {
    <#
    .SYNOPSIS
        Load (and cache) settings.json from the project config folder.
    .DESCRIPTION
        Reads config\settings.json from the project root, parses it, and caches
        the result in a module-scoped variable for the session.  Subsequent calls
        return the cached object without re-reading disk.  Re-import the module
        (-Force) to clear the cache.
    .EXAMPLE
        PS> $cfg = Get-EbookConfig
        PS> $cfg.paths.inbox
        inbox
    #>
    if ($script:Config) { return $script:Config }

    $configPath = Join-Path $script:ModuleRoot 'config' 'settings.json'
    if (-not (Test-Path $configPath)) {
        throw "settings.json not found at: $configPath"
    }
    $script:Config = Get-Content $configPath -Raw | ConvertFrom-Json
    return $script:Config
}

function Resolve-ProjectPath {
    param([string]$RelativeOrAbsolute)
    if ([System.IO.Path]::IsPathRooted($RelativeOrAbsolute)) {
        return $RelativeOrAbsolute
    }
    return Join-Path $script:ModuleRoot $RelativeOrAbsolute
}

function Get-EbookTempPath {
    <#
    .SYNOPSIS
        Return a path in the temp folder that belongs to this one call (EB-477).
    .DESCRIPTION
        A name taken from the clock, or one fixed name, is shared by jobs that run at the same time: two conversions
        that started in the same second had one work folder, and one Kindle file came out with the other book's text.
        The result is no longer than the old name with date and time was, so long book names still fit in the path.
        Nothing is created. The caller removes what it writes there.
    #>
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [Parameter(Mandatory)][string]$Prefix,
        [string]$Extension = ''
    )
    return Join-Path $script:TempDir ('{0}_{1}{2}' -f $Prefix, [guid]::NewGuid().ToString('N').Substring(0, 15), $Extension)
}

function Resolve-PopplerBinDir {
    <#
    .SYNOPSIS
        Return the directory that holds pdftoppm (the Poppler bin dir), or $null.
    .DESCRIPTION
        Search order: the configured paths.poppler value (when set), the legacy
        tools\poppler folder, then pdftoppm on PATH (only when pdfinfo sits in the same folder). An empty paths.poppler is the
        supported setting wherever Poppler is on PATH (SCRUM-331): the repo then
        needs no tools\poppler junction pointing outside the tree. A $null result
        lets callers skip the step or leave pdf2image to search PATH itself.
    .PARAMETER ConfiguredPath
        The paths.poppler value from settings.json: a Poppler root or bin dir,
        absolute or project-relative. Empty means "not configured".
    .PARAMETER LegacyRoot
        The legacy in-repo Poppler folder. Defaults to tools\poppler under the
        project root; tests point it elsewhere.
    #>
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [string]$ConfiguredPath,
        [string]$LegacyRoot = (Join-Path $script:ModuleRoot 'tools' 'poppler')
    )
    # Assign the filter to a variable first: an inline (if ...) as a -Filter
    # argument is unreliable on Linux PS7.
    $exeName = if ($IsLinux -or $IsMacOS) { 'pdftoppm' } else { 'pdftoppm.exe' }
    $roots = @()
    if ($ConfiguredPath) { $roots += Resolve-ProjectPath $ConfiguredPath }
    if ($LegacyRoot) { $roots += $LegacyRoot }
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
        $hit = Get-ChildItem -LiteralPath $root -Recurse -File -Filter $exeName -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($hit) { return $hit.DirectoryName }
    }
    $onPath = Get-Command -Name 'pdftoppm' -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($onPath) {
        # pdf2image needs pdfinfo next to pdftoppm when handed a poppler_path.
        # A lone pdftoppm (e.g. a partial install earlier on PATH) must not pin
        # that folder: return $null so pdf2image searches PATH itself (SCRUM-332).
        $pathDir = [System.IO.Path]::GetDirectoryName($onPath.Source)
        $infoName = if ($IsLinux -or $IsMacOS) { 'pdfinfo' } else { 'pdfinfo.exe' }
        if (Test-Path -LiteralPath (Join-Path $pathDir $infoName) -PathType Leaf) { return $pathDir }
    }
    return $null
}

function Get-EbookMetadataFromFilename {
    <#
    .SYNOPSIS
        Extract title and author from common ebook filename patterns.
    .DESCRIPTION
        Parses filenames from Anna's Archive, libgen, and common naming conventions:
          "Author - Title (Year, Publisher) - libgen.li.pdf"
          "Title -- Author -- Publisher -- Year -- ISBN -- hash -- Anna's Archive.pdf"
          "Author_-_Title_Year_Publisher_-_libgenli.pdf"
        Returns a hashtable with Title, Authors, Publisher, Year, and ISBN keys
        (any may be empty strings if not detected).
    .PARAMETER FileName
        The filename (or full path) of the ebook to parse. The extension is
        stripped automatically before pattern matching.
    .EXAMPLE
        PS> Get-EbookMetadataFromFilename "Andrew Scott Cooper - The Oil Kings (2011, Simon & Schuster) - libgen.li.pdf"

        Name      Value
        ----      -----
        Title     The Oil Kings
        Authors   Andrew Scott Cooper
        Publisher Simon & Schuster
        Year      2011
        ISBN
    .EXAMPLE
        PS> Get-EbookMetadataFromFilename "My Book Title -- John Doe -- Publisher -- 2020 -- Anna's Archive.epub"
    #>
    param([string]$FileName)

    $stem = [System.IO.Path]::GetFileNameWithoutExtension($FileName)
    $title   = ''
    $authors = ''

    # Pattern 0: libgen curly-brace format
    # "Title{Author}(Year, Publisher){ID} libgen.li"
    if ($stem -match '^(.+?)\{(.+?)\}\((\d{4}),?\s*([^)]*)\)\{[^}]*\}\s*libgen') {
        $title   = $Matches[1].Trim()
        $authors = $Matches[2].Trim()
        $year    = $Matches[3]
        $publisher = $Matches[4].Trim()
    }
    # Pattern 0b: libgen curly-brace without publisher parens
    # "Title{Author}{ID} libgen.li"
    elseif ($stem -match '^(.+?)\{(.+?)\}\{[^}]*\}\s*libgen') {
        $title   = $Matches[1].Trim()
        $authors = $Matches[2].Trim()
    }
    # Pattern 1: Anna's Archive double-dash format
    # "Title -- Author -- Publisher -- ..."
    elseif ($stem -match '^(.+?)\s+--\s+(.+?)(\s+--\s+|$)') {
        $title   = $Matches[1].Trim()
        $authors = $Matches[2].Trim()
        # Clean up author field: remove trailing publisher/ISBN fragments
        $authors = ($authors -split '\s+--\s+')[0].Trim()
    }
    # Pattern 2: libgen "Author - Title (Year, Publisher)"
    elseif ($stem -match '^(.+?)\s+-\s+(.+?)(?:\s*[\(\[]|$)') {
        $authors = $Matches[1].Trim()
        $title   = $Matches[2].Trim()
    }
    # Pattern 3: underscored libgen "Author_-_Title_Year_Publisher"
    elseif ($stem -match '^(.+?)_-_(.+?)(?:_\d{4}_|_-_|$)') {
        $authors = ($Matches[1] -replace '_', ' ').Trim()
        $title   = ($Matches[2] -replace '_', ' ').Trim()
    }
    # Fallback: use the whole stem as title
    else {
        $title = ($stem -replace '_', ' ').Trim()
    }

    # Clean up common noise
    $title   = $title -replace '\s*-\s*libgen[\.\s]?li\s*$', '' -replace '\s+', ' '
    $authors = $authors -replace '\s*-\s*libgen[\.\s]?li\s*$', '' -replace '\s+', ' '
    # Remove trailing underscores, hashes, ISBN-like strings
    $title   = $title -replace '\s*[0-9a-f]{20,}\s*$', '' -replace '\s+$', ''
    $authors = $authors -replace '\s*[0-9a-f]{20,}\s*$', '' -replace '\s+$', ''
    # Remove "Anna's Archive" suffix
    $title   = $title -replace "\s*Anna'?s?\s*Archive\s*$", ''
    $authors = $authors -replace "\s*Anna'?s?\s*Archive\s*$", ''

    # Extract publisher, year, ISBN, series from filename patterns
    $publisher = ''
    $year = ''
    $isbn = ''
    $series = ''

    # Series prefix (SCRUM-316): leading parenthetical that is NOT a 4-digit
    # year is treated as a series tag. Example:
    #   "(Great Books in Philosophy) Author - Title (1989).pdf" -> series="Great Books in Philosophy"
    # SCRUM-322: also strip the same prefix from $authors so it doesn't appear
    # as part of the author name. The earlier "Author - Title" pattern matched
    # against the full stem and captured the prefix into the authors group.
    if ($stem -match '^\(([^)]+)\)\s+') {
        $leadingParen = $Matches[1].Trim()
        if ($leadingParen -notmatch '^\d{4}$') {
            $series = $leadingParen
            if ($authors) {
                $escapedSeries = [regex]::Escape($leadingParen)
                $authors = $authors -replace "^\($escapedSeries\)\s*", ''
            }
        }
    }

    # Year (SCRUM-316): pick the LAST 4-digit year-in-range, preferring
    # parens-bound matches. The previous regex picked the first match anywhere,
    # which broke when a leading series tag preceded the publication year.
    # @(...) forces array semantics so [-1] selects the last element rather
    # than the last character of a single-match scalar string.
    $parensYears = @([regex]::Matches($stem, '\((1[89]\d{2}|20\d{2})(?:[,\s)]|$)') |
                     ForEach-Object { $_.Groups[1].Value })
    if ($parensYears.Count -gt 0) {
        $year = $parensYears[-1]
    } else {
        $bareYears = @([regex]::Matches($stem, '\b(1[89]\d{2}|20\d{2})\b') |
                       ForEach-Object { $_.Groups[1].Value })
        if ($bareYears.Count -gt 0) {
            $year = $bareYears[-1]
        }
    }

    # ISBN: 10 or 13 digit number (with optional hyphens)
    if ($stem -match '(97[89][\-]?\d[\-]?\d{2}[\-]?\d{4}[\-]?\d[\-]?\d|[\-]?\d{9}[\dXx])') {
        $isbn = $Matches[1] -replace '-', ''
    }

    # Publisher from Anna's Archive format: "Title -- Author -- Publisher -- Year -- ISBN -- hash -- Anna's Archive"
    # The publisher is typically the 3rd segment in the double-dash format
    if ($stem -match '^.+?\s+--\s+.+?\s+--\s+(.+?)(\s+--\s+|$)') {
        $pub = $Matches[1].Trim()
        # Clean up: remove year, ISBN, hash-like strings
        $pub = $pub -replace '\b(1[89]\d{2}|20\d{2})\b', '' -replace '\b\d{10,13}\b', '' -replace '\b[0-9a-f]{20,}\b', ''
        $pub = ($pub -replace '\s+', ' ').Trim(' ,;-')
        if ($pub.Length -gt 2) { $publisher = $pub }
    }

    # --- Title cleanup ---
    if ($title) {
        # Replace underscore-as-colon: "Title_ Subtitle" -> "Title: Subtitle"
        # Only when _ is preceded by a word char and followed by a space + capital letter
        $title = $title -replace '(\w)_\s+([A-Z])', '$1: $2'
        # Replace double underscores used as separator
        $title = $title -replace '__+', ': '
        # Clean up multiple spaces
        $title = ($title -replace '\s{2,}', ' ').Trim()
    }

    # --- Author cleanup ---
    if ($authors) {
        # Strip "by " prefix if present
        $authors = $authors -replace '^by\s+', ''
        # Clean up multiple spaces
        $authors = ($authors -replace '\s{2,}', ' ').Trim()
    }

    return @{
        Title      = $title.Trim()
        Authors    = $authors.Trim()
        Publisher  = $publisher.Trim()
        Year       = $year
        ISBN       = $isbn
        Series     = $series.Trim()
    }
}

#endregion

#region -- Logging -----------------------------------------------------------

function Write-EbookLog {
    <#
    .SYNOPSIS
        Write a timestamped entry to the daily log file and console.
    .DESCRIPTION
        Appends a timestamped, level-tagged line to the daily log file
        (logs\ebook-automation-YYYY-MM-DD.log) and writes the same line
        to the console with colour coding.  All module functions use this
        for consistent logging.
    .PARAMETER Message
        The log message text.
    .PARAMETER Level
        Severity level: INFO (cyan), WARN (yellow), ERROR (red), or
        SUCCESS (green).  Defaults to INFO.
    .EXAMPLE
        PS> Write-EbookLog "Starting conversion..." -Level INFO
    .EXAMPLE
        PS> Write-EbookLog "Calibre not found" -Level ERROR
    #>
    param(
        [Parameter(Mandatory)][AllowEmptyString()][string]$Message,
        [ValidateSet('INFO','WARN','ERROR','SUCCESS')][string]$Level = 'INFO'
    )

    $cfg      = Get-EbookConfig
    $logDir   = Resolve-ProjectPath $cfg.paths.logs
    $logFile  = Join-Path $logDir ("ebook-automation-{0}.log" -f (Get-Date -Format 'yyyy-MM-dd'))
    $entry    = "[{0}] [{1,-7}] {2}" -f (Get-Date -Format 'HH:mm:ss'), $Level, $Message

    if (-not (Test-Path $logDir)) { New-Item $logDir -ItemType Directory | Out-Null }
    Add-Content -Path $logFile -Value $entry -Encoding UTF8

    $colour = switch ($Level) {
        'INFO'    { 'Cyan'    }
        'WARN'    { 'Yellow'  }
        'ERROR'   { 'Red'     }
        'SUCCESS' { 'Green'   }
    }
    Write-Host $entry -ForegroundColor $colour
}

#endregion

#region -- Toast notifications -----------------------------------------------

function Send-EbookNotification {
    param(
        [string]$Title   = 'Ebook Automation',
        [string]$Message = '',
        [ValidateSet('Info','Success','Warning','Error')][string]$Type = 'Info'
    )

    $cfg = Get-EbookConfig
    if (-not $cfg.notifications.enabled -or -not $cfg.notifications.show_toast) { return }

    try {
        $xml =[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]::new()
        $xml.LoadXml(@"
<toast>
  <visual>
    <binding template='ToastGeneric'>
      <text>$Title</text>
      <text>$Message</text>
    </binding>
  </visual>
</toast>
"@)
        $toast = [Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime]::new($xml)
        $notifier = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]::CreateToastNotifier('EbookAutomation')
        $notifier.Show($toast)
    }
    catch {
        # Toast not available in all environments -- silently skip
    }
}

#endregion

#region -- TTS Conversion ----------------------------------------------------

function Convert-ToTTS {
    <#
    .SYNOPSIS
        Convert an ebook (PDF/EPUB/MOBI/AZW/DJVU) to Balabolka TTS text.
    .DESCRIPTION
        Extracts text from the input ebook using extract_tts_text.py.
        PDF: native pypdf extraction. EPUB: native ebooklib extraction.
        MOBI/AZW/DJVU: converted via Calibre, then text extracted.
    .PARAMETER InputFile
        Full path to the source ebook file.
    .PARAMETER OutputDir
        Folder where the .txt file will be saved.
        Defaults to output\balabolka-txt from settings.json.
    .PARAMETER UseClaudeChapters
        When set, runs a two-pass extraction:
          Pass 1 -- normal regex-based chapter detection (fast)
          Pass 2 -- sends extracted text to the configured text LLM through
                   Get-ChapterStructure for AI-assisted chapter detection, writes
                   a hints JSON, and re-runs the Python extractor with --chapter-hints.
        This catches chapters that the regex missed (e.g. headings that were
        merged into body paragraphs during PDF text extraction).
    .PARAMETER UseOCR
        Force Tesseract OCR extraction for scanned/image-only PDFs.
        When not specified, the Python script auto-detects whether OCR is needed.
        Use this switch to force OCR on a PDF that wasn't auto-detected.
    .PARAMETER ForceColumns
        Force PyMuPDF column-aware extraction regardless of auto-detection
        confidence. Useful for known two-column PDFs (commentaries, academic papers).
    .PARAMETER DialogueVoices
        Enable Balabolka voice tags for dialogue in the output TXT, assigning
        different TTS voices to quoted speech.
    .EXAMPLE
        PS> Convert-ToTTS -InputFile "F:\Books\mybook.pdf"
        Converts a PDF to Balabolka TTS text using default output directory.
    .EXAMPLE
        PS> Convert-ToTTS -InputFile "F:\Books\mybook.pdf" -UseClaudeChapters
        Converts with AI-assisted chapter detection for better ALL-CAPS headings.
    .EXAMPLE
        PS> Convert-ToTTS -InputFile "F:\Books\scanned_book.pdf" -UseOCR
        Forces OCR extraction on a scanned PDF.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$InputFile,
        [string]$OutputDir,
        [switch]$UseClaudeChapters,
        [switch]$UseOCR,
        [switch]$ForceColumns,
        [switch]$DialogueVoices
    )

    $cfg       = Get-EbookConfig

    # Default output directory from config if not specified
    if (-not $OutputDir) {
        $OutputDir = Resolve-ProjectPath $cfg.paths.balabolka_txt
    }

    $python    = $cfg.paths.python          # 'python' or full path
    $toolPath  = Join-Path $script:ModuleRoot 'tools' 'extract_tts_text.py'
    $ext       = [System.IO.Path]::GetExtension($InputFile).TrimStart('.').ToLower()

    if ($ext -notin $cfg.tts.input_formats) {
        Write-EbookLog "TTS: skipping unsupported format .$ext  [$InputFile]" -Level WARN
        return $false
    }

    if (-not (Test-Path $toolPath)) {
        Write-EbookLog "TTS converter not found: $toolPath" -Level ERROR
        return $false
    }

    Write-EbookLog "TTS: converting '$([System.IO.Path]::GetFileName($InputFile))'"

    # ── Early metadata capture (database population only) ──────────
    $fileName = [System.IO.Path]::GetFileName($InputFile)
    $metaTempFile = Join-Path (Resolve-ProjectPath 'processing') "ebook_meta_tts_$(Get-Random).json"
    try {
        $toolsDir = Join-Path $script:ModuleRoot 'tools'
        $patternDb  = Join-Path $toolsDir 'pattern_db.py'

        $extractArgs = "`"$patternDb`" extract-metadata --file `"$InputFile`" --output-file `"$metaTempFile`""
        Start-Process -FilePath $python -ArgumentList $extractArgs -PassThru -NoNewWindow -Wait | Out-Null

        $fileMeta = Get-EbookMetadataFromFilename $fileName
        if (($fileMeta.Title -or $fileMeta.Authors) -and (Test-Path $metaTempFile)) {
            $dbMeta = Get-Content $metaTempFile -Raw | ConvertFrom-Json
            $titleHash = $dbMeta.title_hash
            if ($titleHash) {
                $updateArgs = "`"$patternDb`" update-metadata --title-hash `"$titleHash`""
                if ($fileMeta.Title) { $updateArgs += " --title `"$($fileMeta.Title -replace '"', "'")`"" }
                if ($fileMeta.Authors) { $updateArgs += " --authors `"$($fileMeta.Authors -replace '"', "'")`"" }
                if ($fileMeta.Publisher) { $updateArgs += " --publisher `"$($fileMeta.Publisher -replace '"', "'")`"" }
                if ($fileMeta.Year) { $updateArgs += " --year `"$($fileMeta.Year)`"" }
                if ($fileMeta.ISBN) { $updateArgs += " --isbn `"$($fileMeta.ISBN)`"" }
                $updateArgs += " --source-type filename_parser"
                Start-Process -FilePath $python -ArgumentList $updateArgs -NoNewWindow -Wait | Out-Null
            }
        }
        Write-EbookLog "TTS: metadata captured to database"
    }
    catch {
        Write-EbookLog "TTS: metadata capture failed (non-blocking) -- $_" -Level WARN
    }
    finally {
        if (Test-Path $metaTempFile -ErrorAction SilentlyContinue) {
            Remove-Item $metaTempFile -Force -ErrorAction SilentlyContinue
        }
    }

    # All formats now handled natively by extract_tts_text.py
    # PDF: pypdf extraction, EPUB: ebooklib, MOBI/AZW/DJVU: Calibre (called from Python)
    $workFile = $InputFile

    # Reconstruct the output TXT path so we can poll its size (mirrors safe_stem
    # logic in extract_tts_text.py: strip non-word/space/hyphen chars, collapse spaces to _)
    $stem       = [System.IO.Path]::GetFileNameWithoutExtension($workFile)
    $safeStem   = ($stem -replace '[^\w\s\-]', '').Trim() -replace ' ', '_'
    $outputTxt  = Join-Path $OutputDir ($safeStem + $cfg.tts.output_suffix)

    $hintsJson   = $null   # will hold temp hints file path if Claude chapters are used
    $rawTextFile = $null   # will hold temp raw-PDF-text file for TOC extraction

    try {
        $env:PYTHONIOENCODING = 'utf-8'
        $errFile   = Get-EbookTempPath -Prefix 'tts_err' -Extension '.txt'
        $outLog    = Get-EbookTempPath -Prefix 'tts_out' -Extension '.txt'
        $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

        # Build OCR arguments if applicable
        $ocrArgs = ''
        if ($UseOCR) {
            $ocrArgs += ' --ocr'
            Write-EbookLog "TTS: OCR mode forced by -UseOCR switch"
        }

        # Add tesseract path from config if available
        if ($cfg.paths.tesseract) {
            $resolvedTesseract = if (Test-Path $cfg.paths.tesseract) { $cfg.paths.tesseract }
                                 else { Resolve-ProjectPath $cfg.paths.tesseract }
            if (Test-Path $resolvedTesseract) {
                $ocrArgs += " --tesseract-path `"$resolvedTesseract`""
            }
        }

        # Poppler bin dir via the shared resolver (SCRUM-332); nothing is passed
        # when it returns $null, so pdf2image searches PATH itself.
        $popplerBinDir = Resolve-PopplerBinDir -ConfiguredPath $cfg.paths.poppler
        if ($popplerBinDir) {
            $ocrArgs += " --poppler-path `"$popplerBinDir`""
        }

        # Pass Calibre path for formats that need it (MOBI, AZW, DJVU)
        $calibrePath = Resolve-ProjectPath $cfg.paths.calibre
        if (Test-Path $calibrePath) {
            $ocrArgs += " --calibre-path `"$calibrePath`""
        }

        if ($ForceColumns -and $ext -eq 'pdf') {
            $ocrArgs += " --force-columns"
            Write-EbookLog "TTS: column-aware extraction forced by -ForceColumns switch"
        }

        if ($DialogueVoices) {
            $ocrArgs += " --dialogue-voices"
            Write-EbookLog "TTS: dialogue voice tags ENABLED"
        }

        # Pass 1: normal regex-based extraction
        $proc = Start-Process -FilePath $python `
                              -ArgumentList "$toolPath --input `"$workFile`" --output-dir `"$OutputDir`"$ocrArgs" `
                              -PassThru -NoNewWindow `
                              -RedirectStandardOutput $outLog `
                              -RedirectStandardError $errFile

        while (-not $proc.HasExited) {
            Start-Sleep -Seconds 3
            Write-EbookLog "TTS: extracting text... ($([math]::Round($stopwatch.Elapsed.TotalSeconds, 0))s elapsed)"
        }
        $proc.WaitForExit()   # ensures ExitCode is populated (PS 5.1 quirk)

        $elapsed = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)

        if ($proc.ExitCode -ne 0 -and $null -ne $proc.ExitCode) {
            Write-EbookLog "TTS: Python exited with code $($proc.ExitCode) after ${elapsed}s" -Level ERROR
            if (Test-Path $errFile) {
                $errText = Get-Content $errFile -Tail 5 -ErrorAction SilentlyContinue
                foreach ($line in $errText) {
                    if ($line.Trim()) { Write-EbookLog "TTS:   $line" -Level ERROR }
                }
            }
            return $false
        }

        $sizeMB = if (Test-Path $outputTxt) { [math]::Round((Get-Item $outputTxt).Length / 1MB, 2) } else { '?' }
        Write-EbookLog "TTS: pass 1 done -> $outputTxt ($sizeMB MB, ${elapsed}s)" -Level SUCCESS

        # Pass 2: Claude-assisted chapter detection (optional)
        if ($UseClaudeChapters -and (Test-Path $outputTxt)) {
                $sw2 = [System.Diagnostics.Stopwatch]::StartNew()

                # Check if bookmarks already handled chapters in Pass 1
                $bookmarksUsed = $false
                if (Test-Path $outLog) {
                    $pass1Log = Get-Content $outLog -Raw -ErrorAction SilentlyContinue
                    if ($pass1Log -match 'Placed (\d+) bookmarks as chapter headings') {
                        $bookmarksUsed = $true
                        Write-EbookLog "TTS: PDF bookmarks placed $($Matches[1]) chapter headings in pass 1 -- skipping Claude detection"
                    }
                }

                if (-not $bookmarksUsed) {
                    Write-EbookLog 'TTS: pass 2 -- sending text to the configured LLM for chapter detection...'

                    # Extract raw text from first 30 pages of original PDF (includes TOC)
                    $rawTextFile = Join-Path $script:TempDir ('raw_toc_{0}.txt' -f [System.IO.Path]::GetRandomFileName())
                    $extractCmd = @"
from pypdf import PdfReader
r = PdfReader(r'$workFile')
pages = min(30, len(r.pages))
text = '\n'.join(p.extract_text() or '' for p in r.pages[:pages])
with open(r'$rawTextFile', 'w', encoding='utf-8') as f:
    f.write(text)
"@
                    & $python -c $extractCmd 2>$null

                    if (Test-Path $rawTextFile) {
                        $rawText = Get-Content $rawTextFile -Raw -Encoding UTF8
                        Remove-Item $rawTextFile -Force
                        $rawTextFile = $null
                        Write-EbookLog "TTS: extracted raw text from first 30 PDF pages for TOC detection"

                        # Also append the full cleaned text so Claude can see actual chapter boundaries
                        $cleanedText  = Get-Content $outputTxt -Raw -Encoding UTF8
                        $combinedText = $rawText + "`n`n--- CLEANED BODY TEXT FOLLOWS ---`n`n" + $cleanedText
                        $chapters     = Get-ChapterStructure -TextContent $combinedText
                    } else {
                        Write-EbookLog "TTS: could not extract raw PDF text -- falling back to cleaned text" -Level WARN
                        $txtContent = Get-Content $outputTxt -Raw -Encoding UTF8
                        $chapters   = Get-ChapterStructure -TextContent $txtContent
                    }

                    if ($chapters -and $chapters.Count -gt 0) {
                        # Check how many of Claude's titles are MISSING from the pass 1 output.
                        # A title is "present" if it appears as an ALL-CAPS line in the cleaned text.
                        $cleanedUpper = ($cleanedText -split "`r?`n" | ForEach-Object { $_.Trim().ToUpper() }) -join "`n"
                        $missingCount = 0
                        $missingTitles = @()
                        foreach ($ch in $chapters) {
                            $titleUpper = $ch.title.Trim().ToUpper()
                            if ($cleanedUpper -notmatch [regex]::Escape($titleUpper)) {
                                $missingCount++
                                $missingTitles += $ch.title
                            }
                        }

                        Write-EbookLog "TTS: Claude found $($chapters.Count) chapters, $missingCount missing from pass 1 output"
                        if ($missingTitles.Count -gt 0) {
                            foreach ($mt in $missingTitles) {
                                Write-EbookLog "TTS:   missing: $mt"
                            }
                        }

                        if ($missingCount -gt 0) {

                            # Write hints JSON to temp
                            $hintsJson = Join-Path $script:TempDir ('chapter_hints_{0}.json' -f [System.IO.Path]::GetRandomFileName())
                            $chapters | ConvertTo-Json -Depth 3 | Set-Content $hintsJson -Encoding UTF8

                            # Re-run Python with --chapter-hints
                            $stopwatch.Restart()
                            $proc2 = Start-Process -FilePath $python `
                                                   -ArgumentList "$toolPath --input `"$workFile`" --output-dir `"$OutputDir`" --chapter-hints `"$hintsJson`"" `
                                                   -PassThru -NoNewWindow `
                                                   -RedirectStandardOutput $outLog `
                                                   -RedirectStandardError $errFile

                            while (-not $proc2.HasExited) {
                                Start-Sleep -Seconds 3
                                Write-EbookLog "TTS: re-extracting with hints... ($([math]::Round($stopwatch.Elapsed.TotalSeconds, 0))s elapsed)"
                            }

                            $elapsed2 = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)

                            if ($proc2.ExitCode -eq 0) {
                                $sizeMB2 = if (Test-Path $outputTxt) { [math]::Round((Get-Item $outputTxt).Length / 1MB, 2) } else { '?' }
                                Write-EbookLog "TTS: pass 2 done -> $outputTxt ($sizeMB2 MB, ${elapsed2}s)" -Level SUCCESS
                            }
                            else {
                                Write-EbookLog "TTS: pass 2 failed (exit $($proc2.ExitCode)) -- keeping pass 1 output" -Level WARN
                            }
                        }
                        else {
                            Write-EbookLog "TTS: all $($chapters.Count) Claude chapters already present in pass 1 -- no re-run needed"
                        }
                    }
                    else {
                        Write-EbookLog 'TTS: Claude returned no chapters -- keeping pass 1 output' -Level WARN
                    }
                }

                $sw2.Stop()
                Write-EbookLog "TTS: chapter enhancement took $([math]::Round($sw2.Elapsed.TotalSeconds, 1))s total"
        }

        return $true
    }
    catch {
        Write-EbookLog "TTS: EXCEPTION running converter -- $_" -Level ERROR
        return $false
    }
    finally {
        if ($hintsJson   -and (Test-Path $hintsJson))   { Remove-Item $hintsJson   -Force }
        if ($rawTextFile -and (Test-Path $rawTextFile)) { Remove-Item $rawTextFile -Force }
        foreach ($f in @($errFile, $outLog)) {
            if ($f -and (Test-Path $f)) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
        }
    }
}

#endregion

#region -- Kindle Conversion -------------------------------------------------

# EB-407: the resolver is reached only through this wrapper, so tests mock it and PowerShell never computes an
# identity hash or reads the Spark status endpoint. Returns @{ ExitCode; Result } where Result is the CLI's one JSON line (or $null).
function Invoke-LlmTargetCli {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][ValidateSet('resolve', 'check', 'check-input')][string]$Command,
        [string[]]$CliArgs = @()
    )
    $cfg      = Get-EbookConfig
    $python   = if ($cfg.paths.python) { $cfg.paths.python } else { 'python' }
    $toolsDir = Join-Path $script:ModuleRoot 'tools'
    $settings = Join-Path (Join-Path $script:ModuleRoot 'config') 'settings.json'
    $argv = if ($Command -eq 'check-input') {
        @((Join-Path $toolsDir 'intake_input_check.py')) + $CliArgs + @('--settings', $settings)
    } else {
        @((Join-Path (Join-Path $toolsDir 'llm_targets') 'cli.py'), $Command) + $CliArgs + @('--settings', $settings)
    }
    $lines  = @(& $python @argv 2>$null)
    $exit   = $LASTEXITCODE
    $result = $null
    $last   = @($lines | Where-Object { "$_".Trim() }) | Select-Object -Last 1
    if ($last) {
        try { $result = "$last" | ConvertFrom-Json -ErrorAction Stop } catch { $result = $null }
    }
    [pscustomobject]@{ ExitCode = $exit; Result = $result }
}

# The fixed reason code from a refused (or unreadable) resolver answer. Never free text.
function Get-LlmTargetRefusalReason {
    param($CliResult)
    if ($CliResult -and $CliResult.Result -and $CliResult.Result.reason -and "$($CliResult.Result.reason)" -match '^[A-Za-z0-9_.:]{1,80}$') {
        return "$($CliResult.Result.reason)"
    }
    return "cli_exit_$($CliResult.ExitCode)"
}

# Set environment variables for one child and return what was there before, telling "absent" from "empty".
# On Windows PowerShell 5.1 an empty value cannot be held, so an empty prior value comes back as absent there.
function Set-EbookOcrTargetEnv {
    [CmdletBinding()]
    param([Parameter(Mandatory)][System.Collections.IDictionary]$Values)
    $prior = [ordered]@{}
    foreach ($name in @($Values.Keys)) {
        $present = Test-Path "Env:$name"
        $prior[$name] = [pscustomobject]@{ Present = $present; Value = $(if ($present) { (Get-Item "Env:$name").Value } else { $null }) }
        Set-Item "Env:$name" -Value ([string]$Values[$name])
    }
    return $prior
}

function Restore-EbookOcrTargetEnv {
    [CmdletBinding()]
    param([Parameter(Mandatory)][System.Collections.IDictionary]$Prior)
    foreach ($name in @($Prior.Keys)) {
        $p = $Prior[$name]
        if ($p.Present) { Set-Item "Env:$name" -Value ([string]$p.Value) }
        else { Remove-Item "Env:$name" -ErrorAction SilentlyContinue }
    }
}

# EB-416: the machine whole-book vision OCR goes to when a conversion names none. A non-empty
# EBOOK_OCR_DEFAULT_TARGET wins over llm.ocr.default_target; 'none', or nothing at all, means no default.
# Returns @{ Target; Source } or $null, and throws on any other value so a typo cannot quietly change the machine.
function Get-EbookOcrDefaultTarget {
    [CmdletBinding()]
    param()
    $cfg = Get-EbookConfig
    $source = 'llm.ocr.default_target'
    $value = $null
    if ($env:EBOOK_OCR_DEFAULT_TARGET) {
        $value = $env:EBOOK_OCR_DEFAULT_TARGET
        $source = 'EBOOK_OCR_DEFAULT_TARGET'
    } elseif ($cfg.llm -and $cfg.llm.ocr -and $cfg.llm.ocr.default_target) {
        $value = [string]$cfg.llm.ocr.default_target
    }
    if (-not $value) { return $null }
    $value = $value.Trim().ToLowerInvariant()
    if ($value -eq 'none') { return $null }
    if ($value -notin @('spark', 'r9700')) {
        throw "unsupported OCR default target in ${source}: '$value' (use spark, r9700 or none)"
    }
    return [pscustomobject]@{ Target = $value; Source = $source }
}

# EB-394: whether a PDF is converted from its text layer or read whole by the local vision model. Runs
# tools\classify_source.py, which counts the characters on every page, with a hard time limit. Returns
# @{ Route = 'ocr'|'text'; Reason; Detail; Pages; LowTextPages; LowTextShare; Mixed; HiddenTextShare; HiddenTextLayer }
# (the last two are EB-479's: see Get-HiddenTextHint). It never throws: any failure
# is Route 'text', Reason 'classifier_failed', with a fixed Detail code (no_interpreter, timeout, exit_N, unparseable,
# reported), so a broken classifier cannot stop a book that has a text layer. Convert-ToKindle is its only caller.
function Get-EbookSourceRoute {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Path,
        [ValidateRange(1, 3600)][int]$TimeoutSec = 60,
        [string]$ToolPath
    )
    $failed = {
        param($detail)
        [pscustomobject]@{ Route = 'text'; Reason = 'classifier_failed'; Detail = $detail
                           Pages = 0; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false
                           HiddenTextShare = $null; HiddenTextLayer = $false }
    }
    $cfg = Get-EbookConfig
    $python = if ($cfg.paths.python) { [string]$cfg.paths.python } else { 'python' }
    if (-not $ToolPath) { $ToolPath = Join-Path (Join-Path $script:ModuleRoot 'tools') 'classify_source.py' }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $python
    $psi.Arguments = '"{0}" --input "{1}"' -f $ToolPath, $Path
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'

    $proc = $null
    try {
        try { $proc = [System.Diagnostics.Process]::Start($psi) } catch { return (& $failed 'no_interpreter') }
        # Both streams are drained as they come, so a chatty stderr cannot fill its pipe and hang the child.
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $null = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
            try { $proc.Kill() } catch { }
            return (& $failed 'timeout')
        }
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { return (& $failed "exit_$($proc.ExitCode)") }
        if (-not $outTask.Wait(10000)) { return (& $failed 'unparseable') }

        # The classifier prints indented JSON over many lines: parse the whole of stdout, never its last line.
        $answer = $null
        try { $answer = $outTask.Result | ConvertFrom-Json -ErrorAction Stop } catch { return (& $failed 'unparseable') }
        if (-not $answer -or $answer.route -notin @('ocr', 'text') -or -not $answer.page_yield -or
            $answer.route_reason -notin @('no_text_layer', 'text_layer', 'classifier_failed')) {
            return (& $failed 'unparseable')
        }
        if ($answer.route_reason -eq 'classifier_failed') { return (& $failed 'reported') }
        $py = $answer.page_yield
        return [pscustomobject]@{
            Route        = [string]$answer.route
            Reason       = [string]$answer.route_reason
            Detail       = $null
            Pages        = [int]$py.pages
            LowTextPages = [int]$py.low_text_pages
            LowTextShare = [double]$py.low_text_share
            Mixed        = [bool]$py.mixed
            HiddenTextShare = if ($null -ne $py.hidden_text_share) { [double]$py.hidden_text_share } else { $null }
            HiddenTextLayer = [bool]$py.hidden_text_layer
        }
    } catch {
        return (& $failed 'unparseable')
    } finally {
        if ($proc) { $proc.Dispose() }
    }
}

# EB-496: whether Joe chose a cover for the book a conversion is about to write into the Kindle folder (stage 2,
# Unit 8). Runs tools\cover_change.py chosen with a hard time limit; on "use" that tool writes the picture to -CopyTo.
# Returns @{ Use; Reason; Failed }. Use only when the tool said so and the picture lies at -CopyTo. Reason is the tool's
# code (no_record, other_source, source_has_cover, ambiguous, picture_changed, journal_unreadable, ...) or one of this
# helper's (no_interpreter, timeout, exit_N, unparseable); it counts only in the shape of a code. Failed marks an answer
# that deserves a WARN. It never throws and leaves no file at -CopyTo unless Use: a cover never stops a conversion.
# Each value goes to the tool as an argument of its own, in the --name=value form, never inside one command line: a
# book's name may start with a dash or hold "$(", and a folder may end in a backslash. No rule is computed here: the
# tool decides. Convert-ToKindle is its only caller.
function Get-EbookChosenCover {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$KindleDir,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$CopyTo,
        [string]$SourceSha256,
        [switch]$SourceBringsCover,
        [ValidateRange(1, 3600)][int]$TimeoutSec = 60,
        [string]$ToolPath
    )
    $answer = {
        param($use, $reason, $failed)
        if (-not $use) { try { [System.IO.File]::Delete($CopyTo) } catch { } }
        [pscustomobject]@{ Use = [bool]$use; Reason = $reason; Failed = [bool]$failed }
    }
    $proc = $null
    try {
        $cfg = Get-EbookConfig
        $python = if ($cfg.paths.python) { [string]$cfg.paths.python } else { 'python' }
        if (-not $ToolPath) { $ToolPath = Join-Path (Join-Path $script:ModuleRoot 'tools') 'cover_change.py' }

        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $python
        foreach ($value in @($ToolPath, 'chosen', "--kindle-dir=$KindleDir", "--name=$Name", "--to=$CopyTo")) {
            $psi.ArgumentList.Add($value)
        }
        if ($SourceSha256) { $psi.ArgumentList.Add("--source-sha256=$SourceSha256") }
        if ($SourceBringsCover) { $psi.ArgumentList.Add('--source-brings-cover') }
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'

        try { $proc = [System.Diagnostics.Process]::Start($psi) } catch { return (& $answer $false 'no_interpreter' $true) }
        # Both streams are drained as they come, so a chatty stderr cannot fill its pipe and hang the child.
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $null = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
            try { $proc.Kill($true) } catch { }
            try { $null = $proc.WaitForExit(5000) } catch { }   # it must let go of its file before that is removed
            return (& $answer $false 'timeout' $true)
        }
        $proc.WaitForExit()
        $exit = $proc.ExitCode

        # The tool prints one JSON line; whatever stands before it is not read.
        $said = $null
        if ($outTask.Wait(10000)) {
            $last = @($outTask.Result -split "`r?`n" | Where-Object { $_.Trim() }) | Select-Object -Last 1
            if ($last) { try { $said = $last | ConvertFrom-Json -ErrorAction Stop } catch { $said = $null } }
        }
        $reason = $null
        if ($said -and $said.reason -is [string] -and $said.reason -cmatch '^[a-z_:]{1,64}$') { $reason = $said.reason }
        if ($exit -eq 0 -and $said -and $said.use -is [bool]) {
            if ($said.use) {
                if (Test-Path -LiteralPath $CopyTo -PathType Leaf) { return (& $answer $true $null $false) }
            } elseif ($reason) {
                return (& $answer $false $reason $false)
            }
        }
        if ($exit -ne 0) { return (& $answer $false $(if ($reason) { $reason } else { "exit_$exit" }) $true) }
        return (& $answer $false 'unparseable' $true)
    } catch {
        return (& $answer $false 'unparseable' $true)
    } finally {
        if ($proc) { $proc.Dispose() }
    }
}

# EB-479: what to log for a book that converts from its text layer when that text is a scan's own OCR, drawn so that
# nobody sees it: -UseOCR reads the book again. EB-420 counted fewer wrong words that way in all 5 books measured, but
# not a better book in every respect, so the route stays 'text' and the reader decides. $null when there is nothing to
# say. The time is the Spark's, 14 s a page with the text check (EB-422); the R9700's was not measured, so none is given.
function Get-HiddenTextHint {
    [CmdletBinding()]
    param(
        [AllowNull()]$Routing,
        [string]$OcrTarget
    )
    if (-not $Routing -or $Routing.Route -ne 'text' -or -not $Routing.HiddenTextLayer) { return $null }
    $machine = $OcrTarget
    $command = 'Convert-ToKindle -UseOCR'
    if ($OcrTarget) {
        $command += " -OcrTarget $OcrTarget"
    } else {
        $default = $null
        try { $default = Get-EbookOcrDefaultTarget } catch { }   # a wrong setting is reported where it stops a book
        if ($default) { $machine = $default.Target } else { $command += ' -OcrTarget spark (or r9700)' }
    }
    $hint = "hidden_text_share=$($Routing.HiddenTextShare) -- the text of this PDF is the scan's own OCR, and the book is converted from it. $command reads all $($Routing.Pages) pages again"
    if ($machine) { $hint += " on the $machine" }
    if ($machine -eq 'spark') { $hint += " (about $([math]::Ceiling([int]$Routing.Pages * 14 / 60)) min)" }
    return $hint
}

# EB-423: how long one Calibre step may run: 300 s, plus 4 s for each MB Calibre is given (the file, and the pictures
# folder beside an HTML file). Of 455 logged conversions the slowest took 334 s, for a 172 MB book; its limit is 988 s.
# kindle.calibre_timeout_base_s and kindle.calibre_timeout_per_mb_s change the two numbers; a value not above zero is ignored.
function Get-CalibreTimeLimit {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$InputPath,
        [AllowNull()]$Config
    )
    $base = 300.0
    $perMb = 4.0
    $kindle = if ($Config) { $Config.kindle } else { $null }
    if ($kindle) {
        $b = $kindle.calibre_timeout_base_s -as [double]
        $r = $kindle.calibre_timeout_per_mb_s -as [double]
        if ($b -gt 0) { $base = $b }
        if ($r -gt 0) { $perMb = $r }
    }
    $bytes = 0L
    if (Test-Path -LiteralPath $InputPath -PathType Leaf) { $bytes += (Get-Item -LiteralPath $InputPath).Length }
    if ($InputPath -match '\.html?$') {
        $images = Join-Path (Split-Path -Path $InputPath -Parent) 'images'
        if (Test-Path -LiteralPath $images -PathType Container) {
            $sum = (Get-ChildItem -LiteralPath $images -File -Recurse -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum
            if ($sum) { $bytes += [long]$sum }
        }
    }
    # Never above a day, the most Invoke-CalibreStep accepts: a large setting must not turn into a parameter error.
    return [int][math]::Min(86400, [math]::Ceiling($base + $perMb * $bytes / 1MB))
}

# EB-444: the pictures an HTML book uses (the distinct sources of its <img> tags) and the files in the images folder
# beside it. The log used to give only the folder's count, which says nothing of what the book shows.
function Get-KindleImageCount {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$HtmlPath)
    $html = if (Test-Path -LiteralPath $HtmlPath -PathType Leaf) { Get-Content -LiteralPath $HtmlPath -Raw -Encoding UTF8 } else { '' }
    $sources = [System.Collections.Generic.HashSet[string]]::new()
    foreach ($m in [regex]::Matches("$html", '<img\b[^>]*?\bsrc\s*=\s*(["''])(.*?)\1', 'IgnoreCase')) {
        [void]$sources.Add($m.Groups[2].Value)
    }
    $images = Join-Path (Split-Path -Path $HtmlPath -Parent) 'images'
    $files = if (Test-Path -LiteralPath $images -PathType Container) {
        @(Get-ChildItem -LiteralPath $images -File -ErrorAction SilentlyContinue).Count
    } else { 0 }
    return [pscustomobject]@{ Referenced = $sources.Count; Files = $files }
}

# EB-514: the note links of an HTML whose target is not there, and the ids that stand twice. note_link_faults in
# tools/test_pipeline.py asks the same of the extractor's output; this is asked of the file that Calibre is given.
function Get-EbookNoteLinkFault {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$HtmlPath)
    $html = if (Test-Path -LiteralPath $HtmlPath -PathType Leaf) { Get-Content -LiteralPath $HtmlPath -Raw -Encoding UTF8 } else { '' }
    $ids     = [System.Collections.Generic.HashSet[string]]::new()
    $doubled = [System.Collections.Generic.SortedSet[string]]::new([System.StringComparer]::Ordinal)
    $dead    = [System.Collections.Generic.SortedSet[string]]::new([System.StringComparer]::Ordinal)
    foreach ($m in [regex]::Matches("$html", '\sid="([^"]+)"')) {
        if (-not $ids.Add($m.Groups[1].Value)) { [void]$doubled.Add($m.Groups[1].Value) }
    }
    foreach ($m in [regex]::Matches("$html", 'href="#((?:noteref|endnote|footnote)_[^"]+)"')) {
        if (-not $ids.Contains($m.Groups[1].Value)) { [void]$dead.Add($m.Groups[1].Value) }
    }
    return [pscustomobject]@{ Dead = @($dead); Doubled = @($doubled) }
}

# EB-423: stop a process and every process started under it, deepest first, and return the names of those stopped.
# Calibre's KFX Output runs Kindle Previewer under ebook-convert; stopping ebook-convert alone leaves Kindle Previewer
# running for days (two from 2026-12-15 were still running on 2026-12-19). A child must be younger than its parent,
# so a process id the system has reused is never taken for a child. Stop-Process can fail on Kindle Previewer, so each
# process is ended through WMI first.
function Stop-EbookProcessTree {
    [CmdletBinding()]
    param([Parameter(Mandatory)][int]$ProcessId)
    $all = @(Get-CimInstance -ClassName Win32_Process -ErrorAction SilentlyContinue)
    $root = $all | Where-Object { [int]$_.ProcessId -eq $ProcessId } | Select-Object -First 1
    if (-not $root) { return @() }
    $tree = [System.Collections.Generic.List[object]]::new()
    $seen = @{ ([int]$root.ProcessId) = $true }
    $level = @($root)
    while ($level.Count -gt 0) {
        $next = @()
        foreach ($parent in $level) {
            foreach ($p in $all) {
                $id = [int]$p.ProcessId
                if ([int]$p.ParentProcessId -eq [int]$parent.ProcessId -and -not $seen.ContainsKey($id) -and
                    $p.CreationDate -ge $parent.CreationDate) {
                    $seen[$id] = $true
                    $next += $p
                }
            }
        }
        foreach ($p in $next) { $tree.Add($p) }
        $level = $next
    }
    $stopped = [System.Collections.Generic.List[string]]::new()
    $order = @($tree.ToArray())
    [array]::Reverse($order)
    foreach ($p in @($order) + @($root)) {
        $ended = $false
        try {
            $answer = Invoke-CimMethod -InputObject $p -MethodName Terminate -ErrorAction Stop
            $ended = ($answer.ReturnValue -eq 0)
        } catch { }
        if (-not $ended) {
            try { Stop-Process -Id ([int]$p.ProcessId) -Force -ErrorAction Stop; $ended = $true } catch { }
        }
        if ($ended) { $stopped.Add([string]$p.Name) }
    }
    return $stopped.ToArray()
}

# EB-423: run one Calibre step and wait for it, but not past its time limit. On the limit the step and everything it
# started (Kindle Previewer) are stopped, so the caller can go on to its fallback. Returns ExitCode ($null when stopped),
# TimedOut, Seconds and Stopped (the names of the processes stopped).
function Invoke-CalibreStep {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Calibre,
        [Parameter(Mandatory)][string]$ArgumentList,
        [Parameter(Mandatory)][string]$StdOut,
        [Parameter(Mandatory)][string]$StdErr,
        [Parameter(Mandatory)][ValidateRange(1, 86400)][int]$TimeLimitSec,
        [Parameter(Mandatory)][string]$Step,
        [Parameter(Mandatory)][string]$Progress,
        [ValidateRange(1, 60)][int]$PollSec = 3
    )
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $Calibre -ArgumentList $ArgumentList -PassThru -NoNewWindow `
                          -RedirectStandardOutput $StdOut -RedirectStandardError $StdErr
    while (-not $proc.HasExited) {
        if ($clock.Elapsed.TotalSeconds -ge $TimeLimitSec) {
            $stopped = @(Stop-EbookProcessTree -ProcessId $proc.Id)
            $names = if ($stopped.Count) { ': ' + (($stopped | Select-Object -Unique) -join ', ') } else { '' }
            Write-EbookLog ("Kindle: Calibre ($Step) passed its time limit of $TimeLimitSec s; stopped it and the " +
                            "processes under it ($($stopped.Count)$names) (EB-423)") -Level WARN
            return [pscustomobject]@{ ExitCode = $null; TimedOut = $true
                                      Seconds = [math]::Round($clock.Elapsed.TotalSeconds, 1); Stopped = $stopped }
        }
        Start-Sleep -Seconds $PollSec
        Write-EbookLog "Kindle: $Progress... ($([math]::Round($clock.Elapsed.TotalSeconds, 0))s elapsed)"
    }
    $proc.WaitForExit()   # ensures ExitCode is populated (PS 5.1 quirk)
    return [pscustomobject]@{ ExitCode = $proc.ExitCode; TimedOut = $false
                              Seconds = [math]::Round($clock.Elapsed.TotalSeconds, 1); Stopped = @() }
}

# EB-413: end a job that named its OCR machine without publishing. Everything written so far is in the temp folder.
function Stop-EbookOcrTargetJob {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Target,
        [Parameter(Mandatory)][ValidateSet('refused', 'failed')][string]$Outcome,
        [Parameter(Mandatory)][string]$Reason,
        [AllowNull()][AllowEmptyString()][string[]]$CleanupPath
    )
    Write-EbookLog "Kindle: ocr-target end target=$Target result=$Outcome reason=$Reason -- nothing published" -Level ERROR
    foreach ($path in $CleanupPath) {
        if ($path -and (Test-Path -LiteralPath $path)) { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# One part of the result line extract_tts_text.py prints last: {"html_path": ..., "ocr_book": {...},
# "ocr_layout": {...}, ...}. $null when there is none.
function Get-OcrBookFromLog {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$LogPath,
        [ValidateSet('ocr_book', 'ocr_layout')][string]$Part = 'ocr_book'
    )
    if (-not (Test-Path -LiteralPath $LogPath)) { return $null }
    try {
        $jsonLine = Get-Content -LiteralPath $LogPath -Tail 50 -Encoding UTF8 -ErrorAction Stop |
            Where-Object { $_.TrimStart().StartsWith('{') } | Select-Object -Last 1
        if (-not $jsonLine) { return $null }
        return ($jsonLine | ConvertFrom-Json -ErrorAction Stop).$Part
    } catch { return $null }
}

# EB-412: what the page layout of a book read by OCR counted. The child's own log is deleted with its
# temp folder, so a warning there would never be seen.
function Write-OcrLayoutSummary {
    [CmdletBinding()]
    param([AllowNull()][object]$Layout)
    if (-not $Layout) { return }
    $headings = [int]$Layout.h1 + [int]$Layout.h2 + [int]$Layout.h3
    $missing  = [int]$Layout.contents_entries - [int]$Layout.contents_matched
    # EB-468: marks whose misread number was put right, and marks that are plain figures in the book.
    $marks = ''
    if ([int]$Layout.repaired_note_marks -gt 0) { $marks += "; $([int]$Layout.repaired_note_marks) misread marks put right" }
    if ([int]$Layout.references_without_note -gt 0) { $marks += "; $([int]$Layout.references_without_note) marks have no note" }
    Write-EbookLog ("Kindle: page layout: $headings headings, $([int]$Layout.contents_matched) of " +
        "$([int]$Layout.contents_entries) printed contents entries matched, $([int]$Layout.notes_linked) of " +
        "$([int]$Layout.notes) notes linked$marks")
    if ($missing -gt 0) {
        Write-EbookLog "Kindle: page layout: $missing printed contents entries have no heading in the book" -Level WARN
    }
    if ([int]$Layout.unaccounted_lines -gt 0) {
        $where = if ($Layout.unaccounted_pages) { " (pages $(@($Layout.unaccounted_pages) -join ', '))" } else { '' }
        Write-EbookLog "Kindle: page layout: $($Layout.unaccounted_lines) lines that were read are not in the book$where" -Level WARN
    }
    $broken = @($Layout.broken_off_pages | Where-Object { $_ })
    if ($broken.Count -gt 0) {
        Write-EbookLog "Kindle: page layout: $($broken.Count) paragraphs stop in mid-sentence (pages $($broken -join ', '))" -Level WARN
    }
    $pictures = @($Layout.picture_pages | Where-Object { $_ })
    if ($pictures.Count -gt 0) {
        Write-EbookLog "Kindle: page layout: pictures on $($pictures.Count) pages are not in the book (pages $($pictures -join ', '))" -Level WARN
    }
    # EB-424: page-sized pictures on most pages mean something on every page was cut as a picture.
    $whole = @($Layout.whole_page_pictures | Where-Object { $_ })
    if ($whole.Count -gt 0) {
        Write-EbookLog ("Kindle: page layout: the pictures cut from $($whole.Count) of $([int]$Layout.pages) pages cover most of " +
            "their page (pages $($whole -join ', ')); look at them, a frame round the text may have been cut as a picture") -Level WARN
    }
    # EB-465: on a blank page the model reads the print of the other side, or makes a text up.
    $blank = @($Layout.blank_pages | Where-Object { $_ })
    if ($blank.Count -gt 0) {
        $noun = if ($blank.Count -eq 1) { 'page' } else { 'pages' }
        Write-EbookLog ("Kindle: page layout: no print on $($blank.Count) $noun; the text the OCR gave there is left out " +
            "($noun $($blank -join ', '))")
    }
}

# EB-411: run the text check of a converted book (tools\text_check_book.py) on the local text machine.
# Returns @{ ExitCode; Result }, Result being its one stdout JSON line (counts, page numbers, fixed codes), or
# $null when there is none. The report that quotes the book stays where the tool writes it.
function Invoke-BookTextCheck {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$BookFile)
    $cfg    = Get-EbookConfig
    $python = if ($cfg.paths.python) { $cfg.paths.python } else { 'python' }
    $argv   = @((Join-Path (Join-Path $script:ModuleRoot 'tools') 'text_check_book.py'), '--input', $BookFile)
    if ($cfg.paths.calibre) { $argv += @('--calibre', $cfg.paths.calibre) }
    $lines  = @(& $python @argv 2>$null)
    $exit   = $LASTEXITCODE
    $result = $null
    $last   = @($lines | Where-Object { "$_".Trim() }) | Select-Object -Last 1
    if ($last) {
        try { $result = "$last" | ConvertFrom-Json -ErrorAction Stop } catch { $result = $null }
    }
    [pscustomobject]@{ ExitCode = $exit; Result = $result }
}

# EB-411: say in the log what the text check found. Every outcome leaves the book as published.
function Write-BookTextCheckSummary {
    [CmdletBinding()]
    param([AllowNull()][object]$Check)
    $count = { param([int]$n, [string]$noun) if ($n -eq 1) { "1 $noun" } else { "$n ${noun}s" } }
    $pagesOf = {
        param($list)
        $all = @($list | Where-Object { $_ })
        $shown = ($all | Select-Object -First 20) -join ', '
        $word = if ($all.Count -eq 1) { 'page' } else { 'pages' }
        if ($all.Count -gt 20) { "$word $shown, ..." } else { "$word $shown" }
    }
    $r = if ($Check) { $Check.Result } else { $null }
    if (-not $r -or $r.event -ne 'text_check_finished') {
        $exit = if ($Check) { $Check.ExitCode } else { 'none' }
        Write-EbookLog "Kindle: text check could not run (exit $exit, no result); the book is published as converted" -Level WARN
        return
    }
    $code = [int]$r.exit_code
    $read = & $count $r.pages_checked 'page'
    if ($code -eq 0) {
        Write-EbookLog "Kindle: text check: $read read, nothing claimed ($($r.seconds) s)" -Level SUCCESS
    } elseif ($code -eq 1) {
        if ([int]$r.claims -gt 0) {
            $kinds = (@($r.claims_by_kind.PSObject.Properties) | Sort-Object Value -Descending |
                ForEach-Object { "$($_.Name) $($_.Value)" }) -join ', '
            Write-EbookLog ("Kindle: text check: $(& $count $r.claims 'claim') to look at ($kinds) in $read read, " +
                "on $(& $pagesOf $r.claim_pages) ($($r.seconds) s)") -Level WARN
        } else {
            Write-EbookLog "Kindle: text check: $read read, nothing claimed ($($r.seconds) s)"
        }
        if ([int]$r.pages_failed -gt 0) {
            Write-EbookLog "Kindle: text check: $(& $count $r.pages_failed 'page') not answered, look at $(& $pagesOf $r.failed_pages)" -Level WARN
        }
    } else {
        $reason = if ("$($r.reason)" -match '^[a-z_]{1,40}$') { "$($r.reason)" } else { "exit_$code" }
        Write-EbookLog "Kindle: text check could not assess the book (reason=$reason); the book is published as converted" -Level WARN
    }
    if ($r.report) { Write-EbookLog "Kindle: text check report: $($r.report)" }
}

function Convert-ToKindle {
    <#
    .SYNOPSIS
        Convert an ebook to KFX or AZW3 via Calibre.
    .DESCRIPTION
        Multiple extraction paths for PDF input:

        HtmlExtraction (recommended) — uses pdfminer font metadata to produce
        semantic HTML with h1/h2/h3 headings, then converts via Calibre.
        Produces the best TOC and formatting.

        Legacy (default) — extracts via pypdf to Markdown-formatted TXT, with
        optional Claude AI chapter detection and quality validation.  This is
        the original path and remains the default so nothing breaks for
        existing callers.

        Scans (EB-394) — a PDF with no text layer (at least 90% of its pages
        carry fewer than 50 characters, counted by tools\classify_source.py) is
        read whole by the local vision model, on the default OCR machine
        (llm.ocr.default_target) or the one -OcrTarget names. If no machine can
        take it, the conversion stops and says why; it never falls back to
        Tesseract text by itself. -NoAutoOcr converts such a PDF from its text
        layer as before, Tesseract fallback included.

        For other formats (EPUB, MOBI, etc.): sends directly to Calibre.

        KFX output requires the KFX Output plugin for Calibre:
        https://www.mobileread.com/forums/showthread.php?t=272407

    .PARAMETER InputFile
        Full path to the source file.
    .PARAMETER OutputDir
        Folder where the Kindle file will be saved.
        Defaults to output\kindle from settings.json.
    .PARAMETER UseHtmlExtraction
        Use the pdfminer-based HTML extraction path.  Mutually exclusive with
        the Legacy switch (ValidateQuality).
    .PARAMETER UseClaudeChapters
        Two-pass chapter detection: runs extraction normally, then sends the
        first 30 pages to the configured text LLM to detect the full chapter structure,
        writes a hints JSON, and re-runs extraction with --chapter-hints for
        accurate TOC. Works with all extraction paths (HTML, Legacy,
        Column-aware). Uses the local text gateway by default, without an API key.
    .PARAMETER ChapterHintsFile
        Path to a pre-built chapter-hints JSON file. When provided, skips
        the Claude API call and goes straight to pass 2 re-extraction with
        the supplied hints. Works with all extraction paths.
    .PARAMETER ValidateQuality
        (Legacy path) AI quality-scoring pass after text extraction.
    .PARAMETER ApplyAIFixes
        Enable AI Quality Pass fix application. Without this, the quality
        pass only detects and scores issues without modifying text. Use
        with caution — AI fixes can alter content.
    .PARAMETER OcrTarget
        EB-407. Which machine this one conversion's vision OCR goes to: r9700
        or spark. It directs the OCR the conversion does anyway; it does not
        switch OCR on, and Tesseract is unaffected. r9700 is the same as giving
        nothing, apart from logging the machine's identity. spark runs only when
        the resolver (tools\llm_targets\cli.py) says the Spark's served build is
        cleared for OCR in config\settings.json (llm.targets.spark.cleared_for),
        the input is not under an intake source root, and no paid OCR provider is
        selected. The identity is checked at the start and again before anything
        is written to the output folder; a changed build publishes nothing. The
        LOCAL_LLM_* values are set around the extraction child only (not around
        -ValidateVisual) and restored afterwards. The Spark forces a fresh
        conversion (as -NoCache). Requires a PDF input.
        EB-416: with no -OcrTarget, a PDF read whole by the local vision model
        (-UseGemini or -UseVision) uses llm.ocr.default_target (the Spark;
        EBOOK_OCR_DEFAULT_TARGET overrides it, 'none' turns it off) and is
        checked the same way. If the default is refused, the conversion stops
        and says so; pass -OcrTarget r9700 to convert on the R9700 instead.
    .PARAMETER UseOCR
        EB-394. Read this PDF whole with the local vision model, without asking
        the classifier: the same route a PDF with no text layer takes by itself.
        It no longer runs Tesseract. A file that is not a PDF is refused.
    .PARAMETER NoAutoOcr
        EB-394. Do not route a PDF with no text layer to whole-book OCR: convert
        it from its text layer as before, with the extractor's Tesseract
        fallback, and bypass the caches so an earlier OCR'd result cannot come
        back. Cannot be combined with -UseOCR.
    .PARAMETER NoTextCheck
        EB-411. Skip the text check of a book read by whole-book OCR. Without it,
        once such a book is published, every page of it is read on the local text
        machine (tools\text_check_book.py, about 2 s a page) and the log says what
        it found: misread, split or merged words, stray codes, repeats. The check
        is advisory: it never blocks or withdraws the book. Its report quotes the
        book and stays in %LOCALAPPDATA%\EbookAutomation\text-check\.
    .PARAMETER Title
        Title for the finished book and its file name. Overrides the title stored
        in the file, which is often wrong for scanned PDFs.
    .PARAMETER Author
        Author, likewise.
    .PARAMETER Year
        Publication year, likewise.
    .EXAMPLE
        PS> Convert-ToKindle -InputFile "F:\Books\mybook.pdf" -UseHtmlExtraction
        Converts a PDF to KFX using the pdfminer HTML extraction path (recommended).
    .EXAMPLE
        PS> Convert-ToKindle -InputFile "F:\Books\mybook.pdf" -UseHtmlExtraction -UseClaudeChapters
        HTML extraction with AI-assisted chapter detection for accurate TOC.
    .EXAMPLE
        PS> Convert-ToKindle -InputFile "F:\Books\scanned.pdf" -OcrTarget r9700
        A scan with no text layer is read whole on the R9700 instead of the
        default machine. A PDF with a text layer converts from its text.
    .EXAMPLE
        PS> Convert-ToKindle -InputFile "F:\Books\mybook.epub"
        Converts an EPUB directly via Calibre (no text extraction needed).
    .NOTES
        Requires Calibre installed. KFX output requires the KFX Output plugin.
        Text AI features use llm.text (local by default). The explicitly selected
        Claude provider requires ANTHROPIC_API_KEY.
    #>
    [CmdletBinding(DefaultParameterSetName = 'Legacy')]
    param(
        [Parameter(Mandatory, Position = 0)]
        [string]$InputFile,

        [string]$OutputDir,

        # ── HtmlExtraction path ──
        [Parameter(ParameterSetName = 'HtmlExtraction')]
        [Alias('UsePdfminer')]
        [switch]$UseHtmlExtraction,

        # ── Legacy path ──
        [Parameter(ParameterSetName = 'Legacy')]
        [switch]$ValidateQuality,

        # ── Shared across all paths ──
        [switch]$UseClaudeChapters,
        [string]$ChapterHintsFile,
        [switch]$ForceColumns,
        [switch]$UseOCR,
        [switch]$DirectConversion,
        [switch]$ValidateVisual,
        [switch]$FullVQA,

        [Parameter(HelpMessage = 'EB-411: skip the advisory text check of a book read by whole-book OCR.')]
        [switch]$NoTextCheck,

        [Parameter(HelpMessage = 'EB-394: convert a PDF with no text layer from that layer (Tesseract fallback) instead of reading it whole with local OCR.')]
        [switch]$NoAutoOcr,

        [Parameter(HelpMessage = 'Skip cache lookup and force a fresh conversion even if this book has been successfully converted before.')]
        [switch]$NoCache,

        [Parameter(HelpMessage = 'Transcribe with the configured OCR provider (local by default).')]
        [switch]$UseVision,

        [Parameter(HelpMessage = 'Maximum allowed cost for Vision extraction in USD (default: $15.00).')]
        [double]$VisionCostLimit = 15.0,

        [Parameter(HelpMessage = 'Transcribe with the configured OCR provider (local by default; legacy flag name).')]
        [switch]$UseGemini,

        [Parameter(HelpMessage = 'Remediate low-quality pages with the configured OCR provider (local by default).')]
        [switch]$GeminiRemediate,

        [Parameter(HelpMessage = 'Exact one-based source PDF pages to remediate with configured OCR; bypasses caches.')]
        [ValidateRange(1, 2147483647)]
        [int[]]$OcrPages,

        [Parameter(HelpMessage = 'Maximum cost for Gemini extraction in USD (default: $5.00).')]
        [double]$GeminiCostLimit = 5.0,

        [Parameter(HelpMessage = 'Path to VQA report from a previous iteration, used by the fix engine for targeted corrections.')]
        [string]$VqaReportPath,

        [Parameter(HelpMessage = 'Also produce an EPUB from the intermediate HTML (for email delivery).')]
        [switch]$ProduceEpub,

        [ValidateSet('full','clean-read','text-only')]
        [string]$Profile = 'full',

        [switch]$NoFootnotes,
        [switch]$NoIndex,
        [switch]$NoBibliography,
        [switch]$NoHyperlinks,
        [switch]$NoFrontMatter,
        [switch]$NoBackMatter,
        [switch]$NoImages,
        [switch]$NoBlockQuotes,

        [Parameter(HelpMessage = 'Enable AI Quality Pass fix application. Without this, the quality pass only detects and scores issues without modifying text.')]
        [switch]$ApplyAIFixes,

        [Parameter(HelpMessage = 'Path to custom OCR substitution JSON (merged on top of config/ocr_substitutions.json)')]
        [string]$OCRTable,

        [Parameter(HelpMessage = 'For borderline PDFs (score 60-80), try all 3 extractors and pick the best')]
        [switch]$CompareExtractors,

        # Reserved — active on Invoke-ConvergeLoop
        [switch]$SkipPreflight,
        [switch]$IgnoreRecommendation,
        [switch]$ValidateAlignment,

        [Parameter(HelpMessage = 'EB-407: send this conversion''s vision OCR to r9700 or the DGX Spark (checked at start and end).')]
        [ValidateSet('r9700', 'spark')]
        [string]$OcrTarget,

        [Parameter(HelpMessage = 'Book title to use instead of the one in the file or its name.')]
        [string]$Title,

        [Parameter(HelpMessage = 'Author to use instead of the one in the file or its name.')]
        [string]$Author,

        [Parameter(HelpMessage = 'Publication year to use instead of the one in the file or its name.')]
        [ValidateRange(0, 2200)]
        [int]$Year
    )

    $cfg        = Get-EbookConfig
    $overallSw  = [System.Diagnostics.Stopwatch]::StartNew()
    $stepTimings = [ordered]@{}

    # Quality gate variables (declared at function scope for return object)
    $vqaResult        = $null
    $textQualityScore = $null
    $dbVqaReportPath  = $null
    $ocrRemediation   = $null

    # Helper: build failure result object
    $failResult = @{
        Success = $false; OutputPath = $null; QualityScore = 0
        QualityStatus = 'FAILED'; CategoryScores = $null; VqaReportPath = $null
    }
    if ($OcrPages -and ($UseGemini -or $UseVision -or $UseOCR -or $DirectConversion)) {
        Write-EbookLog 'Kindle: -OcrPages requires HTML extraction and cannot be combined with whole-book OCR or direct conversion' -Level ERROR
        return $failResult
    }

    # Resolve glob patterns in InputFile (e.g. "Burge*.pdf" -> actual path)
    if ($InputFile -match '[*?]') {
        $resolved = Get-ChildItem -Path $InputFile -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($resolved) {
            if ((Get-ChildItem -Path $InputFile -ErrorAction SilentlyContinue).Count -gt 1) {
                Write-EbookLog "Kindle: glob matched multiple files, using: $($resolved.FullName)" -Level WARN
            }
            $InputFile = $resolved.FullName
        } else {
            Write-EbookLog "Kindle: no files match pattern: $InputFile" -Level ERROR
            return $failResult
        }
    }

    # Default output directory from config if not specified
    if (-not $OutputDir) {
        $OutputDir = Resolve-ProjectPath $cfg.paths.kindle
    }

    $calibre = Resolve-ProjectPath $cfg.paths.calibre
    $ext     = [System.IO.Path]::GetExtension($InputFile).TrimStart('.').ToLower()
    if ($OcrPages -and $ext -ne 'pdf') {
        Write-EbookLog 'Kindle: -OcrPages requires a PDF input' -Level ERROR
        return $failResult
    }

    if (-not $cfg.kindle.enabled) {
        return @{ Success = $true; OutputPath = $null; QualityScore = 0; QualityStatus = 'UNKNOWN'; CategoryScores = $null; VqaReportPath = $null }
    }

    if ($ext -notin $cfg.kindle.input_formats) {
        Write-EbookLog "Kindle: skipping unsupported format .$ext  [$InputFile]" -Level WARN
        return $failResult
    }

    if (-not (Test-Path $calibre)) {
        Write-EbookLog "Calibre not found at: $calibre -- skipping Kindle conversion" -Level WARN
        return $failResult
    }

    # ── EB-394: the route, decided once ───────────────────────────
    # A PDF with no text layer is read whole by the local vision model; any other PDF converts from its text layer.
    # Decided before everything that depends on it: the OCR switches' cache bypass, HTML extraction, the extraction
    # path and the EB-416 default machine. A routed book that no machine can take stops with a fixed reason; nothing
    # here ever falls back to Tesseract text or moves the book to another machine.
    $route        = $null    # ocr | text | caller (the caller chose its own OCR); $null for a file that is not a PDF
    $routeReason  = $null
    $routing      = $null    # what the classifier counted, when it was asked
    $routedOcr    = $false   # this book is read whole because of the route
    if ($UseOCR -and $NoAutoOcr) {
        Write-EbookLog 'Kindle: route refused reason=conflict:NoAutoOcr -- -UseOCR asks for whole-book OCR and -NoAutoOcr turns it off; nothing started' -Level ERROR
        return $failResult
    }
    if ($UseOCR -and $ext -ne 'pdf') {
        Write-EbookLog "Kindle: route refused reason=route:not_pdf -- -UseOCR reads a PDF whole and this file is .$ext; nothing started" -Level ERROR
        return $failResult
    }
    if ($ext -eq 'pdf') {
        if ($UseGemini -or $UseVision -or $GeminiRemediate -or $OcrPages -or $DirectConversion) {
            $route = 'caller'; $routeReason = 'caller'
        } elseif ($UseOCR) {
            $route = 'ocr'; $routeReason = 'forced'
        } elseif ($NoAutoOcr) {
            $route = 'text'; $routeReason = 'off'
            $NoCache = $true   # neither cache may hand back an earlier OCR'd result of this book
        } else {
            $routing = Get-EbookSourceRoute -Path $InputFile
            $route = $routing.Route; $routeReason = $routing.Reason
        }
        $UseOCR = $false       # on the Kindle path -UseOCR means only "take the OCR route"; Tesseract is not asked for
        $failResult.Route = $route
        $failResult.RouteReason = $routeReason

        $routeLine  = "Kindle: route=$route reason=$routeReason"
        $routeLevel = 'INFO'
        if ($routing -and $routing.Detail) { $routeLine += " detail=$($routing.Detail)" }
        if ($routing -and [int]$routing.Pages -gt 0) { $routeLine += " low_text_pages=$($routing.LowTextPages)/$($routing.Pages)" }
        if ($route -eq 'ocr' -and $ForceColumns) {
            $routeLine += ' ignores=-ForceColumns'   # no text strategy can read a page that has no text
            $ForceColumns = $false
        }
        if ($route -eq 'text' -and $OcrTarget) { $routeLine += " ocr_target_unused=$OcrTarget" }
        if ($routeReason -eq 'classifier_failed') {
            $routeLevel = 'WARN'
            $routeLine += ' -- the pages could not be counted; converting from the text layer'
        } elseif ($route -eq 'text' -and $routing -and $routing.Mixed) {
            $routeLevel = 'WARN'
            $routeLine += " -- share $($routing.LowTextShare): some pages may be scans, and they are not read whole"
        }
        Write-EbookLog $routeLine -Level $routeLevel

        # EB-479: said once, and nothing changes: the route, the text and the machine stay as they are.
        if ($routing) { $failResult.HiddenTextShare = $routing.HiddenTextShare }
        $hiddenHint = Get-HiddenTextHint -Routing $routing -OcrTarget $OcrTarget
        if ($hiddenHint) { Write-EbookLog "Kindle: $hiddenHint" }

        if ($route -eq 'ocr') {
            # A paid provider is never reached by a book that did not ask for it. The child pins local as well
            # (--use-local-ocr), so a provider named only in .env cannot reach it either.
            $ocrProvider = 'invalid'
            try { $ocrProvider = Get-EbookOCRProvider } catch { }
            if ($ocrProvider -ne 'local') {
                Write-EbookLog "Kindle: route refused reason=route:paid_provider provider=$ocrProvider -- a PDF with no text layer is read only by the local vision model; pass -UseGemini to choose the paid provider, or -NoAutoOcr to convert from the text layer. nothing started" -Level ERROR
                return $failResult
            }
            $UseGemini = $true   # the same whole-book OCR as -UseGemini: default machine, fail closed, saved pages
            $routedOcr = $true
        }
    }

    if ($OcrPages -or $UseGemini -or $UseVision -or $GeminiRemediate) {
        $NoCache = $true
        if ((Get-EbookOCRProvider) -eq 'gemini' -and -not $env:GEMINI_API_KEY) {
            Write-EbookLog 'Kindle: explicitly selected Gemini OCR requires GEMINI_API_KEY' -Level ERROR
            return $failResult
        }
    }

    # Auto-enable HTML extraction for PDFs — the pdfminer HTML path preserves
    # headings, images, footnotes, and links that the legacy TXT path loses.
    if ($ext -eq 'pdf' -and -not $UseHtmlExtraction -and -not $DirectConversion) {
        $UseHtmlExtraction = $true
    }

    # Determine extraction path for database recording
    $extractionPath = if ($ext -ne 'pdf') {
        'direct'   # EPUB, MOBI, AZW go straight to Calibre
    } elseif ($routedOcr) {
        'ocr'
    } elseif ($UseHtmlExtraction) {
        'html_extraction'
    } elseif ($ForceColumns) {
        'column_aware'
    } else {
        'legacy'
    }

    # ── EB-407: per-job OCR target (start check) ──────────────────
    # Only the resolver CLI is asked; PowerShell never computes an identity hash and never reads the Spark status endpoint.
    # With no -OcrTarget nothing below runs and nothing is logged.
    $ocrTargetPin = $null    # set for a cleared Spark only: the pin the end check must match
    $ocrTargetEnv = $null    # the LOCAL_LLM_* values for the extraction child only
    $ocrTargetFailure = $null   # EB-413: why the named machine did not produce the text
    $ocrBook      = $null    # EB-413: what the child says about whole-book OCR (pages, reused)
    # Only the caller's own -NoCache asks for every page to be read again; OCR switches and the Spark set $NoCache themselves.
    $ocrFresh     = $PSBoundParameters.ContainsKey('NoCache') -and [bool]$PSBoundParameters['NoCache']

    # ── EB-416: the default machine for whole-book vision OCR ──
    # A PDF read whole by the local vision model, with no -OcrTarget, goes to the configured default and is then
    # checked exactly as a named target: a refused default stops here, with no quiet move to the other machine.
    # Page remediation (-GeminiRemediate, -OcrPages) and a paid OCR provider get no default.
    $ocrTargetDefault = $null
    if (-not $OcrTarget -and $ext -eq 'pdf' -and ($UseGemini -or $UseVision) -and (Get-EbookOCRProvider) -eq 'local') {
        try {
            $ocrTargetDefault = Get-EbookOcrDefaultTarget
        } catch {
            Write-EbookLog "Kindle: ocr-target refused reason=config_error -- $($_.Exception.Message) -- nothing started" -Level ERROR
            return $failResult
        }
        if ($ocrTargetDefault) {
            $OcrTarget = $ocrTargetDefault.Target
            Write-EbookLog "Kindle: ocr-target default target=$OcrTarget source=$($ocrTargetDefault.Source)"
        } elseif ($routedOcr) {
            # EB-394: the default is 'none' (or the harness pin). A routed book is never read by a machine nobody named.
            Write-EbookLog 'Kindle: route refused reason=route:no_target -- this PDF has no text layer and no OCR machine is set (llm.ocr.default_target or EBOOK_OCR_DEFAULT_TARGET is none); pass -OcrTarget r9700 or -OcrTarget spark, or -NoAutoOcr to convert from the text layer. nothing started' -Level ERROR
            return $failResult
        }
    }
    $ocrDefaultHint = {
        if ($ocrTargetDefault) {
            $other = if ($OcrTarget -eq 'spark') { 'r9700' } else { 'spark' }
            Write-EbookLog "Kindle: $OcrTarget is the default OCR machine ($($ocrTargetDefault.Source)); to convert on the $other instead, pass -OcrTarget $other" -Level WARN
        }
        if ($routedOcr) {
            Write-EbookLog 'Kindle: this PDF was routed to whole-book OCR because it has no text layer; -NoAutoOcr converts it from the text layer instead (Tesseract fallback)' -Level WARN
        }
    }

    if ($OcrTarget) {
        if ($ext -ne 'pdf') {
            Write-EbookLog 'Kindle: -OcrTarget requires a PDF input' -Level ERROR
            return $failResult
        }
        if ($OcrTarget -eq 'spark') {
            # R13: a file from the unsorted intake pile never goes to the Spark. Refused before the resolver is asked.
            $inputCheck = Invoke-LlmTargetCli -Command 'check-input' -CliArgs @('--path', $InputFile)
            if ($inputCheck.ExitCode -ne 0 -or -not $inputCheck.Result -or $inputCheck.Result.ok -ne $true) {
                Write-EbookLog "Kindle: ocr-target refused target=spark reason=$(Get-LlmTargetRefusalReason $inputCheck) -- nothing started" -Level ERROR
                & $ocrDefaultHint
                return $failResult
            }
        }
        $resolved = Invoke-LlmTargetCli -Command 'resolve' -CliArgs @('--task', 'ocr', '--target', $OcrTarget)
        if ($resolved.ExitCode -ne 0 -or -not $resolved.Result -or $resolved.Result.ok -ne $true) {
            Write-EbookLog "Kindle: ocr-target refused target=$OcrTarget reason=$(Get-LlmTargetRefusalReason $resolved) -- nothing started" -Level ERROR
            & $ocrDefaultHint
            return $failResult
        }
        $resolution = $resolved.Result
        if ($OcrTarget -eq 'spark') {
            $pinOk = $resolution.directed -eq $true -and $resolution.identity_sha -and $resolution.run_id -and
                     $resolution.base_url -and $resolution.model -and $resolution.n_ctx
            if (-not $pinOk) {
                Write-EbookLog 'Kindle: ocr-target refused target=spark reason=incomplete_resolution -- nothing started' -Level ERROR
                & $ocrDefaultHint
                return $failResult
            }
            $ocrTargetPin = @{ Sha = [string]$resolution.identity_sha; RunId = [string]$resolution.run_id }
            $ocrTargetEnv = [ordered]@{
                LOCAL_LLM_BASE_URL     = [string]$resolution.base_url
                LOCAL_LLM_VISION_MODEL = [string]$resolution.model
                LOCAL_LLM_N_CTX        = [string]$resolution.n_ctx
                EBOOK_OCR_PROVIDER     = 'local'   # a .env file must not turn the Spark job into a paid one
                EBOOK_OCR_TARGET       = 'spark'   # EB-413: the child stops instead of using other text
                EBOOK_OCR_TARGET_IDENTITY = [string]$resolution.identity_sha   # saved pages belong to this build
            }
            $NoCache = $true   # a cache hit would silently skip the machine that was asked for
            Write-EbookLog "Kindle: ocr-target start target=spark identity_sha=$($resolution.identity_sha) run_id=$($resolution.run_id) base_url=$($resolution.base_url) model=$($resolution.model) n_ctx=$($resolution.n_ctx)"
        } else {
            $seenSha = if ($resolution.identity_sha) { $resolution.identity_sha } else { 'unknown' }
            $seenWhy = if ($resolution.identity_reason) { " identity_reason=$($resolution.identity_reason)" } else { '' }
            $ocrTargetEnv = [ordered]@{ EBOOK_OCR_TARGET = 'r9700' }   # routing is unchanged; a failure must not be hidden
            Write-EbookLog "Kindle: ocr-target start target=r9700 identity_sha=$seenSha$seenWhy"
        }
    }

    $outFmt   = $cfg.kindle.output_format          # 'kfx' or 'azw3'
    $stem     = [System.IO.Path]::GetFileNameWithoutExtension($InputFile)
    $fileName = [System.IO.Path]::GetFileName($InputFile)

    # Cache check — skip conversion if book was already processed successfully
    if ($NoCache) {
        Write-EbookLog "Kindle: cache BYPASSED (-NoCache flag)"
    } elseif ($Title -or $Author -or $Year) {
        Write-EbookLog "Kindle: cache BYPASSED (title, author or year given)"
    } else {
        try {
            $python    = $cfg.paths.python
            $toolsDir  = Join-Path $script:ModuleRoot 'tools'
            $cacheThreshold = if ($cfg.visual_qa.pass_threshold) { $cfg.visual_qa.pass_threshold } else { 70 }
            $safeFileName = $fileName -replace "'", "''"
            $safeInputPath = $InputFile -replace "'", "''"

            # Two-phase cache check: first ANY record (min_score=0), then qualifying
            $cacheScript = @"
import sys, json
sys.path.insert(0, r'$toolsDir')
from pattern_db import get_cached_result
any_result = get_cached_result(filename='$safeFileName', source_file_path=r'$safeInputPath', min_score=0)
good_result = get_cached_result(filename='$safeFileName', source_file_path=r'$safeInputPath', min_score=$cacheThreshold)
output = {}
if good_result:
    output['hit'] = True
    output['score'] = good_result.get('vqa_score')
    output['output_path'] = good_result.get('output_file_path', '')
elif any_result:
    output['hit'] = False
    output['exists'] = True
    output['best_score'] = any_result.get('vqa_score')
else:
    output['hit'] = False
    output['exists'] = False
print(json.dumps(output))
"@
            $cacheCheck = & $python -c $cacheScript 2>$null

            if ($cacheCheck) {
                $cached = $cacheCheck | ConvertFrom-Json

                if ($cached.hit) {
                    Write-EbookLog "Kindle: cache HIT -- '$fileName' was previously converted (score: $($cached.score)/100)" -Level SUCCESS
                    Write-EbookLog "Kindle: cached output at: $($cached.output_path)"
                    Write-EbookLog "Kindle: use -NoCache to force re-conversion"
                    $cachedScore = if ($cached.score) { [int]$cached.score } else { 0 }
                    return @{ Success = $true; OutputPath = $cached.output_path; QualityScore = $cachedScore; QualityStatus = 'UNKNOWN'; CategoryScores = $null; VqaReportPath = $null; Route = $route; RouteReason = $routeReason; HiddenTextShare = $failResult.HiddenTextShare }
                } elseif ($cached.exists) {
                    if ($null -ne $cached.best_score -and $cached.best_score -gt 0) {
                        Write-EbookLog "Kindle: cache miss -- best prior score $($cached.best_score)/100 is below threshold $cacheThreshold for '$fileName'"
                    } else {
                        Write-EbookLog "Kindle: cache miss -- prior conversion exists but has no VQA score for '$fileName'"
                    }
                } else {
                    Write-EbookLog "Kindle: cache miss -- no prior conversion found for '$fileName'"
                }
            } else {
                Write-EbookLog "Kindle: cache miss -- no qualifying prior conversion found for '$fileName'"
            }
        } catch {
            # Cache check failed — continue with normal conversion (non-blocking)
            Write-EbookLog "Kindle: cache check failed (continuing with conversion) -- $_" -Level WARN
        }
    }

    # ── Early metadata capture ────────────────────────────────────
    $metaTempFile = Join-Path (Resolve-ProjectPath 'processing') "ebook_meta_$(Get-Random).json"
    $titleHash = $null

    try {
        $python    = $cfg.paths.python
        $toolsDir  = Join-Path $script:ModuleRoot 'tools'
        $patternDb  = Join-Path $toolsDir 'pattern_db.py'

        # Step 1: Extract internal metadata from source file and store in database
        $extractArgs = "`"$patternDb`" extract-metadata --file `"$InputFile`" --output-file `"$metaTempFile`""
        $extractProc = Start-Process -FilePath $python -ArgumentList $extractArgs -PassThru -NoNewWindow -Wait

        $dbMeta = $null
        if (Test-Path $metaTempFile) {
            $dbMeta = Get-Content $metaTempFile -Raw | ConvertFrom-Json
            $titleHash = $dbMeta.title_hash
        }

        # Step 2: Merge filename-derived metadata (fills gaps the internal metadata missed)
        $fileMeta = Get-EbookMetadataFromFilename $fileName
        if ($fileMeta.Title -or $fileMeta.Authors) {
            $updateArgs = "`"$patternDb`" update-metadata"
            if ($titleHash) {
                $updateArgs += " --title-hash `"$titleHash`""
            } else {
                $hashTitle = if ($fileMeta.Title) { $fileMeta.Title } else { $stem }
                $updateArgs += " --title-hash `"$hashTitle`""
            }
            if ($fileMeta.Title) { $updateArgs += " --title `"$($fileMeta.Title -replace '"', "'")`"" }
            if ($fileMeta.Authors) { $updateArgs += " --authors `"$($fileMeta.Authors -replace '"', "'")`"" }
            if ($fileMeta.Publisher) { $updateArgs += " --publisher `"$($fileMeta.Publisher -replace '"', "'")`"" }
            if ($fileMeta.Year) { $updateArgs += " --year `"$($fileMeta.Year)`"" }
            if ($fileMeta.ISBN) { $updateArgs += " --isbn `"$($fileMeta.ISBN)`"" }
            $updateArgs += " --source-type filename_parser --output-file `"$metaTempFile`""
            Start-Process -FilePath $python -ArgumentList $updateArgs -NoNewWindow -Wait

            # Re-read the merged result
            if (Test-Path $metaTempFile) {
                $dbMeta = Get-Content $metaTempFile -Raw | ConvertFrom-Json
                $titleHash = $dbMeta.title_hash
            }
        }

        # Step 3: Build $meta from merged database metadata, filling gaps from filename
        if (-not $fileMeta) { $fileMeta = Get-EbookMetadataFromFilename $fileName }
        $meta = @{
            Title     = if ($dbMeta -and $dbMeta.title) { $dbMeta.title } else { $fileMeta.Title }
            Authors   = if ($dbMeta -and $dbMeta.authors) { $dbMeta.authors } else { $fileMeta.Authors }
            Publisher = if ($dbMeta -and $dbMeta.publisher) { $dbMeta.publisher } else { $fileMeta.Publisher }
            Year      = if ($dbMeta -and $dbMeta.year) { $dbMeta.year } else { $fileMeta.Year }
            ISBN      = if ($dbMeta -and $dbMeta.isbn) { $dbMeta.isbn } else { $fileMeta.ISBN }
        }

        Write-EbookLog "Kindle: metadata source -> $( if ($dbMeta.source_type) { $dbMeta.source_type } else { 'filename_parser' } )"
    }
    catch {
        Write-EbookLog "Kindle: metadata capture failed (non-blocking) -- $_" -Level WARN
        $fileMeta = Get-EbookMetadataFromFilename $fileName
        $meta = @{
            Title = $fileMeta.Title; Authors = $fileMeta.Authors
            Publisher = $fileMeta.Publisher; Year = $fileMeta.Year; ISBN = $fileMeta.ISBN
        }
    }
    finally {
        if (Test-Path $metaTempFile -ErrorAction SilentlyContinue) {
            Remove-Item $metaTempFile -Force -ErrorAction SilentlyContinue
        }
    }
    # What the caller states beats what the file claims about itself (EB-412)
    if ($Title)  { $meta.Title   = $Title }
    if ($Author) { $meta.Authors = $Author }
    if ($Year)   { $meta.Year    = $Year }

    $cleanStem = if ($meta.Title) {
        # Sanitize title for filesystem: remove illegal chars, brackets, colons
        ($meta.Title -replace '[\\/:*?"<>|]', '' -replace '[\(\)\[\]\{\}]', '' -replace '\s+', ' ').Trim()
    } else { $stem }

    # Further clean the stem: remove trailing noise like "libgen.li", hashes, underscores
    $cleanStem = $cleanStem -replace '\s*libgen[\.\s]?li\s*$', ''
    $cleanStem = $cleanStem -replace '\s*[0-9a-f]{20,}\s*$', ''
    $cleanStem = $cleanStem -replace "\s*Anna'?s?\s*Archive\s*$", ''
    $cleanStem = $cleanStem.Trim(' _-')

    # If we have author info, create "Title - Author" format for the filename
    if ($cleanStem -and $meta.Authors) {
        $cleanAuthors = $meta.Authors -replace '[\\/:*?"<>|]', '' -replace '[\(\)\[\]\{\}]', '' -replace '\s+', ' '
        $outName = "$cleanStem - $cleanAuthors"
    } else {
        $outName = $cleanStem
    }
    # Trim filename to 200 chars max to stay within Windows path limits
    if ($outName.Length -gt 200) { $outName = $outName.Substring(0, 200).TrimEnd(' -') }
    # Replace colons with dashes (belt-and-suspenders for metadata-derived titles)
    $outName = $outName -replace ':', ' -'
    # Clean libgen underscore-as-colon artifacts (e.g. "Title_ Subtitle" -> "Title - Subtitle")
    $outName = $outName -replace '_ ', ' - '
    $outFile = Join-Path $OutputDir "$outName.$outFmt"

    # For PDFs: extract clean text first, then convert the TXT
    $convertInput = $InputFile
    $tempDir      = $null
    $hintsJson    = $null
    $rawTextFile  = $null

    if ($ext -eq 'pdf') {
        Write-EbookLog "Kindle: extracting clean text from PDF (preserving full content)..."

        $python    = $cfg.paths.python
        $toolPath  = Join-Path $script:ModuleRoot 'tools' 'extract_tts_text.py'

        if (-not (Test-Path $toolPath)) {
            Write-EbookLog "Kindle: text extractor not found at $toolPath -- falling back to raw PDF" -Level WARN
        } else {
            # Create a temp folder for the extraction output
            $tempDir = Get-EbookTempPath -Prefix 'ebook_kindle'
            New-Item $tempDir -ItemType Directory -Force | Out-Null

            try {
                $env:PYTHONIOENCODING = 'utf-8'
                $pyLogId = [System.Guid]::NewGuid().ToString('N')
                $pyErrFile  = Join-Path $script:TempDir "kindle_py_err_$pyLogId.txt"
                $pyOutFile  = Join-Path $script:TempDir "kindle_py_out_$pyLogId.txt"
                $pySw       = [System.Diagnostics.Stopwatch]::StartNew()

                # Build argument list
                $pyArgs = "$toolPath --input `"$InputFile`" --mode kindle --output-dir `"$tempDir`""
                # Add HTML extraction flag if requested
                if ($UseHtmlExtraction) {
                    $pyArgs += " --html-extraction"
                }
                if ($ForceColumns) {
                    $pyArgs += " --force-columns"
                }
                # EB-394: -UseOCR no longer reaches the child. The extractor's own Tesseract fallback (SCRUM-148) reads
                # paths.tesseract from config, as it always has, for a book converted from its text layer.
                # Text QA uses llm.text (local by default). Credentials, when
                # explicitly needed, are inherited through the environment.
                # Only apply AI fixes when explicitly requested (fixes can alter content)
                if ($ApplyAIFixes) {
                    $pyArgs += " --apply-ai-fixes"
                    Write-EbookLog "Kindle: AI Quality Pass fix application ENABLED (experimental)" -Level WARN
                }

                # Skip footnote linking if profile/flag will strip them anyway
                $effectiveNoFootnotes = $NoFootnotes -or $Profile -in @('clean-read', 'text-only')
                if ($effectiveNoFootnotes) {
                    $pyArgs += " --skip-footnotes"
                }
                if ($NoCache) {
                    $pyArgs += " --no-cache"
                    if (-not $ocrFresh) { $pyArgs += " --reuse-ocr-pages" }
                }
                if ($UseVision) {
                    $pyArgs += " --use-vision --vision-cost-limit $VisionCostLimit"
                    Write-EbookLog "Kindle: OCR transcription ENABLED — provider=$(Get-EbookOCRProvider)"
                }
                if ($routedOcr) {
                    # EB-394: pins the local provider inside the child, after it has read .env.
                    $pyArgs += " --use-local-ocr"
                    Write-EbookLog "Kindle: OCR transcription ENABLED — provider=local (route=ocr)"
                } elseif ($UseGemini) {
                    $pyArgs += " --use-gemini --gemini-cost-limit $GeminiCostLimit"
                    Write-EbookLog "Kindle: OCR transcription ENABLED — provider=$(Get-EbookOCRProvider)"
                }
                if ($GeminiRemediate) {
                    $pyArgs += " --gemini-remediate"
                    Write-EbookLog "Kindle: OCR page remediation ENABLED — provider=$(Get-EbookOCRProvider)"
                }
                if ($OcrPages) {
                    $pyArgs += " --ocr-pages $($OcrPages -join ',')"
                    Write-EbookLog "Kindle: targeted OCR source pages: $($OcrPages -join ',')"
                }
                if ($OCRTable -and (Test-Path $OCRTable)) {
                    $pyArgs += " --ocr-table `"$OCRTable`""
                }
                if ($CompareExtractors) {
                    $pyArgs += " --compare-extractors"
                    Write-EbookLog "Kindle: multi-extractor comparison ENABLED"
                }

                # EB-407: the OCR target's LOCAL_LLM_* values exist only while this child runs.
                $ocrEnvPrior = if ($ocrTargetEnv) { Set-EbookOcrTargetEnv -Values $ocrTargetEnv } else { $null }
                try {
                    $pyProc = Start-Process -FilePath $python `
                                            -ArgumentList $pyArgs `
                                            -PassThru -NoNewWindow `
                                            -RedirectStandardOutput $pyOutFile `
                                            -RedirectStandardError $pyErrFile

                    while (-not $pyProc.HasExited) {
                        Start-Sleep -Seconds 3
                        Write-EbookLog "Kindle: extracting text... ($([math]::Round($pySw.Elapsed.TotalSeconds, 0))s elapsed)"
                    }
                    $pyProc.WaitForExit()   # ensures ExitCode is populated (PS 5.1 quirk)
                } finally {
                    if ($null -ne $ocrEnvPrior) { Restore-EbookOcrTargetEnv -Prior $ocrEnvPrior }
                }

                if ($pyProc.ExitCode -eq 0 -or $null -eq $pyProc.ExitCode) {
                    $ocrRemediation = Get-OcrRemediationFromLog -LogPath $pyOutFile
                    # Find the output file in the temp folder (HTML or TXT)
                    $tempOutput = Get-ChildItem -Path $tempDir -Include '*.html','*.txt' -File -Recurse | Select-Object -First 1
                    if ($tempOutput) {
                        $txtSizeKB = [math]::Round($tempOutput.Length / 1KB, 0)
                        $extType = if ($tempOutput.Extension -eq '.html') { 'HTML' } else { 'text' }
                        Write-EbookLog "Kindle: extracted $txtSizeKB KB of clean $extType in $([math]::Round($pySw.Elapsed.TotalSeconds, 1))s" -Level SUCCESS
                        $stepTimings['TextExtraction'] = [math]::Round($pySw.Elapsed.TotalSeconds, 1)
                        $convertInput = $tempOutput.FullName
                        if ($OcrTarget) { $ocrBook = Get-OcrBookFromLog -LogPath $pyOutFile }
                        Write-OcrLayoutSummary -Layout (Get-OcrBookFromLog -LogPath $pyOutFile -Part ocr_layout)
                    } elseif ($OcrTarget) {
                        $ocrTargetFailure = 'no_output_file'
                    } else {
                        Write-EbookLog "Kindle: extraction produced no output file -- using raw PDF" -Level WARN
                    }
                } else {
                    if ($OcrTarget) {
                        $ocrTargetFailure = "extraction_exit_$($pyProc.ExitCode)"
                        Write-EbookLog "Kindle: text extraction failed (exit $($pyProc.ExitCode))" -Level WARN
                    } else {
                        Write-EbookLog "Kindle: text extraction failed (exit $($pyProc.ExitCode)) -- using raw PDF" -Level WARN
                    }
                    if (Test-Path $pyErrFile) {
                        $lastLines = Get-Content $pyErrFile -Tail 3 -ErrorAction SilentlyContinue
                        foreach ($line in $lastLines) { if ($line.Trim()) { Write-EbookLog "Kindle:   $line" -Level WARN } }
                    }
                }
            }
            catch {
                if ($OcrTarget) {
                    $ocrTargetFailure = 'extraction_exception'
                    Write-EbookLog "Kindle: text extraction exception -- $_" -Level WARN
                } else {
                    Write-EbookLog "Kindle: text extraction exception -- $_ -- using raw PDF" -Level WARN
                }
            }
        }

        # EB-413: a job that named its OCR machine never goes on with text from somewhere else.
        if ($OcrTarget -and -not $ocrTargetFailure -and ($UseGemini -or $UseVision) -and -not ($ocrBook.pages -gt 0)) {
            $ocrTargetFailure = 'no_ocr_result'
        }
        if ($ocrTargetFailure) {
            Stop-EbookOcrTargetJob -Target $OcrTarget -Outcome failed -Reason $ocrTargetFailure -CleanupPath $tempDir
            return $failResult
        }

        # Pass 2: Claude-assisted chapter detection (works with all extraction paths)
        $claudeSw = [System.Diagnostics.Stopwatch]::StartNew()
        if (($UseClaudeChapters -or $ChapterHintsFile) -and $ext -eq 'pdf' -and $convertInput -and (Test-Path $convertInput)) {
            # Check if bookmarks were already used in Pass 1
            $bookmarksUsed = $false
            $pyOutContent = if (Test-Path $pyOutFile) { Get-Content $pyOutFile -Raw -ErrorAction SilentlyContinue } else { '' }
            if ($pyOutContent -match 'Auto-escalating to Tier 2') {
                Write-EbookLog "Kindle: auto-escalated to Tesseract OCR (poor text quality detected)"
            }
            if ($pyOutContent -match 'STEP 1 \(VISION\)') {
                Write-EbookLog "Kindle: Claude Vision (Tier 3) transcription completed"
            }
            if ($pyOutContent -match 'EXTRACTION CACHE HIT') {
                Write-EbookLog "Kindle: served from extraction cache (instant)"
            }
            if ($pyOutContent -match 'Placed (\d+) bookmarks as chapter headings') {
                $bookmarksUsed = $true
                if ($UseClaudeChapters) {
                    Write-EbookLog "Kindle: PDF bookmarks placed $($Matches[1]) headings -- -UseClaudeChapters overrides, running font+Claude detection anyway"
                } else {
                    Write-EbookLog "Kindle: PDF bookmarks placed $($Matches[1]) chapter headings -- skipping Claude detection"
                }
            }

            if (-not $bookmarksUsed -or $UseClaudeChapters) {
                # Determine chapter hints: use provided file, or call Claude to detect
                $hintsJson = $null

                if ($ChapterHintsFile -and (Test-Path $ChapterHintsFile)) {
                    # Pre-built hints file provided — skip Claude API call
                    $hintsJson = $ChapterHintsFile
                    Write-EbookLog "Kindle: using pre-built chapter hints: $ChapterHintsFile"
                }
                else {
                    Write-EbookLog 'Kindle: pass 2 -- sending text to the configured LLM for chapter detection...'

                    # Extract raw text from first 30 pages of original PDF (includes TOC)
                    $rawTextFile = Join-Path $script:TempDir ('raw_toc_kindle_{0}.txt' -f [System.IO.Path]::GetRandomFileName())
                    $extractCmd = @"
from pypdf import PdfReader
r = PdfReader(r'$InputFile')
pages = min(30, len(r.pages))
text = '\n'.join(p.extract_text() or '' for p in r.pages[:pages])
with open(r'$rawTextFile', 'w', encoding='utf-8') as f:
    f.write(text)
"@
                    & $python -c $extractCmd 2>$null

                    if (Test-Path $rawTextFile) {
                        $rawText = Get-Content $rawTextFile -Raw -Encoding UTF8
                        Remove-Item $rawTextFile -Force
                        $rawTextFile = $null
                        Write-EbookLog "Kindle: extracted raw text from first 30 PDF pages for TOC detection"

                        $cleanedText = Get-Content $convertInput -Raw -Encoding UTF8
                        $combinedText = $rawText + "`n`n--- CLEANED BODY TEXT FOLLOWS ---`n`n" + $cleanedText
                        $chapters = Get-ChapterStructure -TextContent $combinedText -InputFile $InputFile
                    } else {
                        Write-EbookLog "Kindle: could not extract raw PDF text -- falling back to cleaned text" -Level WARN
                        $cleanedText = Get-Content $convertInput -Raw -Encoding UTF8
                        $chapters = Get-ChapterStructure -TextContent $cleanedText -InputFile $InputFile
                    }

                    if ($chapters -and $chapters.Count -gt 0) {
                        # Per-heading insertion for HTML output
                        if ($convertInput -like '*.html') {
                            $htmlContent = Get-Content $convertInput -Raw -Encoding UTF8
                            $headingUpdate = Update-HtmlChapterHeadings -HtmlContent $htmlContent -Chapters $chapters
                            $htmlContent = $headingUpdate.HtmlContent
                            if ($headingUpdate.Inserted -gt 0 -or $headingUpdate.Promoted -gt 0) {
                                Set-Content $convertInput -Value $htmlContent -Encoding UTF8
                            }
                        }
                        else {
                            # TXT output: check if headings exist as Markdown headings (# / ## / ###)
                            if (-not $cleanedText) { $cleanedText = Get-Content $convertInput -Raw -Encoding UTF8 }
                            $txtLines = $cleanedText -split "`r?`n"
                            $missingCount = 0
                            $insertedMd   = 0

                            foreach ($ch in $chapters) {
                                $title = $ch.title.Trim()
                                $titleUpper = $title.ToUpper()
                                $escapedTitle = [regex]::Escape($titleUpper)
                                $level = $ch.level
                                $mdPrefix = switch ($level) {
                                    1 { '# ' }
                                    2 { '## ' }
                                    3 { '### ' }
                                    default { '## ' }
                                }

                                # Check if it already exists as a Markdown heading
                                $alreadyHeading = $false
                                foreach ($line in $txtLines) {
                                    if ($line.Trim() -match "^#{1,3}\s+" -and $line.Trim().ToUpper() -match $escapedTitle) {
                                        $alreadyHeading = $true
                                        break
                                    }
                                }

                                if ($alreadyHeading) { continue }

                                # Title exists as plain text — convert to Markdown heading
                                $foundPlain = $false
                                for ($li = 0; $li -lt $txtLines.Count; $li++) {
                                    if ($txtLines[$li].Trim().ToUpper() -match "^$escapedTitle$") {
                                        $txtLines[$li] = "$mdPrefix$title"
                                        $insertedMd++
                                        $foundPlain = $true
                                        break
                                    }
                                }

                                if (-not $foundPlain) {
                                    $missingCount++
                                }
                            }

                            # Write back if we inserted any Markdown headings
                            if ($insertedMd -gt 0) {
                                $cleanedText = $txtLines -join "`r`n"
                                Set-Content $convertInput -Value $cleanedText -Encoding UTF8
                                Write-EbookLog "Kindle: converted $insertedMd heading(s) to Markdown format" -Level SUCCESS
                            }

                            if ($missingCount -gt 0) {
                                $hintsJson = Join-Path $script:TempDir ('kindle_hints_{0}.json' -f [System.IO.Path]::GetRandomFileName())
                                $chapters | ConvertTo-Json -Depth 3 | Set-Content $hintsJson -Encoding UTF8
                                Write-EbookLog "Kindle: $missingCount of $($chapters.Count) headings not found in text -- writing hints for pass 2"
                            } elseif ($insertedMd -eq 0) {
                                Write-EbookLog "Kindle: all $($chapters.Count) Claude chapters already have Markdown heading format -- no changes needed"
                            }
                        }
                    } else {
                        Write-EbookLog 'Kindle: Claude returned no chapters -- keeping pass 1 output' -Level WARN
                    }
                }

                # Re-run extraction with chapter hints (if we have any to apply)
                if ($hintsJson -and (Test-Path $hintsJson)) {
                    Write-EbookLog "Kindle: re-extracting with chapter hints..."

                    # Build pass 2 args preserving extraction path flags from pass 1
                    $pass2Args = "$toolPath --input `"$InputFile`" --mode kindle --output-dir `"$tempDir`" --quiet --chapter-hints `"$hintsJson`""
                    if ($UseHtmlExtraction) { $pass2Args += " --html-extraction" }
                    if ($ForceColumns)      { $pass2Args += " --force-columns" }
                    # EB-413: without these a directed job's second pass would rebuild the book with Tesseract.
                    # Pass 1 has just saved the pages, so this reads nothing again.
                    if ($ocrTargetEnv -and $routedOcr) { $pass2Args += " --use-local-ocr --reuse-ocr-pages" }
                    elseif ($ocrTargetEnv -and $UseGemini) { $pass2Args += " --use-gemini --reuse-ocr-pages" }
                    elseif ($ocrTargetEnv -and $UseVision) { $pass2Args += " --use-vision --reuse-ocr-pages" }

                    # EB-407: the same scoping for the re-extraction child.
                    $ocrEnvPrior2 = if ($ocrTargetEnv) { Set-EbookOcrTargetEnv -Values $ocrTargetEnv } else { $null }
                    try {
                        $pyProc2 = Start-Process -FilePath $python `
                                                 -ArgumentList $pass2Args `
                                                 -PassThru -NoNewWindow `
                                                 -RedirectStandardOutput $pyOutFile `
                                                 -RedirectStandardError $pyErrFile

                        while (-not $pyProc2.HasExited) {
                            Start-Sleep -Seconds 3
                            Write-EbookLog "Kindle: re-extracting with hints... ($([math]::Round($pySw.Elapsed.TotalSeconds, 0))s elapsed)"
                        }
                        $pyProc2.WaitForExit()
                    } finally {
                        if ($null -ne $ocrEnvPrior2) { Restore-EbookOcrTargetEnv -Prior $ocrEnvPrior2 }
                    }

                    if ($pyProc2.ExitCode -eq 0 -or $null -eq $pyProc2.ExitCode) {
                        $tempOutput2 = Get-ChildItem -Path $tempDir -Include '*.html','*.txt' -File -Recurse |
                                       Sort-Object LastWriteTime -Descending | Select-Object -First 1
                        if ($tempOutput2) {
                            $convertInput = $tempOutput2.FullName
                            Write-EbookLog "Kindle: pass 2 done -- updated input for Calibre" -Level SUCCESS
                        }
                    } else {
                        Write-EbookLog "Kindle: pass 2 failed -- keeping pass 1 output" -Level WARN
                    }
                }
            }
        }
        if ($UseClaudeChapters -or $ChapterHintsFile) {
            $stepTimings['ClaudeChapters'] = [math]::Round($claudeSw.Elapsed.TotalSeconds, 1)
        }
    }

    # For EPUBs: extract and merge chapter HTML (unless -DirectConversion forces passthrough)
    if ($ext -eq 'epub' -and -not $DirectConversion) {
        Write-EbookLog "Kindle: extracting HTML from EPUB (preserving formatting)..."

        $python   = $cfg.paths.python
        $toolPath = Join-Path $script:ModuleRoot 'tools' 'extract_tts_text.py'

        if (Test-Path $toolPath) {
            $tempDir = Get-EbookTempPath -Prefix 'ebook_kindle'
            New-Item $tempDir -ItemType Directory -Force | Out-Null

            try {
                $env:PYTHONIOENCODING = 'utf-8'
                $pyErrFile = Get-EbookTempPath -Prefix 'kindle_epub_err' -Extension '.txt'
                $pyOutFile = Get-EbookTempPath -Prefix 'kindle_epub_out' -Extension '.txt'
                $pySw      = [System.Diagnostics.Stopwatch]::StartNew()

                $pyArgs = "$toolPath --input `"$InputFile`" --mode kindle --output-dir `"$tempDir`" --epub-html"

                # Skip footnote linking if profile/flag will strip them anyway
                $effectiveNoFootnotes = $NoFootnotes -or $Profile -in @('clean-read', 'text-only')
                if ($effectiveNoFootnotes) {
                    $pyArgs += " --skip-footnotes"
                }
                if ($NoCache) {
                    $pyArgs += " --no-cache"
                }

                $pyProc = Start-Process -FilePath $python `
                                        -ArgumentList $pyArgs `
                                        -PassThru -NoNewWindow `
                                        -RedirectStandardOutput $pyOutFile `
                                        -RedirectStandardError $pyErrFile

                while (-not $pyProc.HasExited) {
                    Start-Sleep -Seconds 3
                    Write-EbookLog "Kindle: extracting EPUB HTML... ($([math]::Round($pySw.Elapsed.TotalSeconds, 0))s elapsed)"
                }
                $pyProc.WaitForExit()

                if ($pyProc.ExitCode -eq 0 -or $null -eq $pyProc.ExitCode) {
                    $htmlFile = Get-ChildItem -Path $tempDir -Filter '*.html' -File | Select-Object -First 1
                    if ($htmlFile) {
                        $convertInput   = $htmlFile.FullName
                        $extractionPath = 'epub_html'
                        $txtSizeKB = [math]::Round($htmlFile.Length / 1KB, 0)
                        Write-EbookLog "Kindle: extracted $txtSizeKB KB of HTML from EPUB in $([math]::Round($pySw.Elapsed.TotalSeconds, 1))s" -Level SUCCESS
                        $stepTimings['EpubExtraction'] = [math]::Round($pySw.Elapsed.TotalSeconds, 1)

                        # Parse JSON output for cover image path
                        if (Test-Path $pyOutFile) {
                            $pyOutLines = Get-Content $pyOutFile -ErrorAction SilentlyContinue
                            foreach ($outLine in $pyOutLines) {
                                if ($outLine -match '^\s*\{.*"cover_image"') {
                                    try {
                                        $epubResult = $outLine | ConvertFrom-Json
                                        if ($epubResult.cover_image -and (Test-Path $epubResult.cover_image)) {
                                            $coverImage = $epubResult.cover_image
                                            $coverSizeKB = [math]::Round((Get-Item $coverImage).Length / 1KB, 0)
                                            Write-EbookLog "Kindle: EPUB cover image found ($coverSizeKB KB)"
                                        }
                                    } catch {
                                        # JSON parse failed -- not critical
                                    }
                                    break
                                }
                            }
                        }
                    } else {
                        Write-EbookLog "Kindle: EPUB HTML extraction produced no output -- falling back to direct conversion" -Level WARN
                    }
                } else {
                    Write-EbookLog "Kindle: EPUB HTML extraction failed (exit $($pyProc.ExitCode)) -- falling back to direct conversion" -Level WARN
                    if (Test-Path $pyErrFile) {
                        $lastLines = Get-Content $pyErrFile -Tail 3 -ErrorAction SilentlyContinue
                        foreach ($line in $lastLines) { if ($line.Trim()) { Write-EbookLog "Kindle:   $line" -Level WARN } }
                    }
                }
            }
            catch {
                Write-EbookLog "Kindle: EPUB extraction error -- $_ -- falling back to direct conversion" -Level WARN
            }
            finally {
                foreach ($f in @($pyErrFile, $pyOutFile)) {
                    if ($f -and (Test-Path $f)) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
                }
            }
        }
    }

    # EPUB chapter detection: run after EPUB HTML extraction
    if ($ext -eq 'epub' -and ($UseClaudeChapters -or $ChapterHintsFile) -and $convertInput -and (Test-Path $convertInput) -and $convertInput -like '*.html') {
        $cfg    = Get-EbookConfig
        $python = $cfg.paths.python

        # Early-exit: skip Claude if HTML already has sufficient chapter headings
        $epubHtml = Get-Content $convertInput -Raw -Encoding UTF8
        $existingH1 = [regex]::Matches($epubHtml, '(?s)<h1[^>]*>(.+?)</h1>')
        $backMatterKeywords = @('Notes','Bibliography','Index','Appendix','Glossary',
                                'References','Further Reading','Works Cited')
        $nonBackMatter = @($existingH1 | Where-Object {
            $text = $_.Groups[1].Value
            $isBM = $false
            foreach ($kw in $backMatterKeywords) {
                if ($text -match "^$kw$") { $isBM = $true; break }
            }
            -not $isBM
        })

        if ($nonBackMatter.Count -ge 5) {
            Write-EbookLog "Kindle: EPUB has $($nonBackMatter.Count) non-back-matter h1 headings -- skipping Claude chapter detection"
        } else {
            Write-EbookLog "Kindle: EPUB needs chapter detection ($($nonBackMatter.Count) non-back-matter h1 found)..."
            $epubText = Get-Content $convertInput -Raw -Encoding UTF8
            $chapters = Get-ChapterStructure -TextContent $epubText -InputFile $InputFile

            if ($chapters -and $chapters.Count -gt 0) {
                $htmlContent = Get-Content $convertInput -Raw -Encoding UTF8
                $insertedCount = 0
                $skippedCount  = 0

                foreach ($ch in $chapters) {
                    $title = $ch.title.Trim()
                    $level = $ch.level
                    $tag   = switch ($level) {
                        1 { 'h1' }
                        2 { 'h2' }
                        3 { 'h3' }
                        default { 'h2' }
                    }

                    $escapedTitle = [regex]::Escape($title)
                    if ($htmlContent -match "<h[123][^>]*>\s*$escapedTitle\s*</h[123]>") {
                        $skippedCount++
                        continue
                    }

                    $pattern = "(<(?:p|div)[^>]*>)\s*$escapedTitle\s*(</(?:p|div)>)"
                    $rx = [regex]::new($pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
                    if ($rx.IsMatch($htmlContent)) {
                        $htmlContent = $rx.Replace($htmlContent, "<$tag>$title</$tag>", 1)
                        $insertedCount++
                        continue
                    }

                    $words = $title -split '\s+'
                    if ($words.Count -ge 5) {
                        $fuzzyPrefix = [regex]::Escape(($words[0..4]) -join ' ')
                        $fuzzyPattern = "(<(?:p|div)[^>]*>)\s*($fuzzyPrefix[^<]*)\s*(</(?:p|div)>)"
                        $rxFuzzy = [regex]::new($fuzzyPattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
                        if ($rxFuzzy.IsMatch($htmlContent)) {
                            $htmlContent = $rxFuzzy.Replace($htmlContent, "<$tag>$title</$tag>", 1)
                            $insertedCount++
                            continue
                        }
                    }

                    Write-EbookLog "Kindle: heading not found in HTML: `"$title`"" -Level WARN
                }

                if ($insertedCount -gt 0) {
                    Set-Content $convertInput -Value $htmlContent -Encoding UTF8
                    Write-EbookLog "Kindle: inserted $insertedCount heading(s), skipped $skippedCount already present" -Level SUCCESS
                } else {
                    Write-EbookLog "Kindle: all $($chapters.Count) headings already present in EPUB HTML"
                }
            } else {
                Write-EbookLog 'Kindle: Claude returned no chapters for EPUB -- keeping extracted HTML' -Level WARN
            }
        }
    }

    # Extract cover image from first PDF page (EPUB cover is extracted above)
    if (-not $coverImage) { $coverImage = $null }
    $coverSw = [System.Diagnostics.Stopwatch]::StartNew()
    if ($ext -eq 'pdf') {
        try {
            $coverImage = Join-Path $script:TempDir ('ebook_cover_{0}.jpg' -f [System.IO.Path]::GetRandomFileName())

            # Find the poppler bin dir: paths.poppler when set, the legacy
            # tools\poppler folder, then pdftoppm on PATH on every platform
            # (SCRUM-331; Windows used to need the tools\poppler junction).
            $popplerBinDir = Resolve-PopplerBinDir -ConfiguredPath $cfg.paths.poppler

            if ($popplerBinDir) {
                Write-EbookLog "Kindle: using pdftoppm from $popplerBinDir"
                # Use a temp script + sys.argv to avoid Unicode filename issues in inline Python
                $coverScript = Get-EbookTempPath -Prefix 'ebook_extract_cover' -Extension '.py'
                @"
from pdf2image import convert_from_path
import sys, os
images = convert_from_path(sys.argv[1], first_page=1, last_page=1, dpi=300, fmt='jpeg', poppler_path=sys.argv[2])
if images:
    images[0].save(sys.argv[3], 'JPEG', quality=90)
    kb = os.path.getsize(sys.argv[3]) / 1024
    print(f'Cover: {images[0].size[0]}x{images[0].size[1]}, {kb:.0f} KB')
else:
    print('No pages rendered')
    sys.exit(1)
"@ | Set-Content $coverScript -Encoding UTF8

                # Copy PDF to safe temp path to avoid Unicode filename issues with poppler
                $safePdfCopy = Join-Path $script:TempDir ('ebook_cover_src_{0}.pdf' -f [System.IO.Path]::GetRandomFileName())
                Copy-Item $InputFile $safePdfCopy -Force

                $coverOutput = & $python $coverScript $safePdfCopy $popplerBinDir $coverImage 2>&1

                # Cleanup temp files
                Remove-Item $safePdfCopy -Force -ErrorAction SilentlyContinue
                Remove-Item $coverScript -Force -ErrorAction SilentlyContinue

                if (Test-Path $coverImage) {
                    $coverSizeKB = [math]::Round((Get-Item $coverImage).Length / 1KB, 0)
                    Write-EbookLog "Kindle: cover image extracted ($coverSizeKB KB)"
                    $stepTimings['CoverExtraction'] = [math]::Round($coverSw.Elapsed.TotalSeconds, 1)
                } else {
                    Write-EbookLog "Kindle: cover extraction returned no image -- $coverOutput" -Level WARN
                    $coverImage = $null
                }
            } else {
                Write-EbookLog "Kindle: pdftoppm not found (paths.poppler, tools\poppler, PATH) -- skipping cover extraction" -Level WARN
                $coverImage = $null
            }
        } catch {
            Write-EbookLog "Kindle: cover extraction failed -- $_" -Level WARN
            $coverImage = $null
        }
    }

    # ── Apply rule-based fixes to intermediate text ──────────────────────────
    if ($convertInput -and ($convertInput -ne $InputFile) -and (Test-Path $convertInput)) {
        try {
            $fixEngPath = Join-Path $script:ModuleRoot 'tools' 'fix_engine.py'
            if (Test-Path $fixEngPath) {
                $fixGuid     = [guid]::NewGuid().ToString('N')
                $fixStdout   = Join-Path $script:TempDir "fix_stdout_$fixGuid.txt"
                $fixStderr   = Join-Path $script:TempDir "fix_stderr_$fixGuid.txt"

                $fixArgs = "`"$fixEngPath`" --input `"$convertInput`""

                if ($VqaReportPath -and (Test-Path $VqaReportPath)) {
                    $fixArgs += " --vqa-report `"$VqaReportPath`""
                }

                $fixArgs += " --verbose"

                $fixProc = Start-Process -FilePath $python -ArgumentList $fixArgs `
                                         -NoNewWindow -Wait -PassThru `
                                         -RedirectStandardOutput $fixStdout `
                                         -RedirectStandardError $fixStderr

                if ($fixProc.ExitCode -ne 0) {
                    Write-EbookLog "Kindle: the clean-up pass failed (exit $($fixProc.ExitCode)); the book goes on without its corrections" -Level WARN
                }

                # Log fix engine stderr output
                if (Test-Path $fixStderr) {
                    $fixStderrContent = Get-Content $fixStderr -Raw -ErrorAction SilentlyContinue
                    foreach ($line in ($fixStderrContent -split "`n")) {
                        $trimmed = $line.Trim()
                        if ($trimmed) { Write-EbookLog "  $trimmed" }
                    }
                    Remove-Item $fixStderr -ErrorAction SilentlyContinue
                }

                # Parse JSON summary from stdout
                if (Test-Path $fixStdout) {
                    $fixStdoutContent = Get-Content $fixStdout -Raw -ErrorAction SilentlyContinue
                    Remove-Item $fixStdout -ErrorAction SilentlyContinue

                    if ($fixStdoutContent) {
                        try {
                            $fixResult = $fixStdoutContent | ConvertFrom-Json
                            if ($fixResult.total_fixes -gt 0) {
                                Write-EbookLog "Kindle: applied $($fixResult.total_fixes) rule-based fixes" -Level SUCCESS
                                $stepTimings['RuleBasedFixes'] = 'applied'
                            } else {
                                Write-EbookLog "Kindle: no rule-based fixes needed"
                            }
                        } catch { }
                    }
                }
            }
        } catch {
            # Fix engine failure is non-blocking
            Write-EbookLog "Kindle: fix engine failed (non-blocking) -- $_" -Level WARN
        }
    }

    # ── Apply content profile filter ──────────────────────────────────────────
    $needsFilter = ($Profile -ne 'full') -or $NoFootnotes -or $NoIndex -or $NoBibliography -or $NoHyperlinks -or $NoFrontMatter -or $NoBackMatter -or $NoImages -or $NoBlockQuotes
    # Only filter intermediate files (HTML/TXT), not the original source ebook
    if ($needsFilter -and $convertInput -and ($convertInput -ne $InputFile) -and (Test-Path $convertInput)) {
        try {
            $filterScript = Join-Path $script:ModuleRoot 'tools' 'filter_content.py'
            # Ensure $python is set (it's assigned in PDF/EPUB extraction blocks)
            if (-not $python) { $python = (Get-EbookConfig).paths.python }
            if (Test-Path $filterScript) {
                $filteredPath = [System.IO.Path]::ChangeExtension($convertInput, '.filtered' + [System.IO.Path]::GetExtension($convertInput))

                $filterArgs = "`"$filterScript`" --input `"$convertInput`" --output `"$filteredPath`""
                if ($Profile -ne 'full') { $filterArgs += " --profile $Profile" }
                if ($NoFootnotes)   { $filterArgs += " --no-footnotes" }
                if ($NoIndex)       { $filterArgs += " --no-index" }
                if ($NoBibliography) { $filterArgs += " --no-bibliography" }
                if ($NoHyperlinks)  { $filterArgs += " --no-hyperlinks" }
                if ($NoFrontMatter) { $filterArgs += " --no-front-matter" }
                if ($NoBackMatter)  { $filterArgs += " --no-back-matter" }
                if ($NoImages)      { $filterArgs += " --no-images" }
                if ($NoBlockQuotes) { $filterArgs += " --no-block-quotes" }

                Write-EbookLog "Kindle: filtering content (profile=$Profile)..."

                $filterGuid   = [guid]::NewGuid().ToString('N')
                $filterStdout = Join-Path $script:TempDir "filter_stdout_$filterGuid.txt"
                $filterStderr = Join-Path $script:TempDir "filter_stderr_$filterGuid.txt"

                $filterProc = Start-Process -FilePath $python -ArgumentList $filterArgs `
                                            -NoNewWindow -Wait -PassThru `
                                            -RedirectStandardOutput $filterStdout `
                                            -RedirectStandardError $filterStderr

                if ($filterProc.ExitCode -eq 0 -and (Test-Path $filteredPath)) {
                    # Parse JSON report from stdout
                    if (Test-Path $filterStdout) {
                        $filterReport = Get-Content $filterStdout -Raw -ErrorAction SilentlyContinue
                        Remove-Item $filterStdout -ErrorAction SilentlyContinue
                        if ($filterReport) {
                            try {
                                $filterJson = $filterReport | ConvertFrom-Json
                                $removedItems = ($filterJson.removed.PSObject.Properties | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ', '
                                if ($removedItems) {
                                    Write-EbookLog "Kindle: content filter removed: $removedItems ($($filterJson.size_reduction_percent)% size reduction)" -Level SUCCESS
                                }
                                $stepTimings['ContentFilter'] = "removed $removedItems ($($filterJson.size_reduction_percent)%)"
                            } catch { }
                        }
                    }
                    $convertInput = $filteredPath
                } else {
                    Write-EbookLog "Kindle: content filter failed (non-blocking, using unfiltered)" -Level WARN
                }

                # Clean up stderr
                if (Test-Path $filterStderr) {
                    $stderrContent = Get-Content $filterStderr -Raw -ErrorAction SilentlyContinue
                    if ($stderrContent -and $stderrContent.Trim()) {
                        Write-EbookLog "  Filter: $($stderrContent.Trim())" -Level WARN
                    }
                    Remove-Item $filterStderr -ErrorAction SilentlyContinue
                }
            }
        } catch {
            Write-EbookLog "Kindle: content filter failed (non-blocking) -- $_" -Level WARN
        }
    }

    # ── EB-407: per-job OCR target (end check) ────────────────────
    # The Spark answered only inside the extraction children above, and every route to the output folder
    # (Calibre KFX, the AZW3 fallback, the raw-PDF fallback, intermediates, EPUB, reports) comes after this
    # point. The served build must still be the one pinned at the start, or nothing is published.
    if ($ocrTargetPin) {
        $endCheck = Invoke-LlmTargetCli -Command 'check' -CliArgs @(
            '--target', 'spark', '--pin-sha', $ocrTargetPin.Sha, '--pin-run-id', $ocrTargetPin.RunId)
        if ($endCheck.ExitCode -ne 0 -or -not $endCheck.Result -or $endCheck.Result.ok -ne $true) {
            Stop-EbookOcrTargetJob -Target spark -Outcome refused -Reason (Get-LlmTargetRefusalReason $endCheck) `
                                   -CleanupPath @($tempDir, $hintsJson, $rawTextFile, $coverImage)
            return $failResult
        }
        Write-EbookLog "Kindle: ocr-target end target=spark result=ok identity_sha=$($ocrTargetPin.Sha) run_id=$($ocrTargetPin.RunId)$(if ($ocrBook) { " pages=$($ocrBook.pages) reused=$($ocrBook.reused)" })"
    } elseif ($OcrTarget -and $ocrBook) {
        Write-EbookLog "Kindle: ocr-target end target=$OcrTarget result=ok pages=$($ocrBook.pages) reused=$($ocrBook.reused)"
    }
    if ($OcrTarget -and -not $ocrBook) {
        Write-EbookLog "Kindle: ocr-target $OcrTarget was named, but no whole-book OCR ran: the text is the PDF's own or Tesseract's" -Level WARN
    }

    # EB-455: a fresh clone, a worktree or a new paths.kindle has no output folder yet, and Calibre does not make one.
    # Made here, not at the start, so that a refused job leaves nothing behind.
    if (-not (Test-Path -LiteralPath $OutputDir -PathType Container)) {
        try {
            New-Item -ItemType Directory -Path $OutputDir -Force -ErrorAction Stop | Out-Null
            # New-Item -Force gives neither a folder nor an error when a file stands in the path.
            if (-not (Test-Path -LiteralPath $OutputDir -PathType Container)) { throw 'a file stands in its path' }
            Write-EbookLog "Kindle: created the output folder $OutputDir"
        } catch {
            Write-EbookLog "Kindle: cannot create the output folder $OutputDir -- $($_.Exception.Message)" -Level ERROR
            foreach ($f in @($tempDir, $hintsJson, $rawTextFile, $coverImage)) {
                if ($f -and (Test-Path -LiteralPath $f)) { Remove-Item -LiteralPath $f -Recurse -Force -ErrorAction SilentlyContinue }
            }
            return $failResult
        }
    }

    # Run Calibre conversion
    Write-EbookLog "Kindle: converting '$fileName' -> .$outFmt via Calibre"

    # Build argument string with proper quoting for paths with spaces/special chars
    $argString = "`"$convertInput`" `"$outFile`""

    # Add configured options
    if ($cfg.kindle.calibre_options) {
        $argString += " $($cfg.kindle.calibre_options)"
    }

    # For HTML input, set up TOC detection from HTML heading tags
    if ($convertInput -like '*.html') {
        $argString += " --input-encoding utf-8"
        $htmlContent = Get-Content $convertInput -Raw -Encoding UTF8

        # Strip <a> tags from inside headings — they leak into Calibre's TOC as raw HTML
        $cleanedHeadings = [regex]::Replace($htmlContent, '(<h[123][^>]*>)\s*<a [^>]*>(.*?)</a>\s*(</h[123]>)', '$1$2$3', 'Singleline')
        if ($cleanedHeadings -ne $htmlContent) {
            $htmlContent = $cleanedHeadings
            Set-Content $convertInput -Value $htmlContent -Encoding UTF8 -NoNewline
            Write-EbookLog "Kindle: stripped <a> tags from headings (TOC cleanup)"
        }

        $hasH1 = $htmlContent -match '<h1[^>]*>'
        $hasH2 = $htmlContent -match '<h2[^>]*>'
        # h3 tags provide visual structure but are excluded from the Kindle TOC
        # to avoid E24011 nesting errors in Kindle Previewer's KFX conversion.

        # Smart TOC flag logic: Calibre's --level2-toc only works when level-2
        # entries have a parent level-1 entry ABOVE them in the document. For books
        # with no Parts (h1 is only back-matter like Notes/Bibliography), h2 chapters
        # are orphaned and dropped from the TOC. Fix: detect whether h1 tags appear
        # before h2 (real Part→Chapter hierarchy) or only after (back-matter).
        $tocArgs = ""
        if ($hasH1 -and $hasH2) {
            $firstH1Pos = $htmlContent.IndexOf('<h1')
            $firstH2Pos = $htmlContent.IndexOf('<h2')
            if ($firstH1Pos -ge 0 -and $firstH1Pos -lt $firstH2Pos) {
                # h1 before h2 = genuine Part/Chapter hierarchy
                $tocArgs = " --level1-toc `"//h:h1`" --level2-toc `"//h:h2`""
                Write-EbookLog "Kindle: using HTML input with h1 (Parts) + h2 (Chapters) TOC"
            } else {
                # h1 only after h2 (back matter) — combine as flat level1
                $tocArgs = " --level1-toc `"//h:h1|//h:h2`""
                Write-EbookLog "Kindle: using HTML input with h1+h2 flat TOC (h1 is back-matter only)"
            }
        } elseif ($hasH1) {
            $tocArgs = " --level1-toc `"//h:h1`""
            Write-EbookLog "Kindle: using HTML input with h1 TOC"
        } elseif ($hasH2) {
            $tocArgs = " --level1-toc `"//h:h2`""
            Write-EbookLog "Kindle: using HTML input with h2 TOC (no h1 found)"
        }
        $argString += $tocArgs

        # Start reading where the OCR page layout says the text begins (EB-412), else at the first
        # non-front-matter h2
        if ($htmlContent -match '<h[1-6][^>]* class="start-reading"') {
            $argString += " --start-reading-at `"//*[@class='start-reading']`""
            Write-EbookLog "Kindle: start reading at the heading marked by the OCR page layout"
        } elseif ($hasH2) {
            $fmPatterns = @('Front Matter', 'Contents', 'Table of Contents', 'Acknowledg', 'Foreword', 'Preface', 'Dedication', 'Copyright', 'Title', 'Notes', 'Further reading', 'Bibliography', 'Index', 'Appendix')
            $h2Matches = [regex]::Matches($htmlContent, '<h2[^>]*>([^<]+)</h2>')
            # Collect all h2 texts to detect duplicates (TOC entries repeat as real chapters)
            $allH2Texts = @()
            foreach ($m in $h2Matches) {
                $allH2Texts += $m.Groups[1].Value.Trim()
            }
            $startHeading = $null
            foreach ($m in $h2Matches) {
                $h2Text = $m.Groups[1].Value.Trim()
                # Skip known front/back matter headings
                $isFM = $false
                foreach ($pat in $fmPatterns) {
                    if ($h2Text -like "$pat*") { $isFM = $true; break }
                }
                if ($isFM) { continue }
                # Skip duplicate headings — TOC entries that repeat later as real chapters
                $dupeCount = ($allH2Texts | Where-Object { $_ -eq $h2Text }).Count
                if ($dupeCount -gt 1) { continue }
                $startHeading = $h2Text
                break
            }
            if (-not $startHeading -and $h2Matches.Count -gt 0) {
                $startHeading = $h2Matches[0].Groups[1].Value.Trim()
            }
            if ($startHeading) {
                $safeHeading = $startHeading -replace "'", "\\'" -replace '"', ''
                $argString += " --start-reading-at `"//h:h2[normalize-space()='$safeHeading']`""
                Write-EbookLog "Kindle: start reading at: '$startHeading'"
            }
        }
    }

    # For TXT input, add encoding and enable markdown heading detection
    elseif ($convertInput -like '*.txt') {
        $argString += " --input-encoding utf-8 --formatting-type markdown"
        # Check if the text has h1 headings (# Title) or only h2 (## Title)
        $txtContent = Get-Content $convertInput -Raw -Encoding UTF8
        $hasH1 = $txtContent -match '(?m)^# [^#]'
        $hasH2 = $txtContent -match '(?m)^## '
        $hasH3 = $txtContent -match '(?m)^### '
        $h3Str = if ($hasH3) { " --level3-toc `"//h:h3`"" } else { "" }
        $h3Label = if ($hasH3) { " + h3" } else { "" }
        if ($hasH1 -and $hasH2) {
            $argString += " --level1-toc `"//h:h1`" --level2-toc `"//h:h2`"$h3Str"
            Write-EbookLog "Kindle: using TXT input with UTF-8 + Markdown + 2-level TOC (h1 + h2$h3Label)"
        } elseif ($hasH2) {
            $argString += " --level1-toc `"//h:h2`"$h3Str"
            Write-EbookLog "Kindle: using TXT input with UTF-8 + Markdown + 1-level TOC (h2 only$h3Label)"
        } elseif ($hasH1) {
            $argString += " --level1-toc `"//h:h1`"$h3Str"
            Write-EbookLog "Kindle: using TXT input with UTF-8 + Markdown + 1-level TOC (h1 only$h3Label)"
        } else {
            Write-EbookLog "Kindle: using TXT input with UTF-8 + Markdown (no headings found for TOC)"
        }
        # Set "start reading at" landmark — first real chapter heading (after front matter)
        # Front matter sections (Title, Copyright, Acknowledgements, etc.) are h2 entries
        # nested under a synthetic "# Front Matter" h1, so we must skip past them.
        $fmPatterns = @('Title', 'Copyright', 'Acknowledg', 'Foreword', 'Preface', 'Dedication', 'Contents', 'Front Matter')
        $startHeading = $null
        if ($hasH1 -and $hasH2) {
            # 2-level book: find first h2 that isn't a front matter section.
            # Prefer the first NUMBERED chapter heading (## 1. ..., ## Chapter ...) if any exist.
            $firstNumbered = $null
            $firstNonFM = $null
            $inFrontMatter = $false
            foreach ($line in ($txtContent -split "`n")) {
                # Track whether we're inside a "# Front Matter" section
                if ($line -match '^# ([^#].+)') {
                    $inFrontMatter = ($Matches[1].Trim() -eq 'Front Matter')
                }
                if ($line -match '^## (.+)') {
                    $heading = $Matches[1].Trim()
                    # Skip h2 headings nested under "# Front Matter" (TOC entries, etc.)
                    if ($inFrontMatter) { continue }
                    # Check if numbered chapter
                    if (-not $firstNumbered -and $heading -match '^\d+[\.\):]?\s') {
                        if ($heading.Length -le 120 -and $heading -notmatch '"' -and $heading -notmatch ',$' -and ($heading -split '\s+').Count -le 12) {
                            $firstNumbered = $heading
                        }
                    }
                    # Check if non-FM
                    if (-not $firstNonFM) {
                        $isFM = $false
                        foreach ($pat in $fmPatterns) {
                            if ($heading -like "$pat*") { $isFM = $true; break }
                        }
                        if (-not $isFM) {
                            if ($heading.Length -le 120 -and $heading -notmatch '"' -and $heading -notmatch ',$' -and ($heading -split '\s+').Count -le 12) {
                                $firstNonFM = $heading
                            }
                        }
                    }
                }
            }
            # Use the first non-FM heading (respects document order).
            # Introduction, A Note, etc. that appear before numbered chapters
            # are content headings and should be the start-reading-at target.
            $chosen = if ($firstNonFM) { $firstNonFM } else { $firstNumbered }
            if ($chosen) {
                $safeHeading = $chosen -replace "'", "\\'" -replace '"', ''
                $startHeading = "//h:h2[normalize-space()='$safeHeading']"
                Write-EbookLog "Kindle: start reading at first content heading: '$chosen'"
            }
            if (-not $startHeading) {
                # All h2s are front matter — fall back to first h1 that isn't "Front Matter"
                foreach ($line in ($txtContent -split "`n")) {
                    if ($line -match '^# ([^#].+)') {
                        $heading = $Matches[1].Trim()
                        if ($heading -ne 'Front Matter') {
                            $safeHeading = $heading -replace "'", "\\'" -replace '"', ''
                            $startHeading = "//h:h1[normalize-space()='$safeHeading']"
                            Write-EbookLog "Kindle: start reading at first content part: '$heading'"
                            break
                        }
                    }
                }
            }
        } elseif ($hasH2) {
            $startHeading = "//h:h2[1]"
            Write-EbookLog "Kindle: start reading at first chapter heading"
        } elseif ($hasH1) {
            $startHeading = "//h:h1[1]"
            Write-EbookLog "Kindle: start reading at first part heading"
        }
        if ($startHeading) {
            $argString += " --start-reading-at `"$startHeading`""
        }
    }

    # Apply metadata from filename
    if ($meta.Title) {
        $safeTitle = $meta.Title -replace '"', "'"
        $argString += " --title `"$safeTitle`""
        Write-EbookLog "Kindle: title  -> $($meta.Title)"
    }
    if ($meta.Authors) {
        $safeAuthors = $meta.Authors -replace '"', "'"
        $argString += " --authors `"$safeAuthors`""
        Write-EbookLog "Kindle: author -> $($meta.Authors)"
    }
    if ($meta.Publisher) {
        $safePub = $meta.Publisher -replace '"', "'"
        $argString += " --publisher `"$safePub`""
        Write-EbookLog "Kindle: publisher -> $($meta.Publisher)"
    }
    if ($meta.Year) {
        $argString += " --pubdate `"$($meta.Year)-01-01`""
        Write-EbookLog "Kindle: year -> $($meta.Year)"
    }
    if ($meta.ISBN) {
        $argString += " --isbn `"$($meta.ISBN)`""
        Write-EbookLog "Kindle: ISBN -> $($meta.ISBN)"
    }
    # Always set language to English (can be made configurable later)
    $argString += " --language en"

    # EB-496: the source's SHA-256, taken once. The question below and the pattern database both go by it. By the
    # file's literal name: read as a pattern, "Vol [1].pdf" gives no digest, or that of "Vol 1.pdf" beside it.
    $sourceHash = ''
    try { $sourceHash = (Get-FileHash -LiteralPath $InputFile -Algorithm SHA256 -ErrorAction Stop).Hash } catch { }

    # EB-496: a cover Joe chose for this book takes the place of page 1, or of an EPUB's own (stage 2, Unit 8). It is
    # asked for only when the book goes into the Kindle folder of the settings, the folder the cover tool knows its
    # books by. The two are compared as full paths, without regard to case or a backslash at the end; a folder reached
    # through a junction or a substituted drive letter is another one. An output folder given from the current
    # location is read from PowerShell's location, as the rest of this function reads it, not from the process's.
    $coverAnswer = $null
    $kindleFolder = ''
    $outFolder = ''
    try {
        $kindleFolder = [System.IO.Path]::GetFullPath((Resolve-ProjectPath $cfg.paths.kindle)).TrimEnd('\', '/')
        $outFolder = [System.IO.Path]::GetFullPath(
            $PSCmdlet.GetUnresolvedProviderPathFromPSPath($OutputDir)).TrimEnd('\', '/')
    } catch { }
    if ($kindleFolder -and $outFolder -ieq $kindleFolder) {
        $chosenCopy = Get-EbookTempPath -Prefix 'ebook_chosen_cover' -Extension '.jpg'
        $question = @{ KindleDir = $outFolder; Name = [System.IO.Path]::GetFileName($outFile); CopyTo = $chosenCopy }
        if ($sourceHash) { $question.SourceSha256 = $sourceHash.ToLowerInvariant() }
        # The source brings a cover of its own: the one the extractor found in an EPUB, or whatever a file holds
        # that Calibre converts as it is (an EPUB given directly or after a failed extraction, a MOBI, a DOCX).
        # This module cannot see into such a file, so it counts as bringing one; a PDF and a text file have none.
        $convertedAsItIs = ($convertInput -eq $InputFile) -and ($ext -notin @('pdf', 'txt'))
        if (($ext -eq 'epub' -and $coverImage) -or $convertedAsItIs) { $question.SourceBringsCover = $true }
        $coverAnswer = Get-EbookChosenCover @question
        if ($coverAnswer.Use) {
            # The picture of page 1 that this module made is not needed. An EPUB's own cover file stays: the HTML may
            # link it, and it goes with the work folder.
            if ($ext -eq 'pdf' -and $coverImage -and (Test-Path -LiteralPath $coverImage)) {
                Remove-Item -LiteralPath $coverImage -Force -ErrorAction SilentlyContinue
            }
            $coverImage = $chosenCopy
            Write-EbookLog 'Kindle: chosen cover used'
        } elseif ($coverAnswer.Failed) {
            Write-EbookLog "Kindle: chosen cover not used reason=$($coverAnswer.Reason)" -Level WARN
        } else {
            Write-EbookLog "Kindle: chosen cover not used reason=$($coverAnswer.Reason)"
        }
    } else {
        Write-EbookLog 'Kindle: chosen cover not asked for: the output folder is not the Kindle folder of the settings'
    }

    # Add the cover: the chosen one, page 1 of a PDF, or an EPUB's own
    if ($coverImage -and (Test-Path $coverImage)) {
        $argString += " --cover `"$coverImage`""
        Write-EbookLog "Kindle: using $(if ($coverAnswer -and $coverAnswer.Use) { 'the chosen' } else { 'extracted' }) cover image"
    }

    Write-EbookLog "Kindle: calibre args: $argString"

    # Report the pictures the HTML uses and the files in the images folder beside it (EB-444)
    if ($convertInput -like '*.html') {
        $imageCount = Get-KindleImageCount -HtmlPath $convertInput
        if ($imageCount.Referenced -gt 0 -or $imageCount.Files -gt 0) {
            Write-EbookLog "Kindle: pictures used by the HTML: $($imageCount.Referenced); files in the images folder beside it: $($imageCount.Files)"
        }
        # Every step that changes the HTML is over: what a reader taps on must have its target (EB-514)
        $noteFault = Get-EbookNoteLinkFault -HtmlPath $convertInput
        if ($noteFault.Dead.Count -or $noteFault.Doubled.Count) {
            $some = { param($names) if ($names.Count) { " ($(@($names | Select-Object -First 3) -join ', ')$(if ($names.Count -gt 3) { ', ...' }))" } }
            Write-EbookLog ("Kindle: note links in the HTML for Calibre: $($noteFault.Dead.Count) lead nowhere$(& $some $noteFault.Dead), " +
                "$($noteFault.Doubled.Count) ids stand twice$(& $some $noteFault.Doubled)") -Level WARN
        }
    }

    try {
        # Use Start-Process to avoid PowerShell treating Calibre's stderr as exceptions
        $errFile   = Get-EbookTempPath -Prefix 'calibre_err' -Extension '.txt'
        $outLog    = Get-EbookTempPath -Prefix 'calibre_out' -Extension '.txt'

        # Snapshot existing KFX files so we can detect an unexpected-path output later
        # (filename prediction mismatch: code computes a different name than Calibre/KFX plugin uses)
        $existingKfxFiles = if (Test-Path $OutputDir) {
            @(Get-ChildItem -Path $OutputDir -Filter '*.kfx' -File -ErrorAction SilentlyContinue |
              Select-Object -ExpandProperty FullName)
        } else { @() }

        $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

        # EB-423: every Calibre step has a time limit. Kindle Previewer's own retry sometimes hangs; without a limit the
        # conversion waited for ever and never reached the AZW3 fallback, which works.
        $calibreLimit = Get-CalibreTimeLimit -InputPath $convertInput -Config $cfg
        $step = Invoke-CalibreStep -Calibre $calibre -ArgumentList $argString -StdOut $outLog -StdErr $errFile `
                                   -TimeLimitSec $calibreLimit -Step "$outFmt".ToUpper() -Progress 'converting'

        $elapsed   = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)
        $kfxFailed = $false

        if ($step.TimedOut) {
            # A step stopped part-way may have left a half-written book; it must never be published.
            if (Test-Path -LiteralPath $outFile) { Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue }
            if ($outFmt -eq 'kfx') {
                Write-EbookLog "Kindle: KFX conversion stopped at its time limit ($calibreLimit s) — trying AZW3 fallback" -Level WARN
                $kfxFailed = $true
            } else {
                Write-EbookLog "Kindle: Calibre stopped at its time limit ($calibreLimit s); no fallback for $outFmt" -Level ERROR
                return $failResult
            }
        } elseif ($step.ExitCode -eq 0 -or $null -eq $step.ExitCode) {
            if (-not (Test-Path $outFile)) {
                # Calibre exited OK but the file isn't at the expected path.
                # Check if the KFX plugin wrote to a different filename (sanitization mismatch).
                $newKfx = Get-ChildItem -Path $OutputDir -Filter '*.kfx' -File -ErrorAction SilentlyContinue |
                           Where-Object { $existingKfxFiles -notcontains $_.FullName } |
                           Sort-Object LastWriteTime -Descending |
                           Select-Object -First 1
                if ($newKfx) {
                    Write-EbookLog "Kindle: KFX at unexpected path: $($newKfx.FullName)" -Level WARN
                    Write-EbookLog "Kindle: renaming to expected path"
                    Rename-Item $newKfx.FullName $outFile -Force -ErrorAction SilentlyContinue
                }
                if (-not (Test-Path $outFile)) {
                    if ($outFmt -eq 'kfx') {
                        Write-EbookLog "Kindle: KFX missing after successful Calibre run — trying AZW3 fallback" -Level WARN
                        $kfxFailed = $true
                    } else {
                        Write-EbookLog "Kindle: Calibre exited OK but output file not found: $outFile" -Level ERROR
                        return $failResult
                    }
                }
            }
        } else {
            Write-EbookLog "Kindle: Calibre exited with code $($step.ExitCode)" -Level ERROR
            if (Test-Path $errFile) {
                $errText = Get-Content $errFile -Tail 50 -ErrorAction SilentlyContinue
                foreach ($line in $errText) {
                    if ($line.Trim()) { Write-EbookLog "[CALIBRE_STDERR] $line" -Level ERROR }
                }
            }
            if (Test-Path $outLog) {
                $outText = Get-Content $outLog -Tail 50 -ErrorAction SilentlyContinue
                foreach ($line in $outText) {
                    if ($line.Trim()) { Write-EbookLog "[CALIBRE_STDOUT] $line" -Level ERROR }
                }
            }
            if ($outFmt -eq 'kfx') {
                Write-EbookLog "Kindle: KFX conversion failed — trying AZW3 fallback" -Level WARN
                $kfxFailed = $true
            } else {
                return $failResult
            }
        }

        # AZW3 fallback: triggered when KFX is missing or Calibre exited non-zero
        if ($kfxFailed) {
            $azw3OutFile = [IO.Path]::ChangeExtension($outFile, 'azw3')
            $azw3Args   = $argString.Replace("`"$outFile`"", "`"$azw3OutFile`"")
            $stopwatch.Restart()

            $step2 = Invoke-CalibreStep -Calibre $calibre -ArgumentList $azw3Args -StdOut $outLog -StdErr $errFile `
                                        -TimeLimitSec $calibreLimit -Step 'AZW3 fallback' -Progress 'AZW3 fallback converting'
            $elapsed = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)

            if ($step2.TimedOut) {
                if (Test-Path -LiteralPath $azw3OutFile) { Remove-Item -LiteralPath $azw3OutFile -Force -ErrorAction SilentlyContinue }
                Write-EbookLog "Kindle: AZW3 fallback stopped at its time limit ($calibreLimit s); no book was made" -Level ERROR
                return $failResult
            }

            if (($step2.ExitCode -eq 0 -or $null -eq $step2.ExitCode) -and (Test-Path $azw3OutFile)) {
                Write-EbookLog "Kindle: AZW3 fallback succeeded" -Level SUCCESS
                $outFile = $azw3OutFile

                # Optional: try AZW3 -> KFX for better Kindle typography
                if ($outFmt -eq 'kfx') {
                    $kfxFromAzw3 = [System.IO.Path]::ChangeExtension($azw3OutFile, '.kfx')
                    Write-EbookLog "Kindle: attempting AZW3 -> KFX conversion for better typography..."
                    $stopwatch.Restart()
                    # Minimal args: Calibre embeds metadata in AZW3; the KFX plugin
                    # re-wraps it without needing profile/language flags from $argString.
                    $kfxArgs = "`"$azw3OutFile`" `"$kfxFromAzw3`""
                    $kfxLimit = Get-CalibreTimeLimit -InputPath $azw3OutFile -Config $cfg
                    $step3 = Invoke-CalibreStep -Calibre $calibre -ArgumentList $kfxArgs -StdOut $outLog -StdErr $errFile `
                                                -TimeLimitSec $kfxLimit -Step 'AZW3->KFX' -Progress 'AZW3->KFX converting'
                    if ($step3.TimedOut) {
                        # The AZW3 is whole; only the half-written KFX goes.
                        if (Test-Path -LiteralPath $kfxFromAzw3) { Remove-Item -LiteralPath $kfxFromAzw3 -Force -ErrorAction SilentlyContinue }
                        Write-EbookLog "Kindle: AZW3->KFX stopped at its time limit ($kfxLimit s) -- keeping AZW3" -Level WARN
                    } elseif (($step3.ExitCode -eq 0 -or $null -eq $step3.ExitCode) -and (Test-Path $kfxFromAzw3)) {
                        Write-EbookLog "Kindle: AZW3->KFX succeeded -- using KFX output" -Level SUCCESS
                        $elapsed = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)
                        Remove-Item $azw3OutFile -ErrorAction SilentlyContinue
                        $outFile = $kfxFromAzw3
                    } else {
                        Write-EbookLog "Kindle: AZW3->KFX failed -- keeping AZW3" -Level WARN
                    }
                }
            } else {
                Write-EbookLog "Kindle: AZW3 fallback failed (exit $($step2.ExitCode))" -Level ERROR
                if (Test-Path $errFile) {
                    $errText2 = Get-Content $errFile -Tail 50 -ErrorAction SilentlyContinue
                    foreach ($line in $errText2) {
                        if ($line.Trim()) { Write-EbookLog "[CALIBRE_STDERR] $line" -Level ERROR }
                    }
                }
                if (Test-Path $outLog) {
                    $outText2 = Get-Content $outLog -Tail 50 -ErrorAction SilentlyContinue
                    foreach ($line in $outText2) {
                        if ($line.Trim()) { Write-EbookLog "[CALIBRE_STDOUT] $line" -Level ERROR }
                    }
                }
                return $failResult
            }
        }

        $stepTimings['CalibreConversion'] = $elapsed
        $sizeMB = [math]::Round((Get-Item $outFile).Length / 1MB, 1)
        Write-EbookLog "Kindle: done -> $outFile ($sizeMB MB, ${elapsed}s)" -Level SUCCESS
        if ($null -ne $ocrRemediation) {
            try {
                $ocrRemediation | ConvertTo-Json -Depth 12 |
                    Set-Content -LiteralPath ($outFile + '.ocr.json') -Encoding UTF8 -ErrorAction Stop
                Write-EbookLog "Kindle: OCR provenance saved to $outFile.ocr.json"
            } catch {
                Write-EbookLog "Kindle: unable to save OCR provenance -- $_" -Level WARN
            }
        }

        # Check for AI Quality Report (saved alongside the kindle.txt by the Python script)
        if ($tempDir) {
            $qualityReport = Get-ChildItem -Path $tempDir -Filter '*_quality_report.json' -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($qualityReport) {
                try {
                    $qr = Get-Content $qualityReport.FullName -Raw -Encoding utf8 | ConvertFrom-Json
                    $qOrigScore = if ($qr.original_score) { $qr.original_score } else { $qr.quality_score }
                    $qFinalScore = if ($qr.final_score) { $qr.final_score } else { $qr.quality_score }
                    $textQualityScore = $qFinalScore
                    $qIssues = @($qr.issues).Count
                    $qSampleFixes = if ($qr.sample_fixes) { $qr.sample_fixes } else { 0 }
                    $qGlobalFixes = if ($qr.global_fixes) { $qr.global_fixes } else { 0 }
                    $qFixed = if ($qr.total_fixes) { $qr.total_fixes } elseif ($qr.fixes_applied) { $qr.fixes_applied } else { 0 }
                    $qFlagged = if ($qr.fixes_flagged) { $qr.fixes_flagged } else { 0 }
                    $scoreStr = if ($qOrigScore -ne $qFinalScore) { "$qOrigScore -> $qFinalScore/100" } else { "$qFinalScore/100" }
                    $fixDetail = if ($qGlobalFixes -gt 0) { "$qSampleFixes sample + $qGlobalFixes global" } else { "$qFixed" }
                    $fixStr = if ($qFixed -gt 0 -or $qFlagged -gt 0) { " ($fixDetail fixed, $qFlagged flagged)" } else { "" }
                    if ($qFinalScore -lt 80) {
                        Write-EbookLog "Kindle: AI Quality Score: $scoreStr ($qIssues issues)$fixStr -- NEEDS REVIEW" -Level WARN
                    } else {
                        Write-EbookLog "Kindle: AI Quality Score: $scoreStr ($qIssues issues)$fixStr" -Level SUCCESS
                    }
                    foreach ($rec in @($qr.recommendations)) {
                        if ($rec) { Write-EbookLog "Kindle:   [rec] $rec" }
                    }
                    # Copy quality report to output directory alongside the KFX/AZW3
                    $reportDest = Join-Path (Split-Path $outFile) (
                        [System.IO.Path]::GetFileNameWithoutExtension($outFile) + '_quality_report.json'
                    )
                    Copy-Item $qualityReport.FullName $reportDest -Force -ErrorAction SilentlyContinue
                } catch {
                    Write-EbookLog "Kindle: failed to read quality report -- $_" -Level WARN
                }
            }
        }

        # Emit per-step timing summary
        $stepTimings['Total'] = [math]::Round($overallSw.Elapsed.TotalSeconds, 1)
        $bookTitle = if ($meta.Title) { $meta.Title } else { $stem }
        Write-EbookLog "Kindle: timing summary for '$bookTitle':"
        foreach ($key in $stepTimings.Keys) {
            Write-EbookLog ("  {0,-22} {1}s" -f "$key`:", $stepTimings[$key])
        }

        # Visual QA (warn-only, never blocks the pipeline)
        if ($ValidateVisual -and $outFile -and (Test-Path $outFile)) {
            Write-EbookLog "Kindle: running visual QA on $outFile..."
            $vqaResult = Test-ConversionQuality -InputFile $outFile -FullVQA:$FullVQA
            if ($vqaResult -and -not $vqaResult.overall_pass) {
                Write-EbookLog "Kindle: visual QA flagged issues (score $($vqaResult.overall_score)/100)" -Level WARN
            }
        }

        # ── Record conversion to pattern database ──────────────────────────
        try {
            $dbPython = $cfg.paths.python
            if (-not $dbPython) { $dbPython = "python" }

            # Collect conversion flags
            $flagsJson = @{
                UseHtmlExtraction = [bool]$UseHtmlExtraction
                ForceColumns      = [bool]$ForceColumns
                UseClaudeChapters = [bool]$UseClaudeChapters
                ValidateQuality   = [bool]$ValidateQuality
                ValidateVisual    = [bool]$ValidateVisual
                NoCache           = [bool]$NoCache
            } | ConvertTo-Json -Compress

            # Find VQA report if it exists
            $dbVqaReportPath = ""
            if ($ValidateVisual -and $outFile) {
                $dbReportFile = Join-Path (Split-Path $outFile) (
                    [System.IO.Path]::GetFileNameWithoutExtension($outFile) + '_visual_qa_report.json'
                )
                if (Test-Path $dbReportFile) {
                    $dbVqaReportPath = $dbReportFile
                }
            }

            # Get output file size
            $dbOutputSize = 0
            if ($outFile -and (Test-Path $outFile)) {
                $dbOutputSize = (Get-Item $outFile).Length
            }

            # The source's SHA-256, as taken before Calibre ran (EB-496)
            $dbSourceHash = $sourceHash

            # Copy cover to persistent location before temp cleanup
            $dbCoverPath = ""
            if ($coverImage -and (Test-Path $coverImage)) {
                $coversDir = Join-Path $script:ModuleRoot "data" "covers"
                if (-not (Test-Path $coversDir)) { New-Item -ItemType Directory -Path $coversDir -Force | Out-Null }
                $coverDest = Join-Path $coversDir ([System.IO.Path]::GetFileNameWithoutExtension($outFile) + '.jpg')
                Copy-Item $coverImage $coverDest -Force -ErrorAction SilentlyContinue
                if (Test-Path $coverDest) { $dbCoverPath = $coverDest }
            }

            # Compute quality classification early (needed by db-write and return)
            $qualityScore = 0
            $qualityStatus = 'UNKNOWN'
            $categoryScores = $null
            if ($vqaResult) {
                $qualityScore   = [int]$vqaResult.overall_score
                $categoryScores = $vqaResult.category_scores
            } elseif ($textQualityScore) {
                $qualityScore = [int]$textQualityScore
            }
            $qCfg = (Get-EbookConfig).quality_gate
            $cleanThreshold  = if ($qCfg -and $qCfg.thresholds.clean)       { $qCfg.thresholds.clean }       else { 90 }
            $acceptThreshold = if ($qCfg -and $qCfg.thresholds.acceptable)  { $qCfg.thresholds.acceptable }  else { 80 }
            $reviewThreshold = if ($qCfg -and $qCfg.thresholds.needs_review) { $qCfg.thresholds.needs_review } else { 60 }
            $qualityStatus = if ($qualityScore -ge $cleanThreshold)  { 'CLEAN' }
                             elseif ($qualityScore -ge $acceptThreshold) { 'ACCEPTABLE' }
                             elseif ($qualityScore -ge $reviewThreshold) { 'NEEDS_REVIEW' }
                             elseif ($qualityScore -gt 0)                { 'POOR' }
                             else                                         { 'UNKNOWN' }
            if ($vqaResult -and ($vqaResult.coverage_status -eq 'partial' -or
                    ($vqaResult.evaluation_status -and $vqaResult.evaluation_status -notin @('evaluated', 'evaluated_degraded')))) {
                # A high score from the surviving pages cannot clear incomplete QA.
                $qualityStatus = 'NEEDS_REVIEW'
            }

            # Escape single quotes for Python string literals
            $dbOutLeaf = ($outFile | Split-Path -Leaf) -replace "'", "''"
            $dbTitle = if ($meta.Title) { $meta.Title -replace "'", "''" } else { "" }
            $dbAuthor = if ($meta.Authors) { $meta.Authors -replace "'", "''" } else { "" }
            $dbPublisher = if ($meta.Publisher) { $meta.Publisher -replace "'", "''" } else { "" }
            $dbYear = if ($meta.Year) { $meta.Year } else { "None" }
            $dbISBN = if ($meta.ISBN) { $meta.ISBN -replace "'", "''" } else { "" }
            $dbPages = if ($vqaResult -and $vqaResult.pages_total) { $vqaResult.pages_total } else { "None" }
            $dbOutExt = [System.IO.Path]::GetExtension($outFile).TrimStart('.').ToLower()
            $dbDuration = [math]::Round($overallSw.Elapsed.TotalSeconds, 1)

            # FU-3: Build duration breakdown from step timings (numeric values only)
            $dbBreakdownHash = @{}
            foreach ($k in $stepTimings.Keys) {
                $v = $stepTimings[$k]
                if ($v -is [double] -or $v -is [int] -or $v -is [decimal] -or $v -is [float]) {
                    $dbBreakdownHash[$k] = $v
                }
            }
            $dbDurationBreakdown = if ($dbBreakdownHash.Count -gt 0) { ($dbBreakdownHash | ConvertTo-Json -Compress) -replace "'", "''" } else { "" }

            # Paths passed via r'...' raw strings — no escaping needed
            $dbInputPathEsc = $InputFile
            $dbOutPathEsc = $outFile
            $dbVqaPathEsc = $dbVqaReportPath
            $dbCoverPathEsc = $dbCoverPath
            $dbToolsPath = Join-Path $script:ModuleRoot "tools"

            $dbScript = @"
import sys, json, os
sys.path.insert(0, r'$dbToolsPath')
from pattern_db import get_or_create_book, add_conversion, add_issues_from_vqa_report, update_source_profile_from_book

book_id = get_or_create_book(
    filename='$dbOutLeaf',
    title='$dbTitle' or None,
    author='$dbAuthor' or None,
    publisher='$dbPublisher' or None,
    year=$dbYear,
    format='$dbOutExt',
    page_count=$dbPages,
    isbn='$dbISBN' or None,
    source_file_path=r'$dbInputPathEsc',
    source_file_hash='$dbSourceHash' or None,
    cover_image_path=r'$dbCoverPathEsc' or None,
)

conv_kwargs = dict(
    book_id=book_id,
    extraction_path='$extractionPath',
    duration_seconds=$dbDuration,
    output_file_path=r'$dbOutPathEsc',
    output_file_size=$dbOutputSize,
    conversion_flags='$($flagsJson -replace "'", "''")',
)

# FU-3: Duration breakdown from step timings
_db_breakdown = '$dbDurationBreakdown'
if _db_breakdown:
    try:
        conv_kwargs['duration_breakdown'] = json.loads(_db_breakdown)
    except (json.JSONDecodeError, ValueError):
        pass

# SCRUM-16: Quality gate status
_qs = '$qualityStatus'
if _qs and _qs not in ('', 'UNKNOWN'):
    conv_kwargs['quality_status'] = _qs

vqa_report_path = r'$dbVqaPathEsc'
if vqa_report_path and os.path.isfile(vqa_report_path):
    with open(vqa_report_path, 'r', encoding='utf-8') as f:
        report = json.load(f)
    tu = report.get('token_usage', {})
    conv_kwargs['vqa_score'] = report.get('overall_score')
    conv_kwargs['vqa_report_path'] = vqa_report_path
    conv_kwargs['api_input_tokens'] = tu.get('input_tokens', 0)
    conv_kwargs['api_output_tokens'] = tu.get('output_tokens', 0)
    conv_kwargs['cost_usd'] = tu.get('total_estimated_cost_usd', tu.get('estimated_cost_usd', 0))
    cs = report.get('category_scores')
    if cs:
        conv_kwargs['category_scores'] = cs

conv_id = add_conversion(**conv_kwargs)

issue_count = 0
if vqa_report_path and os.path.isfile(vqa_report_path):
    issue_count = add_issues_from_vqa_report(conv_id, book_id, report)

# Update publisher/source_type aggregate profiles
try:
    update_source_profile_from_book(book_id)
except Exception:
    pass  # non-blocking

result = {'book_id': book_id, 'conversion_id': conv_id, 'issues': issue_count}
if conv_kwargs.get('vqa_score') is not None:
    result['vqa_score'] = conv_kwargs['vqa_score']
print(json.dumps(result))
"@

            $dbResult = & $dbPython -c $dbScript 2>$null
            if ($dbResult) {
                $dbParsed = $dbResult | ConvertFrom-Json
                $dbMsg = "Kindle: recorded in pattern database (book=$($dbParsed.book_id), conv=$($dbParsed.conversion_id)"
                if ($dbParsed.vqa_score) { $dbMsg += ", score=$($dbParsed.vqa_score)" }
                if ($dbParsed.issues -gt 0) { $dbMsg += ", issues=$($dbParsed.issues)" }
                $dbMsg += ")"
                Write-EbookLog $dbMsg
            }
        } catch {
            Write-EbookLog "Kindle: pattern database write-back failed (non-blocking) -- $_" -Level WARN
        }

        # ── Preserve intermediate HTML + images alongside KFX ──────────────
        if ($convertInput -and (Test-Path $convertInput) -and $convertInput -like '*.html') {
            $intermediatesDir = Join-Path $OutputDir '.intermediates'
            if (-not (Test-Path $intermediatesDir)) {
                New-Item $intermediatesDir -ItemType Directory -Force | Out-Null
                try { (Get-Item $intermediatesDir -Force).Attributes = (Get-Item $intermediatesDir -Force).Attributes -bor [System.IO.FileAttributes]::Hidden } catch {}
            }
            $htmlDest = Join-Path $intermediatesDir "${outName}_kindle.html"
            Copy-Item $convertInput $htmlDest -Force -ErrorAction SilentlyContinue
            $srcImagesDir = Join-Path (Split-Path $convertInput) 'images'
            if (Test-Path $srcImagesDir) {
                $destImagesDir = Join-Path $intermediatesDir 'images'
                Copy-Item $srcImagesDir $destImagesDir -Recurse -Force -ErrorAction SilentlyContinue
                Write-EbookLog "Kindle: preserved intermediate HTML + images/ in .intermediates/"
            }
        }

        # ── EPUB generation (for email delivery) ──────────────────────────
        if ($ProduceEpub -and $tempDir) {
            # $convertInput is always set by this point (the HTML/TXT path used for KFX).
            $htmlSource = if ($convertInput -and (Test-Path $convertInput) -and $convertInput -like '*.html') {
                              $convertInput
                          } else { $null }

            if ($htmlSource) {
                $epubFile = Join-Path $OutputDir "$outName.epub"
                $epubArgs = "`"$htmlSource`" `"$epubFile`" --input-encoding utf-8"
                if ($tocArgs) { $epubArgs += $tocArgs }
                if ($meta.Title) { $epubArgs += " --title `"$($meta.Title -replace '"', "'")`"" }
                if ($meta.Authors) { $epubArgs += " --authors `"$($meta.Authors -replace '"', "'")`"" }
                if ($meta.Publisher) { $epubArgs += " --publisher `"$($meta.Publisher -replace '"', "'")`"" }
                if ($meta.Year) { $epubArgs += " --pubdate `"$($meta.Year)-01-01`"" }
                if ($meta.ISBN) { $epubArgs += " --isbn `"$($meta.ISBN)`"" }
                $epubArgs += " --language en"
                if ($coverImage -and (Test-Path $coverImage)) {
                    $epubArgs += " --cover `"$coverImage`""
                }

                Write-EbookLog "Kindle: generating EPUB for email delivery..."
                try {
                    $epubOutLog = Join-Path $script:TempDir "epub_out_$(Get-Random).txt"
                    $epubErrLog = Join-Path $script:TempDir "epub_err_$(Get-Random).txt"
                    $epubProc = Start-Process -FilePath $calibre -ArgumentList $epubArgs `
                                              -PassThru -NoNewWindow `
                                              -RedirectStandardOutput $epubOutLog `
                                              -RedirectStandardError $epubErrLog
                    $epubProc.WaitForExit()

                    if (($epubProc.ExitCode -eq 0 -or $null -eq $epubProc.ExitCode) -and (Test-Path $epubFile)) {
                        $epubMB = [math]::Round((Get-Item $epubFile).Length / 1MB, 1)
                        Write-EbookLog "Kindle: EPUB generated -> $epubFile ($epubMB MB)" -Level SUCCESS
                    } else {
                        Write-EbookLog "Kindle: EPUB generation failed (non-blocking)" -Level WARN
                    }

                    foreach ($f in @($epubOutLog, $epubErrLog)) {
                        if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
                    }
                } catch {
                    Write-EbookLog "Kindle: EPUB generation exception (non-blocking) -- $_" -Level WARN
                }

                # Intermediate HTML already preserved above (unconditional for HTML conversions)
            } else {
                Write-EbookLog "Kindle: no intermediate HTML available for EPUB generation" -Level WARN
            }
        }

        # EB-411: the text check of a book read by whole-book OCR, last, so it holds up nothing else. Advisory:
        # its own try, so no failure of it can reach the catch below and turn a published book into a failure.
        $textCheck = $null
        if ($ocrBook -and [int]$ocrBook.pages -gt 0 -and -not $NoTextCheck -and $outFile -and (Test-Path -LiteralPath $outFile)) {
            Write-EbookLog "Kindle: text check: reading every page of the converted book on the text machine (advisory; -NoTextCheck skips it)..."
            try {
                $textCheck = Invoke-BookTextCheck -BookFile $outFile
                Write-BookTextCheckSummary -Check $textCheck
            } catch {
                Write-EbookLog "Kindle: text check could not run ($($_.Exception.GetType().Name)); the book is published as converted" -Level WARN
            }
        }

        # Return quality result object (classification computed before db-write)
        return @{
            Success        = $true
            OutputPath     = $outFile
            QualityScore   = $qualityScore
            QualityStatus  = $qualityStatus
            CategoryScores = $categoryScores
            VqaReportPath  = if ($dbVqaReportPath) { $dbVqaReportPath } else { $null }
            OcrRemediation = $ocrRemediation
            TextCheck      = if ($textCheck) { $textCheck.Result } else { $null }
            Route          = $route
            RouteReason    = $routeReason
            HiddenTextShare = $failResult.HiddenTextShare
        }
    }
    catch {
        Write-EbookLog "Kindle: EXCEPTION launching Calibre -- $_" -Level ERROR
        return $failResult
    }
    finally {
        # Clean up temp text extraction folder and log files
        if ($tempDir -and (Test-Path $tempDir)) {
            Remove-Item $tempDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        foreach ($f in @($errFile, $outLog)) {
            if ($f -and (Test-Path $f)) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
        }
        if ($hintsJson -and (Test-Path $hintsJson)) { Remove-Item $hintsJson -Force -ErrorAction SilentlyContinue }
        if ($rawTextFile -and (Test-Path $rawTextFile)) { Remove-Item $rawTextFile -Force -ErrorAction SilentlyContinue }
        if ($coverImage -and (Test-Path $coverImage)) { Remove-Item $coverImage -Force -ErrorAction SilentlyContinue }
    }
}

#endregion

#region -- Merge to Kindle ---------------------------------------------------

function Merge-ToKindle {
    <#
    .SYNOPSIS
        Merge multiple files into a single Kindle KFX book.
    .DESCRIPTION
        Accepts multiple input files (Markdown, TXT, HTML, or any Calibre-supported
        format), concatenates them in natural sort order with section headings derived
        from filenames, and converts the merged result to KFX via Convert-ToKindle.

        Wildcard/glob patterns are supported in -InputFiles.

        Each source file becomes a top-level chapter (## heading) in the merged
        document under the book title (# heading). Existing headings within each
        file are demoted one level (# -> ##, ## -> ###) to preserve hierarchy
        under the file-level chapter.
    .PARAMETER InputFiles
        One or more file paths or wildcard patterns. Resolved files are sorted
        using natural (alphanumeric) ordering so "01_Intro" comes before "02_Core"
        and "10_Appendix".
    .PARAMETER Title
        Book title for KFX metadata. If omitted, derived from the common prefix
        of the input filenames.
    .PARAMETER Author
        Author name for KFX metadata.
    .PARAMETER OutputDir
        Folder for the output KFX file. Defaults to output\kindle from settings.json.
    .PARAMETER UseHtmlExtraction
        Pass through to Convert-ToKindle for any PDF inputs in the merge set.
    .PARAMETER KeepMergedFile
        Do not delete the intermediate merged Markdown file after conversion.
        Useful for debugging.
    .EXAMPLE
        Merge-ToKindle -InputFiles "F:\notes\Miso_Interview_Prep_*.md" -Title "Miso Interview Prep"
    .EXAMPLE
        Merge-ToKindle -InputFiles @("01_STAR.md","02_Hands_On.md","03_Knowledge.md") -Title "Interview Prep" -Author "Joe"
    .EXAMPLE
        Get-ChildItem .\notes\*.md | Merge-ToKindle -Title "Combined Notes"
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipeline, ValueFromPipelineByPropertyName, Position = 0)]
        [Alias('Path','FullName')]
        [string[]]$InputFiles,

        [string]$Title,
        [string]$Author,
        [string]$OutputDir,
        [switch]$UseHtmlExtraction,
        [switch]$KeepMergedFile
    )

    begin {
        $collectedFiles = [System.Collections.Generic.List[string]]::new()
    }

    process {
        foreach ($pattern in $InputFiles) {
            $resolved = Resolve-Path $pattern -ErrorAction SilentlyContinue
            if ($resolved) {
                foreach ($r in $resolved) {
                    $collectedFiles.Add($r.Path)
                }
            } else {
                Write-EbookLog "Merge: pattern resolved no files: $pattern" -Level WARN
            }
        }
    }

    end {
        if ($collectedFiles.Count -eq 0) {
            Write-EbookLog "Merge: no input files found" -Level ERROR
            return $false
        }

        if ($collectedFiles.Count -eq 1) {
            Write-EbookLog "Merge: only 1 file found — passing directly to Convert-ToKindle"
            $convertParams = @{ InputFile = $collectedFiles[0] }
            if ($OutputDir)           { $convertParams.OutputDir          = $OutputDir }
            if ($UseHtmlExtraction)   { $convertParams.UseHtmlExtraction  = $true }
            return Convert-ToKindle @convertParams
        }

        # -- Natural sort --
        # Pad all digit runs to 20 chars for natural ordering
        $sorted = $collectedFiles | Sort-Object {
            [regex]::Replace($_, '\d+', { param($m) $m.Value.PadLeft(20, '0') })
        }

        Write-EbookLog "Merge: $($sorted.Count) files to merge (natural sort order):"
        foreach ($f in $sorted) {
            Write-EbookLog "  - $(Split-Path $f -Leaf)"
        }

        # -- Derive title from common filename prefix if not provided --
        if (-not $Title) {
            $names = $sorted | ForEach-Object { [IO.Path]::GetFileNameWithoutExtension($_) }
            $prefix = $names[0]
            foreach ($name in $names[1..($names.Count - 1)]) {
                while ($prefix.Length -gt 0 -and (
                    $name.Length -lt $prefix.Length -or
                    $name.Substring(0, $prefix.Length) -ne $prefix)) {
                    $prefix = $prefix.Substring(0, $prefix.Length - 1)
                }
            }
            $Title = ($prefix -replace '[_\-\s]+$', '').Trim()
            if (-not $Title) { $Title = 'Merged Document' }
            $Title = $Title -replace '_', ' '
            Write-EbookLog "Merge: auto-derived title: $Title"
        }

        # -- Build merged Markdown --
        $cfg = Get-EbookConfig
        $processingDir = Resolve-ProjectPath $cfg.paths.processing
        if (-not (Test-Path $processingDir)) {
            New-Item $processingDir -ItemType Directory -Force | Out-Null
        }

        $safeName = ($Title -replace '[^\w\-]', '_')
        $mergedFile = Join-Path $processingDir "${safeName}_merged.md"

        Write-EbookLog "Merge: building merged document..."
        $sb = [System.Text.StringBuilder]::new()

        [void]$sb.AppendLine("# $Title")
        [void]$sb.AppendLine()

        foreach ($filePath in $sorted) {
            $fileName = [IO.Path]::GetFileNameWithoutExtension($filePath)

            # Derive section title: strip numeric prefixes and clean up
            $sectionTitle = $fileName -replace '^\d+[\._\-\s]*', ''
            $sectionTitle = $sectionTitle -replace '_', ' '
            if (-not $sectionTitle) { $sectionTitle = $fileName }

            Write-EbookLog "Merge: appending $fileName as section '$sectionTitle'"

            [void]$sb.AppendLine("## $sectionTitle")
            [void]$sb.AppendLine()

            $content = Get-Content $filePath -Raw -Encoding UTF8 -ErrorAction Stop

            # Demote existing Markdown headings by one level (# -> ##, ## -> ###, etc.)
            $lines = $content -split "`r?`n"
            for ($i = 0; $i -lt $lines.Count; $i++) {
                if ($lines[$i] -match '^(#{1,5})\s') {
                    $lines[$i] = '#' + $lines[$i]
                }
            }
            $content = $lines -join "`r`n"

            [void]$sb.AppendLine($content)
            [void]$sb.AppendLine()
            [void]$sb.AppendLine('---')
            [void]$sb.AppendLine()
        }

        Set-Content $mergedFile -Value $sb.ToString() -Encoding UTF8 -NoNewline
        $mergedMB = [math]::Round((Get-Item $mergedFile).Length / 1MB, 2)
        Write-EbookLog "Merge: merged document written -> $mergedFile ($mergedMB MB)" -Level SUCCESS

        # -- Convert via existing pipeline --
        $convertParams = @{ InputFile = $mergedFile }
        if ($OutputDir) {
            $convertParams.OutputDir = $OutputDir
        }
        if ($UseHtmlExtraction) {
            $convertParams.UseHtmlExtraction = $true
        }

        # Rename merged file to encode metadata for Get-EbookMetadataFromFilename
        if ($Author) {
            $metaName = "${safeName} - ${Author}_merged.md"
        } else {
            $metaName = "${safeName}_merged.md"
        }
        $metaPath = Join-Path $processingDir $metaName
        if ($metaPath -ne $mergedFile) {
            Rename-Item $mergedFile $metaPath -Force -ErrorAction SilentlyContinue
            $mergedFile = $metaPath
            $convertParams.InputFile = $mergedFile
        }

        Write-EbookLog "Merge: handing off to Convert-ToKindle..."
        $result = Convert-ToKindle @convertParams

        # -- Cleanup --
        if (-not $KeepMergedFile -and (Test-Path $mergedFile)) {
            Remove-Item $mergedFile -Force -ErrorAction SilentlyContinue
            Write-EbookLog "Merge: cleaned up intermediate file"
        } elseif ($KeepMergedFile) {
            Write-EbookLog "Merge: intermediate file kept at $mergedFile"
        }

        return $result
    }
}

#endregion

#region -- Send to Kindle Device ---------------------------------------------

# Have Calibre's ebook-meta write a book's details to an OPF file. Called with &, not Start-Process: the output files
# of Start-Process are released a moment after the program ends, so they could not be deleted (24 of 80, EB-475).
# With -CoverPath the same run writes the cover the book holds to that file (EB-496), and nothing when a KFX holds
# none. Not so for an EPUB: Calibre 9.9 draws the first page of one without a cover and gives that; an AZW3 without
# one gives its first picture. Send-ToKindle asks only a KFX for its cover.
# The call has no --disallow-rendered-cover, and must not get it: it changes neither of those answers, and with it
# ebook-meta takes the run for a request to set details and writes the file's own details back into it (a date on the
# first of a month a day later, an author in the form Calibre sorts by). The two options here only read.
function Export-EbookOpf {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$OpfPath, [string]$CoverPath)
    $calibreDir = Split-Path (Resolve-ProjectPath (Get-EbookConfig).paths.calibre) -Parent
    $reader = Join-Path $calibreDir $(if ($IsLinux -or $IsMacOS) { 'ebook-meta' } else { 'ebook-meta.exe' })
    # Typed as an array: an `if` gives back one string as a string, and @ on a string hands over its letters one by one.
    [string[]]$cover = if ($CoverPath) { "--get-cover=$CoverPath" } else { @() }
    & $reader $Path "--to-opf=$OpfPath" @cover *> $null
}

# EB-496: what kind of picture a file is, by its first bytes: '.jpg', '.png', or $null for anything else. Calibre takes
# the kind of a cover from its file's name, so a cover read out of a book is named by what it is.
function Get-EbookPictureExtension {
    [CmdletBinding()]
    [OutputType([string])]
    param([Parameter(Mandatory)][string]$Path)

    $head = [byte[]]::new(8)
    $stream = [System.IO.File]::OpenRead($Path)
    try { $read = $stream.Read($head, 0, $head.Length) } finally { $stream.Dispose() }
    if ($read -ge 3 -and $head[0] -eq 0xFF -and $head[1] -eq 0xD8 -and $head[2] -eq 0xFF) { return '.jpg' }
    if ($read -eq 8 -and [System.Convert]::ToHexString($head) -eq '89504E470D0A1A0A') { return '.png' }
    return $null
}

# EB-475: the title and author a book file holds itself. $null when the file cannot be read or does not name its title.
# Two authors come as "A & B", which is how Calibre takes them back.
# With -CoverPath the cover the file holds is written there by the same run of ebook-meta (EB-496), whatever the answer
# is; a book without a cover leaves no file. The caller removes it.
function Get-EbookOwnDetails {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Path, [string]$CoverPath)

    # Calibre fills a missing title and author from the file name, so it gets a copy whose name says nothing.
    $copy = Get-EbookTempPath -Prefix 'own_details' -Extension ([System.IO.Path]::GetExtension($Path))
    $opf = [System.IO.Path]::ChangeExtension($copy, '.opf')
    try {
        Copy-Item -LiteralPath $Path -Destination $copy -ErrorAction Stop
        # From an OPF file, not from the lines it prints: those come in the console's code page.
        $cover = @{}
        if ($CoverPath) { $cover.CoverPath = $CoverPath }
        Export-EbookOpf -Path $copy -OpfPath $opf @cover
        if (-not (Test-Path -LiteralPath $opf)) { return $null }

        $xml = [System.Xml.XmlDocument]::new()
        $xml.Load($opf)
        $held = @{}
        # "Unknown" is Calibre's word for a missing one, "Untitled" our extractor's.
        $none = 'Unknown', 'Untitled', ([System.IO.Path]::GetFileNameWithoutExtension($copy) -replace '_', ' ')
        foreach ($name in 'title', 'creator') {
            $held[$name] = @($xml.GetElementsByTagName($name, 'http://purl.org/dc/elements/1.1/') |
                             ForEach-Object { $_.InnerText.Trim() } | Where-Object { $_ -and $_ -notin $none })
        }
        if (-not $held.title.Count) { return $null }
        return @{ Title = $held.title[0]; Authors = ($held.creator -join ' & ') }
    }
    catch {
        Write-EbookLog "SendToKindle: could not read the book's own title and author -- $_" -Level WARN
        return $null
    }
    finally {
        Remove-Item -LiteralPath $copy, $opf -Force -ErrorAction SilentlyContinue
    }
}

function Send-ToKindle {
    <#
    .SYNOPSIS
        Send a converted ebook file to a connected Kindle device via Calibre.
    .DESCRIPTION
        Uses Calibre's library infrastructure and device drivers to send an ebook
        to a USB-connected Kindle.  This replicates the behavior of Calibre's GUI
        "Send to device" button -- including cover images, thumbnails, and metadata.

        The process:
        1. Adds the book to a Calibre library via calibredb
        2. Runs send_to_kindle.py through calibre-debug to detect the Kindle
           and transfer the file with covers/thumbnails
        3. Optionally removes the book from the Calibre library after sending

        Requires:
        - Calibre installed (same location as ebook-convert.exe in settings.json)
        - A Kindle device connected via USB and recognized by Windows
        - Calibre GUI must NOT be running (exclusive device access)

        With -Email the book is mailed instead: no device, no Calibre library,
        and Calibre may be open.

    .PARAMETER InputFile
        Full path to the ebook file to send (.kfx, .azw3, .epub, .mobi, .pdf).
        Accepts paths from the pipeline.

    .PARAMETER CoverImage
        Optional path to a cover image (.jpg/.png) to embed with the book.
        If not specified, Calibre will try to extract one from the ebook.

    .PARAMETER DeleteFromLibrary
        Remove the book from the Calibre library after successfully sending
        to the device.  Default: uses kindle_delivery.delete_from_library_after_send
        from settings.json.

    .PARAMETER DeviceTimeout
        Seconds to wait for Kindle device detection. Default: 60.

    .PARAMETER WhatIf
        Show what would be sent without sending anything.

    .OUTPUTS
        System.Boolean. For each file, $true when the book was sent, else $false;
        the log says why. An e-mail that the mail script could not deliver throws.

    .EXAMPLE
        Send-ToKindle -InputFile "F:\Projects\EbookAutomation\output\kindle\MyBook.kfx"
    .EXAMPLE
        $book = Convert-ToKindle -InputFile ".\inbox\book.pdf"
        if ($book.Success) { Send-ToKindle -InputFile $book.OutputPath }
    .EXAMPLE
        Send-ToKindle -InputFile ".\output\kindle\book.kfx" -WhatIf
    .EXAMPLE
        Invoke-EbookPipeline -SendToKindle
    #>
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory, ValueFromPipeline, ValueFromPipelineByPropertyName)]
        [Alias('Path','FullName')]
        [string]$InputFile,

        [string]$CoverImage,
        [switch]$DeleteFromLibrary,
        [int]$DeviceTimeout = 60,

        [switch]$Email,

        [ValidateSet('EPUB','PDF')]
        [string]$EmailFormat = 'EPUB',

        [switch]$Compress,

        [int]$SplitMaxMB
    )

    begin {
        # 'return' in this block ends the block, not the function: process{} asks $ready (EB-481).
        $ready = $false
        $cfg = Get-EbookConfig

        # Validate kindle_delivery config exists
        if (-not $cfg.kindle_delivery) {
            Write-EbookLog "SendToKindle: 'kindle_delivery' section missing from settings.json" -Level ERROR
            Write-EbookLog "SendToKindle: Add kindle_delivery config block -- see CLAUDE.md for schema" -Level ERROR
            return
        }

        if (-not $cfg.kindle_delivery.enabled) {
            Write-EbookLog "SendToKindle: disabled in settings.json (kindle_delivery.enabled = false)" -Level WARN
            return
        }

        # ── Email path validation ──
        if ($Email) {
            $emailCfg = $cfg.kindle_delivery.email
            if (-not $emailCfg -or -not $emailCfg.kindle_address) {
                Write-EbookLog "SendToKindle: kindle_delivery.email.kindle_address not configured in settings.json" -Level ERROR
                return
            }
            if (-not $emailCfg.smtp_user) {
                Write-EbookLog "SendToKindle: kindle_delivery.email.smtp_user not configured" -Level ERROR
                return
            }
            $passwordEnvVar = if ($emailCfg.smtp_app_password_env) { $emailCfg.smtp_app_password_env } else { 'EBOOK_SMTP_PASSWORD' }
            if (-not [System.Environment]::GetEnvironmentVariable($passwordEnvVar)) {
                Write-EbookLog "SendToKindle: environment variable '$passwordEnvVar' not set -- required for email delivery" -Level ERROR
                Write-EbookLog "SendToKindle: set it with: `$env:$passwordEnvVar = 'your-gmail-app-password'" -Level ERROR
                return
            }
            $emailScript = Join-Path $script:ModuleRoot 'tools' 'email_to_kindle.py'
            if (-not (Test-Path $emailScript)) {
                Write-EbookLog "SendToKindle: email_to_kindle.py not found at $emailScript" -Level ERROR
                return
            }
        }

        # Warn if -Compress/-SplitMaxMB used without -Email
        if (-not $Email -and ($Compress -or $SplitMaxMB)) {
            Write-EbookLog "SendToKindle: ignoring -Compress/-SplitMaxMB (only applicable with -Email delivery)" -Level WARN
        }

        # Resolve Calibre paths -- calibredb and calibre-debug are in the same folder as ebook-convert
        if (-not $cfg.paths.calibre) { throw "paths.calibre is not set in config/settings.json" }
        if ($Email) {
            # The checks below are for the device. A mail needs neither it nor the library, and goes out with Calibre open.
            $ready = $true
            return
        }
        $calibreDir   = Split-Path (Resolve-ProjectPath $cfg.paths.calibre) -Parent
        $exeSuffix    = if ($IsLinux -or $IsMacOS) { '' } else { '.exe' }
        $calibreDb    = Join-Path $calibreDir "calibredb$exeSuffix"
        $calibreDbg   = Join-Path $calibreDir "calibre-debug$exeSuffix"

        if (-not (Test-Path $calibreDb)) {
            Write-EbookLog "SendToKindle: calibredb.exe not found at $calibreDb" -Level ERROR
            return
        }
        if (-not (Test-Path $calibreDbg)) {
            Write-EbookLog "SendToKindle: calibre-debug.exe not found at $calibreDbg" -Level ERROR
            return
        }

        # Resolve library path
        $libraryPath = $cfg.kindle_delivery.calibre_library
        if (-not $libraryPath -or -not (Test-Path $libraryPath)) {
            Write-EbookLog "SendToKindle: Calibre library path not found: $libraryPath" -Level ERROR
            Write-EbookLog "SendToKindle: Set kindle_delivery.calibre_library in settings.json to your Calibre library folder" -Level ERROR
            return
        }

        # Check if Calibre GUI is running -- device access is exclusive
        $calibreProc = Get-Process -Name 'calibre' -ErrorAction SilentlyContinue
        if ($calibreProc) {
            Write-EbookLog "SendToKindle: Calibre GUI is running -- please close it first (device access is exclusive)" -Level ERROR
            return
        }

        $sendScript = Join-Path $script:ModuleRoot 'tools' 'send_to_kindle.py'
        if (-not (Test-Path $sendScript)) {
            Write-EbookLog "SendToKindle: send_to_kindle.py not found at $sendScript" -Level ERROR
            return
        }

        $deleteAfter = if ($DeleteFromLibrary) { $true }
                       elseif ($cfg.kindle_delivery.delete_from_library_after_send) { $true }
                       else { $false }
        $ready = $true
    }

    process {
        if (-not $ready) { return $false }
        $sent = $false   # the answer for this file

        if (-not (Test-Path -LiteralPath $InputFile)) {
            Write-EbookLog "SendToKindle: file not found: $InputFile" -Level ERROR
            return $false
        }

        $fileName = [System.IO.Path]::GetFileName($InputFile)
        $sw = [System.Diagnostics.Stopwatch]::StartNew()

        Write-EbookLog "SendToKindle: preparing to send '$fileName'..."

        # ── Scanned PDF pre-flight warning ──
        # When emailing a raw PDF (not a pipeline-converted file), check if it's a scan.
        # Scanned PDFs are unusably slow on Kindle — warn the user.
        if ($Email -and $EmailFormat -eq 'PDF') {
            $inputExt = [System.IO.Path]::GetExtension($InputFile).TrimStart('.').ToLower()
            if ($inputExt -eq 'pdf') {
                try {
                    $python = (Get-EbookConfig).paths.python
                    $classifyScript = Join-Path $script:ModuleRoot 'tools' 'classify_source.py'
                    if (Test-Path $classifyScript) {
                        $classifyResult = & $python $classifyScript --input "$InputFile" 2>$null
                        if ($classifyResult) {
                            $classification = ($classifyResult -join "`n") | ConvertFrom-Json
                            if ($classification.classification -in @('scan_with_text', 'scan_no_text')) {
                                Write-EbookLog "" -Level WARN
                                Write-EbookLog "═══════════════════════════════════════════════════════════════" -Level WARN
                                Write-EbookLog " WARNING: This appears to be a scanned/image PDF." -Level WARN
                                Write-EbookLog " Sending raw scanned PDFs to Kindle causes extremely slow" -Level WARN
                                Write-EbookLog " page turns, long load times, and potential device freezes." -Level WARN
                                Write-EbookLog "" -Level WARN
                                Write-EbookLog " RECOMMENDED: Run through the conversion pipeline first:" -Level WARN
                                Write-EbookLog "   Invoke-EbookPipeline -EmailToKindle" -Level WARN
                                Write-EbookLog " This will OCR the text and produce a fast reflowable EPUB." -Level WARN
                                Write-EbookLog "═══════════════════════════════════════════════════════════════" -Level WARN
                                Write-EbookLog "" -Level WARN
                                # Don't block — user may have a reason to send raw PDF
                            }
                        }
                    }
                } catch {
                    # Classification failure is non-blocking — proceed with send
                    Write-EbookLog "SendToKindle: source classification failed (non-blocking) -- $_" -Level WARN
                }
            }
        }

        # ── Email delivery path ──
        if ($Email) {
            $fileExt = [System.IO.Path]::GetExtension($InputFile).TrimStart('.').ToUpper()
            $supportedEmailFormats = @('EPUB','PDF','DOC','DOCX','TXT','RTF','HTM','HTML','PNG','GIF','JPG','JPEG','BMP')

            # Determine the file to email
            $emailFile = $InputFile
            $ownDetails = $null
            if ($EmailFormat -eq 'EPUB' -and $fileExt -eq 'KFX') {
                $stem = [System.IO.Path]::GetFileNameWithoutExtension($InputFile)
                # The folder in full: a file named without its folder has none to join a name to.
                $dir = Split-Path (Convert-Path -LiteralPath $InputFile) -Parent
                # This book's EPUB and its saved HTML, each by its exact name (EB-496). Found by the start of the name,
                # the EPUB of a book whose name begins with this one's was mailed in its place, and so was the
                # compressed copy an earlier send left there, with the cover the book had then.
                $epubBeside = Join-Path $dir "$stem.epub"
                $hasEpub = Test-Path -LiteralPath $epubBeside -PathType Leaf
                # An EPUB built here gets the cover the KFX holds (EB-496). It comes out of the run that reads the KFX's
                # details, into a temp file that is gone again on every way out. That file is moved and deleted without
                # cmdlets: -WhatIf would skip them.
                $coverRead = if ($hasEpub) { $null } else { Get-EbookTempPath -Prefix 'send_cover' -Extension '.img' }
                $coverFile = $null
                try {
                    # The KFX's own title and author, for an EPUB made from it here (EB-475): the kept HTML names no
                    # author, and Calibre turns the KFX's into "Last, First".
                    $ownDetails = if ($coverRead) { Get-EbookOwnDetails -Path $InputFile -CoverPath $coverRead }
                                  else { Get-EbookOwnDetails -Path $InputFile }
                    $detailArgs = ''
                    if ($ownDetails) {
                        $detailArgs = " --title `"$($ownDetails.Title -replace '"', "'")`""
                        if ($ownDetails.Authors) { $detailArgs += " --authors `"$($ownDetails.Authors -replace '"', "'")`"" }
                    }
                    if ($hasEpub) {
                        $emailFile = $epubBeside
                        Write-EbookLog "SendToKindle: found EPUB for email: $stem.epub"
                    } else {
                        if (Test-Path -LiteralPath $coverRead -PathType Leaf) {
                            # A cover never stops a mail: a file that cannot be opened or renamed is left out.
                            try {
                                $kind = Get-EbookPictureExtension -Path $coverRead
                                if ($kind) {
                                    $named = [System.IO.Path]::ChangeExtension($coverRead, $kind)
                                    [System.IO.File]::Move($coverRead, $named)
                                    $coverFile = $named
                                    $detailArgs += " --cover `"$coverFile`""   # after the title and the authors
                                } else {
                                    Write-EbookLog "SendToKindle: the cover the Kindle file holds is neither a JPEG nor a PNG; the mail copy is built without it" -Level WARN
                                }
                            } catch {
                                Write-EbookLog "SendToKindle: the cover read from the Kindle file could not be used ($($_.Exception.GetType().Name)); the mail copy is built without it" -Level WARN
                            }
                        } elseif ($ownDetails) {
                            Write-EbookLog "SendToKindle: the Kindle file holds no cover of its own; the mail copy is built without one"
                        } elseif (-not $WhatIfPreference) {
                            # -WhatIf reads nothing, so it has nothing to say. Otherwise the file could not be read,
                            # or it names no title: no details come back for either.
                            Write-EbookLog "SendToKindle: no details and no cover could be read from the Kindle file; the mail copy is built without a cover" -Level WARN
                        }
                        $htmlKept = Join-Path (Join-Path $dir '.intermediates') "${stem}_kindle.html"
                        if (Test-Path -LiteralPath $htmlKept -PathType Leaf) {
                            Write-EbookLog "SendToKindle: generating EPUB from intermediate HTML..."
                            $epubFile = Join-Path $dir "$stem.epub"
                            $calibreExe = Resolve-ProjectPath $cfg.paths.calibre
                            $epubArgs = "`"$htmlKept`" `"$epubFile`" --input-encoding utf-8"
                            $epubArgs += $detailArgs
                            Start-Process -FilePath $calibreExe -ArgumentList $epubArgs -NoNewWindow -Wait
                            if (Test-Path -LiteralPath $epubFile) {
                                $emailFile = $epubFile
                            } else {
                                Write-EbookLog "SendToKindle: EPUB generation from HTML failed" -Level WARN
                            }
                        }
                        if ($emailFile -eq $InputFile) {
                            Write-EbookLog "SendToKindle: no EPUB or intermediate HTML available. Attempting KFX->EPUB (quality may vary)" -Level WARN
                            Write-EbookLog "SendToKindle: for best quality, re-run pipeline with -EmailToKindle" -Level WARN
                            $calibreExe = Resolve-ProjectPath $cfg.paths.calibre
                            $epubFile = Join-Path $dir "$stem.epub"
                            $lossyArgs = "`"$InputFile`" `"$epubFile`"$detailArgs"
                            Start-Process -FilePath $calibreExe -ArgumentList $lossyArgs -NoNewWindow -Wait
                            if (Test-Path -LiteralPath $epubFile) { $emailFile = $epubFile }
                        }
                    }
                }
                finally {
                    foreach ($left in $coverRead, $coverFile) {
                        if ($left) { try { [System.IO.File]::Delete($left) } catch { } }
                    }
                }
            }

            # Validate the email file format
            $emailExt = [System.IO.Path]::GetExtension($emailFile).TrimStart('.').ToUpper()
            if ($emailExt -notin $supportedEmailFormats) {
                Write-EbookLog "SendToKindle: format .$emailExt is not supported for email delivery. Supported: EPUB, PDF" -Level ERROR
                return $false
            }

            $emailFileName = [System.IO.Path]::GetFileName($emailFile)
            if (-not $PSCmdlet.ShouldProcess($emailFileName, "Email to Kindle via SMTP")) {
                return $false
            }

            # The book's own title and author, else those of the file name (libgen/Anna's Archive patterns). The file
            # name alone was wrong for every converted book: Convert-ToKindle writes "Title - Author", and one dash is
            # read as "Author - Title" (EB-475). A PDF's own details are often junk, so a PDF goes by its name.
            if (-not $ownDetails -and $emailExt -eq 'EPUB') { $ownDetails = Get-EbookOwnDetails -Path $emailFile }
            $emailMeta = if ($ownDetails) { $ownDetails }
                         else { Get-EbookMetadataFromFilename ([System.IO.Path]::GetFileName($emailFile)) }
            $bookTitle = if ($emailMeta.Title -and $emailMeta.Authors) {
                             "$($emailMeta.Title) - $($emailMeta.Authors)"
                         } elseif ($emailMeta.Title) {
                             $emailMeta.Title
                         } else {
                             [System.IO.Path]::GetFileNameWithoutExtension($emailFile)
                         }
            $bookTitle = $bookTitle -replace '"', "'"   # it goes into a quoted argument
            $pyArgs = "`"$emailScript`" --file `"$emailFile`" --kindle-address `"$($emailCfg.kindle_address)`""
            $pyArgs += " --smtp-server `"$($emailCfg.smtp_server)`" --smtp-port $($emailCfg.smtp_port)"
            $pyArgs += " --smtp-user `"$($emailCfg.smtp_user)`" --book-title `"$bookTitle`""
            $pyArgs += " --password-env-var `"$passwordEnvVar`""

            # Look up enriched metadata from database (may have PDF/EPUB internal metadata)
            $metaTempFile = Join-Path (Resolve-ProjectPath 'processing') "ebook_meta_send_$(Get-Random).json"
            try {
                $python   = $cfg.paths.python
                $toolsDir = Join-Path $script:ModuleRoot 'tools'
                $patternDb  = Join-Path $toolsDir 'pattern_db.py'
                $lookupArgs = "`"$patternDb`" get-metadata"
                if ($emailMeta.Title) {
                    $lookupArgs += " --title `"$($emailMeta.Title -replace '"', "'")`""
                }
                if ($emailMeta.Authors) {
                    $lookupArgs += " --author `"$($emailMeta.Authors -replace '"', "'")`""
                }
                $lookupArgs += " --output-file `"$metaTempFile`""
                Start-Process -FilePath $python -ArgumentList $lookupArgs -NoNewWindow -Wait

                if ((Test-Path $metaTempFile) -and (Get-Item $metaTempFile).Length -gt 5) {
                    $pyArgs += " --metadata-file `"$metaTempFile`""
                    Write-EbookLog "SendToKindle: passing enriched metadata to email script"
                }
            }
            catch {
                Write-EbookLog "SendToKindle: metadata lookup failed (non-blocking) -- $_" -Level WARN
            }

            if ($emailCfg.convert_subject -and $emailExt -ne 'PDF') {
                $pyArgs += " --convert-subject"
            }
            if ($Compress) { $pyArgs += " --compress" }
            $maxMB = if ($SplitMaxMB) { $SplitMaxMB } else { $emailCfg.max_email_size_mb }
            if ($maxMB) { $pyArgs += " --split-max-mb $maxMB" }

            $gsPath = $cfg.paths.ghostscript
            if ($gsPath -and (Test-Path $gsPath)) {
                $pyArgs += " --ghostscript-path `"$gsPath`""
            }

            # Pass Calibre path for EPUB compression
            $calibreExe = Resolve-ProjectPath $cfg.paths.calibre
            if ($calibreExe -and (Test-Path $calibreExe)) {
                $pyArgs += " --calibre-path `"$calibreExe`""
            }

            Write-EbookLog "SendToKindle: emailing '$emailFileName' to $($emailCfg.kindle_address)..."
            $python = $cfg.paths.python
            $outFile = Get-EbookTempPath -Prefix 'kindle_email_out' -Extension '.txt'
            $errFile = Get-EbookTempPath -Prefix 'kindle_email_err' -Extension '.txt'

            $proc = Start-Process -FilePath $python -ArgumentList $pyArgs `
                                  -PassThru -NoNewWindow `
                                  -RedirectStandardOutput $outFile `
                                  -RedirectStandardError $errFile
            $proc.WaitForExit()

            $output = if (Test-Path $outFile) { Get-Content $outFile -Raw } else { '' }
            $errOut = if (Test-Path $errFile) { Get-Content $errFile -Raw } else { '' }

            if ($proc.ExitCode -eq 0 -or $null -eq $proc.ExitCode) {
                $lastJson = ($output -split "`n" | Where-Object { $_ -match '^\{' } | Select-Object -Last 1)
                $result = $null
                if ($lastJson) { try { $result = $lastJson | ConvertFrom-Json } catch { } }
                if ($result -and $result.success) {
                    $sent = $true
                    $elapsed = [math]::Round($sw.Elapsed.TotalSeconds, 1)
                    Write-EbookLog "SendToKindle: EMAIL SUCCESS -- '$emailFileName' sent to $($emailCfg.kindle_address) (${elapsed}s)" -Level SUCCESS
                    Send-EbookNotification -Title 'Emailed to Kindle' -Message "$emailFileName -> Kindle" -Type Success
                } else {
                    Write-EbookLog "SendToKindle: the mail script ended without saying that the mail was sent" -Level WARN
                }
            } else {
                Write-EbookLog "SendToKindle: EMAIL FAILED (exit code $($proc.ExitCode))" -Level ERROR
                if ($errOut) {
                    $errOut -split "`n" | Where-Object { $_.Trim() } | Select-Object -First 5 | ForEach-Object {
                        Write-EbookLog "SendToKindle:   $_" -Level ERROR
                    }
                }
                # Throw so the pipeline's try/catch can detect the failure
                foreach ($f in @($outFile, $errFile, $metaTempFile)) {
                    if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
                }
                throw "Email delivery failed (exit code $($proc.ExitCode))"
            }

            # Cleanup temp files
            foreach ($f in @($outFile, $errFile)) {
                if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
            }
            if (Test-Path $metaTempFile -ErrorAction SilentlyContinue) {
                Remove-Item $metaTempFile -Force -ErrorAction SilentlyContinue
            }

            return $sent  # Email path complete -- don't fall through to USB
        }

        if (-not $PSCmdlet.ShouldProcess($fileName, 'Send to Kindle device')) {
            return $false
        }

        # --- Step 1: Add book to Calibre library ---
        Write-EbookLog "SendToKindle: adding to Calibre library..."
        $addErrFile = Get-EbookTempPath -Prefix 'calibredb_add_err' -Extension '.txt'
        $addOutFile = Get-EbookTempPath -Prefix 'calibredb_add_out' -Extension '.txt'

        $addArgs = "add `"$InputFile`" --library-path `"$libraryPath`""

        # Add cover if provided
        if ($CoverImage -and (Test-Path $CoverImage)) {
            $addArgs += " --cover `"$CoverImage`""
            Write-EbookLog "SendToKindle: using cover image: $CoverImage"
        }

        $addProc = Start-Process -FilePath $calibreDb `
                                 -ArgumentList $addArgs `
                                 -PassThru -NoNewWindow `
                                 -RedirectStandardOutput $addOutFile `
                                 -RedirectStandardError $addErrFile
        $addProc.WaitForExit()

        $addOutput = if (Test-Path $addOutFile) { Get-Content $addOutFile -Raw } else { '' }
        $addError  = if (Test-Path $addErrFile) { Get-Content $addErrFile -Raw } else { '' }

        # Parse the book ID from calibredb output -- it prints "Added book ids: 42"
        $bookId = $null
        if ($addOutput -match 'Added book ids:\s*(\d+)') {
            $bookId = [int]$Matches[1]
            Write-EbookLog "SendToKindle: added to library as ID $bookId"
        }
        elseif ($addOutput -match 'book ids:\s*(\d+)') {
            $bookId = [int]$Matches[1]
            Write-EbookLog "SendToKindle: added to library as ID $bookId"
        }
        else {
            Write-EbookLog "SendToKindle: failed to parse book ID from calibredb output" -Level ERROR
            Write-EbookLog "SendToKindle: stdout: $addOutput" -Level ERROR
            Write-EbookLog "SendToKindle: stderr: $addError" -Level ERROR
            # Cleanup temp files
            foreach ($f in @($addErrFile, $addOutFile)) {
                if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
            }
            return $false
        }

        # --- Step 2: Send to device via calibre-debug ---
        Write-EbookLog "SendToKindle: sending to Kindle device (timeout: ${DeviceTimeout}s)..."

        $sendErrFile = Get-EbookTempPath -Prefix 'kindle_send_err' -Extension '.txt'
        $sendOutFile = Get-EbookTempPath -Prefix 'kindle_send_out' -Extension '.txt'

        $sendArgs = "-e `"$sendScript`" -- --library-path `"$libraryPath`" --book-id $bookId --timeout $DeviceTimeout"
        if ($deleteAfter) {
            $sendArgs += " --delete-after"
        }

        $sendProc = Start-Process -FilePath $calibreDbg `
                                  -ArgumentList $sendArgs `
                                  -PassThru -NoNewWindow `
                                  -RedirectStandardOutput $sendOutFile `
                                  -RedirectStandardError $sendErrFile

        # Monitor progress
        while (-not $sendProc.HasExited) {
            Start-Sleep -Seconds 3
            if (Test-Path $sendOutFile) {
                $currentOutput = Get-Content $sendOutFile -Tail 1 -ErrorAction SilentlyContinue
                if ($currentOutput -and $currentOutput -match '\[SendToKindle\]') {
                    Write-EbookLog "  $($currentOutput.Trim())"
                }
            }
        }
        $sendProc.WaitForExit()

        $sendOutput = if (Test-Path $sendOutFile) { Get-Content $sendOutFile -Raw } else { '' }
        $sendError  = if (Test-Path $sendErrFile) { Get-Content $sendErrFile -Raw } else { '' }

        $elapsed = [math]::Round($sw.Elapsed.TotalSeconds, 1)

        # Check result
        if ($sendProc.ExitCode -eq 0) {
            # The helper's last line says whether the book was sent
            $lastLine = ($sendOutput -split "`n" | Where-Object { $_ -match '^\{' } | Select-Object -Last 1)
            $result = $null
            if ($lastLine) { try { $result = $lastLine | ConvertFrom-Json } catch { } }
            if ($result -and $result.success) {
                $sent = $true
                Write-EbookLog "SendToKindle: SUCCESS -- '$($result.title)' sent as $($result.format) to $($result.device) (${elapsed}s)" -Level SUCCESS
                Send-EbookNotification -Title 'Sent to Kindle' -Message "$fileName -> $($result.device)" -Type Success
            } else {
                Write-EbookLog "SendToKindle: send_to_kindle.py ended without saying that the book was sent (${elapsed}s)" -Level WARN
            }
        }
        elseif ($sendProc.ExitCode -eq 2) {
            Write-EbookLog "SendToKindle: No Kindle device detected -- is it plugged in via USB?" -Level ERROR
            # Take the book out of the library again, also with --delete-after: the helper deletes it only after a send.
            # calibredb gives no ID for a book the library already holds, so the next try would fail (EB-481).
            Write-EbookLog "SendToKindle: removing book from library (send failed)..."
            $rmArgs = "remove $bookId --library-path `"$libraryPath`" --permanent"
            Start-Process -FilePath $calibreDb -ArgumentList $rmArgs -NoNewWindow -Wait
        }
        else {
            Write-EbookLog "SendToKindle: FAILED (exit code $($sendProc.ExitCode), ${elapsed}s)" -Level ERROR
            if ($sendError) {
                $sendError -split "`n" | Where-Object { $_.Trim() } | ForEach-Object {
                    Write-EbookLog "SendToKindle:   $_" -Level ERROR
                }
            }
            # Clean up library on failure
            Write-EbookLog "SendToKindle: removing book from library (send failed)..."
            $rmArgs = "remove $bookId --library-path `"$libraryPath`" --permanent"
            Start-Process -FilePath $calibreDb -ArgumentList $rmArgs -NoNewWindow -Wait
        }

        # Cleanup temp files
        foreach ($f in @($addErrFile, $addOutFile, $sendErrFile, $sendOutFile)) {
            if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
        }
        return $sent
    }
}

#endregion

#region -- File tracking (prevent re-processing) -----------------------------

function Get-ProcessedManifest {
    $path = Join-Path $script:ModuleRoot 'logs' 'processed.txt'
    if (Test-Path $path) {
        return (Get-Content $path -Encoding UTF8 | Where-Object { $_ -ne '' } | ForEach-Object { $_.Trim() })
    }
    return @()
}

function Add-ProcessedFile {
    param([string]$FilePath)
    $path = Join-Path $script:ModuleRoot 'logs' 'processed.txt'
    $hash = (Get-FileHash $FilePath -Algorithm MD5).Hash
    $entry = "$hash|$([System.IO.Path]::GetFileName($FilePath))|$(Get-Date -Format 'yyyy-MM-dd HH:mm')"
    Add-Content $path $entry -Encoding UTF8
}

function Test-AlreadyProcessed {
    param([string]$FilePath)
    $manifest = Get-ProcessedManifest
    if (-not $manifest) { return $false }
    $hash = (Get-FileHash $FilePath -Algorithm MD5).Hash
    return ($manifest | Where-Object { $_ -like "$hash|*" }).Count -gt 0
}

function Test-FullChainSucceeded {
    <#
    .SYNOPSIS
        Returns $true only when every enabled pipeline step that was actually
        attempted also succeeded.  Used by Invoke-EbookPipeline to determine
        whether a book should be added to processed.txt.

    .DESCRIPTION
        A step is considered "required" when it was enabled AND was not merely
        skipped (e.g. unsupported file format).  $XxxMsg values of 'disabled'
        or starting with 'skipped' indicate the step was not required.

        SCRUM-317: previously the pipeline used ($ttsOk -or $kindleOk) which
        caused books to be cache-poisoned when TTS succeeded but Kindle failed.

    .PARAMETER KindleEnabled
        Whether Kindle conversion was enabled in settings.

    .PARAMETER KindleOk
        Whether the Kindle conversion step returned success.

    .PARAMETER KindleMsg
        The status message for the Kindle step ('disabled', 'skipped (...)',
        'FAILED', 'EXCEPTION', or 'OK (...)').

    .PARAMETER TtsEnabled
        Whether TTS conversion was enabled in settings.

    .PARAMETER TtsOk
        Whether the TTS conversion step returned success.

    .PARAMETER TtsMsg
        The status message for the TTS step.

    .PARAMETER Mp3Enabled
        Whether MP3 generation was requested (via flag or settings).

    .PARAMETER Mp3Ok
        Whether the MP3 generation step returned success.
    #>
    param(
        [bool]$KindleEnabled,
        [bool]$KindleOk,
        [string]$KindleMsg,
        [bool]$TtsEnabled,
        [bool]$TtsOk,
        [string]$TtsMsg,
        [bool]$Mp3Enabled,
        [bool]$Mp3Ok
    )

    # A step "was required" if it was enabled and was actually attempted
    # (not just skipped because the file format is not in supported formats).
    $kindleRequired = $KindleEnabled -and
                      ($KindleMsg -ne 'disabled') -and
                      ($KindleMsg -notlike 'skipped*')

    $ttsRequired    = $TtsEnabled -and
                      ($TtsMsg -ne 'disabled') -and
                      ($TtsMsg -notlike 'skipped*')

    # MP3 is only required if it was enabled AND TTS succeeded (MP3 gate checks $ttsOk)
    $mp3Required    = $Mp3Enabled -and $TtsOk

    $ttsPass    = (-not $ttsRequired)    -or $TtsOk
    $kindlePass = (-not $kindleRequired) -or $KindleOk
    $mp3Pass    = (-not $mp3Required)    -or $Mp3Ok

    # At least one step must have actually succeeded (guard against all-disabled)
    $anyActualSuccess = $TtsOk -or $KindleOk

    return $anyActualSuccess -and $ttsPass -and $kindlePass -and $mp3Pass
}

#endregion

#region -- File validation ---------------------------------------------------

function Test-EbookFile {
    <#
    .SYNOPSIS
        Validate an ebook file for format, size, and basic integrity.
    .DESCRIPTION
        Checks file extension, size constraints, and attempts to open the file
        with the appropriate library (pypdf for PDF, ebooklib for EPUB) to
        detect corruption.  Returns a validation result hashtable.
    .PARAMETER FilePath
        Full path to the file to validate.
    .PARAMETER MaxSizeMB
        Maximum allowed file size in MB.  Default: 500.
    .EXAMPLE
        PS> Test-EbookFile -FilePath "inbox\mybook.pdf"

        Valid  : True
        File   : mybook.pdf
        SizeMB : 12.3
        Checks : {extension: ok, size: ok, ...}
    .EXAMPLE
        PS> Test-EbookFile -FilePath "inbox\corrupt.epub"

        Valid  : False
        File   : corrupt.epub
        Reason : EPUB corrupt: ...
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [int]$MaxSizeMB = 500
    )

    $checks = @()
    $reason = ''
    $retry  = $false

    # ── Check 1: File exists ──────────────────────────────────────────────
    if (-not (Test-Path $FilePath)) {
        return @{ Valid = $false; File = (Split-Path $FilePath -Leaf); SizeMB = 0; Reason = 'File not found'; Retry = $false; Checks = @('exists: FAIL') }
    }
    $file = Get-Item $FilePath
    $checks += 'exists: ok'

    # ── Check 2: Extension ────────────────────────────────────────────────
    $cfg = Get-EbookConfig
    $allFormats = ($cfg.tts.input_formats + $cfg.kindle.input_formats | Select-Object -Unique)
    $ext = $file.Extension.TrimStart('.').ToLower()
    if ($ext -notin $allFormats) {
        return @{ Valid = $false; File = $file.Name; SizeMB = [math]::Round($file.Length / 1MB, 1); Reason = "Unsupported format: .$ext"; Retry = $false; Checks = ($checks + "extension: FAIL (.$ext)") }
    }
    $checks += "extension: ok (.$ext)"

    # ── Check 3: Zero-byte ────────────────────────────────────────────────
    if ($file.Length -eq 0) {
        return @{ Valid = $false; File = $file.Name; SizeMB = 0; Reason = 'File is empty (0 bytes)'; Retry = $false; Checks = ($checks + 'size: FAIL (0 bytes)') }
    }
    $checks += "size: ok ($([math]::Round($file.Length / 1MB, 1)) MB)"

    # ── Check 4: Maximum size ─────────────────────────────────────────────
    $sizeMB = [math]::Round($file.Length / 1MB, 1)
    if ($file.Length / 1MB -gt $MaxSizeMB) {
        return @{ Valid = $false; File = $file.Name; SizeMB = $sizeMB; Reason = "File too large: $sizeMB MB (max: $MaxSizeMB MB)"; Retry = $false; Checks = ($checks + "max-size: FAIL ($sizeMB MB > $MaxSizeMB MB)") }
    }
    $checks += "max-size: ok"

    # ── Check 5: File lock (still being written?) ─────────────────────────
    try {
        $stream = [System.IO.File]::Open($file.FullName, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::None)
        $stream.Close()
        $checks += 'lock: ok (not locked)'
    } catch {
        return @{ Valid = $false; File = $file.Name; SizeMB = $sizeMB; Reason = 'File is locked (still being written?)'; Retry = $true; Checks = ($checks + 'lock: FAIL (sharing violation)') }
    }

    # ── Check 6: Format-specific integrity ────────────────────────────────
    $python = $cfg.paths.python
    $calibreFormats = @('mobi', 'azw', 'azw3', 'djvu')

    if ($ext -eq 'pdf') {
        $integrityScript = Get-EbookTempPath -Prefix 'ebook_validate_pdf' -Extension '.py'
        try {
            @"
from pypdf import PdfReader
import sys, json
try:
    r = PdfReader(sys.argv[1])
    print(json.dumps({"valid": True, "pages": len(r.pages)}))
except Exception as e:
    print(json.dumps({"valid": False, "error": str(e)}))
"@ | Set-Content $integrityScript -Encoding UTF8

            $result = & $python $integrityScript $file.FullName 2>&1 | Where-Object { $_ -is [string] } | Select-Object -Last 1
            if ($result) {
                $parsed = $result | ConvertFrom-Json
                if ($parsed.valid) {
                    $checks += "integrity: ok (PDF, $($parsed.pages) pages)"
                } else {
                    return @{ Valid = $false; File = $file.Name; SizeMB = $sizeMB; Reason = "PDF corrupt: $($parsed.error)"; Retry = $false; Checks = ($checks + "integrity: FAIL ($($parsed.error))") }
                }
            } else {
                $checks += 'integrity: skipped (no output from validator)'
            }
        } catch {
            $checks += "integrity: skipped (pypdf error: $_)"
        } finally {
            if (Test-Path $integrityScript) { Remove-Item $integrityScript -Force -ErrorAction SilentlyContinue }
        }
    } elseif ($ext -eq 'epub') {
        $integrityScript = Get-EbookTempPath -Prefix 'ebook_validate_epub' -Extension '.py'
        try {
            @"
from ebooklib import epub
import sys, json
try:
    b = epub.read_epub(sys.argv[1], options={'ignore_ncx': True})
    print(json.dumps({"valid": True, "items": len(list(b.get_items()))}))
except Exception as e:
    print(json.dumps({"valid": False, "error": str(e)}))
"@ | Set-Content $integrityScript -Encoding UTF8

            $result = & $python $integrityScript $file.FullName 2>&1 | Where-Object { $_ -is [string] } | Select-Object -Last 1
            if ($result) {
                $parsed = $result | ConvertFrom-Json
                if ($parsed.valid) {
                    $checks += "integrity: ok (EPUB, $($parsed.items) items)"
                } else {
                    return @{ Valid = $false; File = $file.Name; SizeMB = $sizeMB; Reason = "EPUB corrupt: $($parsed.error)"; Retry = $false; Checks = ($checks + "integrity: FAIL ($($parsed.error))") }
                }
            } else {
                $checks += 'integrity: skipped (no output from validator)'
            }
        } catch {
            $checks += "integrity: skipped (ebooklib error: $_)"
        } finally {
            if (Test-Path $integrityScript) { Remove-Item $integrityScript -Force -ErrorAction SilentlyContinue }
        }
    } elseif ($ext -in $calibreFormats) {
        $checks += "integrity: skipped (Calibre-routed format)"
    } else {
        $checks += "integrity: skipped (no validator for .$ext)"
    }

    return @{ Valid = $true; File = $file.Name; SizeMB = $sizeMB; Reason = ''; Retry = $false; Checks = $checks }
}

#endregion

#region -- Main pipeline -----------------------------------------------------

function Invoke-EbookPipeline {
    <#
    .SYNOPSIS
        Scan the inbox, process any new files through TTS and Kindle converters.
    .DESCRIPTION
        Picks up every supported file in the inbox folder, skips already-processed
        files, runs TTS and/or Kindle conversion, archives the original, and logs
        everything.  Each book is processed independently -- a failure on one book
        does not stop the remaining books from being processed.

    .PARAMETER DryRun
        Log what would happen without actually converting anything.

    .PARAMETER GenerateMP3
        Generate MP3 audio from the TTS text output via Invoke-Balabolka.
        Overrides the mp3.enabled setting in settings.json.

    .PARAMETER UseClaudeChapters
        Pass -UseClaudeChapters through to Convert-ToTTS and Convert-ToKindle
        for AI-assisted chapter detection on all extraction paths.

    .PARAMETER UseOCR
        Convert-ToTTS: force Tesseract OCR extraction. Convert-ToKindle (PDFs
        only): read the book whole with the local vision model, the route a PDF
        with no text layer takes by itself (EB-394).

    .PARAMETER OcrTarget
        EB-394: the machine (r9700 or spark) that reads a PDF routed to
        whole-book OCR, instead of the default (llm.ocr.default_target).
        Forwarded to Convert-ToKindle for PDFs only.

    .PARAMETER NoAutoOcr
        EB-394: do not route a PDF with no text layer to whole-book OCR; convert
        it from its text layer as before (Tesseract fallback).

    .PARAMETER ForceColumns
        Force PyMuPDF column-aware extraction regardless of detection confidence.

    .PARAMETER ValidateVisual
        Run visual QA (Claude Vision) on each Kindle output after conversion.

    .PARAMETER NoCache
        Skip cache lookup and force fresh conversion even if a book has been
        successfully converted before.

    .PARAMETER UseVision
        Use Claude Vision API for premium Tier 3 extraction.

    .PARAMETER VisionCostLimit
        Maximum allowed cost for Vision extraction in USD. Default: 15.00.

    .PARAMETER UseGemini
        Use Gemini Flash for full book transcription (Tier 2.5). Requires GEMINI_API_KEY.

    .PARAMETER GeminiRemediate
        Use Gemini Flash to remediate low-quality pages only. Requires GEMINI_API_KEY.

    .PARAMETER GeminiCostLimit
        Maximum cost for Gemini extraction in USD. Default: 5.00.

    .PARAMETER SendToKindle
        After conversion, send the KFX output to a USB-connected Kindle device.

    .PARAMETER EmailToKindle
        After conversion, email the EPUB output to the Kindle email address
        configured in settings.json.

    .PARAMETER Profile
        Content profile: 'full' (default), 'clean-read', or 'text-only'.

    .PARAMETER NoFootnotes
        Strip footnotes from the output.

    .PARAMETER NoIndex
        Strip the index section from the output.

    .PARAMETER NoBibliography
        Strip bibliography/references from the output.

    .PARAMETER NoHyperlinks
        Remove hyperlinks from the output.

    .PARAMETER NoFrontMatter
        Strip front matter (title page, copyright, etc.) from the output.

    .PARAMETER NoBackMatter
        Strip back matter (appendices, etc.) from the output.

    .PARAMETER NoImages
        Strip image references from the output.

    .PARAMETER NoBlockQuotes
        Strip block quotes from the output.

    .PARAMETER ApplyAIFixes
        Enable AI Quality Pass fix application during Kindle conversion.

    .PARAMETER SkipPreflight
        Skip pre-flight analysis (passed through to Invoke-ConvergeLoop).

    .PARAMETER IgnoreRecommendation
        Run pre-flight analysis but do not apply its recipe as defaults.

    .PARAMETER ValidateAlignment
        Run chapter alignment verification after conversion.

    .PARAMETER SkipTTS
        Skip text extraction and generate MP3s directly from existing TXT files
        in the balabolka-txt output folder.  Implies -GenerateMP3.
        Voice, speed, and volume are read from user-defaults.json first,
        falling back to settings.json.  Useful for re-generating audiobooks
        with a different voice or speed without re-running extraction.

    .PARAMETER RetryFailed
        Reset failure counts and retry all previously-failed books that are
        still in the inbox.

    .PARAMETER ForceReprocess
        One or more wildcard patterns (PowerShell -like syntax, e.g. '*Oil Kings*').
        Any inbox file whose name matches any pattern bypasses the already-processed
        cache check and is processed unconditionally. A WARN log line is emitted per
        match. The cache record is NOT removed; this is a one-time per-run bypass.

    .EXAMPLE
        PS> Invoke-EbookPipeline
        Processes all new ebooks in the inbox folder.
    .EXAMPLE
        PS> Invoke-EbookPipeline -DryRun
        Shows what would be processed without converting anything.
    .EXAMPLE
        PS> Invoke-EbookPipeline -GenerateMP3 -UseClaudeChapters
        Converts with MP3 generation and AI-assisted chapter detection.
    .EXAMPLE
        PS> Invoke-EbookPipeline -EmailToKindle
        Converts and emails EPUB to Kindle after successful conversion.
    .EXAMPLE
        PS> Set-EbookDefaults -Voice "Microsoft Guy Online" -Speed 2
        PS> Invoke-EbookPipeline -SkipTTS
        Re-generates all audiobooks from existing TXT files with a different voice.
    #>
    [CmdletBinding()]
    param(
        [switch]$DryRun,
        [switch]$GenerateMP3,
        [switch]$UseClaudeChapters,
        [switch]$UseOCR,
        [switch]$ForceColumns,
        [switch]$ValidateVisual,
        [switch]$NoCache,
        [switch]$UseVision,
        [double]$VisionCostLimit = 15.0,
        [switch]$UseGemini,
        [switch]$GeminiRemediate,
        [double]$GeminiCostLimit = 5.0,
        [switch]$SendToKindle,
        [switch]$EmailToKindle,

        [ValidateSet('full','clean-read','text-only')]
        [string]$Profile = 'full',

        [switch]$NoFootnotes,
        [switch]$NoIndex,
        [switch]$NoBibliography,
        [switch]$NoHyperlinks,
        [switch]$NoFrontMatter,
        [switch]$NoBackMatter,
        [switch]$NoImages,
        [switch]$NoBlockQuotes,

        [switch]$ApplyAIFixes,

        # Reserved — active on Invoke-ConvergeLoop
        [switch]$SkipPreflight,
        [switch]$IgnoreRecommendation,
        [switch]$ValidateAlignment,

        [Parameter(HelpMessage = 'EB-394: the machine that reads a PDF with no text layer (r9700 or spark) instead of the default.')]
        [ValidateSet('r9700', 'spark')]
        [string]$OcrTarget,

        [Parameter(HelpMessage = 'EB-394: convert a PDF with no text layer from that layer instead of reading it whole with local OCR.')]
        [switch]$NoAutoOcr,

        [switch]$SkipTTS,
        [switch]$RetryFailed,

        [string[]]$ForceReprocess = @()
    )

    $pipelineStart  = Get-Date
    $cfg            = Get-EbookConfig
    $inboxDir       = Resolve-ProjectPath $cfg.paths.inbox
    $archiveDir     = Resolve-ProjectPath $cfg.paths.archive
    $ttsOutDir      = Resolve-ProjectPath $cfg.paths.balabolka_txt
    $kindleDir      = Resolve-ProjectPath $cfg.paths.kindle
    $audiobooksDir  = Resolve-ProjectPath $cfg.paths.audiobooks
    $procDir        = Resolve-ProjectPath $cfg.paths.processing

    Write-EbookLog "--------------------------------------------------------"
    Write-EbookLog "Pipeline started at $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
    Write-EbookLog "  Inbox:         $inboxDir"
    Write-EbookLog "  TTS output:    $ttsOutDir"
    Write-EbookLog "  Kindle output: $kindleDir"
    Write-EbookLog "  MP3 output:    $audiobooksDir"
    Write-EbookLog "  Archive:       $archiveDir"
    $mp3Active = $GenerateMP3 -or $cfg.mp3.enabled
    $sendActive = $SendToKindle -or ($cfg.kindle_delivery -and $cfg.kindle_delivery.auto_send)
    $emailActive = $EmailToKindle -or ($cfg.kindle_delivery.email -and $cfg.kindle_delivery.email.auto_send)
    Write-EbookLog "  TTS enabled:   $($cfg.tts.enabled)   |  Kindle enabled: $($cfg.kindle.enabled)   |  MP3 enabled: $mp3Active$(if ($GenerateMP3) { ' (-GenerateMP3)' })"
    if ($UseClaudeChapters) { Write-EbookLog "  Claude chapter detection: ENABLED" }
    if ($UseOCR) { Write-EbookLog "  OCR: FORCED (TTS: Tesseract; Kindle: whole-book local OCR for PDFs)" }
    if ($OcrTarget) { Write-EbookLog "  OCR machine: $OcrTarget (-OcrTarget)" }
    if ($NoAutoOcr) { Write-EbookLog "  Whole-book OCR routing: OFF (-NoAutoOcr)" }
    if ($ValidateVisual) { Write-EbookLog "  Visual QA: ENABLED" }
    if ($ForceColumns) { Write-EbookLog "  Column-aware extraction: FORCED (-ForceColumns)" }
    if ($NoCache) { Write-EbookLog "  Cache bypass: ENABLED (-NoCache)" }
    if ($sendActive) { Write-EbookLog "  Send to Kindle: ENABLED" }
    if ($emailActive) { Write-EbookLog "  Email to Kindle: ENABLED" }
    if ($ApplyAIFixes) { Write-EbookLog "  AI Quality Fix application: ENABLED (experimental)" -Level WARN }
    if ($SkipTTS) { Write-EbookLog "  MODE: SkipTTS -- skipping extraction, generating MP3 from existing TXT files" }
    if ($DryRun) { Write-EbookLog "  MODE: DRY RUN -- no files will be modified" -Level WARN }
    Write-EbookLog "--------------------------------------------------------"

    # Tesseract precondition (SCRUM-309): warn once at pipeline start so scanned
    # PDFs don't fail per-book mid-batch with an unresolvable tesseract path.
    if ($cfg.paths.tesseract) {
        $tesseractCheck = if (Test-Path $cfg.paths.tesseract) { $cfg.paths.tesseract }
                          else { Resolve-ProjectPath $cfg.paths.tesseract }
        if (-not (Test-Path $tesseractCheck)) {
            Write-EbookLog "Tesseract OCR not resolvable at '$($cfg.paths.tesseract)' -- scanned/image-only PDFs will fail OCR. Install via 'winget install --id UB-Mannheim.TesseractOCR -e' or update paths.tesseract in settings.json." -Level WARN
        }
    }

    # Ensure directories exist
    foreach ($dir in @($inboxDir, $archiveDir, $ttsOutDir, $kindleDir, $audiobooksDir, $procDir)) {
        if (-not (Test-Path $dir)) { New-Item $dir -ItemType Directory | Out-Null }
    }

    # ── SkipTTS mode: generate MP3s from existing TXT files ────────────────
    if ($SkipTTS) {
        # Resolve MP3 settings: user-defaults.json > settings.json
        $userDefaults = Get-EbookDefaults
        $mp3Voice   = if ($userDefaults.voice)           { $userDefaults.voice }  else { $cfg.mp3.voice }
        $mp3Speed   = if ($null -ne $userDefaults.speed)  { $userDefaults.speed }  else { $cfg.mp3.speed }
        $mp3Volume  = if ($null -ne $userDefaults.volume) { $userDefaults.volume } else { $cfg.mp3.volume }

        $suffix   = $cfg.tts.output_suffix   # e.g. '_balabolka.txt'
        $txtFiles = Get-ChildItem -Path $ttsOutDir -Filter "*$suffix" -File -ErrorAction SilentlyContinue

        if (-not $txtFiles) {
            Write-EbookLog "SkipTTS: no TXT files matching *$suffix found in $ttsOutDir"
            return
        }

        Write-EbookLog "SkipTTS: found $($txtFiles.Count) TXT file(s) in $ttsOutDir"
        Write-EbookLog "SkipTTS: voice=$mp3Voice  speed=$mp3Speed  volume=$mp3Volume"

        $generated = 0
        $skippedMp3 = 0
        foreach ($txt in $txtFiles) {
            $mp3File = Join-Path $audiobooksDir ([System.IO.Path]::ChangeExtension($txt.Name, '.mp3'))

            if (-not $NoCache -and (Test-Path $mp3File)) {
                Write-EbookLog "  SKIP: $($txt.Name) -- MP3 already exists"
                $skippedMp3++
                continue
            }

            if ($DryRun) {
                Write-EbookLog "  DRY RUN: would generate $mp3File" -Level WARN
                continue
            }

            Write-EbookLog "  Generating: $($txt.Name) -> $(Split-Path $mp3File -Leaf)"
            $mp3Ok = Invoke-Balabolka -InputFile $txt.FullName -OutputFile $mp3File `
                                      -Voice   $mp3Voice  `
                                      -Speed   $mp3Speed  `
                                      -Volume  $mp3Volume `
                                      -Bitrate $cfg.mp3.bitrate
            if ($mp3Ok) { $generated++ }
            else { Write-EbookLog "  FAILED: $($txt.Name)" -Level ERROR }
        }

        Write-EbookLog "SkipTTS: generated $generated MP3s from $($txtFiles.Count) existing TXT files ($skippedMp3 skipped -- MP3 already exists)"
        return
    }

    # Scan inbox
    $allFormats  = ($cfg.tts.input_formats + $cfg.kindle.input_formats | Select-Object -Unique)
    $files       = Get-ChildItem -Path $inboxDir -File |
                   Where-Object { $_.Extension.TrimStart('.').ToLower() -in $allFormats }

    if (-not $files) {
        Write-EbookLog "Inbox scan: no supported files found in $inboxDir"
        Write-EbookLog "  Supported formats: $($allFormats -join ', ')"
        return
    }

    Write-EbookLog "Inbox scan: found $($files.Count) file(s)"

    # ── Inbox file validation ─────────────────────────────────────────────
    $rejectedDir = Join-Path $inboxDir 'rejected'
    if (-not (Test-Path $rejectedDir)) { New-Item $rejectedDir -ItemType Directory -Force | Out-Null }

    $rejectedCount = (Get-ChildItem $rejectedDir -File -ErrorAction SilentlyContinue).Count
    if ($rejectedCount -gt 0) {
        Write-EbookLog "  Rejected files: inbox\rejected\ ($rejectedCount files)"
    }

    $validFiles   = @()
    $rejCount     = 0
    $lockedCount  = 0
    foreach ($f in $files) {
        $vr = Test-EbookFile -FilePath $f.FullName
        if ($vr.Valid) {
            $validFiles += $f
        } elseif ($vr.Retry) {
            Write-EbookLog "  SKIPPED (locked): $($f.Name) -- will retry next cycle" -Level WARN
            $lockedCount++
        } else {
            Write-EbookLog "  REJECTED: $($f.Name) -- $($vr.Reason)" -Level WARN
            try { Move-Item $f.FullName (Join-Path $rejectedDir $f.Name) -Force } catch {
                Write-EbookLog "    Could not move to rejected: $_" -Level WARN
            }
            $rejCount++
        }
    }
    $files = $validFiles
    Write-EbookLog "  Inbox validation: $($validFiles.Count) valid, $rejCount rejected, $lockedCount locked (skipped)"

    if (-not $files) {
        Write-EbookLog "Inbox scan: no valid files after validation"
        return
    }

    # ── Failed-books retry tracking ────────────────────────────────────────
    $logsDir      = Resolve-ProjectPath $cfg.paths.logs
    $failedPath   = Join-Path $logsDir 'failed-books.json'
    $failedBooks  = @{}
    if (Test-Path $failedPath) {
        try {
            $loaded = Get-Content $failedPath -Raw | ConvertFrom-Json
            foreach ($prop in $loaded.PSObject.Properties) {
                $failedBooks[$prop.Name] = $prop.Value
            }
        } catch {
            Write-EbookLog "  [WARN] Could not parse failed-books.json -- starting fresh" -Level WARN
        }
    }
    if ($RetryFailed -and $failedBooks.Count -gt 0) {
        Write-EbookLog "RetryFailed: resetting failure counts for $($failedBooks.Count) book(s)"
        $failedBooks = @{}
        Set-Content $failedPath '{}' -Encoding UTF8
    }

    # Tracking
    $processed    = 0
    $skipped      = 0
    $errors       = 0
    $bookNumber   = 0
    $resultLog    = @()   # collect per-book summaries for final report
    $statusPath   = Join-Path $procDir 'status.json'

    foreach ($file in $files) {
        $bookNumber++
        $bookLabel = "[$bookNumber/$($files.Count)]"
        $bookStart = Get-Date

        # Write processing status (best-effort, non-blocking)
        try {
            @{ status = 'processing'; file = $file.Name; started = (Get-Date -Format 'o'); book_number = $bookNumber; total_books = $files.Count; current_step = 'validation' } |
                ConvertTo-Json | Set-Content $statusPath -Encoding UTF8
        } catch {}

        # Skip books that have failed too many times (max 3 attempts)
        $failKey = $file.Name
        if ($failedBooks.ContainsKey($failKey)) {
            $failCount = $failedBooks[$failKey].failures
            if ($failCount -ge 3) {
                Write-EbookLog "$bookLabel SKIP (failed $failCount times): $failKey" -Level WARN
                $skipped++
                $resultLog += [PSCustomObject]@{
                    File = $file.Name; TTS = 'skip'; Kindle = 'skip'; MP3 = 'skip'; DeviceSend = 'n/a'; EmailSend = 'n/a'; Status = 'max-failures'; Time = '-'
                }
                continue
            }
        }

        # Skip already-processed (unless -ForceReprocess matches this file)
        $forceMatch = $ForceReprocess | Where-Object { $file.Name -like $_ } | Select-Object -First 1
        if ($forceMatch) {
            Write-EbookLog "Pipeline: -ForceReprocess matched '$($file.Name)' against '$forceMatch'; bypassing already-processed check" -Level WARN
        } elseif (Test-AlreadyProcessed $file.FullName) {
            Write-EbookLog "$bookLabel SKIP (already processed): $($file.Name)" -Level WARN
            $skipped++
            $resultLog += [PSCustomObject]@{
                File = $file.Name; TTS = 'skip'; Kindle = 'skip'; MP3 = 'skip'; DeviceSend = 'n/a'; EmailSend = 'n/a'; Status = 'skipped'; Time = '-'
            }
            continue
        }

        $sizeMB = [math]::Round($file.Length / 1MB, 1)
        $ext    = $file.Extension.TrimStart('.').ToLower()
        Write-EbookLog "----------------------------------------------------"
        Write-EbookLog "$bookLabel $($file.Name)  ($sizeMB MB, .$ext)"

        if ($DryRun) {
            Write-EbookLog "  DRY RUN: would process this file" -Level WARN
            $resultLog += [PSCustomObject]@{
                File = $file.Name; TTS = 'dry-run'; Kindle = 'dry-run'; MP3 = 'dry-run'; DeviceSend = 'n/a'; EmailSend = 'n/a'; Status = 'dry-run'; Time = '-'
            }
            continue
        }

        # Copy to processing dir
        $workCopy = Join-Path $procDir $file.Name
        try {
            Copy-Item $file.FullName $workCopy -Force
            Write-EbookLog "  Copied to processing: $procDir"
        }
        catch {
            Write-EbookLog "  Failed to copy to processing dir: $_" -Level ERROR
            $errors++
            $resultLog += [PSCustomObject]@{
                File = $file.Name; TTS = 'n/a'; Kindle = 'n/a'; MP3 = 'n/a'; DeviceSend = 'n/a'; EmailSend = 'n/a'; Status = 'COPY FAILED'; Time = '-'
            }
            continue
        }

        $ttsOk     = $false
        $ttsMsg    = 'disabled'
        $kindleOk  = $false
        $kindleMsg = 'disabled'
        $kindleResult = $null   # never the previous book's result
        $mp3Ok     = $false
        $mp3Msg    = 'disabled'

        # TTS conversion
        if ($cfg.tts.enabled) {
            if ($ext -notin $cfg.tts.input_formats) {
                Write-EbookLog "  TTS: skipping -- .$ext not in supported formats ($($cfg.tts.input_formats -join ', '))" -Level WARN
                $ttsMsg = "skipped (.$ext)"
            } else {
                Write-EbookLog "  TTS: starting conversion..."
                try { (@{ status = 'processing'; file = $file.Name; started = $bookStart.ToString('o'); book_number = $bookNumber; total_books = $files.Count; current_step = 'TTS extraction' } | ConvertTo-Json) | Set-Content $statusPath -Encoding UTF8 } catch {}
                $ttsStart = Get-Date
                try {
                    $ttsOk = Convert-ToTTS -InputFile $workCopy -OutputDir $ttsOutDir -UseClaudeChapters:$UseClaudeChapters -UseOCR:$UseOCR -ForceColumns:$ForceColumns
                    $ttsDuration = (Get-Date) - $ttsStart

                    if ($ttsOk) {
                        Write-EbookLog "  TTS: SUCCESS ($([math]::Round($ttsDuration.TotalSeconds, 1))s)" -Level SUCCESS
                        $ttsMsg = "OK ($([math]::Round($ttsDuration.TotalSeconds, 1))s)"
                    } else {
                        Write-EbookLog "  TTS: converter returned failure (exit code non-zero)" -Level ERROR
                        $ttsMsg = 'FAILED (exit code)'
                    }
                }
                catch {
                    $ttsDuration = (Get-Date) - $ttsStart
                    Write-EbookLog "  TTS: EXCEPTION after $([math]::Round($ttsDuration.TotalSeconds, 1))s -- $_" -Level ERROR
                    Write-EbookLog "  TTS: $($_.ScriptStackTrace)" -Level ERROR
                    $ttsMsg = 'EXCEPTION'
                }
            }
        }

        # MP3 generation
        if (($GenerateMP3 -or $cfg.mp3.enabled) -and $ttsOk) {
            if ($GenerateMP3 -and -not $cfg.mp3.enabled) {
                Write-EbookLog "  MP3: enabled via -GenerateMP3 flag"
            } else {
                Write-EbookLog "  MP3: enabled via settings.json"
            }
            # Resolve MP3 settings: user-defaults.json > settings.json
            $userDefaults = Get-EbookDefaults
            $mp3Voice   = if ($userDefaults.voice)           { $userDefaults.voice }  else { $cfg.mp3.voice }
            $mp3Speed   = if ($null -ne $userDefaults.speed)  { $userDefaults.speed }  else { $cfg.mp3.speed }
            $mp3Volume  = if ($null -ne $userDefaults.volume) { $userDefaults.volume } else { $cfg.mp3.volume }

            # Reconstruct the TXT filename that Convert-ToTTS produced.
            # Mirrors the safe_stem logic in extract_tts_text.py.
            $stem     = [System.IO.Path]::GetFileNameWithoutExtension($workCopy)
            $safeStem = ($stem -replace '[^\w\s\-]', '').Trim() -replace ' ', '_'
            $txtFile  = Join-Path $ttsOutDir ($safeStem + $cfg.tts.output_suffix)
            $mp3File  = Join-Path $audiobooksDir ([System.IO.Path]::ChangeExtension(
                            (Split-Path $txtFile -Leaf), '.mp3'))

            if (-not (Test-Path $txtFile)) {
                Write-EbookLog "  MP3: TXT file not found -- $txtFile" -Level WARN
                $mp3Msg = 'skipped (txt missing)'
            } else {
                Write-EbookLog "  MP3: starting generation..."
                try { (@{ status = 'processing'; file = $file.Name; started = $bookStart.ToString('o'); book_number = $bookNumber; total_books = $files.Count; current_step = 'MP3 generation' } | ConvertTo-Json) | Set-Content $statusPath -Encoding UTF8 } catch {}
                $mp3Start = Get-Date
                try {
                    $ttsEngine = $cfg.mp3.engine ?? 'balabolka'
                    if ($ttsEngine -eq 'kokoro') {
                        $mp3Ok = Invoke-KokoroTTS -InputFile  $txtFile `
                                                   -OutputDir (Split-Path $mp3File -Parent)
                    } else {
                        $mp3Ok = Invoke-Balabolka -InputFile $txtFile -OutputFile $mp3File `
                                                  -Voice   $mp3Voice  `
                                                  -Speed   $mp3Speed  `
                                                  -Volume  $mp3Volume `
                                                  -Bitrate $cfg.mp3.bitrate
                    }

                    $mp3Duration = (Get-Date) - $mp3Start
                    if ($mp3Ok) {
                        Write-EbookLog "  MP3: SUCCESS ($([math]::Round($mp3Duration.TotalSeconds, 1))s)" -Level SUCCESS
                        $mp3Msg = "OK ($([math]::Round($mp3Duration.TotalSeconds, 1))s)"
                    } else {
                        Write-EbookLog "  MP3: generation failed" -Level ERROR
                        $mp3Msg = 'FAILED'
                    }
                } catch {
                    $mp3Duration = (Get-Date) - $mp3Start
                    Write-EbookLog "  MP3: EXCEPTION after $([math]::Round($mp3Duration.TotalSeconds, 1))s -- $_" -Level ERROR
                    $mp3Msg = 'EXCEPTION'
                }
            }
        }

        # Kindle conversion
        if ($cfg.kindle.enabled) {
            if ($ext -notin $cfg.kindle.input_formats) {
                Write-EbookLog "  Kindle: skipping -- .$ext not in supported formats ($($cfg.kindle.input_formats -join ', '))" -Level WARN
                $kindleMsg = "skipped (.$ext)"
            } else {
                Write-EbookLog "  Kindle: starting conversion..."
                try { (@{ status = 'processing'; file = $file.Name; started = $bookStart.ToString('o'); book_number = $bookNumber; total_books = $files.Count; current_step = 'Kindle conversion' } | ConvertTo-Json) | Set-Content $statusPath -Encoding UTF8 } catch {}
                # Auto-enable HTML extraction for PDFs — the pdfminer HTML path is
                # superior to legacy TXT (preserves headings, images, footnotes, links).
                $useHtml = ($ext -eq 'pdf')
                if ($useHtml) {
                    Write-EbookLog "  Kindle: HTML extraction enabled for PDF (images + semantic headings)"
                }
                # EB-394: Convert-ToKindle decides the route itself (a PDF with no text layer is read whole by the
                # local vision model). The pipeline only forwards the operator's switches, and only for a PDF:
                # an EPUB in the same run is never refused for them. TTS still gets -UseOCR (Tesseract).
                $kindleUseOcr = $UseOCR -and $ext -eq 'pdf'
                $kindleTarget = @{}
                if ($OcrTarget -and $ext -eq 'pdf') { $kindleTarget.OcrTarget = $OcrTarget }
                # NOTE: For multi-file merges (e.g. Obsidian notes), use Merge-ToKindle instead
                $kindleStart = Get-Date
                try {
                    $kindleResult = Convert-ToKindle -InputFile $workCopy -OutputDir $kindleDir `
                        -UseHtmlExtraction:$useHtml `
                        -UseClaudeChapters:$UseClaudeChapters `
                        -UseOCR:$kindleUseOcr `
                        -NoAutoOcr:$NoAutoOcr `
                        @kindleTarget `
                        -ForceColumns:$ForceColumns `
                        -ValidateVisual:$ValidateVisual `
                        -NoCache:$NoCache `
                        -UseVision:$UseVision `
                        -VisionCostLimit $VisionCostLimit `
                        -UseGemini:$UseGemini `
                        -GeminiRemediate:$GeminiRemediate `
                        -GeminiCostLimit $GeminiCostLimit `
                        -ProduceEpub:$emailActive `
                        -ApplyAIFixes:$ApplyAIFixes `
                        -Profile $Profile `
                        -NoFootnotes:$NoFootnotes `
                        -NoIndex:$NoIndex `
                        -NoBibliography:$NoBibliography `
                        -NoHyperlinks:$NoHyperlinks `
                        -NoFrontMatter:$NoFrontMatter `
                        -NoBackMatter:$NoBackMatter `
                        -NoImages:$NoImages `
                        -NoBlockQuotes:$NoBlockQuotes
                    $kindleDuration = (Get-Date) - $kindleStart
                    $kindleOk = $kindleResult -and $kindleResult.Success

                    $kindleQualityScore  = if ($kindleResult) { $kindleResult.QualityScore }  else { 0 }
                    $kindleQualityStatus = if ($kindleResult) { $kindleResult.QualityStatus } else { 'FAILED' }

                    if ($kindleOk) {
                        Write-EbookLog "  Kindle: SUCCESS ($kindleQualityStatus, $kindleQualityScore/100, $([math]::Round($kindleDuration.TotalSeconds, 1))s)" -Level SUCCESS
                        $kindleMsg = "OK ($kindleQualityStatus, $kindleQualityScore/100, $([math]::Round($kindleDuration.TotalSeconds, 1))s)"
                    } elseif ($kindleResult -and $kindleResult.Route -eq 'ocr') {
                        Write-EbookLog "  Kindle: converter returned failure (route=ocr: the book has no text layer and was not read whole; the reason is logged above)" -Level ERROR
                        $kindleMsg = 'FAILED (route=ocr)'
                    } else {
                        Write-EbookLog "  Kindle: converter returned failure" -Level ERROR
                        $kindleMsg = 'FAILED'
                    }
                }
                catch {
                    $kindleDuration = (Get-Date) - $kindleStart
                    Write-EbookLog "  Kindle: EXCEPTION after $([math]::Round($kindleDuration.TotalSeconds, 1))s -- $_" -Level ERROR
                    Write-EbookLog "  Kindle: $($_.ScriptStackTrace)" -Level ERROR
                    $kindleMsg = 'EXCEPTION'
                    $kindleQualityStatus = 'FAILED'
                    $kindleQualityScore = 0
                }
            }
        }

        # Quality gate: review folder routing
        if ($kindleOk -and $kindleQualityStatus -in @('NEEDS_REVIEW', 'POOR')) {
            $qGateCfg = (Get-EbookConfig).quality_gate
            if ($qGateCfg -and $qGateCfg.review_folder -and $kindleResult.OutputPath) {
                $reviewDir = Join-Path $kindleDir 'review'
                if (-not (Test-Path $reviewDir)) { New-Item $reviewDir -ItemType Directory -Force | Out-Null }
                $reviewDest = Join-Path $reviewDir (Split-Path $kindleResult.OutputPath -Leaf)
                Copy-Item $kindleResult.OutputPath $reviewDest -Force -ErrorAction SilentlyContinue
                Write-EbookLog "  Kindle: quality $kindleQualityStatus — copy placed in review/ folder" -Level WARN
            }
        }

        # Quality gate: block poor-quality delivery
        $deliveryBlocked = $false
        if ($kindleOk -and $kindleQualityStatus -eq 'POOR') {
            $qGateCfg = (Get-EbookConfig).quality_gate
            if ($qGateCfg -and $qGateCfg.block_poor_delivery) {
                Write-EbookLog "  Kindle: delivery BLOCKED — quality $kindleQualityStatus ($kindleQualityScore/100) below acceptable threshold" -Level WARN
                $deliveryBlocked = $true
            }
        }

        # The file Convert-ToKindle made. It is named "Title - Author", so the source's name does not find it (EB-481).
        $kindleFile = if ($kindleOk) { $kindleResult.OutputPath }
        if ($kindleFile -and -not (Test-Path -LiteralPath $kindleFile)) { $kindleFile = $null }

        # Send to Kindle device
        $sentToKindle = $false
        if ($kindleOk -and $sendActive -and (-not $deliveryBlocked)) {
            if ($kindleFile) {
                try {
                    Write-EbookLog "  Sending to Kindle device..."
                    $sentToKindle = (Send-ToKindle -InputFile $kindleFile) -eq $true
                    if (-not $sentToKindle) { Write-EbookLog "  Send to Kindle: the book was not sent (the reason is logged above)" -Level WARN }
                } catch {
                    Write-EbookLog "  Send to Kindle failed: $_" -Level WARN
                }
            } else {
                Write-EbookLog "  Send to Kindle: the converted file is not there, nothing sent" -Level WARN
            }
        }

        # Email to Kindle: the EPUB beside that file. One older than the file is from an earlier conversion.
        $emailedToKindle = $false
        if ($kindleOk -and $emailActive -and (-not $deliveryBlocked)) {
            $epubFile = if ($kindleFile) { Get-Item -LiteralPath ([IO.Path]::ChangeExtension($kindleFile, '.epub')) -ErrorAction SilentlyContinue }
            if ($epubFile -and $epubFile.LastWriteTime -lt (Get-Item -LiteralPath $kindleFile).LastWriteTime) { $epubFile = $null }
            if ($epubFile) {
                try {
                    Write-EbookLog "  Emailing to Kindle..."
                    $emailedToKindle = (Send-ToKindle -InputFile $epubFile.FullName -Email) -eq $true
                    if (-not $emailedToKindle) { Write-EbookLog "  Email to Kindle: the book was not sent (the reason is logged above)" -Level WARN }
                } catch {
                    Write-EbookLog "  Email to Kindle failed: $_" -Level WARN
                }
            } else {
                Write-EbookLog "  Email to Kindle: no EPUB of this conversion beside the converted file, nothing sent" -Level WARN
            }
        }

        # Per-book result
        $bookDuration = (Get-Date) - $bookStart
        $bookTime     = "$([math]::Round($bookDuration.TotalSeconds, 1))s"
        $anySuccess   = $ttsOk -or $kindleOk   # MP3 failure does not affect this
        # EB-394: a PDF routed to whole-book OCR that was not read (refused, or the OCR failed) stays in the inbox
        # and takes one strike, even when TTS succeeded: archiving it would take the book out of the inbox for good.
        # The 3-strike skip bounds the retries.
        $routedKindleFailed = (-not $kindleOk) -and $kindleResult -and $kindleResult.Route -eq 'ocr'
        if ($routedKindleFailed) { $anySuccess = $false }

        # SCRUM-317: Only mark processed when the full requested chain succeeded.
        # $anySuccess (TTS -or Kindle) is kept for $processed counter and status display,
        # but Add-ProcessedFile is gated on all enabled/attempted steps succeeding.
        $allRequiredSucceeded = Test-FullChainSucceeded `
            -KindleEnabled $cfg.kindle.enabled `
            -KindleOk      $kindleOk `
            -KindleMsg     $kindleMsg `
            -TtsEnabled    $cfg.tts.enabled `
            -TtsOk         $ttsOk `
            -TtsMsg        $ttsMsg `
            -Mp3Enabled    ($GenerateMP3 -or $cfg.mp3.enabled) `
            -Mp3Ok         $mp3Ok

        if ($anySuccess) {
            try { (@{ status = 'processing'; file = $file.Name; started = $bookStart.ToString('o'); book_number = $bookNumber; total_books = $files.Count; current_step = 'archiving' } | ConvertTo-Json) | Set-Content $statusPath -Encoding UTF8 } catch {}
            # Archive the original — only mark processed when full chain succeeded (SCRUM-317)
            if ($allRequiredSucceeded) {
                Add-ProcessedFile $file.FullName
            } else {
                Write-EbookLog "  NOT marking processed: one or more required steps failed (TTS:$ttsMsg | Kindle:$kindleMsg | MP3:$mp3Msg)" -Level WARN
            }

            if ($cfg.archive_originals) {
                try {
                    $archiveDest = Join-Path $archiveDir $file.Name
                    if (Test-Path $archiveDest) {
                        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
                        $archiveDest = Join-Path $archiveDir ("{0}_{1}{2}" -f $file.BaseName, $stamp, $file.Extension)
                    }
                    Move-Item $file.FullName $archiveDest -Force
                    Write-EbookLog "  Archived original -> $archiveDest"
                }
                catch {
                    Write-EbookLog "  Archive failed (original left in inbox): $_" -Level WARN
                }
            }

            $processed++
            $bookStatus = if ($ttsOk -and $kindleOk) {
                if ($kindleQualityStatus -eq 'CLEAN')       { 'OK' }
                elseif ($kindleQualityStatus -eq 'ACCEPTABLE') { 'OK' }
                elseif ($kindleQualityStatus -eq 'NEEDS_REVIEW') { 'REVIEW' }
                elseif ($kindleQualityStatus -eq 'POOR')    { 'POOR' }
                else { 'OK' }
            }
            elseif ($ttsOk)    { 'TTS only' }
            else               { 'Kindle only' }

            Write-EbookLog "  Result: $bookStatus  ($bookTime)" -Level SUCCESS
        } else {
            $errors++
            $bookStatus = 'FAILED'
            $failWhat = if ($routedKindleFailed) { 'Kindle whole-book OCR did not run or failed (route=ocr)' } else { 'ALL STEPS FAILED' }
            Write-EbookLog "  Result: $failWhat -- file left in inbox ($bookTime)" -Level ERROR

            # Track failure in failed-books.json
            $failKey = $file.Name
            $prevFail = if ($failedBooks.ContainsKey($failKey)) { $failedBooks[$failKey].failures } else { 0 }
            $failedBooks[$failKey] = @{
                failures     = $prevFail + 1
                last_attempt = (Get-Date -Format 'o')
                last_error   = "$ttsMsg / $kindleMsg"
            }
            try { $failedBooks | ConvertTo-Json -Depth 3 | Set-Content $failedPath -Encoding UTF8 } catch {}
        }

        $devSendStatus  = if ($sendActive -and $kindleOk) { if ($sentToKindle) { 'OK' } else { 'FAILED' } } elseif ($sendActive) { 'skipped' } else { 'n/a' }
        $emailSendStatus = if ($emailActive -and $kindleOk) { if ($emailedToKindle) { 'OK' } else { 'FAILED' } } elseif ($emailActive) { 'skipped' } else { 'n/a' }
        $resultLog += [PSCustomObject]@{
            File = $file.Name; TTS = $ttsMsg; Kindle = $kindleMsg; MP3 = $mp3Msg; DeviceSend = $devSendStatus; EmailSend = $emailSendStatus; Status = $bookStatus; Time = $bookTime; Quality = $kindleQualityStatus
        }

        # Cleanup processing copy
        if (Test-Path $workCopy) {
            try { Remove-Item $workCopy -Force } catch {}
        }
    }

    # Final summary
    $totalDuration = (Get-Date) - $pipelineStart
    $totalTime     = "$([math]::Round($totalDuration.TotalSeconds, 1))s"

    Write-EbookLog "--------------------------------------------------------"
    Write-EbookLog "PIPELINE SUMMARY  ($totalTime total)"
    Write-EbookLog "  Books processed:  $processed"
    Write-EbookLog "  Books skipped:    $skipped"
    Write-EbookLog "  Books failed:     $errors"
    Write-EbookLog "  Total scanned:    $($files.Count)"
    Write-EbookLog "--------------------------------------------------------"

    foreach ($entry in $resultLog) {
        $icon = switch ($entry.Status) {
            'OK'          { '+' }
            'REVIEW'      { '?' }
            'POOR'        { '!' }
            'TTS only'    { '~' }
            'Kindle only' { '~' }
            'skipped'     { '-' }
            'dry-run'     { '?' }
            default       { 'x' }
        }
        $level = if ($entry.Status -like 'FAIL*') { 'ERROR' }
                 elseif ($entry.Status -eq 'OK')  { 'SUCCESS' }
                 elseif ($entry.Status -in @('REVIEW', 'POOR')) { 'WARN' }
                 else                              { 'INFO' }

        $shortName = if ($entry.File.Length -gt 55) { $entry.File.Substring(0, 52) + '...' } else { $entry.File }
        $deliveryInfo = ''
        if ($sendActive)  { $deliveryInfo += "  |  USB: $($entry.DeviceSend)" }
        if ($emailActive) { $deliveryInfo += "  |  Email: $($entry.EmailSend)" }
        Write-EbookLog "  $icon $shortName  |  TTS: $($entry.TTS)  |  Kindle: $($entry.Kindle)  |  MP3: $($entry.MP3)$deliveryInfo" -Level $level
    }

    # Quality summary
    $qualityEntries = $resultLog | Where-Object { $_.Quality -and $_.Quality -ne 'FAILED' }
    if ($qualityEntries) {
        $qualityCounts = $qualityEntries | Group-Object -Property Quality
        $qualitySummary = ($qualityCounts | ForEach-Object { "$($_.Count) $($_.Name)" }) -join ', '
        Write-EbookLog "  Quality breakdown: $qualitySummary"
    }

    Write-EbookLog "--------------------------------------------------------"

    # Notifications
    if ($processed -gt 0) {
        Send-EbookNotification -Title 'Ebook Automation' `
            -Message "$processed book(s) converted successfully" -Type Success
    }
    if ($errors -gt 0) {
        Send-EbookNotification -Title 'Ebook Automation -- errors' `
            -Message "$errors file(s) failed -- check the log" -Type Warning
    }

    # Clear processing status
    if (Test-Path $statusPath) { Remove-Item $statusPath -Force -ErrorAction SilentlyContinue }

    # Daily summary log (condensed, append-mode)
    if ($processed -gt 0 -or $errors -gt 0) {
        $summaryPath = Join-Path (Resolve-ProjectPath $cfg.paths.logs) 'daily-summary.txt'
        $summaryLines = @()
        $summaryLines += "=== Pipeline Summary -- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="
        $summaryLines += "Books processed: $processed"
        foreach ($entry in $resultLog) {
            if ($entry.Status -eq 'skipped' -or $entry.Status -eq 'max-failures') { continue }
            $icon = if ($entry.Status -like 'FAIL*') { 'FAILED' } else { 'OK' }
            $details = "TTS: $($entry.TTS), Kindle: $($entry.Kindle)"
            $summaryLines += "  ${icon}: $($entry.File) ($details, $($entry.Time))"
        }
        $summaryLines += "Total time: $totalTime"
        $summaryLines += "================================================"
        $summaryLines += ""
        try { $summaryLines | Add-Content $summaryPath -Encoding UTF8 } catch {}
    }
}

#endregion

#region -- Scheduled task management -----------------------------------------

# EB-422: how long one scheduled pipeline run may take before Task Scheduler stops it. A scan routed to whole-book OCR
# (EB-394) takes about 14 s a page on the Spark (11.8 s for the OCR, mean of 1,806 production calls, and about 2 s for
# the text check), so the hour the task had stopped a 458-page book part way. 8 hours covers about 2,000 pages.
# scheduler.time_limit_hours changes it; a value not above zero is ignored, and it is never above 72 hours (3 days,
# the longest Task Scheduler offers), so a large setting cannot overflow a TimeSpan.
function Get-EbookTaskTimeLimit {
    [CmdletBinding()]
    [OutputType([TimeSpan])]
    param([AllowNull()]$Config)
    $hours = 8.0
    $scheduler = if ($Config) { $Config.scheduler } else { $null }
    if ($scheduler) {
        $h = $scheduler.time_limit_hours -as [double]
        if ($h -gt 0) { $hours = [math]::Min(72.0, $h) }
    }
    return [TimeSpan]::FromHours($hours)
}

# EB-459: where the scheduled task lives, its name, and how it logs on. ClaudeInfra's task standard (INFRA-404) keeps
# each project's tasks in a folder of their own, \EbookAutomation\ here (EbookAutomation-PatternDBSync is in it), named
# <Project>-<Purpose> and logged on as S4U, so a task runs in session 0 whether or not Joe is signed in and never
# flashes a console window. The pipeline task was registered at the root as 'EbookAutomation', the name of that folder.
# Task Scheduler keeps a folder as a directory and a task as a file under C:\Windows\System32\Tasks, so it refused the
# task: "Cannot create a file when that file already exists". scheduler.task_path, task_name and logon_type change
# these. logon_type is S4U or Interactive, in any case; for anything else LogonType is $null and LogonTypeSetting holds
# what was written. ClaudeInfra's weekly compliance audit expects S4U unless its task registry declares the task
# Interactive.
function Get-EbookTaskTarget {
    [CmdletBinding()]
    param([AllowNull()]$Config)
    $scheduler = if ($Config) { $Config.scheduler } else { $null }
    $name  = if ($scheduler) { [string]$scheduler.task_name }  else { '' }
    $path  = if ($scheduler) { [string]$scheduler.task_path }  else { '' }
    $logon = if ($scheduler) { [string]$scheduler.logon_type } else { '' }
    if ([string]::IsNullOrWhiteSpace($name))  { $name  = 'EbookAutomation-Pipeline' }
    if ([string]::IsNullOrWhiteSpace($path))  { $path  = '\EbookAutomation\' }
    if ([string]::IsNullOrWhiteSpace($logon)) { $logon = 'S4U' }
    $folder = $path.Trim().Trim('\')
    [pscustomobject]@{
        TaskPath         = if ($folder) { "\$folder\" } else { '\' }
        TaskName         = $name.Trim()
        LogonType        = @{ 'S4U' = 'S4U'; 'Interactive' = 'Interactive' }[$logon.Trim()]
        LogonTypeSetting = $logon.Trim()
    }
}

# EB-459: the task runs PowerShell 7. Windows PowerShell 5.1 cannot parse this module (?? and the three-argument
# Join-Path are PowerShell 7 only), so the task, which ran powershell.exe, would have failed at Import-Module on every
# run. This takes the pwsh.exe running the install, else the first one on the PATH, else $null.
function Get-EbookPwshPath {
    [CmdletBinding()]
    [OutputType([string])]
    param()
    $here = Join-Path $PSHOME 'pwsh.exe'
    if (Test-Path -LiteralPath $here -PathType Leaf) { return $here }
    $found = Get-Command 'pwsh.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    return $null
}

# EB-459: what a failed registration means. Every failure used to be reported as missing administrator rights, a name
# already taken included. Task Scheduler's cmdlets throw a CimException whose own HResult is the generic 0x80131500;
# the Win32 code is only in the error id ("HRESULT 0x80070005,Register-ScheduledTask"), so the hint is read from there.
function Get-EbookTaskRegisterHint {
    [CmdletBinding()]
    [OutputType([string])]
    param(
        [Parameter(Mandatory)][System.Management.Automation.ErrorRecord]$ErrorRecord,
        [string]$TaskPath,
        [string]$TaskName
    )
    $id = [string]$ErrorRecord.FullyQualifiedErrorId
    $ex = $ErrorRecord.Exception
    if ($id -match '\b0x80070005\b' -or $ex -is [System.UnauthorizedAccessException]) {
        return 'Registering the task needs PowerShell 7 run as Administrator.'
    }
    if ($id -match '\b0x800700b7\b' -or ($ex -and $ex.HResult -eq -2147024713)) {
        return ("Task Scheduler already holds a folder or a task named '$TaskName' in '$TaskPath'; " +
            'set scheduler.task_name or scheduler.task_path to another name.')
    }
    return $null
}

function Install-EbookScheduledTask {
    <#
    .SYNOPSIS
        Register a Windows Scheduled Task that runs the pipeline automatically.
    .DESCRIPTION
        Creates the task \EbookAutomation\EbookAutomation-Pipeline (settings.json
        scheduler.task_path and scheduler.task_name), which fires every N minutes
        (scheduler.interval_minutes) and at logon (scheduler.run_on_login), and is
        stopped after scheduler.time_limit_hours (8 by default; see
        Get-EbookTaskTimeLimit). It runs PowerShell 7 (pwsh.exe), hidden, from the
        project folder, logged on as S4U unless scheduler.logon_type says
        Interactive (see Get-EbookTaskTarget).
        Also writes the launcher script (module\Run-Pipeline.ps1) that the task runs.
    .PARAMETER Force
        Replace an existing scheduled task if one is already registered.
    .EXAMPLE
        PS> Install-EbookScheduledTask
        Registers the scheduled task with settings from settings.json.
    .EXAMPLE
        PS> Install-EbookScheduledTask -Force
        Re-registers the task, replacing the existing one.
    .NOTES
        Run it from PowerShell 7 started as Administrator: the task runs at the
        highest run level.
    #>
    [CmdletBinding()]
    param(
        [switch]$Force   # Replace existing task if present
    )

    $cfg          = Get-EbookConfig
    $target       = Get-EbookTaskTarget -Config $cfg
    $taskPath     = $target.TaskPath
    $taskName     = $target.TaskName
    $fullName     = "$taskPath$taskName"
    $intervalMins = $cfg.scheduler.interval_minutes
    $modulePath   = Join-Path $script:ModuleRoot 'module' 'EbookAutomation.psm1'
    $runnerScript = Join-Path $script:ModuleRoot 'module\Run-Pipeline.ps1'

    if (-not $target.LogonType) {
        Write-EbookLog "scheduler.logon_type must be S4U or Interactive, not '$($target.LogonTypeSetting)'; nothing registered" -Level ERROR
        return
    }
    $pwsh = Get-EbookPwshPath
    if (-not $pwsh) {
        Write-EbookLog ("PowerShell 7 (pwsh.exe) not found: the task needs it, as Windows PowerShell 5.1 cannot load " +
            'this module (EB-459); nothing registered') -Level ERROR
        return
    }

    if ((Get-ScheduledTask -TaskPath $taskPath -TaskName $taskName -ErrorAction SilentlyContinue) -and -not $Force) {
        Write-EbookLog "Scheduled task '$fullName' already exists. Use -Force to replace." -Level WARN
        return
    }

    # Write the launcher script that the task will call
    $projectRoot = $script:ModuleRoot
    $launcherContent = @"
# Auto-generated launcher for EbookAutomation scheduled task
# Regenerated by Install-EbookScheduledTask -- do not edit manually
`$ErrorActionPreference = 'Continue'

try {
    Import-Module '$modulePath' -Force

    # Read user defaults for pipeline flags
    `$defaults = Get-EbookDefaults

    `$pipelineArgs = @{}
    if (`$defaults.generate_mp3)       { `$pipelineArgs['GenerateMP3'] = `$true }
    if (`$defaults.use_claude_chapters) { `$pipelineArgs['UseClaudeChapters'] = `$true }

    Invoke-EbookPipeline @pipelineArgs
}
catch {
    # Write error to a persistent location (not just console)
    `$errorLog = Join-Path '$projectRoot' 'logs' 'scheduler-errors.txt'
    `$timestamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    "`$timestamp  SCHEDULER ERROR: `$_" | Add-Content `$errorLog -Encoding UTF8
    "`$timestamp  Stack: `$(`$_.ScriptStackTrace)" | Add-Content `$errorLog -Encoding UTF8
    exit 1
}
"@
    # With a byte order mark, as the tracked copy has: in PowerShell 7, -Encoding UTF8 writes none, so each install
    # showed module\Run-Pipeline.ps1 as changed (EB-459).
    Set-Content $runnerScript $launcherContent -Encoding utf8BOM

    $action    = New-ScheduledTaskAction `
        -Execute $pwsh `
        -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runnerScript`"" `
        -WorkingDirectory $projectRoot

    $triggers = @(
        New-ScheduledTaskTrigger -RepetitionInterval (New-TimeSpan -Minutes $intervalMins) -Once -At (Get-Date)
    )

    if ($cfg.scheduler.run_on_login) {
        $triggers += New-ScheduledTaskTrigger -AtLogOn
    }

    $timeLimit = Get-EbookTaskTimeLimit -Config $cfg
    $settings  = New-ScheduledTaskSettingsSet `
        -ExecutionTimeLimit $timeLimit `
        -RunOnlyIfNetworkAvailable:$false `
        -StartWhenAvailable `
        -MultipleInstances IgnoreNew

    $principal = New-ScheduledTaskPrincipal `
        -UserId "$env:USERDOMAIN\$env:USERNAME" `
        -LogonType $target.LogonType `
        -RunLevel Highest

    if (Get-ScheduledTask -TaskPath $taskPath -TaskName $taskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskPath $taskPath -TaskName $taskName -Confirm:$false
    }

    try {
        Register-ScheduledTask `
            -TaskPath  $taskPath `
            -TaskName  $taskName `
            -Action    $action `
            -Trigger   $triggers `
            -Settings  $settings `
            -Principal $principal `
            -Description "Automatically converts new ebooks in the inbox to TTS text and Kindle format" `
            -ErrorAction Stop |
            Out-Null

        Write-EbookLog ("Scheduled task '$fullName' registered (every $intervalMins min, time limit " +
            "$($timeLimit.TotalHours) h); it runs $pwsh as $($principal.UserId), $($target.LogonType)") -Level SUCCESS
    } catch {
        Write-EbookLog "Failed to register scheduled task '$fullName': $_" -Level ERROR
        $hint = Get-EbookTaskRegisterHint -ErrorRecord $_ -TaskPath $taskPath -TaskName $taskName
        if ($hint) { Write-EbookLog "  $hint" -Level ERROR }
    }
}

function Uninstall-EbookScheduledTask {
    <#
    .SYNOPSIS
        Remove the Windows Scheduled Task created by Install-EbookScheduledTask.
    .DESCRIPTION
        Unregisters the scheduled task that settings.json names (scheduler.task_path
        and scheduler.task_name; see Get-EbookTaskTarget).  No-ops with a warning if
        the task is not found.
    .EXAMPLE
        PS> Uninstall-EbookScheduledTask
        Removes the \EbookAutomation\EbookAutomation-Pipeline scheduled task.
    #>
    [CmdletBinding()]
    param()
    $cfg      = Get-EbookConfig
    $target   = Get-EbookTaskTarget -Config $cfg
    $fullName = "$($target.TaskPath)$($target.TaskName)"

    if (Get-ScheduledTask -TaskPath $target.TaskPath -TaskName $target.TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskPath $target.TaskPath -TaskName $target.TaskName -Confirm:$false
        Write-EbookLog "Scheduled task '$fullName' removed" -Level SUCCESS
    } else {
        Write-EbookLog "Scheduled task '$fullName' not found" -Level WARN
    }
}

function Get-EbookTaskStatus {
    <#
    .SYNOPSIS
        Show the current state of the scheduled task and last run info.
    .DESCRIPTION
        Queries the Windows Task Scheduler for the pipeline task (scheduler.task_path
        and scheduler.task_name; see Get-EbookTaskTarget) and returns an object with
        TaskPath, TaskName, State, LogonType, LastRunTime, LastResult, and
        NextRunTime.  Returns nothing if the task is not installed.
    .EXAMPLE
        PS> Get-EbookTaskStatus

        TaskPath    : \EbookAutomation\
        TaskName    : EbookAutomation-Pipeline
        State       : Ready
        LogonType   : S4U
        LastRunTime : 2026-03-27 08:00:00
        LastResult  : 0
        NextRunTime : 2026-03-27 08:30:00
    #>
    [CmdletBinding()]
    param()
    $cfg    = Get-EbookConfig
    $target = Get-EbookTaskTarget -Config $cfg
    $task   = Get-ScheduledTask -TaskPath $target.TaskPath -TaskName $target.TaskName -ErrorAction SilentlyContinue

    if (-not $task) {
        Write-Host "Task '$($target.TaskPath)$($target.TaskName)' is not installed." -ForegroundColor Yellow
        return
    }

    $info = Get-ScheduledTaskInfo -TaskPath $target.TaskPath -TaskName $target.TaskName
    [PSCustomObject]@{
        TaskPath    = $target.TaskPath
        TaskName    = $target.TaskName
        State       = $task.State
        LogonType   = $task.Principal.LogonType
        LastRunTime = $info.LastRunTime
        LastResult  = $info.LastTaskResult
        NextRunTime = $info.NextRunTime
    } | Format-List
}

#endregion

#region -- Setup wizard ------------------------------------------------------

function Initialize-EbookAutomation {
    <#
    .SYNOPSIS
        First-time setup: verify dependencies, create folders, optionally install task.
    .DESCRIPTION
        Runs a four-step setup wizard:
          1. Checks Python (and pypdf, pytesseract)
          2. Checks Calibre (and KFX Output plugin)
          3. Checks Tesseract OCR (optional)
          4. Creates all required directories from settings.json

        Optionally registers a Windows Scheduled Task at the end.
    .PARAMETER InstallTask
        If specified, also calls Install-EbookScheduledTask after the setup
        wizard completes successfully.
    .EXAMPLE
        PS> Initialize-EbookAutomation
        Runs the full dependency check and folder creation wizard.
    .EXAMPLE
        PS> Initialize-EbookAutomation -InstallTask
        Runs setup and registers the scheduled task in one step.
    #>
    [CmdletBinding()]
    param(
        [switch]$InstallTask
    )

    Write-Host "`n=== Ebook Automation Setup ===" -ForegroundColor Cyan
    $cfg = Get-EbookConfig
    $ok  = $true

    # Check Python
    Write-Host "`n[1/4] Checking Python..." -ForegroundColor White
    try {
        $pyVer = & $cfg.paths.python --version 2>&1
        Write-Host "  + $pyVer" -ForegroundColor Green
    } catch {
        Write-Host "  x Python not found. Install from python.org and ensure it is in PATH." -ForegroundColor Red
        $ok = $false
    }

    # Check pypdf
    try {
        & $cfg.paths.python -c "import pypdf" 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Host "  + pypdf installed" -ForegroundColor Green
        } else {
            Write-Host "  x pypdf not found. Run: pip install pypdf" -ForegroundColor Red
            $ok = $false
        }
    } catch {}

    # Check pytesseract
    try {
        $pytesseractCheck = & $cfg.paths.python -c "import pytesseract; print('ok')" 2>&1
        if ($pytesseractCheck -eq 'ok') {
            Write-Host "  + pytesseract installed" -ForegroundColor Green
        } else {
            Write-Host "  [Optional] pytesseract not installed (python -m pip install pytesseract)" -ForegroundColor Yellow
        }
    } catch {}

    # Check Calibre
    Write-Host "`n[2/4] Checking Calibre..." -ForegroundColor White
    $calibrePath = Resolve-ProjectPath $cfg.paths.calibre
    if (Test-Path $calibrePath) {
        Write-Host "  + Calibre found at $calibrePath" -ForegroundColor Green

        # Check calibredb and calibre-debug (for Send-ToKindle)
        $calibreDir = Split-Path $calibrePath -Parent
        $exeSuffix    = if ($IsLinux -or $IsMacOS) { '' } else { '.exe' }
        $calibreDbPath  = Join-Path $calibreDir "calibredb$exeSuffix"
        $calibreDbgPath = Join-Path $calibreDir "calibre-debug$exeSuffix"
        if (Test-Path $calibreDbPath) {
            Write-Host "  + calibredb${exeSuffix}: $calibreDbPath" -ForegroundColor Green
        } else {
            Write-Host "  [Optional] calibredb$exeSuffix not found (needed for Send-ToKindle)" -ForegroundColor Yellow
        }
        if (Test-Path $calibreDbgPath) {
            Write-Host "  + calibre-debug${exeSuffix}: $calibreDbgPath" -ForegroundColor Green
        } else {
            Write-Host "  [Optional] calibre-debug$exeSuffix not found (needed for Send-ToKindle)" -ForegroundColor Yellow
        }

        # Check email delivery configuration
        $emailCfg = $cfg.kindle_delivery.email
        if ($emailCfg -and $emailCfg.smtp_user) {
            Write-Host "`n  [Optional] Send-to-Kindle email configured" -ForegroundColor White
            Write-Host "    + SMTP server: $($emailCfg.smtp_server):$($emailCfg.smtp_port)" -ForegroundColor Green
            Write-Host "    + Sender: $($emailCfg.smtp_user)" -ForegroundColor Green
            if ($emailCfg.kindle_address) {
                Write-Host "    + Kindle: $($emailCfg.kindle_address)" -ForegroundColor Green
            } else {
                Write-Host "    ! Kindle address not configured (kindle_delivery.email.kindle_address)" -ForegroundColor Yellow
            }
            Write-Host "    ! REMINDER: Your sender address ($($emailCfg.smtp_user)) must be on Amazon's" -ForegroundColor Yellow
            Write-Host "      Approved Personal Document E-mail List. Configure at:" -ForegroundColor Yellow
            Write-Host "      amazon.com/manageyourkindle -> Preferences -> Personal Document Settings" -ForegroundColor Yellow

            # Check Ghostscript
            $gsPath = $cfg.paths.ghostscript
            $gsFound = $false
            if ($gsPath -and (Test-Path $gsPath)) {
                Write-Host "    + Ghostscript: $gsPath" -ForegroundColor Green
                $gsFound = $true
            } else {
                $gsProbe = Get-Command 'gswin64c' -ErrorAction SilentlyContinue
                if (-not $gsProbe) { $gsProbe = Get-Command 'gs' -ErrorAction SilentlyContinue }
                if ($gsProbe) {
                    Write-Host "    + Ghostscript: $($gsProbe.Source) (found on PATH)" -ForegroundColor Green
                    $gsFound = $true
                }
            }
            if (-not $gsFound) {
                Write-Host "    [Optional] Ghostscript not found (PDF compression will use PyMuPDF)" -ForegroundColor DarkGray
            }
        }
    } else {
        Write-Host "  ! Calibre not found at $calibrePath" -ForegroundColor Yellow
        Write-Host "    Install from calibre-ebook.com or update config/settings.json" -ForegroundColor Yellow
        Write-Host "    Kindle conversion will be skipped until Calibre is configured." -ForegroundColor Yellow
    }

    # Check Tesseract OCR
    Write-Host "`n[3/4] Checking Tesseract OCR..." -ForegroundColor White
    $tesseractPath = $cfg.paths.tesseract
    if ($tesseractPath) {
        $resolvedTesseract = if (Test-Path $tesseractPath) { $tesseractPath }
                             else { Resolve-ProjectPath $tesseractPath }

        if (Test-Path $resolvedTesseract) {
            $tesseractVersion = & $resolvedTesseract --version 2>&1 | Select-Object -First 1
            Write-Host "  + Tesseract OCR: $resolvedTesseract ($tesseractVersion)" -ForegroundColor Green
        } else {
            Write-Host "  [Optional] Tesseract OCR not found at $tesseractPath" -ForegroundColor Yellow
            Write-Host "    Install from github.com/UB-Mannheim/tesseract/wiki" -ForegroundColor Yellow
            Write-Host "    Scanned PDF conversion will be skipped without Tesseract." -ForegroundColor Yellow
        }
    } else {
        Write-Host "  [Optional] Tesseract OCR: not configured in settings.json" -ForegroundColor DarkGray
    }

    # Create folders
    Write-Host "`n[4/4] Creating folders..." -ForegroundColor White
    $dirs = @(
        $cfg.paths.inbox,
        $cfg.paths.processing,
        $cfg.paths.archive,
        $cfg.paths.logs,
        $cfg.paths.audiobooks,
        $cfg.paths.kindle,
        $cfg.paths.balabolka_txt,
        $cfg.paths.episodes,
        $cfg.paths.dictionaries
    )
    foreach ($d in $dirs) {
        $full = Resolve-ProjectPath $d
        if (-not (Test-Path $full)) {
            New-Item $full -ItemType Directory | Out-Null
            Write-Host "  Created: $full" -ForegroundColor Green
        } else {
            Write-Host "  Exists:  $full" -ForegroundColor DarkGray
        }
    }

    # Install scheduled task
    if ($InstallTask) {
        Write-Host "`nInstalling scheduled task..." -ForegroundColor White
        Install-EbookScheduledTask
    }

    Write-Host "`n=== Setup complete ===" -ForegroundColor $(if ($ok) { 'Green' } else { 'Yellow' })
    if (-not $ok) {
        Write-Host "Fix the issues above, then run Initialize-EbookAutomation again." -ForegroundColor Yellow
    } else {
        Write-Host @"

Next steps:
  1. Drop a PDF or EPUB into:   $(Resolve-ProjectPath $cfg.paths.inbox)
  2. Run manually:              Invoke-EbookPipeline
  3. Install scheduled task:    Install-EbookScheduledTask
  4. Check status:              Get-EbookTaskStatus

"@ -ForegroundColor Cyan
    }
}

#endregion

#region -- YouTube packaging -------------------------------------------------

function Convert-BriefToYouTube {
    <#
    .SYNOPSIS
        Combine Balabolka MP3 segments with a cover image to produce
        YouTube-ready MP4 files using FFmpeg.

    .DESCRIPTION
        Balabolka splits a daily brief into one MP3 per ALL-CAPS segment heading.
        This function takes those MP3s and a static cover image and produces one
        MP4 per segment -- ready to upload to YouTube individually, or combined
        into a single full-episode video.

        FFmpeg must be installed and available on the PATH, or the path to
        ffmpeg.exe must be set in config\settings.json under paths.ffmpeg.

    .PARAMETER InputFolder
        Folder containing the MP3 files from Balabolka. Defaults to
        output\audiobooks if not specified.

    .PARAMETER CoverImage
        Path to the cover image (JPG or PNG) to use as the video background.
        Recommended size: 1920x1080 (16:9). If omitted, looks for cover.jpg or
        cover.png in the InputFolder.

    .PARAMETER OutputFolder
        Where to save the MP4 files. Defaults to output\episodes.

    .PARAMETER EpisodeName
        Prefix added to each output filename. E.g. "FOH_Brief_Mar15" produces
        "FOH_Brief_Mar15_01_SEGMENT_TITLE.mp4". Defaults to today's date.

    .PARAMETER Combine
        If specified, also produce a single combined MP4 of all segments in order
        after the individual files are created.

    .PARAMETER DryRun
        Show what would be created without actually running FFmpeg.

    .EXAMPLE
        Convert-BriefToYouTube -CoverImage "F:\Projects\EbookAutomation\cover.jpg"

    .EXAMPLE
        Convert-BriefToYouTube `
            -InputFolder "F:\Projects\EbookAutomation\output\audiobooks" `
            -CoverImage  "F:\Projects\EbookAutomation\cover.jpg" `
            -EpisodeName "FOH_Brief_Mar15_IranArc" `
            -Combine
    #>
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [string]$InputFolder  = '',
        [string]$CoverImage   = '',
        [string]$OutputFolder = '',
        [string]$EpisodeName  = '',
        [switch]$Combine,
        [switch]$DryRun
    )

    $cfg = Get-EbookConfig

    # Resolve paths
    if (-not $InputFolder)  { $InputFolder  = Resolve-ProjectPath $cfg.paths.audiobooks }
    if (-not $OutputFolder) { $OutputFolder = Resolve-ProjectPath $cfg.paths.episodes }
    if (-not $EpisodeName)  { $EpisodeName  = "FOH_Brief_{0}" -f (Get-Date -Format 'yyyy-MM-dd') }

    # Locate FFmpeg
    $ffmpeg = $cfg.paths.ffmpeg
    if (-not $ffmpeg) { $ffmpeg = 'ffmpeg' }
    try {
        $null = & $ffmpeg -version 2>&1
    } catch {
        Write-EbookLog "FFmpeg not found at '$ffmpeg'. Install FFmpeg and ensure it is on your PATH, or set paths.ffmpeg in settings.json." -Level ERROR
        Write-Host @"

  Install FFmpeg:
    winget install ffmpeg
  -- or --
    Download from https://ffmpeg.org/download.html and add to PATH.

"@ -ForegroundColor Yellow
        return
    }

    # Locate cover image
    if (-not $CoverImage) {
        foreach ($name in @('cover.jpg','cover.png','cover.jpeg')) {
            $candidate = Join-Path $InputFolder $name
            if (Test-Path $candidate) { $CoverImage = $candidate; break }
        }
    }
    if (-not $CoverImage -or -not (Test-Path $CoverImage)) {
        Write-EbookLog "Cover image not found. Provide -CoverImage path or place cover.jpg in the input folder." -Level ERROR
        return
    }
    Write-EbookLog "Cover image : $CoverImage" -Level INFO

    # Find MP3 files
    $mp3s = Get-ChildItem -Path $InputFolder -Filter '*.mp3' | Sort-Object Name
    if (-not $mp3s) {
        Write-EbookLog "No MP3 files found in: $InputFolder" -Level WARN
        return
    }
    Write-EbookLog "Found $($mp3s.Count) MP3 file(s) in $InputFolder" -Level INFO

    # Create output folder
    if (-not (Test-Path $OutputFolder)) {
        New-Item $OutputFolder -ItemType Directory | Out-Null
        Write-EbookLog "Created output folder: $OutputFolder" -Level INFO
    }

    # Convert each MP3 to MP4
    $ffErrFile   = Get-EbookTempPath -Prefix 'ffmpeg_err' -Extension '.txt'
    $concatFile  = Get-EbookTempPath -Prefix 'ffmpeg_concat' -Extension '.txt'
    $outputFiles = @()
    $index = 1

    foreach ($mp3 in $mp3s) {
        # Build output filename: EpisodeName_01_original-name.mp4
        $baseName   = [System.IO.Path]::GetFileNameWithoutExtension($mp3.Name)
        $outName    = "{0}_{1:D2}_{2}.mp4" -f $EpisodeName, $index, $baseName
        $outPath    = Join-Path $OutputFolder $outName

        Write-Host ("  [{0}/{1}] {2}" -f $index, $mp3s.Count, $mp3.Name) -ForegroundColor Cyan

        if ($DryRun) {
            Write-Host "    [DryRun] Would create: $outName" -ForegroundColor DarkGray
        } else {
            # FFmpeg: loop the cover image, mux with audio, stop when audio ends
            $ffArgs = @(
                '-y',
                '-loop', '1',
                '-i', "`"$CoverImage`"",
                '-i', "`"$($mp3.FullName)`"",
                '-c:v', 'libx264',
                '-tune', 'stillimage',
                '-c:a', 'aac',
                '-b:a', '192k',
                '-pix_fmt', 'yuv420p',
                '-shortest',
                "`"$outPath`""
            )

            $proc = Start-Process -FilePath $ffmpeg `
                                  -ArgumentList ($ffArgs -join ' ') `
                                  -Wait -PassThru -NoNewWindow `
                                  -RedirectStandardError $ffErrFile

            if ($proc.ExitCode -eq 0) {
                $sizeMB = [math]::Round((Get-Item $outPath).Length / 1MB, 1)
                Write-EbookLog "Created: $outName ($sizeMB MB)" -Level SUCCESS
                $outputFiles += $outPath
            } else {
                $errText = Get-Content $ffErrFile -Tail 5 -ErrorAction SilentlyContinue
                Write-EbookLog "FFmpeg failed on $($mp3.Name): $errText" -Level ERROR
            }
        }
        $index++
    }

    # Combine into single episode video (optional)
    if ($Combine -and $outputFiles.Count -gt 1) {
        Write-Host "`n  Combining $($outputFiles.Count) segments into single episode..." -ForegroundColor White

        $combinedName = "{0}_FULL_EPISODE.mp4" -f $EpisodeName
        $combinedPath = Join-Path $OutputFolder $combinedName

        # Build FFmpeg concat list
        $outputFiles | ForEach-Object { "file '$_'" } | Set-Content $concatFile -Encoding UTF8

        if ($DryRun) {
            Write-Host "    [DryRun] Would create combined: $combinedName" -ForegroundColor DarkGray
        } else {
            $concatArgs = "-y -f concat -safe 0 -i `"$concatFile`" -c copy `"$combinedPath`""
            $proc = Start-Process -FilePath $ffmpeg `
                                  -ArgumentList $concatArgs `
                                  -Wait -PassThru -NoNewWindow `
                                  -RedirectStandardError $ffErrFile

            if ($proc.ExitCode -eq 0) {
                $sizeMB = [math]::Round((Get-Item $combinedPath).Length / 1MB, 1)
                Write-EbookLog "Combined episode: $combinedName ($sizeMB MB)" -Level SUCCESS
            } else {
                $errText = Get-Content $ffErrFile -Tail 5 -ErrorAction SilentlyContinue
                Write-EbookLog "Combine step failed: $errText" -Level ERROR
            }
        }
    }

    foreach ($f in @($ffErrFile, $concatFile)) {
        if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
    }

    # Summary
    Write-Host ""
    if ($DryRun) {
        Write-EbookLog "DryRun complete. $($mp3s.Count) file(s) would be created in: $OutputFolder" -Level INFO
    } else {
        Write-EbookLog "YouTube packaging complete. Output: $OutputFolder" -Level SUCCESS
        Write-Host @"

  Next steps:
    1. Open YouTube Studio:  https://studio.youtube.com
    2. Click 'Create' -> 'Upload videos'
    3. Upload individual segments or the FULL_EPISODE file
    4. Set visibility to 'Unlisted' to share via link only,
       or 'Public' to appear in search.

"@ -ForegroundColor Cyan
    }
}

#endregion

function Test-BalabolkaVoices {
    <#
    .SYNOPSIS
        Diagnostic: list SAPI voices available to balcon and flag mismatches against settings.json.
    .DESCRIPTION
        Runs balcon -l to discover registered SAPI voices, then compares against the
        narrator, dialogue, and blockquote voices configured in settings.json voice_tags.
        Warns on any mismatch so the user can fix voice names before synthesis.
    .EXAMPLE
        PS> Test-BalabolkaVoices
        Lists all available voices and flags any config mismatches.
    #>
    [CmdletBinding()]
    param()

    $cfg    = Get-EbookConfig
    $balcon = Resolve-ProjectPath $cfg.paths.balcon

    if (-not (Test-Path $balcon)) {
        Write-EbookLog "Test-BalabolkaVoices: balcon.exe not found at: $balcon" -Level ERROR
        return $false
    }

    $voiceList = & $balcon -l 2>$null
    $available = $voiceList | Where-Object { $_ -match '^\s+\S' } |
                 ForEach-Object { $_.Trim() }

    Write-EbookLog "Available SAPI voices ($($available.Count)):" -Level INFO
    foreach ($v in $available) {
        Write-EbookLog "  $v"
    }

    # Check configured voices against available list
    $narrator   = $cfg.mp3.voice
    $dialogue   = $cfg.voice_tags.dialogue_voice
    $blockquote = $cfg.voice_tags.blockquote_voice

    $allOk = $true
    foreach ($entry in @(
        @{ Name = 'Narrator (mp3.voice)';            Voice = $narrator },
        @{ Name = 'Dialogue (voice_tags.dialogue)';   Voice = $dialogue },
        @{ Name = 'Blockquote (voice_tags.blockquote)'; Voice = $blockquote }
    )) {
        if ($entry.Voice -and ($entry.Voice -notin $available)) {
            Write-EbookLog "  MISMATCH: $($entry.Name) = '$($entry.Voice)' -- NOT in SAPI registry" -Level WARN
            $allOk = $false
        } else {
            Write-EbookLog "  OK: $($entry.Name) = '$($entry.Voice)'"
        }
    }

    return $allOk
}


function Invoke-Balabolka {
    <#
    .SYNOPSIS
        Convert a TXT file to MP3 audio using balcon.exe and ffmpeg.
    .DESCRIPTION
        Stage 1 -- balcon.exe synthesises speech to a temporary WAV file using -w,
        which suppresses speaker playback. Progress is monitored via WAV file growth.

        Stage 2 -- ffmpeg encodes the WAV to 128k MP3, then the temp WAV is deleted.

    .PARAMETER InputFile
        Path to the Balabolka-ready .txt file.
    .PARAMETER OutputFile
        Path for the output .mp3 file.
    .PARAMETER Voice
        TTS voice name. Default: 'Microsoft Steffan Online'.
    .PARAMETER Speed
        Speech speed (-10 to +10). Default: 0.
    .PARAMETER Volume
        Speech volume (0-100). Default: 100.
    .PARAMETER DictionaryFile
        Path to a .dic pronunciation file.
        Defaults to dictionaries\master_pronunciation.dic if present.
    .PARAMETER Bitrate
        MP3 bitrate for ffmpeg. Default: 128k.
    .EXAMPLE
        PS> Invoke-Balabolka -InputFile "F:\Projects\EbookAutomation\output\balabolka-txt\MyBook.txt" `
                             -OutputFile "F:\Projects\EbookAutomation\output\audiobooks\MyBook.mp3"
        Converts TTS text to MP3 using the default voice and settings.
    .EXAMPLE
        PS> Invoke-Balabolka -InputFile ".\output\balabolka-txt\Brief.txt" `
                             -OutputFile ".\output\audiobooks\Brief.mp3" `
                             -Voice "Microsoft Guy Online" -Speed 2
        Converts with an alternate voice at slightly faster speed.
    .NOTES
        Requires balcon.exe (in tools\balcon) and ffmpeg on PATH or in settings.json.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$InputFile,
        [Parameter(Mandatory)][string]$OutputFile,
        [string]$Voice          = 'Microsoft Steffan Online',
        [int]   $Speed          = 0,
        [int]   $Volume         = 100,
        [string]$DictionaryFile = '',
        [string]$Bitrate        = '128k'
    )

    $cfg    = Get-EbookConfig
    $balcon = Resolve-ProjectPath $cfg.paths.balcon
    $ffmpeg = $cfg.paths.ffmpeg   # may be just 'ffmpeg' (on PATH) or a full path

    if (-not (Test-Path $balcon)) {
        Write-EbookLog "Invoke-Balabolka: balcon.exe not found at: $balcon" -Level ERROR
        return $false
    }

    if (-not (Test-Path $InputFile)) {
        Write-EbookLog "Invoke-Balabolka: input file not found: $InputFile" -Level ERROR
        return $false
    }

    # Resolve dictionary
    $dictPath = ''
    if ($DictionaryFile) {
        $dictPath = $DictionaryFile
    } else {
        $defaultDic = Resolve-ProjectPath 'dictionaries\master_pronunciation.dic'
        if (Test-Path $defaultDic) { $dictPath = $defaultDic }
    }

    # Ensure output directory exists
    $outDir = Split-Path $OutputFile -Parent
    if ($outDir -and -not (Test-Path $outDir)) {
        New-Item $outDir -ItemType Directory -Force | Out-Null
    }

    # Temp WAV path (same folder as output, cleaned up in finally)
    $tempWav = [System.IO.Path]::ChangeExtension($OutputFile, '.tmp.wav')

    # ── Voice validation: verify requested voice exists in SAPI ──
    $voiceList = & $balcon -l 2>$null
    if ($voiceList) {
        $available = $voiceList | Where-Object { $_ -match '^\s+\S' } |
                     ForEach-Object { $_.Trim() }
        if ($available -and ($Voice -notin $available)) {
            Write-EbookLog "Balabolka: WARNING -- voice '$Voice' not found in SAPI registry" -Level WARN
            Write-EbookLog "Balabolka: available voices: $($available -join ', ')" -Level WARN
        }
    }

    Write-EbookLog "Balabolka: voice=$Voice  speed=$Speed  volume=$Volume"
    if ($dictPath) { Write-EbookLog "Balabolka: dictionary=$dictPath" }
    Write-EbookLog "Balabolka: $InputFile -> $OutputFile"

    try {
        # Stage 1: TTS -> WAV (no speaker output -- -w suppresses playback)
        # -enc utf8: pipeline output is UTF-8; ensures SAPI XML tags are parsed correctly
        $balconArgs = @('-f', "`"$InputFile`"", '-w', "`"$tempWav`"",
                        '-n', "`"$Voice`"", '-s', $Speed, '-v', $Volume,
                        '-enc', 'utf8')
        if ($dictPath) { $balconArgs += '-d', "`"$dictPath`"" }

        $errFile   = Get-EbookTempPath -Prefix 'balcon_err' -Extension '.txt'
        $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

        # Track input size for ETA estimation
        # Heuristic: 1 KB of TXT ≈ 900 KB of WAV at 22050 Hz 16-bit mono
        $inputSizeKB   = (Get-Item $InputFile).Length / 1KB
        $estimatedWavKB = $inputSizeKB * 900

        $estMinutes = [math]::Round($estimatedWavKB / 1KB / 60 / 100, 0)
        if ($estMinutes -gt 1) {
            Write-EbookLog "Balabolka: estimated synthesis time: ~${estMinutes} minutes"
        }

        $proc = Start-Process -FilePath $balcon `
                              -ArgumentList ($balconArgs -join ' ') `
                              -PassThru -NoNewWindow `
                              -RedirectStandardError $errFile

        while (-not $proc.HasExited) {
            Start-Sleep -Seconds 3
            $sizeMB = if (Test-Path $tempWav) {
                [math]::Round((Get-Item $tempWav).Length / 1MB, 1)
            } else { 0 }
            $elapsedSec = $stopwatch.Elapsed.TotalSeconds
            $wavSizeKB  = if (Test-Path $tempWav) { (Get-Item $tempWav).Length / 1KB } else { 0 }

            if ($wavSizeKB -gt 100 -and $elapsedSec -gt 5 -and $estimatedWavKB -gt 0) {
                $rateKBps    = $wavSizeKB / $elapsedSec
                $remainingKB = [math]::Max(0, $estimatedWavKB - $wavSizeKB)
                $etaSeconds  = if ($rateKBps -gt 0) { $remainingKB / $rateKBps } else { 0 }
                $etaMin      = [math]::Round($etaSeconds / 60, 0)
                $pctDone     = [math]::Min(99, [math]::Round(($wavSizeKB / $estimatedWavKB) * 100, 0))
                Write-EbookLog "Balabolka: synthesising... $sizeMB MB ($pctDone% — ~${etaMin}m remaining)"
            } else {
                Write-EbookLog "Balabolka: synthesising... ($sizeMB MB)"
            }
        }

        if ($proc.ExitCode -ne 0) {
            $errText = if (Test-Path $errFile) { Get-Content $errFile -Raw } else { '(no stderr)' }
            Write-EbookLog "Balabolka: balcon failed (exit $($proc.ExitCode)) -- $errText" -Level ERROR
            return $false
        }

        $wavMB = [math]::Round((Get-Item $tempWav).Length / 1MB, 1)
        Write-EbookLog "Balabolka: synthesis done -- WAV $wavMB MB in $([math]::Round($stopwatch.Elapsed.TotalSeconds, 1))s"

        # Stage 2: WAV -> MP3 via ffmpeg
        Write-EbookLog "Balabolka: encoding MP3..."
        $ffmpegArgs = "-y -i `"$tempWav`" -b:a $Bitrate -loglevel error `"$OutputFile`""
        $ffErrFile  = Get-EbookTempPath -Prefix 'ffmpeg_err' -Extension '.txt'

        $ffProc = Start-Process -FilePath $ffmpeg `
                                -ArgumentList $ffmpegArgs `
                                -Wait -PassThru -NoNewWindow `
                                -RedirectStandardError $ffErrFile

        if ($ffProc.ExitCode -ne 0) {
            $errText = if (Test-Path $ffErrFile) { Get-Content $ffErrFile -Raw } else { '(no stderr)' }
            Write-EbookLog "Balabolka: ffmpeg failed (exit $($ffProc.ExitCode)) -- $errText" -Level ERROR
            return $false
        }

        $elapsed = [math]::Round($stopwatch.Elapsed.TotalSeconds, 1)
        $mp3MB   = if (Test-Path $OutputFile) { [math]::Round((Get-Item $OutputFile).Length / 1MB, 2) } else { '?' }
        Write-EbookLog "Balabolka: done -- $OutputFile ($mp3MB MB, ${elapsed}s total)"
        return $true

    } catch {
        Write-EbookLog "Balabolka: exception -- $_" -Level ERROR
        return $false
    } finally {
        foreach ($f in @($tempWav, $errFile, $ffErrFile)) {
            if ($f -and (Test-Path $f)) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
        }
    }
}

function Invoke-KokoroTTS {
    <#
    .SYNOPSIS
        Convert a _balabolka.txt file to audio using Kokoro neural TTS.
    .DESCRIPTION
        Calls tools\kokoro_synth.py which splits the input on ALL-CAPS chapter
        headings, synthesises each chapter via Kokoro ONNX, and optionally
        stitches the results to a chaptered M4B. Run scripts\install-kokoro.ps1
        once before first use to install the model and Python package.
    .PARAMETER InputFile
        Path to a _balabolka.txt file produced by Convert-ToTTS.
    .PARAMETER OutputDir
        Output directory. Chapter WAVs land in <OutputDir>\<stem>\ and the
        final M4B lands at <OutputDir>\<stem>.m4b.
    .PARAMETER Voice
        Kokoro voice ID (default: from config kokoro.voice, fallback af_heart).
    .PARAMETER Speed
        Speed multiplier (default: from config kokoro.speed, fallback 1.0).
    .PARAMETER StitchM4B
        Produce a single chaptered M4B after synthesis.
        Defaults to config kokoro.stitch_m4b.
    .PARAMETER Device
        Inference device: auto | cpu | gpu (default: config kokoro.device).
    .EXAMPLE
        PS> Invoke-KokoroTTS -InputFile output\balabolka-txt\MyBook_balabolka.txt `
                              -OutputDir output\audiobooks -StitchM4B
    .NOTES
        Requires: scripts\install-kokoro.ps1 run once. ffmpeg must be on PATH.
        Words the voice says wrongly are mended by the lexicon that config kokoro.lexicon names
        (EB-509). An empty setting uses none; a file that is not there is a warning.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$InputFile,
        [Parameter(Mandatory)][string]$OutputDir,
        [string]$Voice      = '',
        [float] $Speed      = 0,
        [switch]$StitchM4B,
        [string]$Device     = ''
    )

    $cfg    = Get-EbookConfig
    $python = $cfg.paths.python
    $script = Resolve-ProjectPath 'tools\kokoro_synth.py'

    if (-not (Test-Path $python)) {
        Write-EbookLog "KokoroTTS: python not found at: $python" -Level ERROR
        return $false
    }
    if (-not (Test-Path $script)) {
        Write-EbookLog "KokoroTTS: kokoro_synth.py not found at: $script" -Level ERROR
        return $false
    }
    if (-not (Test-Path $InputFile)) {
        Write-EbookLog "KokoroTTS: input file not found: $InputFile" -Level ERROR
        return $false
    }

    # Resolve config with param overrides
    $kcfg      = $cfg.kokoro
    $useVoice  = if ($Voice)  { $Voice  } else { $kcfg.voice  ?? 'af_heart' }
    $useSpeed  = if ($Speed -ne 0) { $Speed } else { $kcfg.speed  ?? 1.0 }
    $useDevice = if ($Device) { $Device } else { $kcfg.device ?? 'auto' }
    $doStitch  = $StitchM4B.IsPresent -or ($kcfg.stitch_m4b -eq $true)
    $modelDir  = Resolve-ProjectPath ($kcfg.model_dir ?? 'tools\kokoro-models')
    $ffmpeg    = $cfg.paths.ffmpeg ?? 'ffmpeg'

    $lexicon   = if ($kcfg.lexicon) { Resolve-ProjectPath $kcfg.lexicon } else { '' }
    if ($lexicon -and -not (Test-Path -LiteralPath $lexicon -PathType Leaf)) {
        Write-EbookLog "KokoroTTS: pronunciation lexicon not found, going on without it: $lexicon" -Level WARN
        $lexicon = ''
    }

    New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

    $pyArgs = @(
        $script,
        '--input',      "`"$InputFile`"",
        '--output-dir', "`"$OutputDir`"",
        '--voice',      $useVoice,
        '--speed',      $useSpeed,
        '--model-dir',  "`"$modelDir`"",
        '--device',     $useDevice,
        '--ffmpeg',     "`"$ffmpeg`""
    )
    if ($doStitch) { $pyArgs += '--stitch' }
    if ($lexicon)  { $pyArgs += '--lexicon', "`"$lexicon`"" }

    $lexiconName = if ($lexicon) { Split-Path $lexicon -Leaf } else { 'none' }
    Write-EbookLog "KokoroTTS: voice=$useVoice  speed=$useSpeed  device=$useDevice  stitch=$doStitch  lexicon=$lexiconName"
    Write-EbookLog "KokoroTTS: $InputFile -> $OutputDir"

    try {
        $proc = Start-Process -FilePath $python -ArgumentList ($pyArgs -join ' ') `
                              -Wait -PassThru -NoNewWindow
        if ($proc.ExitCode -ne 0) {
            Write-EbookLog "KokoroTTS: kokoro_synth.py exited with code $($proc.ExitCode)" -Level ERROR
            return $false
        }
        Write-EbookLog "KokoroTTS: done"
        return $true
    } catch {
        Write-EbookLog "KokoroTTS: exception -- $_" -Level ERROR
        return $false
    }
}

#region -- Claude API integration --------------------------------------------

function Update-HtmlChapterHeadings {
    <# Apply confirmed chapter levels without replacing existing heading content. #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$HtmlContent,
        [Parameter(Mandatory)] [object[]]$Chapters
    )
    $inserted = 0
    $promoted = 0
    $existing = 0
    $missing = 0
    $headingRx = [regex]::new('<(?<tag>h[123])\b(?<attrs>[^>]*)>(?<body>.*?)</\k<tag>\s*>', 'IgnoreCase, Singleline')
    foreach ($chapter in $Chapters) {
        $title = [regex]::Replace([System.Net.WebUtility]::HtmlDecode([string]$chapter.title), '\s+', ' ').Trim()
        if (-not $title) { continue }
        $tag = switch ($chapter.level) { 1 { 'h1' } 2 { 'h2' } 3 { 'h3' } default { 'h2' } }
        $matchedHeading = $null
        foreach ($candidate in $headingRx.Matches($HtmlContent)) {
            $visible = [System.Net.WebUtility]::HtmlDecode([regex]::Replace($candidate.Groups['body'].Value, '<[^>]+>', ''))
            $visible = [regex]::Replace($visible, '\s+', ' ').Trim()
            if ($visible -eq $title) { $matchedHeading = $candidate; break }
        }
        if ($null -ne $matchedHeading) {
            if ($matchedHeading.Groups['tag'].Value -eq 'h3' -and $tag -in @('h1', 'h2')) {
                $replacement = '<' + $tag + $matchedHeading.Groups['attrs'].Value + '>' + $matchedHeading.Groups['body'].Value + '</' + $tag + '>'
                $HtmlContent = $HtmlContent.Substring(0, $matchedHeading.Index) + $replacement + $HtmlContent.Substring($matchedHeading.Index + $matchedHeading.Length)
                $promoted++
            } else {
                $existing++
            }
            continue
        }

        # Keep the existing paragraph insertion rules, allowing line wrapping.
        $words = $title -split '\s+'
        $escapedTitle = ($words | ForEach-Object { [regex]::Escape($_) }) -join '\s+'
        $rx = [regex]::new("(<(?:p|div)[^>]*>)\s*$escapedTitle\s*(</(?:p|div)>)", 'IgnoreCase')
        if ($rx.IsMatch($HtmlContent)) {
            $replacement = '<' + $tag + '>' + [System.Net.WebUtility]::HtmlEncode($title) + '</' + $tag + '>'
            $HtmlContent = $rx.Replace($HtmlContent, [System.Text.RegularExpressions.MatchEvaluator]{ param($match) $replacement }, 1)
            $inserted++
            continue
        }
        if ($words.Count -ge 5) {
            $fuzzyPrefix = ($words[0..4] | ForEach-Object { [regex]::Escape($_) }) -join '\s+'
            $rxFuzzy = [regex]::new("(<(?:p|div)[^>]*>)\s*($fuzzyPrefix[^<]*)\s*(</(?:p|div)>)", 'IgnoreCase')
            if ($rxFuzzy.IsMatch($HtmlContent)) {
                $replacement = '<' + $tag + '>' + [System.Net.WebUtility]::HtmlEncode($title) + '</' + $tag + '>'
                $HtmlContent = $rxFuzzy.Replace($HtmlContent, [System.Text.RegularExpressions.MatchEvaluator]{ param($match) $replacement }, 1)
                $inserted++
                continue
            }
        }
        $missing++
        Write-EbookLog "Kindle: heading not found in HTML: `"$title`"" -Level WARN
    }
    $level = if ($missing -gt 0) { 'WARN' } elseif ($inserted + $promoted -gt 0) { 'SUCCESS' } else { 'INFO' }
    Write-EbookLog "Kindle: chapter headings: $inserted inserted, $promoted promoted, $existing already present, $missing not found" -Level $level
    return @{ HtmlContent = $HtmlContent; Inserted = $inserted; Promoted = $promoted; Existing = $existing; Missing = $missing }
}

function Get-OcrRemediationFromLog {
    [CmdletBinding()]
    param([Parameter(Mandatory)] [string]$LogPath)
    if (-not (Test-Path -LiteralPath $LogPath)) { return $null }
    try {
        $jsonLine = Get-Content -LiteralPath $LogPath -Tail 50 -Encoding UTF8 -ErrorAction Stop |
            Where-Object { $_.TrimStart().StartsWith('{') } | Select-Object -Last 1
        if (-not $jsonLine) { return $null }
        $payload = $jsonLine | ConvertFrom-Json -ErrorAction Stop
        $remediation = $payload.ocr_remediation
        if ($null -eq $remediation) { return $null }
        $applied = @($remediation.applied_pages) -join ','
        $failed = @($remediation.failed_pages) -join ','
        $provider = if ($remediation.provider) { $remediation.provider } else { 'unavailable' }
        $level = if ($failed) { 'WARN' } else { 'INFO' }
        Write-EbookLog ("Kindle: OCR remediation provider={0} applied=[{1}] failed=[{2}] cost=`${3:F4}" -f
            $provider, $applied, $failed, [double]$remediation.cost_usd) -Level $level
        return $remediation
    } catch {
        Write-EbookLog "Kindle: could not read OCR remediation provenance -- $_" -Level WARN
        return $null
    }
}

function Get-EbookOCRProvider {
    [CmdletBinding()]
    param()
    $cfg = Get-EbookConfig
    $provider = if ($env:EBOOK_OCR_PROVIDER) { $env:EBOOK_OCR_PROVIDER }
                elseif ($cfg.llm.ocr.provider) { $cfg.llm.ocr.provider } else { 'local' }
    $provider = $provider.Trim().ToLowerInvariant()
    if ($provider -notin @('local', 'gemini')) { throw "Unsupported OCR provider: $provider" }
    return $provider
}

function Write-EbookLlmCall {
    <#
    .SYNOPSIS
        Append one line to the EA model call log (counts only). Never throws.
    .DESCRIPTION
        Writes one JSON line in the same fixed format as tools/llm_calllog.py: schema, ts, task,
        endpoint (host:port only), outcome, seconds, prompt_tokens, completion_tokens, status and
        job_kind. No prompt text, file name, URL path or server text is ever written.
        Path precedence: $env:EBOOK_LLM_CALL_LOG, then llm.call_log.path in config/settings.json,
        then %LOCALAPPDATA%\EbookAutomation\llm-calls.jsonl. llm.call_log.enabled = false disables it.
        $env:EBOOK_LLM_JOB_KIND selects production (default), measurement or bench (EB-420).
        Any failure is reported with Write-Verbose and dropped.
    .PARAMETER Task
        Lower-case task name, letters and underscores only (for example chapter_structure).
    .PARAMETER Endpoint
        The request URL or host:port. Only host:port is kept (default port by scheme).
    .PARAMETER Outcome
        ok, waited, skipped or failed.
    .PARAMETER Seconds
        Elapsed seconds for the call.
    .PARAMETER Status
        An HTTP status code or an exception class name; anything else is recorded as null.
    .EXAMPLE
        PS> Write-EbookLlmCall -Task chapter_structure -Endpoint 'http://localhost:8000/v1' -Outcome ok -Seconds 2.5
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$Task,
        [string]$Endpoint,
        [Parameter(Mandatory)] [string]$Outcome,
        [double]$Seconds = 0,
        [object]$PromptTokens = $null,
        [object]$CompletionTokens = $null,
        [object]$Status = $null
    )
    try {
        $cfgBlock = $null
        try { $cfgBlock = (Get-EbookConfig).llm.call_log } catch { $cfgBlock = $null }
        if ($cfgBlock -and $cfgBlock.enabled -eq $false) { return }

        if ($Task -cnotmatch '^[a-z_]{1,32}\z') { return }
        if ($Outcome -cnotin @('ok', 'waited', 'skipped', 'failed')) { return }

        $hostPort = $null
        if ($Endpoint -match '://') {
            $uri = $null
            if ([Uri]::TryCreate($Endpoint, [UriKind]::Absolute, [ref]$uri) -and $uri.Host) {
                $hostPort = '{0}:{1}' -f $uri.Host.ToLowerInvariant(), $uri.Port
            }
        } elseif ($Endpoint -match '^([A-Za-z0-9._-]+):([0-9]{1,5})\z') {
            $hostPort = '{0}:{1}' -f $Matches[1].ToLowerInvariant(), [int]$Matches[2]
        } elseif ($Endpoint -match '^[A-Za-z0-9._-]+\z') {
            $hostPort = '{0}:80' -f $Endpoint.ToLowerInvariant()
        }
        if (-not $hostPort -or $hostPort -notmatch '^[A-Za-z0-9._-]{1,253}:[0-9]{1,5}\z') { return }

        $secs = if ([double]::IsNaN($Seconds) -or [double]::IsInfinity($Seconds) -or $Seconds -lt 0) { 0.0 } else { [Math]::Round($Seconds, 3) }
        $secText = $secs.ToString('0.0##', [Globalization.CultureInfo]::InvariantCulture)

        $toCount = {
            param($v)
            $n = 0
            if ($null -ne $v -and $v -isnot [bool] -and [int]::TryParse([string]$v, [ref]$n) -and $n -ge 0) { return [string]$n }
            return 'null'
        }
        $promptText = & $toCount $PromptTokens
        $completionText = & $toCount $CompletionTokens

        $statusText = 'null'
        if ($null -ne $Status) {
            $s = [string]$Status
            if ($s -cmatch '^[0-9]{3}\z' -or $s -cmatch '^[A-Za-z_][A-Za-z0-9_.]{0,63}\z') { $statusText = '"' + $s + '"' }
        }

        $kind = ([string]$env:EBOOK_LLM_JOB_KIND).Trim().ToLowerInvariant()
        if ($kind -ne 'measurement' -and $kind -ne 'bench') { $kind = 'production' }

        $ts = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture)

        # Keys in sorted order, compact: byte-for-byte what the Python writer produces.
        $line = '{{"completion_tokens":{0},"endpoint":"{1}","job_kind":"{2}","outcome":"{3}","prompt_tokens":{4},"schema":1,"seconds":{5},"status":{6},"task":"{7}","ts":"{8}"}}' -f `
            $completionText, $hostPort, $kind, $Outcome, $promptText, $secText, $statusText, $Task, $ts

        $path = [Environment]::GetEnvironmentVariable('EBOOK_LLM_CALL_LOG')
        if ([string]::IsNullOrWhiteSpace($path) -and $cfgBlock -and $cfgBlock.path) { $path = [Environment]::ExpandEnvironmentVariables([string]$cfgBlock.path) }
        if ([string]::IsNullOrWhiteSpace($path)) {
            $root = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME 'AppData\Local' }
            $path = Join-Path $root 'EbookAutomation\llm-calls.jsonl'
        }
        $dir = Split-Path -Parent $path
        if ($dir -and -not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
        $bytes = (New-Object Text.UTF8Encoding($false)).GetBytes($line + "`n")
        $attempt = 0
        while ($true) {
            $attempt++
            $stream = $null
            try {
                $stream = New-Object System.IO.FileStream($path, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
                $stream.Write($bytes, 0, $bytes.Length)
                $stream.Flush($true)
                break
            } catch [System.IO.IOException] {
                if ($attempt -ge 3) { throw }
                Start-Sleep -Milliseconds 25
            } finally {
                if ($stream) { $stream.Dispose() }
            }
        }
    } catch {
        Write-Verbose "Write-EbookLlmCall: call log write dropped ($($_.Exception.GetType().Name))"
    }
}

function Send-ToTextLLM {
    <#
    .SYNOPSIS
        Analyze text with the local gateway, or an explicitly selected cloud provider.
    .DESCRIPTION
        Uses llm.text configuration. EBOOK_TEXT_PROVIDER overrides local/claude;
        LOCAL_LLM_TEXT_BASE_URL and LOCAL_LLM_TEXT_MODEL override the local target;
        LOCAL_LLM_TEXT_TIMEOUT_S (positive seconds, blank = config) overrides the timeout.
        A local failure returns null and never retries through a paid provider.
    .PARAMETER MaxTokens
        The answer budget sent as max_tokens. An answer cut off at the budget is rejected.
    .PARAMETER TimeoutSec
        EB-410: the least time a long answer needs. The request waits for the larger of this and the
        configured (or LOCAL_LLM_TEXT_TIMEOUT_S) timeout, so a caller can lengthen the wait but never shorten it.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$SystemPrompt,
        [Parameter(Mandatory)] [string]$UserMessage,
        [int]$MaxTokens = 4096,
        [int]$TimeoutSec = 0
    )

    $llmCallClock = $null   # set once a request to the local gateway starts; used for the call log
    $llmCallEndpoint = $null
    $llmCutOff = $null      # EB-410: the usage of an answer cut off at max_tokens, for the call log
    try {
        $cfg = Get-EbookConfig
        $textCfg = $cfg.llm.text
        if ($textCfg -and $textCfg.enabled -eq $false) { return $null }
        $provider = if ($env:EBOOK_TEXT_PROVIDER) { $env:EBOOK_TEXT_PROVIDER }
                    elseif ($textCfg.provider) { $textCfg.provider } else { 'local' }
        if ($provider -eq 'claude') {
            if ($textCfg.claude_model) {
                return Send-ToClaudeAPI -SystemPrompt $SystemPrompt -UserMessage $UserMessage -MaxTokens $MaxTokens -Model $textCfg.claude_model
            }
            return Send-ToClaudeAPI -SystemPrompt $SystemPrompt -UserMessage $UserMessage -MaxTokens $MaxTokens
        }
        if ($provider -ne 'local') { throw "Unsupported text LLM provider: $provider" }
        $baseUrl = if ($env:LOCAL_LLM_TEXT_BASE_URL) { $env:LOCAL_LLM_TEXT_BASE_URL }
                   elseif ($textCfg.base_url) { $textCfg.base_url } else { 'http://localhost:8000/v1' }
        $model = if ($env:LOCAL_LLM_TEXT_MODEL) { $env:LOCAL_LLM_TEXT_MODEL }
                 elseif ($textCfg.model) { $textCfg.model } else { 'sb-chat' }
        $timeout = if ($textCfg.timeout_seconds) { [int]$textCfg.timeout_seconds } else { 120 }
        # EB-406: optional LOCAL_LLM_TEXT_TIMEOUT_S, same precedence as the URL override. Unset or blank
        # means the config value; anything other than a positive finite number is an error.
        $timeoutOverride = if ($env:LOCAL_LLM_TEXT_TIMEOUT_S) { $env:LOCAL_LLM_TEXT_TIMEOUT_S.Trim() } else { '' }
        if ($timeoutOverride) {
            $parsedTimeout = 0.0
            if (-not [double]::TryParse($timeoutOverride, [System.Globalization.NumberStyles]::Float,
                    [System.Globalization.CultureInfo]::InvariantCulture, [ref]$parsedTimeout) -or
                [double]::IsNaN($parsedTimeout) -or [double]::IsInfinity($parsedTimeout) -or $parsedTimeout -le 0) {
                throw 'LOCAL_LLM_TEXT_TIMEOUT_S must be a positive number of seconds'
            }
            $timeout = [int][math]::Ceiling($parsedTimeout)
        }
        if ($TimeoutSec -gt $timeout) { $timeout = $TimeoutSec }
        $body = @{
            model = $model
            max_tokens = $MaxTokens
            temperature = 0
            chat_template_kwargs = @{ enable_thinking = $false }
            messages = @(
                @{ role = 'system'; content = $SystemPrompt }
                @{ role = 'user'; content = $UserMessage }
            )
        } | ConvertTo-Json -Depth 6
        Write-EbookLog "Text LLM: provider=local model=$model base_url=$baseUrl"
        $probeKey = "$baseUrl|$model"
        if (-not $script:TextLLMProbes) { $script:TextLLMProbes = @{} }
        if (-not $script:TextLLMProbes.ContainsKey($probeKey)) {
            $script:TextLLMProbes[$probeKey] = $true
            try {
                $models = Invoke-RestMethod -Uri ($baseUrl.TrimEnd('/') + '/models') -TimeoutSec 5 -MaximumRedirection 0 -ErrorAction Stop
                $served = $models.data | Where-Object { $_.id -eq $model } | Select-Object -First 1
                if (-not $served) { throw "Requested model is absent from /models" }
                $backend = if ($served.backend_model) { $served.backend_model } else { $served.id }
                Write-EbookLog "Text LLM backend: model=$backend n_ctx=$($served.meta.n_ctx) quantization=$($served.meta.ftype)"
            } catch {
                Write-EbookLog "Text LLM backend probe unavailable: $_" -Level WARN
            }
        }
        $llmCallEndpoint = $baseUrl
        $llmCallClock = [System.Diagnostics.Stopwatch]::StartNew()
        $response = Invoke-RestMethod -Uri ($baseUrl.TrimEnd('/') + '/chat/completions') `
            -Method POST -ContentType 'application/json; charset=utf-8' `
            -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) `
            -TimeoutSec $timeout -MaximumRedirection 0 -ErrorAction Stop
        if ($response.choices[0].finish_reason -eq 'length') {
            $llmCutOff = @{ Usage = $response.usage }
            throw "Local text response was truncated at max_tokens=$MaxTokens; analysis was not applied"
        }
        $content = $response.choices[0].message.content
        if (-not $content) { throw 'Local text provider returned no content' }
        Write-EbookLlmCall -Task 'chapter_structure' -Endpoint $llmCallEndpoint -Outcome 'ok' `
            -Seconds $llmCallClock.Elapsed.TotalSeconds `
            -PromptTokens $response.usage.prompt_tokens -CompletionTokens $response.usage.completion_tokens
        return $content
    } catch {
        if ($llmCallClock) {
            # Counts only: an HTTP code when the server answered, otherwise the exception class name.
            $failStatus = $null
            try { $failStatus = [int]$_.Exception.Response.StatusCode } catch { $failStatus = $null }
            if (-not $failStatus) { $failStatus = $_.Exception.GetType().Name }
            if ($llmCutOff) {
                # EB-410: name a cut-off answer as the Python providers do, and keep its token counts.
                Write-EbookLlmCall -Task 'chapter_structure' -Endpoint $llmCallEndpoint -Outcome 'failed' `
                    -Seconds $llmCallClock.Elapsed.TotalSeconds -Status 'OutputTruncatedError' `
                    -PromptTokens $llmCutOff.Usage.prompt_tokens -CompletionTokens $llmCutOff.Usage.completion_tokens
            } else {
                Write-EbookLlmCall -Task 'chapter_structure' -Endpoint $llmCallEndpoint -Outcome 'failed' `
                    -Seconds $llmCallClock.Elapsed.TotalSeconds -Status $failStatus
            }
        }
        Write-EbookLog "Text LLM: request failed -- $_" -Level ERROR
        return $null
    }
}

function Send-ToClaudeAPI {
    <#
    .SYNOPSIS
        Send a single-turn message to the Anthropic Messages API.
    .DESCRIPTION
        General-purpose wrapper around POST /v1/messages. Reads the API key from
        $env:ANTHROPIC_API_KEY -- never logs or exposes the key value.
    .PARAMETER SystemPrompt
        The system message to prefix the conversation with.
    .PARAMETER UserMessage
        The user turn content.
    .PARAMETER Model
        Claude model ID. Defaults to claude-sonnet-4-6.
    .PARAMETER MaxTokens
        Maximum tokens in the response. Defaults to 4096.
    .OUTPUTS
        The response text string, or $null on failure.
    .EXAMPLE
        PS> $response = Send-ToClaudeAPI -SystemPrompt "You are a helpful assistant." `
                                          -UserMessage "Summarise this chapter."
    .EXAMPLE
        PS> Send-ToClaudeAPI -SystemPrompt "Classify this text." `
                              -UserMessage $bookText `
                              -MaxTokens 512
    .NOTES
        Requires ANTHROPIC_API_KEY environment variable. Each call incurs API costs.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$SystemPrompt,
        [Parameter(Mandatory)] [string]$UserMessage,
        [string]$Model     = 'claude-sonnet-4-6',
        [int]   $MaxTokens = 4096
    )

    if (-not $env:ANTHROPIC_API_KEY) {
        Write-EbookLog 'Claude API: ANTHROPIC_API_KEY is not set -- cannot call API' -Level ERROR
        return $null
    }

    # Read model from settings.json if using default
    if ($Model -eq 'claude-sonnet-4-6') {
        try {
            $cfg = Get-EbookConfig
            $cfgModel = $cfg.api_models.sonnet_latest
            if ($cfgModel) { $Model = $cfgModel }
        } catch {
            # Fall through to hardcoded default
        }
    }

    $body = @{
        model      = $Model
        max_tokens = $MaxTokens
        system     = $SystemPrompt
        messages   = @(
            @{ role = 'user'; content = $UserMessage }
        )
    } | ConvertTo-Json -Depth 6

    $headers = @{
        'x-api-key'         = $env:ANTHROPIC_API_KEY
        'anthropic-version' = '2023-06-01'
        'Content-Type'      = 'application/json'
    }

    try {
        Write-EbookLog "Claude API: calling model=$Model maxTokens=$MaxTokens"
        $response = Invoke-RestMethod `
            -Uri     'https://api.anthropic.com/v1/messages' `
            -Method  POST `
            -Headers $headers `
            -Body    $body `
            -ErrorAction Stop

        $inputTok  = $response.usage.input_tokens
        $outputTok = $response.usage.output_tokens
        Write-EbookLog "Claude API: done -- input=$inputTok tokens, output=$outputTok tokens"

        # Extract the first text content block
        $textBlock = $response.content | Where-Object { $_.type -eq 'text' } | Select-Object -First 1
        if (-not $textBlock) {
            Write-EbookLog 'Claude API: response contained no text block' -Level WARN
            return $null
        }
        return $textBlock.text

    } catch {
        Write-EbookLog "Claude API: request failed -- $_" -Level ERROR
        return $null
    }
}

# EB-410: the answer budget and the wait for one chapter-structure request. The answer is one JSON entry per heading,
# so the budget follows the headings the model can see. Measured 2026-12-19 on Python in Easy Steps (the EB-410 book):
# 103 entries in 7,003 tokens (68 each) in 93 s on the Blackwell, so 80 tokens an entry plus 1,024 leaves margin.
# The cap (24,576) plus a ~20K-token prompt fits the Blackwell's 65,536-token slot. The wait allows 40 tokens a second
# (the Blackwell wrote about 75 including the prompt; the Spark about 44 per stream) plus a minute for the prompt.
function Get-ChapterStructureBudget {
    [CmdletBinding()]
    param([int]$CandidateCount = 0)
    $maxTokens = [int][Math]::Min(24576, [Math]::Max(4096, 80 * [Math]::Max(0, $CandidateCount) + 1024))
    $timeoutSec = [int][Math]::Ceiling($maxTokens / 40.0) + 60
    return [pscustomobject]@{ MaxTokens = $maxTokens; TimeoutSec = $timeoutSec }
}

function Get-ChapterStructure {
    <#
    .SYNOPSIS
        Use the configured text LLM to identify chapter/part titles with font-based pre-analysis.
    .DESCRIPTION
        Runs font-based heading detection on the source file, then sends three-zone
        text samples + font candidates to the text LLM for chapter confirmation.
    .PARAMETER TextContent
        The full extracted text of a book.
    .PARAMETER InputFile
        Path to the source PDF/EPUB. Required for font-based detection.
    .OUTPUTS
        An array of objects with 'level' and 'title' properties, or $null on failure.
    .EXAMPLE
        PS> $text = Get-Content "extracted_text.txt" -Raw
        PS> $chapters = Get-ChapterStructure -TextContent $text -InputFile "F:\Books\mybook.pdf"
        PS> $chapters | Format-Table level, title
    .EXAMPLE
        PS> Get-ChapterStructure -TextContent $text
        Runs chapter detection without font analysis (text-only mode).
    .NOTES
        Uses the local text gateway by default. Select llm.text.provider=claude
        explicitly to use the paid Claude provider.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$TextContent,
        [string]$InputFile
    )

    # -- Step 1: Run font-based heading detection (if source file provided)
    $fontCandidatesSection = ""
    $fontCandidateCount = 0   # EB-410: sizes the answer budget
    if ($InputFile -and (Test-Path $InputFile)) {
        $cfg    = Get-EbookConfig
        $python = $cfg.paths.python
        $detectScript = Join-Path $script:ModuleRoot 'tools\detect_headings_font.py'

        if (Test-Path $detectScript) {
            Write-EbookLog "Chapter detection: running font-based heading analysis..."
            try {
                $fontJsonRaw = & $python $detectScript --input "$InputFile" --format json 2>$null
                $fontJson = if ($fontJsonRaw -is [array]) { $fontJsonRaw -join "`n" } else { $fontJsonRaw }
                if ($fontJson) {
                    $fontResult = $fontJson | ConvertFrom-Json
                    $candidates = $fontResult.heading_candidates
                    if ($candidates -and $candidates.Count -gt 0) {
                        $fontCandidateCount = @($candidates).Count
                        Write-EbookLog "Chapter detection: font analysis found $($candidates.Count) heading candidates"
                        $lines = @()
                        $lines += "=== FONT-DETECTED HEADING CANDIDATES ==="
                        $lines += "The following headings were detected from font analysis of the full document."
                        $lines += "Confirm which are real chapter/section headings, flag false positives, and note any chapters in the text samples not in this list."
                        $lines += ""
                        foreach ($c in $candidates) {
                            $sizeStr = if ($c.font_size) { "$($c.font_size)pt" } else { "" }
                            $boldStr = if ($c.is_bold) { " bold" } else { "" }
                            $detail  = if ($sizeStr) { " ($sizeStr$boldStr)" } else { "" }
                            $lines += "  $($c.level)  p.$($c.page)  [$($c.confidence)] `"$($c.text)`"$detail"
                        }
                        $fontCandidatesSection = $lines -join "`n"
                    } else {
                        Write-EbookLog "Chapter detection: font analysis found 0 candidates -- LLM will search text only"
                    }
                }
            } catch {
                Write-EbookLog "Chapter detection: font analysis failed ($_) -- continuing without font candidates" -Level WARN
            }
        }
    }

    # -- Step 2: Build three-zone text samples
    $words = $TextContent -split '\s+'
    $totalWords = $words.Count

    if ($totalWords -lt 9000) {
        $sample = $TextContent
        Write-EbookLog "Chapter detection: short book ($totalWords words) -- sending full text to configured LLM"
    } else {
        $sampleParts = [System.Collections.Generic.List[string]]::new()

        # Zone 1: Front matter (first 3000 words)
        $zone1 = ($words[0..2999]) -join ' '
        $sampleParts.Add("=== FRONT MATTER (first 3000 words) ===`n$zone1")

        # Zone 2: 8 body samples at 10%-80%
        for ($i = 0; $i -lt 8; $i++) {
            $pct = 0.10 + $i * 0.10
            $startWord = [Math]::Floor($totalWords * $pct)
            $endWord = [Math]::Min($startWord + 499, $totalWords - 1)
            $pageEstimate = [Math]::Floor($pct * 100)
            $chunk = ($words[$startWord..$endWord]) -join ' '
            $sampleParts.Add("=== BODY SAMPLE $($i + 1) (~${pageEstimate}% through book) ===`n$chunk")
        }

        # Zone 3: Back matter (last 2000 words)
        $backStart = [Math]::Max(0, $totalWords - 2000)
        $zone3 = ($words[$backStart..($totalWords - 1)]) -join ' '
        $sampleParts.Add("=== BACK MATTER (last 2000 words) ===`n$zone3")

        $sample = $sampleParts -join "`n`n"
        Write-EbookLog "Chapter detection: three-zone sampling ($totalWords words total) -- sending ~9000 words to configured LLM"
    }

    # -- Step 3: Build Claude prompt (load from agent file)
    $agentPromptFile = Join-Path $script:ModuleRoot 'agents' 'structure-analysis' 'system-prompt.md'
    if (Test-Path $agentPromptFile) {
        $systemPrompt = Get-Content $agentPromptFile -Raw -Encoding UTF8
        Write-EbookLog "Chapter detection: loaded agent prompt from $agentPromptFile"
    } else {
        Write-EbookLog "Chapter detection: agent prompt file not found at $agentPromptFile -- using inline fallback" -Level WARN
        $systemPrompt = @"
You are analyzing an ebook to build its table of contents. Identify the CHAPTER STRUCTURE.
Respond with a raw JSON array. Each entry: {"title": "...", "level": 1, "is_back_matter": false, "page_estimate": 0, "confidence": 0.9, "notes": ""}
level 1 = Part/Book/Volume, level 2 = Chapter, level 3 = Sub-section.
"@
    }

    $userContent = ""
    if ($fontCandidatesSection) {
        $userContent += "$fontCandidatesSection`n`n"
    }
    $userContent += "TEXT SAMPLES:`n`n$sample"

    # EB-410: Convert-ToKindle sends the HTML, so the model also sees the headings marked in it and may list each one.
    $markedHeadings = [regex]::Matches($TextContent, '<h[1-3][\s>]', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase).Count
    $budget = Get-ChapterStructureBudget -CandidateCount ([Math]::Max($fontCandidateCount, $markedHeadings))
    Write-EbookLog "Chapter detection: sending to configured text LLM ($fontCandidateCount font candidates, $markedHeadings marked headings; max_tokens=$($budget.MaxTokens), wait up to $($budget.TimeoutSec) s)..."
    $raw = Send-ToTextLLM -SystemPrompt $systemPrompt -UserMessage $userContent -MaxTokens $budget.MaxTokens -TimeoutSec $budget.TimeoutSec

    if ($null -eq $raw) {
        Write-EbookLog 'Chapter detection: API call failed -- returning null' -Level ERROR
        return $null
    }

    # -- Step 4: Parse JSON response (tolerant -- handles prose preamble, single object, fenced blocks)
    $json = Invoke-ChapterJsonExtract -RawResponse $raw

    try {
        $chapters = $json | ConvertFrom-Json
        # ConvertFrom-Json on a single object returns a PSCustomObject, not an array
        if ($chapters -isnot [System.Array]) {
            $chapters = @($chapters)
        }
        Write-EbookLog "Chapter detection: found $($chapters.Count) heading(s)" -Level SUCCESS
        return $chapters
    } catch {
        $parseError = $_
        Write-EbookLog "Chapter detection: failed to parse JSON response -- $parseError" -Level ERROR
        Write-EbookLog "Chapter detection: raw response was: $($raw.Substring(0, [Math]::Min(200, $raw.Length)))" -Level ERROR

        # AC4: Capture failed-parse raw response for offline analysis
        $bookLabel = if ($InputFile) { [System.IO.Path]::GetFileNameWithoutExtension($InputFile) } else { 'unknown' }
        $safeLabel = $bookLabel -replace '[^\w\-]', '_'
        $timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $failureDir = Join-Path $script:ModuleRoot "logs\chapter-detect-failures"
        if (-not (Test-Path $failureDir)) {
            New-Item -ItemType Directory -Path $failureDir -Force | Out-Null
        }
        $failureFile = Join-Path $failureDir "${timestamp}-${safeLabel}.txt"
        try {
            Set-Content -Path $failureFile -Value $raw -Encoding UTF8 -Force
            Write-EbookLog "Chapter detection: saved failed response to $failureFile" -Level WARN
        } catch {
            Write-EbookLog "Chapter detection: could not save failure log ($_)" -Level WARN
        }

        # AC3: Fall back to PDF-bookmark-only mode (return null so caller uses bookmarks)
        Write-EbookLog "Chapter detection: falling back to PDF-bookmark-only mode" -Level WARN
        return $null
    }
}

function Invoke-ChapterJsonExtract {
    <#
    .SYNOPSIS
        Tolerant JSON extractor for Claude chapter-detection responses.
    .DESCRIPTION
        Handles three failure modes observed in production (SCRUM-313):
        A) Conversational preamble before the JSON array.
        B) Single JSON object instead of an array.
        C) Markdown code fence wrapping (```json ... ```).
        Returns a string ready for ConvertFrom-Json. Does NOT throw.
    .PARAMETER RawResponse
        The raw string returned by the Claude API.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$RawResponse
    )

    $s = $RawResponse.Trim()

    # 1. Extract array from fenced block: ```json [ ... ] ```
    if ($s -match '(?s)```(?:json)?\s*(\[[\s\S]*?\])\s*```') {
        return $Matches[1].Trim()
    }

    # 2. Extract standalone array anywhere in the response (ignores leading prose)
    if ($s -match '(?s)(\[[\s\S]*\])') {
        return $Matches[1].Trim()
    }

    # 3. Single object in fenced block: ```json { ... } ```
    if ($s -match '(?s)```(?:json)?\s*(\{[\s\S]*?\})\s*```') {
        return "[$($Matches[1].Trim())]"
    }

    # 4. Bare single object (sub-failure B): wrap as one-element array
    if ($s -match '(?s)(\{[\s\S]*\})') {
        return "[$($Matches[1].Trim())]"
    }

    # 5. Strip fences and return whatever remains (last resort)
    $stripped = $s -replace '(?s)^```(?:json)?\s*', '' -replace '\s*```\s*$', ''
    return $stripped.Trim()
}

function Invoke-StructureAgent {
    <#
    .SYNOPSIS
        Run the Structure Analysis Agent standalone for diagnostics.
    .DESCRIPTION
        Convenience wrapper for testing chapter detection on a single file
        without running the full conversion pipeline. Loads the agent prompt
        from agents/structure-analysis/system-prompt.md, runs font-based
        detection + Claude API analysis, and outputs results to console and
        optionally to a JSON file.
    .PARAMETER InputFile
        Path to the source PDF or EPUB file.
    .PARAMETER OutputJson
        Optional path to write the chapter map JSON. If omitted, results are
        displayed to console only.
    .PARAMETER Model
        Claude model to use. Defaults to claude-sonnet-4-6. Use claude-opus-4-6
        for complex books.
    .EXAMPLE
        Invoke-StructureAgent -InputFile "C:\Books\MyBook.pdf"
    .EXAMPLE
        Invoke-StructureAgent -InputFile "C:\Books\MyBook.pdf" -OutputJson "chapters.json" -Model claude-opus-4-6
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [string]$InputFile,
        [string]$OutputJson,
        [string]$Model = 'claude-sonnet-4-6'
    )

    if (-not (Test-Path $InputFile)) {
        Write-EbookLog "Structure Agent: file not found -- $InputFile" -Level ERROR
        return $null
    }

    Write-EbookLog "=========================================="
    Write-EbookLog "Structure Analysis Agent — Standalone Run"
    Write-EbookLog "  Input:  $InputFile"
    Write-EbookLog "  Model:  $Model"
    Write-EbookLog "=========================================="

    $sw = [System.Diagnostics.Stopwatch]::StartNew()

    # Extract text for analysis
    $cfg    = Get-EbookConfig
    $python = $cfg.paths.python
    $ext    = [System.IO.Path]::GetExtension($InputFile).TrimStart('.').ToLower()

    # Use pypdf for quick raw text extraction
    $tempText = Join-Path $script:TempDir ('struct_agent_{0}.txt' -f [System.IO.Path]::GetRandomFileName())
    $extractCmd = @"
from pypdf import PdfReader
import sys
try:
    r = PdfReader(r'$InputFile')
    text = '\n'.join(p.extract_text() or '' for p in r.pages)
    with open(r'$tempText', 'w', encoding='utf-8') as f:
        f.write(text)
except Exception as e:
    print(f'Error: {e}', file=sys.stderr)
    sys.exit(1)
"@
    & $python -c $extractCmd 2>$null

    if (-not (Test-Path $tempText)) {
        Write-EbookLog "Structure Agent: text extraction failed" -Level ERROR
        return $null
    }

    $textContent = Get-Content $tempText -Raw -Encoding UTF8
    Remove-Item $tempText -Force -ErrorAction SilentlyContinue
    $wordCount = ($textContent -split '\s+').Count
    Write-EbookLog "Structure Agent: extracted $wordCount words from source"

    # Run chapter detection (reuses existing Get-ChapterStructure)
    $chapters = Get-ChapterStructure -TextContent $textContent -InputFile $InputFile

    $sw.Stop()
    $elapsed = [math]::Round($sw.Elapsed.TotalSeconds, 1)

    if ($chapters -and $chapters.Count -gt 0) {
        Write-EbookLog "Structure Agent: detected $($chapters.Count) headings in ${elapsed}s" -Level SUCCESS

        # Display results
        Write-Host "`n--- Chapter Map ---" -ForegroundColor Cyan
        foreach ($ch in $chapters) {
            $indent = '  ' * ($ch.level - 1)
            $bm = if ($ch.is_back_matter) { ' [back matter]' } else { '' }
            $conf = if ($ch.confidence) { " ($([math]::Round($ch.confidence * 100))%)" } else { '' }
            Write-Host "  ${indent}L$($ch.level)  $($ch.title)${bm}${conf}" -ForegroundColor White
        }
        Write-Host ""

        # Write JSON if requested
        if ($OutputJson) {
            $chapters | ConvertTo-Json -Depth 4 | Set-Content $OutputJson -Encoding UTF8
            Write-EbookLog "Structure Agent: chapter map written to $OutputJson"
        }
    } else {
        Write-EbookLog "Structure Agent: no chapters detected (${elapsed}s)" -Level WARN
    }

    return $chapters
}

#endregion

#region -- Test harness --------------------------------------------------------

function Test-EbookPipeline {
    <#
    .SYNOPSIS
        Run the pdfminer HTML extraction regression test suite.
    .DESCRIPTION
        Invokes tools\test_pipeline.py which runs the core test books through
        the pdfminer HTML extraction path and checks heading counts, endnote
        links, chapter detection, and PAGE marker survival.  Returns $true
        if all tests pass, $false otherwise.
    .PARAMETER TestName
        Name of a specific test to run (e.g. "Oil Kings").  When omitted,
        all test cases in test-corpus\ and tools\test_cases.json are run.
    .PARAMETER Quick
        Skip KFX conversion and only validate HTML output.  Much faster
        (~30-60s vs several minutes).
    .PARAMETER List
        List available test case names and exit without running any tests.
    .EXAMPLE
        PS> Test-EbookPipeline
        Runs the full test suite (all books, including KFX conversion).
    .EXAMPLE
        PS> Test-EbookPipeline -Quick
        Runs HTML-only checks for fast feedback after code changes.
    .EXAMPLE
        PS> Test-EbookPipeline -TestName "Oil Kings"
        Runs tests for a single book by name.
    .EXAMPLE
        PS> Test-EbookPipeline -List
        Lists all available test case names.
    #>
    [CmdletBinding()]
    param(
        [string]$TestName,
        [switch]$Quick,
        [switch]$List
    )

    $pythonPath = (Get-EbookConfig).paths.python
    if (-not $pythonPath) { $pythonPath = "python" }
    $testScript = Join-Path $script:ModuleRoot "tools" "test_pipeline.py"

    if (-not (Test-Path $testScript)) {
        Write-EbookLog "Test harness not found: $testScript" -Level ERROR
        return $false
    }

    $pyArgs = "`"$testScript`""
    if ($TestName) { $pyArgs += " `"$TestName`"" }
    if ($Quick)    { $pyArgs += " --quick" }
    if ($List)     { $pyArgs += " --list" }

    Write-EbookLog "Running pipeline tests..."
    $proc = Start-Process -FilePath $pythonPath -ArgumentList $pyArgs `
                          -NoNewWindow -Wait -PassThru
    return ($proc.ExitCode -eq 0)
}

function Test-ConversionQuality {
    <#
    .SYNOPSIS
        Run visual QA on a converted ebook using Claude Vision API.
    .DESCRIPTION
        Converts the output file (KFX, AZW3, EPUB) to a paginated PDF via Calibre,
        renders sampled pages to PNG, and sends them to the Claude Vision API for
        structured evaluation against a visual quality rubric.

        Returns a report object and writes a _visual_qa_report.json file alongside
        the input file.

        Requires: Calibre, poppler (pdftoppm on PATH or in tools\poppler), ANTHROPIC_API_KEY env var.
    .PARAMETER InputFile
        Path to the KFX, AZW3, or EPUB file to evaluate.
    .PARAMETER OutputDir
        Directory for the report JSON. Defaults to same directory as InputFile.
    .PARAMETER DPI
        PNG rendering resolution. Default: 100 (quick mode). Use -FullVQA for 150.
    .PARAMETER MaxPages
        Maximum pages to sample. Default: 8 (quick mode). Use -FullVQA for 20.
    .PARAMETER RubricPath
        Path to the rubric prompt template. Default: tools\visual_qa_rubric.md.
    .PARAMETER Model
        Claude model to use for evaluation. Default: claude-sonnet-4-6.
    .PARAMETER FullVQA
        Use full evaluation mode (20 pages at 150 DPI). Default is quick mode (8 pages at 100 DPI).
    .PARAMETER PassThreshold
        Minimum score to consider a pass. Default: 70.
    .EXAMPLE
        Test-ConversionQuality -InputFile "output\kindle\Author - Title.kfx"
    .EXAMPLE
        Get-ChildItem output\kindle\*.kfx | ForEach-Object {
            Test-ConversionQuality -InputFile $_.FullName
        }
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipelineByPropertyName)]
        [Alias('FullName')]
        [string]$InputFile,

        [string]$OutputDir,
        [int]$DPI = 100,
        [int]$MaxPages = 8,
        [string]$RubricPath,
        [string]$Model = 'claude-sonnet-4-6',
        [int]$PassThreshold = 70,
        [switch]$FullVQA
    )

    $config = Get-EbookConfig
    $pythonPath = $config.paths.python
    if (-not $pythonPath) { $pythonPath = "python" }

    # Read model from settings.json if using default
    if ($Model -eq 'claude-sonnet-4-6') {
        try {
            $cfgModel = $config.api_models.sonnet_latest
            if ($cfgModel) { $Model = $cfgModel }
        } catch {
            # Fall through to hardcoded default
        }
    }

    $qaScript = Join-Path (Join-Path $script:ModuleRoot "tools") "visual_qa.py"
    if (-not (Test-Path $qaScript)) {
        Write-EbookLog "Visual QA script not found: $qaScript" -Level ERROR
        return $null
    }

    if (-not (Test-Path $InputFile)) {
        Write-EbookLog "Input file not found: $InputFile" -Level ERROR
        return $null
    }

    # Build arguments
    $pyArgs = @("`"$qaScript`"", "--input", "`"$InputFile`"")

    if ($OutputDir) {
        $pyArgs += @("--output-dir", "`"$OutputDir`"")
    }
    if ($DPI -ne 100) {
        $pyArgs += @("--dpi", $DPI)
    }
    if ($MaxPages -ne 8) {
        $pyArgs += @("--max-pages", $MaxPages)
    }
    if ($FullVQA) {
        $pyArgs += "--full"
    }
    if ($Model -ne 'claude-sonnet-4-6') {
        $pyArgs += @("--model", $Model)
    }
    if ($PassThreshold -ne 70) {
        $pyArgs += @("--pass-threshold", $PassThreshold)
    }
    if ($RubricPath) {
        $pyArgs += @("--rubric", "`"$RubricPath`"")
    }

    $pyArgs += "--verbose"

    Write-EbookLog "Running visual QA on: $(Split-Path $InputFile -Leaf)"

    try {
        # Unique temp paths to prevent collision with concurrent VQA runs
        $vqaGuid   = [System.Guid]::NewGuid().ToString('N').Substring(0, 8)
        $vqaStdout = Join-Path $script:TempDir "vqa_stdout_$vqaGuid.txt"
        $vqaStderr = Join-Path $script:TempDir "vqa_stderr_$vqaGuid.txt"

        $argString = $pyArgs -join ' '
        $proc = Start-Process -FilePath $pythonPath -ArgumentList $argString `
                              -NoNewWindow -Wait -PassThru `
                              -RedirectStandardOutput $vqaStdout `
                              -RedirectStandardError $vqaStderr

        $stdout = ""
        $stderr = ""
        if (Test-Path $vqaStdout) {
            $stdout = Get-Content $vqaStdout -Raw -ErrorAction SilentlyContinue
            Remove-Item $vqaStdout -ErrorAction SilentlyContinue
        }
        if (Test-Path $vqaStderr) {
            $stderr = Get-Content $vqaStderr -Raw -ErrorAction SilentlyContinue
            Remove-Item $vqaStderr -ErrorAction SilentlyContinue
        }

        # Log stderr (verbose progress)
        if ($stderr) {
            foreach ($line in ($stderr -split "`n")) {
                $trimmed = $line.Trim()
                if ($trimmed) {
                    Write-EbookLog "  [VQA] $trimmed"
                }
            }
        }

        if ($proc.ExitCode -eq 2) {
            Write-EbookLog "Visual QA failed (see errors above)" -Level ERROR
            return $null
        }

        # Parse summary from stdout
        $summary = $null
        if ($stdout) {
            try {
                $summary = $stdout | ConvertFrom-Json
            } catch {
                Write-EbookLog "Could not parse VQA summary JSON" -Level WARN
            }
        }

        if ($summary) {
            $scoreMsg = "Visual QA: $($summary.overall_score)/100"
            if ($summary.coverage_status -eq 'partial') {
                $scoreMsg += " (INCOMPLETE: $($summary.pages_evaluated)/$($summary.pages_requested) pages evaluated)"
                Write-EbookLog $scoreMsg -Level WARN
            } elseif ($summary.overall_pass) {
                $scoreMsg += " (PASS)"
                Write-EbookLog $scoreMsg
            } else {
                $scoreMsg += " (FAIL)"
                Write-EbookLog $scoreMsg -Level WARN
            }
            if ($summary.summary) {
                Write-EbookLog "  Summary: $($summary.summary)"
            }
            Write-EbookLog "  Cost: `$$($summary.estimated_cost_usd)"
        }

        return $summary

    } catch {
        Write-EbookLog "Visual QA error: $_" -Level ERROR
        return $null
    }
}

#endregion

#region -- Batch QA ----------------------------------------------------------

function Invoke-BatchQA {
    <#
    .SYNOPSIS
        Run batch QA diagnostics on a folder of ebooks.
    .DESCRIPTION
        Processes every supported file in the target folder through the extraction
        and conversion pipeline, collects structured diagnostics, detects failure
        patterns across books, and produces a summary report.

        Results are stored in the pattern database and written as both
        JSON (machine-readable) and Markdown (human-readable) reports.
    .PARAMETER FolderPath
        Path to folder containing ebooks to process. Required.
    .PARAMETER Quick
        Skip KFX conversion and visual QA. HTML extraction diagnostics only.
        This is the default mode.
    .PARAMETER Full
        Include KFX conversion (slower, more complete).
    .PARAMETER IncludeVQA
        Run visual QA scoring on each book's KFX output. Requires --Full.
        Adds ~$0.04 per book in API costs.
    .PARAMETER Limit
        Maximum number of books to process.
    .PARAMETER FormatFilter
        Filter to specific format (pdf, epub, mobi, etc.)
    .PARAMETER Parallel
        Number of concurrent workers. Default: 1.
    .PARAMETER Resume
        Resume an interrupted batch run by its run ID.
    .PARAMETER NoDb
        Skip writing results to the pattern database (dry run).
    .EXAMPLE
        Invoke-BatchQA -FolderPath "F:\TestBooks"
    .EXAMPLE
        Invoke-BatchQA -FolderPath "F:\TestBooks" -Quick -Limit 10
    .EXAMPLE
        Invoke-BatchQA -FolderPath "F:\Library\PDFs" -Full -IncludeVQA
    .EXAMPLE
        Invoke-BatchQA -FolderPath "F:\TestBooks" -Parallel 3
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, Position = 0)]
        [string]$FolderPath,

        [switch]$Quick,

        [switch]$Full,

        [switch]$IncludeVQA,

        [int]$Limit,

        [string]$FormatFilter,

        [int]$Parallel = 1,

        [string]$Resume,

        [switch]$NoDb
    )

    if (-not (Test-Path $FolderPath -PathType Container)) {
        Write-EbookLog "Folder not found: $FolderPath" -Level ERROR
        return $false
    }

    $config   = Get-EbookConfig
    $python   = $config.paths.python
    $qaScript = Join-Path $script:ModuleRoot 'tools' 'batch_qa.py'

    if (-not (Test-Path $qaScript)) {
        Write-EbookLog "batch_qa.py not found at $qaScript" -Level ERROR
        return $false
    }

    # Build argument list
    $argList = @($qaScript, "run", $FolderPath)

    if ($Full)       { $argList += "--full" }
    if ($IncludeVQA) { $argList += "--vqa" }
    if ($Limit -gt 0){ $argList += "--limit"; $argList += $Limit.ToString() }
    if ($FormatFilter){ $argList += "--format"; $argList += $FormatFilter }
    if ($Parallel -gt 1){ $argList += "--parallel"; $argList += $Parallel.ToString() }
    if ($Resume)     { $argList += "--resume"; $argList += $Resume }
    if ($NoDb)       { $argList += "--no-db" }

    Write-EbookLog "Starting Batch QA on: $FolderPath"

    try {
        & $python @argList 2>&1 | ForEach-Object { Write-Host $_ }
        $success = $LASTEXITCODE -eq 0
        if ($success) {
            Write-EbookLog "Batch QA completed successfully"
        } else {
            Write-EbookLog "Batch QA finished with errors (exit code $LASTEXITCODE)" -Level WARN
        }
        return $success
    } catch {
        Write-EbookLog "Batch QA error: $_" -Level ERROR
        return $false
    }
}

#endregion

#region -- Converge Loop -----------------------------------------------------

function Invoke-ConvergeLoop {
    <#
    .SYNOPSIS
        Convert an ebook with autonomous quality improvement.
    .DESCRIPTION
        Runs the converge loop: convert -> evaluate via VQA -> check exit conditions ->
        optionally shift extraction strategy -> repeat. Delivers the highest-scoring
        version of the book plus a diagnostic report.

        Exit conditions:
        - Score >= target: PASS — book meets quality standards
        - Score improved < stall_threshold from previous: CEILING — quality plateau reached
        - Max iterations reached: BUDGET — fix budget exhausted
        - No alternate strategy available: CEILING — all paths tried

        Each iteration is recorded in the pattern database. The final report includes
        score progression, costs, timing, and recommendations.
    .PARAMETER InputFile
        Path to the source ebook (PDF, EPUB, MOBI, AZW).
    .PARAMETER MaxIterations
        Maximum conversion+evaluation cycles. Default: 4.
    .PARAMETER TargetScore
        Minimum VQA score to accept as passing. Default: 85.
    .PARAMETER StallThreshold
        Minimum score improvement required between iterations. If the score improves
        by less than this, the loop stops (quality ceiling reached). Default: 3.
    .PARAMETER OutputDir
        Directory for the final KFX output. Defaults to kindle output path from settings.json.
    .PARAMETER CostLimit
        Maximum total API cost (USD) before stopping. Default: 2.00.
    .EXAMPLE
        Invoke-ConvergeLoop -InputFile "inbox\book.pdf"
    .EXAMPLE
        Invoke-ConvergeLoop -InputFile "inbox\book.pdf" -TargetScore 90 -MaxIterations 3
    .EXAMPLE
        Get-ChildItem inbox\*.pdf | ForEach-Object {
            Invoke-ConvergeLoop -InputFile $_.FullName
        }
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, Position = 0, ValueFromPipelineByPropertyName)]
        [Alias('FullName')]
        [string]$InputFile,

        [int]$MaxIterations = 4,
        [int]$TargetScore = 85,
        [int]$StallThreshold = 3,
        [string]$OutputDir,
        [double]$CostLimit = 2.00,

        [ValidateSet('full','clean-read','text-only')]
        [string]$Profile = 'full',

        [switch]$NoFootnotes,
        [switch]$NoIndex,
        [switch]$NoBibliography,
        [switch]$NoHyperlinks,
        [switch]$NoFrontMatter,
        [switch]$NoBackMatter,
        [switch]$NoImages,
        [switch]$NoBlockQuotes,

        [Parameter(HelpMessage = 'Allow Gemini Flash extraction (Tier 2.5) in strategy rotation. Cost: ~$0.005/page. Requires GEMINI_API_KEY.')]
        [switch]$UseGemini,

        [Parameter(HelpMessage = 'Allow Claude Vision extraction (Tier 3) in strategy rotation. Cost: ~$0.02-0.04/page. Requires ANTHROPIC_API_KEY.')]
        [switch]$UseVision,

        [Parameter(HelpMessage = 'Allow any paid extraction tier without per-strategy flags. Use for batch processing where cost is pre-approved.')]
        [switch]$AllowPaidExtraction,

        [Parameter(HelpMessage = 'Skip pre-flight analysis entirely; use existing default behavior.')]
        [switch]$SkipPreflight,

        [Parameter(HelpMessage = 'Run pre-flight analysis (logged) but do not apply recipe as defaults.')]
        [switch]$IgnoreRecommendation,

        [Parameter(HelpMessage = 'Run chapter alignment verification after conversion (warn-only, non-blocking).')]
        [switch]$ValidateAlignment
    )

    # ── Step 1: Setup ────────────────────────────────────────────────────────
    $cfg = Get-EbookConfig

    # Load converge_loop settings from config (with fallbacks)
    $clCfg = $cfg.converge_loop
    if ($clCfg) {
        if (-not $PSBoundParameters.ContainsKey('MaxIterations') -and $clCfg.max_iterations) {
            $MaxIterations = $clCfg.max_iterations
        }
        if (-not $PSBoundParameters.ContainsKey('TargetScore') -and $clCfg.target_score) {
            $TargetScore = $clCfg.target_score
        }
        if (-not $PSBoundParameters.ContainsKey('StallThreshold') -and $clCfg.stall_threshold) {
            $StallThreshold = $clCfg.stall_threshold
        }
        if (-not $PSBoundParameters.ContainsKey('CostLimit') -and $clCfg.cost_limit_per_book_usd) {
            $CostLimit = $clCfg.cost_limit_per_book_usd
        }
    }

    if (-not (Test-Path $InputFile)) {
        Write-EbookLog "ConvergeLoop: input file not found: $InputFile" -Level ERROR
        return $null
    }

    $fileName = Split-Path $InputFile -Leaf
    $ext      = [System.IO.Path]::GetExtension($InputFile).TrimStart('.').ToLower()

    Write-EbookLog "==================================================================" -Level INFO
    Write-EbookLog "CONVERGE LOOP: $fileName" -Level INFO
    Write-EbookLog "  Target: $TargetScore/100 | Max iterations: $MaxIterations | Stall: +$StallThreshold | Cost cap: `$$CostLimit" -Level INFO
    Write-EbookLog "==================================================================" -Level INFO

    $loopStart     = Get-Date
    $iterations    = @()   # Array of iteration result hashtables
    $totalCost     = 0.0
    $bestScore     = 0
    $bestIteration = 0
    $bestOutputPath = ""
    $exitReason    = "unknown"
    $lastVqaReportPath = ""   # VQA report from previous iteration for fix engine
    $cachedChapterHints = $null  # Chapter hints JSON cached from iteration 1 for reuse

    # ── Step 1b: Pre-flight analysis ─────────────────────────────────────
    $python   = $cfg.paths.python
    $toolsDir = Join-Path $script:ModuleRoot "tools"

    $preflightResult = $null
    $classification  = $null
    if (-not $SkipPreflight) {
        Write-EbookLog "ConvergeLoop: running pre-flight analysis..."
        try {
            $preflightScript = Join-Path $script:ModuleRoot "tools" "preflight_analysis.py"
            $preflightArgs = @("$preflightScript", "--input", "`"$InputFile`"")

            # Pass database path if data directory exists
            $dataDir = Join-Path $script:ModuleRoot "tools" "data"
            $dbFile  = Join-Path $dataDir "ebook_patterns.db"
            if (Test-Path $dbFile) {
                $preflightArgs += @("--db-path", "`"$dbFile`"")
            }

            $preflightRaw = & $python @preflightArgs 2>$null
            if ($preflightRaw) {
                $preflightJson   = ($preflightRaw -join "`n")
                $preflightResult = $preflightJson | ConvertFrom-Json

                # Log the analysis summary
                $cls    = $preflightResult.analysis.source_classification
                $tq     = $preflightResult.analysis.text_quality
                $cs     = $preflightResult.analysis.chapter_structure
                $recipe = $preflightResult.recipe

                Write-EbookLog "Pre-flight: $fileName ($($preflightResult.page_count) pages)"
                Write-EbookLog "  Source: $($cls.classification) (confidence: $($cls.confidence))"
                if ($tq) {
                    Write-EbookLog "  Text quality: $($tq.quality_tier) (score: $($tq.score)/100, OCR artifact rate: $([math]::Round($tq.ocr_artifact_rate * 100))%)"
                }
                if ($cs) {
                    Write-EbookLog "  Chapters: $($cs.bookmark_count) bookmarks ($($cs.recommended_chapter_source))"
                }
                $cv = $preflightResult.analysis.content_viability
                if ($cv) {
                    $viabilityParts = @()
                    if ($cv.footnotes)   { $viabilityParts += "footnotes=$($cv.footnotes.viability)" }
                    if ($cv.index)       { $viabilityParts += "index=$($cv.index.viability)" }
                    if ($cv.hyperlinks)  { $viabilityParts += "links=$($cv.hyperlinks.viability)" }
                    if ($cv.images)      { $viabilityParts += "images=$($cv.images.viability)" }
                    if ($viabilityParts.Count -gt 0) {
                        Write-EbookLog "  Content: $($viabilityParts -join ', ')"
                    }
                }
                Write-EbookLog "  RECOMMENDATION: profile=$($recipe.profile), strategy=$($recipe.extraction_strategy -join ' -> ')"
                Write-EbookLog "  CONFIDENCE: $($recipe.confidence)"
                foreach ($reason in $recipe.reasoning) {
                    Write-EbookLog "    - $reason"
                }
            }
        } catch {
            Write-EbookLog "ConvergeLoop: pre-flight analysis failed (non-blocking) -- $_" -Level WARN
        }
    }

    # ── Step 1c: EB-394 route, decided once ──────────────────────────────
    # The preflight classification carries no route, and preflight can be skipped, so the loop asks the route
    # helper itself. A PDF with no text layer gets one whole-book OCR iteration; any other PDF keeps its strategy
    # rotation, without the 'ocr' strategy, and every text iteration is told not to route again (-NoAutoOcr).
    $loopRoute = $null
    if ($ext -eq 'pdf') {
        $loopRouting = Get-EbookSourceRoute -Path $InputFile
        $loopRoute = $loopRouting.Route
        $routeCounts = if ([int]$loopRouting.Pages -gt 0) { " low_text_pages=$($loopRouting.LowTextPages)/$($loopRouting.Pages)" } else { '' }
        $routeDetail = if ($loopRouting.Detail) { " detail=$($loopRouting.Detail)" } else { '' }
        $routeLevel = if ($loopRouting.Reason -eq 'classifier_failed') { 'WARN' } else { 'INFO' }
        Write-EbookLog "ConvergeLoop: route=$loopRoute reason=$($loopRouting.Reason)$routeDetail$routeCounts" -Level $routeLevel
        # EB-479: the attempts below pass -NoAutoOcr, so Convert-ToKindle asks no route and says nothing of this.
        $hiddenHint = Get-HiddenTextHint -Routing $loopRouting
        if ($hiddenHint) { Write-EbookLog "ConvergeLoop: $hiddenHint" }
    }

    # ── Step 2: Build strategy sequence from preflight recipe ─────────────
    $strategies     = @()
    $strategySource = 'default (no data)'
    $autoClaudeChapters = $false

    # Helper to build strategy hashtable from a path name
    # (used by preflight recipe and fallback priority levels)
    function _BuildStrategyFromPath {
        param([string]$PathName)
        switch ($PathName) {
            'html_extraction' {
                return @{
                    Name        = "HTML extraction (pdfminer)"
                    Flags       = @{ UseHtmlExtraction = $true }
                    Description = "Font-metadata semantic HTML extraction"
                }
            }
            'legacy' {
                return @{
                    Name        = "Legacy extraction (pypdf)"
                    Flags       = @{ UseHtmlExtraction = $false; ForceColumns = $false }
                    Description = "Standard pypdf text extraction with Markdown headings"
                }
            }
            'column_aware' {
                return @{
                    Name        = "Column-aware extraction"
                    Flags       = @{ ForceColumns = $true }
                    Description = "PyMuPDF multi-column extraction for academic/commentary layouts"
                }
            }
            'ocr' {
                return @{
                    Name        = "Whole-book local OCR"
                    Flags       = @{ UseOCR = $true }
                    Description = "Read the whole book with the local vision model (EB-394: -UseOCR)"
                }
            }
            'epub_html' {
                return @{
                    Name        = "EPUB HTML extraction"
                    Flags       = @{}
                    Description = "Extract and merge EPUB chapter HTML preserving formatting"
                }
            }
            'direct' {
                return @{
                    Name        = "Direct conversion"
                    Flags       = @{ DirectConversion = $true }
                    Description = "Send raw file straight to Calibre without extraction"
                }
            }
            'gemini' {
                return @{
                    Name        = "Gemini Flash extraction (Tier 2.5)"
                    Flags       = @{ UseGemini = $true }
                    Description = "Gemini 2.5 Flash transcription for image-based PDFs (~`$0.005/page)"
                    PaidTier    = $true
                }
            }
            'vision' {
                return @{
                    Name        = "Claude Vision extraction (Tier 3)"
                    Flags       = @{ UseVision = $true }
                    Description = "Claude Vision premium OCR for complex layouts (~`$0.02/page)"
                    PaidTier    = $true
                }
            }
        }
    }

    # EB-394: a routed book takes none of the recipe's strategies, profile or structural flags: the scan_no_text
    # recipe's -NoFootnotes would drop the notes the OCR page layout links (EB-412).
    if ($loopRoute -eq 'ocr' -and $preflightResult -and -not $IgnoreRecommendation) {
        Write-EbookLog "ConvergeLoop: route=ocr -- the preflight recipe (profile=$($preflightResult.recipe.profile)) is not applied"
        if ($preflightResult.analysis.source_classification) {
            $classification = $preflightResult.analysis.source_classification
        }
    }

    # Apply preflight recipe (if available and not ignored)
    if ($preflightResult -and -not $IgnoreRecommendation -and $loopRoute -ne 'ocr') {
        $recipe = $preflightResult.recipe

        # Strategy sequence from recipe
        foreach ($strat in $recipe.extraction_strategy) {
            $s = _BuildStrategyFromPath $strat
            if ($s) { $strategies += $s }
        }
        $strategySource = "preflight (confidence: $($recipe.confidence))"

        # Apply profile recommendation ONLY if user didn't explicitly set one
        if ($recipe.profile -ne 'full' -and -not $PSBoundParameters.ContainsKey('Profile')) {
            $Profile = $recipe.profile
            Write-EbookLog "ConvergeLoop: preflight recommends profile '$($recipe.profile)' (auto-applied)"
        }

        # Apply content filter flags from recipe (only if user didn't explicitly set them)
        $flagMap = @{
            'NoFootnotes'  = 'NoFootnotes'
            'NoIndex'         = 'NoIndex'
            'NoBibliography'  = 'NoBibliography'
            'NoHyperlinks'    = 'NoHyperlinks'
        }
        foreach ($entry in $flagMap.GetEnumerator()) {
            $recFlag = $entry.Key
            $psParam = $entry.Value
            if ($recipe.flags.$recFlag -and -not $PSBoundParameters.ContainsKey($psParam)) {
                Set-Variable -Name $psParam -Value $true
                Write-EbookLog "ConvergeLoop: preflight recommends -$psParam (auto-applied)"
            }
        }

        # Claude chapters recommendation
        if ($recipe.flags.UseClaudeChapters) {
            $autoClaudeChapters = $true
        }

        # Classification data (still needed for scanned PDF warnings downstream)
        if ($preflightResult.analysis.source_classification) {
            $classification = $preflightResult.analysis.source_classification
        }
    }

    # Fallback: if preflight didn't produce strategies (skipped, failed, or ignored)
    if ($strategies.Count -eq 0) {
        if ($classification -and $classification.recommended_strategies) {
            # Fallback Priority 1: Classification recommendation
            foreach ($strat in $classification.recommended_strategies) {
                $s = _BuildStrategyFromPath $strat
                if ($s) { $strategies += $s }
            }
            $strategySource = "classification ($($classification.classification))"
        } elseif ($ext -eq 'pdf') {
            # Fallback Priority 2: Default order for PDFs
            $strategies += @{
                Name        = "HTML extraction (pdfminer)"
                Flags       = @{ UseHtmlExtraction = $true }
                Description = "Font-metadata semantic HTML extraction"
            }
            $strategies += @{
                Name        = "Legacy extraction (pypdf)"
                Flags       = @{ UseHtmlExtraction = $false; ForceColumns = $false }
                Description = "Standard pypdf text extraction with Markdown headings"
            }
            $strategies += @{
                Name        = "Column-aware extraction"
                Flags       = @{ ForceColumns = $true }
                Description = "PyMuPDF multi-column extraction for academic/commentary layouts"
            }
            $strategySource = "default (no data)"
        } elseif ($ext -eq 'epub') {
            $strategies += @{
                Name        = "EPUB HTML extraction"
                Flags       = @{}
                Description = "Extract and merge EPUB chapter HTML preserving formatting"
            }
            $strategies += @{
                Name        = "Direct conversion"
                Flags       = @{ DirectConversion = $true }
                Description = "Send raw EPUB straight to Calibre without extraction"
            }
            $strategySource = "default (epub)"
        } else {
            $strategies += @{
                Name        = "Direct conversion"
                Flags       = @{ DirectConversion = $true }
                Description = "Native format straight to Calibre"
            }
            $strategySource = "default (direct)"
        }
    }

    if ($loopRoute -eq 'ocr') {
        # One iteration: the whole book read once by the local vision model. Another strategy cannot read a page
        # that has no text, and a second OCR pass would read the same pages again.
        $strategies = @(@{
            Name        = "Whole-book local OCR (route=ocr)"
            Flags       = @{ UseOCR = $true }
            Description = "No text layer: the whole book read once by the local vision model"
            RouteOcr    = $true
        })
        $strategySource = 'route (no text layer)'
    } elseif ($loopRoute -eq 'text') {
        $ocrStrategies = @($strategies | Where-Object { $_.Flags.ContainsKey('UseOCR') -and $_.Flags['UseOCR'] })
        if ($ocrStrategies.Count -gt 0) {
            $strategies = @($strategies | Where-Object { -not ($_.Flags.ContainsKey('UseOCR') -and $_.Flags['UseOCR']) })
            Write-EbookLog "ConvergeLoop: dropped the 'ocr' strategy: this PDF has a text layer, and whole-book OCR of a text-layer book is unmeasured (EB-420)"
        }
        if ($strategies.Count -eq 0) {
            $strategies += _BuildStrategyFromPath 'html_extraction'
            $strategySource = "$strategySource; html_extraction after the 'ocr' strategy was dropped"
        }
    }

    Write-EbookLog "ConvergeLoop: strategy source: $strategySource"
    Write-EbookLog "ConvergeLoop: sequence: $($strategies.Name -join ' -> ')"
    if ($classification -and $classification.recommended_strategies) {
        Write-EbookLog "ConvergeLoop: classification recommended: $($classification.recommended_strategies -join ' -> ')"
        Write-EbookLog "ConvergeLoop: classification type: $($classification.classification)"
    }

    # For non-PDFs, max iterations is effectively 1 (no alternate strategies)
    $effectiveMax = [Math]::Min($MaxIterations, $strategies.Count)

    # ── Step 3: The Loop ─────────────────────────────────────────────────────
    for ($iter = 1; $iter -le $effectiveMax; $iter++) {
        $strategy  = $strategies[$iter - 1]
        $iterStart = Get-Date

        Write-EbookLog "------------------------------------------------------------------" -Level INFO
        Write-EbookLog "ITERATION $iter/$effectiveMax - $($strategy.Name)" -Level INFO
        Write-EbookLog "  Strategy: $($strategy.Description)" -Level INFO
        Write-EbookLog "------------------------------------------------------------------" -Level INFO

        # --- Convert ---
        $convertParams = @{
            InputFile          = $InputFile
            NoCache            = $true   # Always fresh conversion in converge loop
            CompareExtractors  = $true   # Always compare extractors for borderline results
            NoTextCheck        = $true   # EB-411: a 10-20 minute advisory check on every attempt would multiply the loop's time
        }
        if ($OutputDir) { $convertParams['OutputDir'] = $OutputDir }

        # Pass VQA report from previous iteration for targeted fix engine corrections
        if ($lastVqaReportPath -and (Test-Path $lastVqaReportPath)) {
            $convertParams['VqaReportPath'] = $lastVqaReportPath
        }

        # Chapter analysis uses the configured text LLM (local by default).
        if ($ext -eq 'pdf') {
            if ($cachedChapterHints -and (Test-Path $cachedChapterHints)) {
                # Reuse cached hints from iteration 1 — skip Claude API call
                $convertParams['ChapterHintsFile'] = $cachedChapterHints
                Write-EbookLog "  Using cached chapter hints from iteration 1"
            } else {
                # First iteration — let the configured text LLM detect chapters
                $convertParams['UseClaudeChapters'] = $true
            }
        }

        # Apply strategy-specific flags
        foreach ($flag in $strategy.Flags.GetEnumerator()) {
            $convertParams[$flag.Key] = $flag.Value
        }

        # EB-394: the OCR iteration starts from the pages already read (no -NoCache) and compares no text extractors.
        # A text iteration is told not to route again, so the loop's one decision holds for every attempt.
        if ($strategy.RouteOcr) {
            $convertParams.Remove('NoCache')
            $convertParams.Remove('CompareExtractors')
        } elseif ($loopRoute -eq 'text' -and -not ($convertParams['UseGemini'] -or $convertParams['UseVision'])) {
            $convertParams['NoAutoOcr'] = $true
        }

        # Pass through profile flags (user preference, not strategy-dependent)
        if ($Profile -ne 'full') { $convertParams['Profile'] = $Profile }
        if ($NoFootnotes)   { $convertParams['NoFootnotes']   = $true }
        if ($NoIndex)       { $convertParams['NoIndex']       = $true }
        if ($NoBibliography) { $convertParams['NoBibliography'] = $true }
        if ($NoHyperlinks)  { $convertParams['NoHyperlinks']  = $true }
        if ($NoFrontMatter) { $convertParams['NoFrontMatter'] = $true }
        if ($NoBackMatter)  { $convertParams['NoBackMatter']  = $true }
        if ($NoImages)      { $convertParams['NoImages']      = $true }
        if ($NoBlockQuotes) { $convertParams['NoBlockQuotes'] = $true }

        # Guard: a paid Gemini strategy runs only when explicitly requested or batch-approved. The loop only ever
        # recommends it (EB-394 removed the EB-349 auto-enable and its classifier_escalation config).
        if ($convertParams.ContainsKey('UseGemini') -and $convertParams['UseGemini'] -and -not $UseGemini -and -not $AllowPaidExtraction -and (Get-EbookOCRProvider) -ne 'local') {
            if ($classification -and $classification.flags.needs_paid_tier -and
                $classification.flags.recommended_paid_tier -eq 'gemini') {
                $pgCount = if ($classification.signals.total_pages) { $classification.signals.total_pages } else { 0 }
                $estCost = '{0:F2}' -f ($pgCount * 0.0016)
                Write-EbookLog "  ============================================" -Level WARN
                Write-EbookLog "  RECOMMENDATION: This book needs Gemini extraction (Tier 2.5)." -Level WARN
                Write-EbookLog "  Classification: $($classification.classification) (producer: $($classification.signals.pdf_producer))" -Level WARN
                Write-EbookLog "  To enable once: re-run with -UseGemini flag" -Level WARN
                Write-EbookLog "  Estimated cost: ~`$$estCost" -Level WARN
                Write-EbookLog "  ============================================" -Level WARN
            } else {
                Write-EbookLog "  Skipping Gemini strategy (not explicitly requested via -UseGemini)" -Level INFO
            }
            continue
        }

        # Guard: skip Vision strategy unless explicitly requested or batch-approved
        if ($convertParams.ContainsKey('UseVision') -and $convertParams['UseVision'] -and -not $UseVision -and -not $AllowPaidExtraction -and (Get-EbookOCRProvider) -ne 'local') {
            if ($classification -and $classification.flags.needs_paid_tier -and
                $classification.flags.recommended_paid_tier -eq 'vision') {
                Write-EbookLog "  ════════════════════════════════════════════" -Level WARN
                Write-EbookLog "  RECOMMENDATION: This book needs Claude Vision extraction (Tier 3)." -Level WARN
                Write-EbookLog "  To enable: re-run with -UseVision flag" -Level WARN
                Write-EbookLog "  ════════════════════════════════════════════" -Level WARN
            } else {
                Write-EbookLog "  Skipping Vision strategy (not explicitly requested via -UseVision)" -Level INFO
            }
            continue
        }

        $convertOk = Convert-ToKindle @convertParams

        # Capture chapter hints from iteration 1 for reuse in subsequent iterations
        if (-not $cachedChapterHints -or -not (Test-Path $cachedChapterHints)) {
            $hintsCandidate = Get-ChildItem $script:TempDir -Filter 'kindle_hints_*.json' -File -ErrorAction SilentlyContinue |
                              Where-Object { $_.LastWriteTime -gt $iterStart } |
                              Sort-Object LastWriteTime -Descending |
                              Select-Object -First 1
            if ($hintsCandidate) {
                $cachedChapterHints = Join-Path $script:TempDir "converge_chapters_$([System.Guid]::NewGuid().ToString('N').Substring(0,8)).json"
                Copy-Item $hintsCandidate.FullName $cachedChapterHints -Force
                Write-EbookLog "  Cached chapter hints for reuse: $cachedChapterHints"
            }
        }
        if (-not $convertOk) {
            Write-EbookLog "  Iteration $iter`: conversion FAILED - skipping to next strategy" -Level WARN
            $iterations += @{
                Iteration = $iter
                Strategy  = $strategy.Name
                Score     = 0
                Pass      = $false
                Cost      = 0
                Duration  = [math]::Round(((Get-Date) - $iterStart).TotalSeconds, 1)
                Error     = "Conversion failed"
            }
            continue
        }

        # --- Find the output file ---
        $kindleDir = if ($OutputDir) { $OutputDir } else {
            Resolve-ProjectPath ($cfg.paths.kindle)
        }
        $outFile = $null
        # Find the most recently modified KFX in the output dir written after iteration started
        $recentKfx = Get-ChildItem -Path $kindleDir -Filter '*.kfx' -File -ErrorAction SilentlyContinue |
                     Sort-Object LastWriteTime -Descending |
                     Select-Object -First 1
        if ($recentKfx -and $recentKfx.LastWriteTime -gt $iterStart.AddSeconds(-5)) {
            $outFile = $recentKfx.FullName
        }

        if (-not $outFile -or -not (Test-Path $outFile)) {
            Write-EbookLog "  Iteration $iter`: output file not found after conversion" -Level WARN
            $iterations += @{
                Iteration = $iter
                Strategy  = $strategy.Name
                Score     = 0
                Pass      = $false
                Cost      = 0
                Duration  = [math]::Round(((Get-Date) - $iterStart).TotalSeconds, 1)
                Error     = "Output file not found"
            }
            continue
        }

        # --- Zero-text detection: catch empty extractions before wasting time on VQA ---
        if ($classification -and $classification.signals.total_pages) {
            $pgCount = [int]$classification.signals.total_pages
            $outFileSize = (Get-Item $outFile).Length
            # Rule: if KFX is under 20KB for a 50+ page book, extraction produced nothing useful
            # (a valid KFX with content for 50 pages would be at minimum ~50-100KB)
            if ($pgCount -gt 50 -and $outFileSize -lt 20480) {
                Write-EbookLog "  ZERO-TEXT DETECTED: $([math]::Round($outFileSize/1024, 1))KB output for $pgCount-page book" -Level WARN
                Write-EbookLog "  This strategy cannot extract text from this source — advancing to next strategy" -Level WARN
                $iterations += @{
                    Iteration = $iter
                    Strategy  = $strategy.Name
                    Score     = 0
                    Pass      = $false
                    Cost      = 0
                    Duration  = [math]::Round(((Get-Date) - $iterStart).TotalSeconds, 1)
                    Error     = "Zero-text: ${outFileSize}B output for ${pgCount}-page book"
                }
                continue
            }
        }

        # --- Evaluate via VQA (always quick — full adds cost without diagnostic value) ---
        Write-EbookLog "  Running VQA evaluation (quick)..." -Level INFO
        $vqaParams = @{
            InputFile     = $outFile
            PassThreshold = $TargetScore
        }
        $vqaResult = Test-ConversionQuality @vqaParams

        # Save VQA report path for next iteration's fix engine
        $vqaReportFile = Join-Path (Split-Path $outFile) (
            [System.IO.Path]::GetFileNameWithoutExtension($outFile) + '_visual_qa_report.json'
        )
        if (Test-Path $vqaReportFile) {
            $lastVqaReportPath = $vqaReportFile
        }

        $iterScore = 0
        $iterCost  = 0
        $iterPass  = $false

        if ($vqaResult) {
            $iterScore = [int]$vqaResult.overall_score
            $iterPass  = [bool]$vqaResult.overall_pass
            $iterCost  = if ($vqaResult.estimated_cost_usd) { [double]$vqaResult.estimated_cost_usd } else { 0 }
        } else {
            Write-EbookLog "  Iteration $iter`: VQA returned no result" -Level WARN
        }

        # Content density sanity check — don't trust high scores on empty content.
        # EB-394: not for an iteration that read the pages whole: its text comes from the page images, so the source's
        # text-layer density says nothing about it (on a routed scan it would zero every successful conversion).
        $readWhole = $strategy.Flags['UseOCR'] -or $strategy.Flags['UseGemini'] -or $strategy.Flags['UseVision']
        if ($iterScore -ge 90 -and $classification -and -not $readWhole) {
            if ($classification.classification -in @('scan_no_text', 'scan_with_text') -and
                $classification.signals.text_density_per_page -lt 200) {
                Write-EbookLog "ConvergeLoop: HIGH SCORE ($iterScore) on LOW-DENSITY source - likely empty content, not a real pass" -Level WARN
                $iterScore = 0
                $iterPass  = $false
            }
        }

        $totalCost   += $iterCost
        $iterDuration = [math]::Round(((Get-Date) - $iterStart).TotalSeconds, 1)

        # Track best result
        if ($iterScore -gt $bestScore) {
            $bestScore      = $iterScore
            $bestIteration  = $iter
            $bestOutputPath = $outFile
        }

        $iterations += @{
            Iteration      = $iter
            Strategy       = $strategy.Name
            Score          = $iterScore
            Pass           = $iterPass
            Cost           = $iterCost
            Duration       = $iterDuration
            OutputPath     = $outFile
            CategoryScores = if ($vqaResult -and $vqaResult.category_scores) {
                $vqaResult.category_scores
            } else { $null }
        }

        $resultLevel = if ($iterPass) { 'SUCCESS' } else { 'INFO' }
        Write-EbookLog "  Result: $iterScore/100 $(if ($iterPass) {'(PASS)'} else {'(FAIL)'}) | Cost: `$$([math]::Round($iterCost, 2)) | Time: ${iterDuration}s" -Level $resultLevel

        # --- Optional: Chapter Alignment Verification ---
        if ($ValidateAlignment -and $ext -eq 'pdf' -and $outFile -and (Test-Path $outFile)) {
            Write-EbookLog "  Running chapter alignment verification..." -Level INFO
            try {
                $alignScript = Join-Path $script:ModuleRoot "tools" "chapter_alignment.py"
                $python = if ($cfg.paths.python) { $cfg.paths.python } else { "python" }

                # Find the intermediate HTML
                $intermediateDir = Join-Path (Split-Path $outFile) '.intermediates'
                $stem = [System.IO.Path]::GetFileNameWithoutExtension($outFile)
                $htmlPath = Join-Path $intermediateDir "${stem}_kindle.html"
                # Fallback: try without _kindle suffix
                if (-not (Test-Path $htmlPath)) {
                    $htmlCandidates = Get-ChildItem -Path $intermediateDir -Filter "*_kindle.html" -File -ErrorAction SilentlyContinue
                    if ($htmlCandidates) {
                        $htmlPath = $htmlCandidates[0].FullName
                    }
                }

                if (Test-Path $htmlPath) {
                    $alignResult = & $python "$alignScript" --source "$InputFile" --output "$htmlPath" 2>$null
                    if ($alignResult) {
                        $alignJson = ($alignResult -join "`n") | ConvertFrom-Json
                        $alignScore = $alignJson.alignment_score
                        $aligned = $alignJson.summary.aligned
                        # EB-473: chapters whose PDF page has no text to compare are not in the score
                        $total = $alignJson.total_bookmarks - [int]$alignJson.summary.not_compared

                        if ($null -ne $alignScore) {
                            if ($alignScore -ge 70) {
                                Write-EbookLog "  Chapter alignment: $alignScore% ($aligned/$total chapters aligned)" -Level SUCCESS
                            } else {
                                Write-EbookLog "  Chapter alignment: $alignScore% ($aligned/$total) — review misaligned chapters" -Level WARN
                                foreach ($ch in $alignJson.chapters) {
                                    if ($ch.status -notin 'aligned', 'not_compared') {
                                        Write-EbookLog "    $($ch.status): '$($ch.bookmark_title)' (page $($ch.bookmark_page))" -Level WARN
                                    }
                                }
                            }
                        } else {
                            Write-EbookLog "  Chapter alignment: skipped (no bookmarks, or no text to compare)" -Level INFO
                        }
                    }
                } else {
                    Write-EbookLog "  Chapter alignment: skipped (no intermediate HTML found)" -Level INFO
                }
            } catch {
                Write-EbookLog "  Chapter alignment: failed (non-blocking) -- $_" -Level WARN
            }
        }

        # --- Check exit conditions ---

        # EXIT: Score meets target
        if ($iterPass) {
            $exitReason = "PASS"
            Write-EbookLog "  EXIT: Score $iterScore >= target $TargetScore - PASS" -Level SUCCESS
            break
        }

        # EXIT: Score stalled (not enough improvement from previous iteration)
        if ($iter -gt 1) {
            $prevScore   = $iterations[$iter - 2].Score
            $improvement = $iterScore - $prevScore
            if ($improvement -lt $StallThreshold -and $improvement -ge 0) {
                $exitReason = "CEILING"
                Write-EbookLog "  EXIT: Score improved only +$improvement (threshold: +$StallThreshold) - quality ceiling reached" -Level WARN
                break
            }
        }

        # EXIT: Cost limit reached
        if ($totalCost -ge $CostLimit) {
            $exitReason = "COST"
            Write-EbookLog "  EXIT: Total cost `$$([math]::Round($totalCost, 2)) >= limit `$$CostLimit - budget exhausted" -Level WARN
            break
        }

        # EXIT: Last iteration
        if ($iter -eq $effectiveMax) {
            $exitReason = if ($effectiveMax -lt $MaxIterations) { "NO_ALTERNATE_STRATEGY" } else { "MAX_ITERATIONS" }
            Write-EbookLog "  EXIT: $(if ($exitReason -eq 'NO_ALTERNATE_STRATEGY') {'No more extraction strategies to try'} else {'Max iterations reached'})" -Level WARN
            break
        }

        Write-EbookLog "  Score $iterScore < target $TargetScore - trying next strategy..." -Level INFO
    }

    # Clean up cached chapter hints
    if ($cachedChapterHints -and (Test-Path $cachedChapterHints)) {
        Remove-Item $cachedChapterHints -Force -ErrorAction SilentlyContinue
    }

    # ── Recommend paid tier if all free strategies failed ─────────────────────
    $bestPass = $iterations | Where-Object { $_.Pass } | Select-Object -First 1
    if (-not $bestPass -and $classification -and $classification.flags.needs_paid_tier) {
        $recTier  = $classification.flags.recommended_paid_tier
        $pgCount  = if ($classification.signals.total_pages) { [int]$classification.signals.total_pages } else { 0 }
        $producer = if ($classification.signals.pdf_producer) { $classification.signals.pdf_producer } else { 'unknown' }

        if ($recTier -eq 'gemini') {
            $estCost = '{0:F2}' -f ($pgCount * 0.005)
            $flag    = '-UseGemini'
        } elseif ($recTier -eq 'vision') {
            $estCost = '{0:F2}' -f ($pgCount * 0.02)
            $flag    = '-UseVision'
        } else {
            $estCost = '?.??'
            $flag    = '-AllowPaidExtraction'
        }

        Write-EbookLog "" -Level INFO
        Write-EbookLog "═══════════════════════════════════════════════════════════" -Level WARN
        Write-EbookLog " ALL FREE STRATEGIES EXHAUSTED — PAID EXTRACTION AVAILABLE" -Level WARN
        Write-EbookLog " This book's producer ($producer) is" -Level WARN
        Write-EbookLog " known to require $recTier for successful extraction." -Level WARN
        Write-EbookLog " Re-run with $flag to extract (~`$$estCost)" -Level WARN
        Write-EbookLog "═══════════════════════════════════════════════════════════" -Level WARN
    }

    # ── Record path switches to pattern database ─────────────────────────────
    if ($iterations.Count -gt 1) {
        $dbToolsPath = Join-Path $script:ModuleRoot "tools"
        $dbPython = 'python'

        for ($swIdx = 1; $swIdx -lt $iterations.Count; $swIdx++) {
            $prevIter = $iterations[$swIdx - 1]
            $currIter = $iterations[$swIdx]

            # Skip recording if either iteration had an error (no meaningful score)
            if ($prevIter.Error -or $currIter.Error) { continue }

            # Build escalation_details JSON
            $escDetails = @{
                score_delta       = $currIter.Score - $prevIter.Score
                cost_of_switch    = [math]::Round($currIter.Cost, 4)
                duration_before   = $prevIter.Duration
                duration_after    = $currIter.Duration
            }

            # Include category scores if available
            if ($prevIter.CategoryScores) {
                $escDetails['category_scores_before'] = $prevIter.CategoryScores
            }
            if ($currIter.CategoryScores) {
                $escDetails['category_scores_after'] = $currIter.CategoryScores
            }

            $escDetailsJson = ($escDetails | ConvertTo-Json -Compress -Depth 3) -replace "'", "''"
            $dbFromPath = ($prevIter.Strategy -replace "'", "''")
            $dbToPath   = ($currIter.Strategy -replace "'", "''")

            $switchScript = @"
import sys, json
sys.path.insert(0, r'$dbToolsPath')
from pattern_db import record_path_switch_by_filename
sid = record_path_switch_by_filename(
    filename=r'$fileName',
    from_path='$dbFromPath',
    to_path='$dbToPath',
    source_format='$ext',
    score_before=$($prevIter.Score),
    score_after=$($currIter.Score),
    escalation_details='$escDetailsJson',
)
print(json.dumps({'switch_id': sid}))
"@

            try {
                $switchResult = & $dbPython -c $switchScript 2>$null
                if ($switchResult) {
                    $swParsed = $switchResult | ConvertFrom-Json
                    if ($swParsed.switch_id) {
                        Write-EbookLog "  Path switch recorded: $($prevIter.Strategy) -> $($currIter.Strategy) ($($prevIter.Score) -> $($currIter.Score))"
                    }
                }
            } catch {
                Write-EbookLog "  Failed to record path switch: $_" -Level WARN
            }
        }
    }

    # ── Step 4: Final Report ─────────────────────────────────────────────────
    $totalDuration = [math]::Round(((Get-Date) - $loopStart).TotalSeconds, 1)

    # Build score progression
    $scoreProgression = $iterations | ForEach-Object { $_.Score }

    # Generate recommendation text
    $recommendation = switch ($exitReason) {
        "PASS"                  { "Book meets quality target ($bestScore/$TargetScore). Ready for reading." }
        "CEILING"               { "Score $bestScore/100 represents the quality ceiling for this source. For higher quality, try a different edition or re-scanned source." }
        "COST"                  { "Cost limit reached at `$$([math]::Round($totalCost, 2)). Best score achieved: $bestScore/100." }
        "MAX_ITERATIONS"        { "All $MaxIterations iterations used. Best score: $bestScore/100. Consider manual review or a different source file." }
        "NO_ALTERNATE_STRATEGY" { "All available extraction strategies tried. Best score: $bestScore/100 from iteration $bestIteration." }
        default                 { "Loop completed. Best score: $bestScore/100." }
    }

    # Build the report object
    $report = @{
        book                   = $fileName
        exit_reason            = $exitReason
        best_score             = $bestScore
        best_iteration         = $bestIteration
        best_output_path       = $bestOutputPath
        target_score           = $TargetScore
        iterations_run         = $iterations.Count
        score_progression      = $scoreProgression
        total_cost_usd         = [math]::Round($totalCost, 4)
        total_duration_seconds = $totalDuration
        recommendation         = $recommendation
        iterations             = $iterations | ForEach-Object {
            @{
                iteration        = $_.Iteration
                strategy         = $_.Strategy
                score            = $_.Score
                pass             = $_.Pass
                cost_usd         = [math]::Round($_.Cost, 4)
                duration_seconds = $_.Duration
                output_path      = $_.OutputPath
                error            = $_.Error
            }
        }
        timestamp = (Get-Date -Format 'o')
    }

    # Write report JSON
    $reportDir  = if ($OutputDir) { $OutputDir } else { Resolve-ProjectPath ($cfg.paths.kindle) }
    $reportStem = [System.IO.Path]::GetFileNameWithoutExtension($bestOutputPath)
    if (-not $reportStem) { $reportStem = [System.IO.Path]::GetFileNameWithoutExtension($fileName) }
    $reportPath = Join-Path $reportDir "${reportStem}_converge_report.json"

    try {
        $report | ConvertTo-Json -Depth 5 | Set-Content $reportPath -Encoding UTF8
        Write-EbookLog "  Report: $reportPath" -Level INFO
    } catch {
        Write-EbookLog "  Failed to write converge report: $_" -Level WARN
    }

    # Print summary
    $summaryLevel = if ($exitReason -eq 'PASS') { 'SUCCESS' } else { 'WARN' }
    Write-EbookLog "==================================================================" -Level INFO
    Write-EbookLog "CONVERGE LOOP COMPLETE: $fileName" -Level $summaryLevel
    Write-EbookLog "  Exit: $exitReason | Best: $bestScore/100 (iteration $bestIteration)" -Level INFO
    Write-EbookLog "  Score progression: $($scoreProgression -join ' -> ')" -Level INFO
    Write-EbookLog "  Total: `$$([math]::Round($totalCost, 2)) | ${totalDuration}s | $($iterations.Count) iteration(s)" -Level INFO
    Write-EbookLog "  Output: $bestOutputPath" -Level INFO
    Write-EbookLog "  $recommendation" -Level INFO
    Write-EbookLog "==================================================================" -Level INFO

    # Return the report object for pipeline use
    return $report
}

#endregion

#region -- BookFinder — ebook search & download ─────────────────────────────

function Invoke-EbookBookSearch {
    <#
    .SYNOPSIS
        Search Library Genesis and Anna's Archive for ebooks.
    .DESCRIPTION
        Searches LibGen first (stable, structured API), falls back to
        Anna's Archive (meta-indexer, catches LibGen-missing books).
        Returns ranked results with format preference scoring.

        Results are emitted as JSON objects that can be piped to
        Invoke-EbookBookDownload.

    .PARAMETER Title
        Book title to search for.

    .PARAMETER Titles
        Array of book titles for batch search.

    .PARAMETER Author
        Author name (optional, improves match accuracy).

    .PARAMETER Format
        Preferred format: epub, pdf, mobi, azw3, txt, djvu.
        Results are ranked with preference for this format.

    .PARAMETER Top
        Maximum results per source (default: 10).

    .PARAMETER Sources
        Which sources to search: libgen, anna. Defaults to both.

    .PARAMETER Column
        LibGen search column: title, author, or any. Default: any.

    .PARAMETER PassThru
        Output results as JSON to the pipeline instead of the console table.

    .EXAMPLE
        PS> Invoke-EbookBookSearch -Title "Atomic Habits" -Author "James Clear"

    .EXAMPLE
        PS> Invoke-EbookBookSearch -Titles @("Book One", "Book Two") -Format epub

    .EXAMPLE
        PS> Invoke-EbookBookSearch -Title "Deep Work" -Format epub |
               Invoke-EbookBookDownload -Format epub
    #>
    [CmdletBinding()]
    param(
        [Parameter(ParameterSetName = 'Single', Mandatory)][string]$Title,
        [Parameter(ParameterSetName = 'Batch', Mandatory)][string[]]$Titles,
        [string]$Author,
        [ValidateSet('epub', 'pdf', 'mobi', 'azw3', 'txt', 'djvu')][string]$Format,
        [int]$Top = 10,
        [string[]]$Sources = @('libgen', 'anna'),
        [ValidateSet('title', 'author', 'any')][string]$Column = 'any',
        [switch]$PassThru
    )

    $cfg          = Get-EbookConfig
    $python       = $cfg.paths.python
    $toolsDir     = Join-Path $script:ModuleRoot 'tools'
    $finderScript = Join-Path $toolsDir 'book_finder.py'

    if (-not (Test-Path $finderScript)) {
        Write-EbookLog "BookFinder: book_finder.py not found at $finderScript" -Level ERROR
        return
    }

    $argsList = @('search', '-n', $Top.ToString())

    if ($PSCmdlet.ParameterSetName -eq 'Batch') {
        # Batch: write titles to temp file
        $tmpFile = Join-Path $script:TempDir "bf_titles_$(Get-Random).txt"
        $Titles | Out-File -FilePath $tmpFile -Encoding utf8
        # EB-356: splatted (@argsList) native args must NOT be manually quoted —
        # PowerShell passes embedded quotes literally, so book_finder.py would
        # look for a file named `"...txt"` (with quotes) and fail.
        $argsList += @('--file', $tmpFile)
        Write-EbookLog "BookFinder: batch search $($Titles.Count) title(s)" -Level INFO
    } else {
        # EB-356: book_finder.py declares `title` as a POSITIONAL arg, not
        # --title. Pass the value positionally; array-splatting (@argsList)
        # handles quoting, so no manual quotes are needed.
        $argsList += $Title
        if ($Author) { $argsList += @('-a', $Author) }
    }

    if ($Format) { $argsList += @('-f', $Format) }
    # EB-356: pass sources as a single -s followed by all values. book_finder.py
    # declares --sources with nargs="+", so repeating "-s libgen -s anna" keeps
    # only the LAST occurrence — silently collapsing the default to Anna-only.
    $argsList += '-s'
    $argsList += $Sources
    if ($Column -ne 'any') { $argsList += @('-c', $Column) }

    Write-EbookLog "BookFinder: searching '$Title$(if ($Author) { " by $Author" })'..."

    try {
        $jsonOutput = & $python $finderScript @argsList --json 2>&1
        if (-not $?) {
            # Parse the table output from stdout for display
            $consoleOutput = $jsonOutput | Where-Object { $_ -notmatch '^--- JSON' }
            if ($consoleOutput) {
                Write-EbookLog ($consoleOutput -join "`n") -Level INFO
            }
        }

        # Extract JSON block from output
        $jsonBlock = $jsonOutput -join "`n"
        $jsonMatch = [regex]::Match($jsonBlock, '(?s)--- JSON START ---(.*?)(?=--- JSON END ---)')
        if ($jsonMatch.Success) {
            $jsonStr = $jsonMatch.Groups[1].Value.Trim()
            if ($jsonStr) {
                $results = $jsonStr | ConvertFrom-Json
                if ($PassThru) {
                    return $results
                }
                return $results
            }
        }
    } catch {
        Write-EbookLog "BookFinder search failed: $_" -Level ERROR
    }
}

function Invoke-EbookBookDownload {
    <#
    .SYNOPSIS
        Download books from search results with resume and retry support.
    .DESCRIPTION
        Queues books for download from LibGen / Anna's Archive.
        Handles format preference, automatic resume of interrupted downloads,
        and exponential backoff retry.

        Accepts input from pipeline (JSON objects from Invoke-EbookBookSearch)
        or from a file of book metadata.

    .PARAMETER InputObject
        Book objects from Invoke-EbookBookSearch pipeline output.

    .PARAMETER Ids
        Comma-separated book IDs (numeric IDs from previous download sessions).

    .PARAMETER File
        Path to a JSON file with book results (output from search).

    .PARAMETER Format
        Preferred download format: epub, pdf, mobi, azw3, txt, djvu.

    .PARAMETER OutputDir
        Download root directory. Default: F:\Books\_Inbox\BookFinder.

    .PARAMETER MaxRetries
        Max download retries per book (default: 5).

    .PARAMETER DryRun
        Show what would be downloaded without downloading.

    .PARAMETER Resume
        Resume failed downloads from the current queue.

    .PARAMETER List
        Show current download queue status.

    .PARAMETER Stats
        Show download statistics.

    .PARAMETER History
        Show download history.

    .PARAMETER Limit
        Max downloads to process (default: 100).

    .EXAMPLE
        PS> Invoke-EbookBookSearch -Title "Atomic Habits" |
               Invoke-EbookBookDownload -Format epub

    .EXAMPLE
        PS> Invoke-EbookBookDownload -File "search-results.json" -Format epub

    .EXAMPLE
        PS> Invoke-EbookBookDownload -Resume

    .EXAMPLE
        PS> Invoke-EbookBookDownload -List

    .EXAMPLE
        PS> Invoke-EbookBookDownload -DryRun
    #>
    [CmdletBinding(DefaultParameterSetName = 'FromResult')]
    param(
        [Parameter(Mandatory, ValueFromPipeline, ParameterSetName = 'FromResult')]
        $InputObject,

        [Parameter(Mandatory, ParameterSetName = 'ById')][string]$Ids,

        [Parameter(Mandatory, ParameterSetName = 'FromFile')][string]$File,

        # EB-356: Format/OutputDir/Timeout apply to every download path — the
        # end{} block uses them for FromResult, ById, and FromFile alike. Pinning
        # them to a single set made `-Ids x -Format pdf` and `-File x -Format pdf`
        # fail parameter binding. Set-less (no ParameterSetName) = all sets, the
        # same way MaxRetries/DryRun/Limit are already declared.
        [ValidateSet('epub', 'pdf', 'mobi', 'azw3', 'txt', 'djvu')][string]$Format = 'epub',

        [string]$OutputDir,

        [int]$MaxRetries = 5,

        [string]$Timeout,

        [switch]$DryRun,
        # EB-356: the standalone query/action switches live in their own
        # parameter set so they bind without the FromResult set's mandatory
        # -InputObject. Previously `Invoke-EbookBookDownload -List` failed with
        # "missing mandatory parameters: InputObject".
        [Parameter(ParameterSetName = 'Query')][switch]$Resume,
        [Parameter(ParameterSetName = 'Query')][switch]$List,
        [Parameter(ParameterSetName = 'Query')][switch]$Stats,
        [Parameter(ParameterSetName = 'Query')][switch]$History,
        [int]$Limit = 100
    )

    begin {
        $cfg          = Get-EbookConfig
        $python       = $cfg.paths.python
        $dlScript     = Join-Path $script:ModuleRoot 'tools' 'book_downloader.py'
        $bookFinderCfg = if ($cfg.BookFinder) { $cfg.BookFinder } else {}
        $defaultOutputDir = if ($bookFinderCfg.output_root) {
            $bookFinderCfg.output_root
        } else {
            'F:\Books\_Inbox\BookFinder'
        }
        $queued = @()
    }

    process {
        if ($PSCmdlet.ParameterSetName -eq 'FromResult' -and $InputObject -and $InputObject.PSObject.TypeNames -notmatch 'string') {
            if ($InputObject -is [System.Array]) {
                $queued += $InputObject
            } elseif ($InputObject -is [Object] -and $InputObject.PSObject.TypeNames -match 'PSCustomObject') {
                $queued += $InputObject
            }
        }
    }

    end {
        if (-not (Test-Path $dlScript)) {
            Write-EbookLog "BookDownloader: book_downloader.py not found at $dlScript" -Level ERROR
            return
        }

        $outputDir = if ($OutputDir) { $OutputDir } else { $defaultOutputDir }
        $argsList = @()

        # EB-442: -List, -Stats and -History only read, so a dry run of them means
        # nothing. Refuse before Python is called.
        if ($DryRun) {
            foreach ($readOnly in 'List', 'Stats', 'History') {
                if ($PSBoundParameters.ContainsKey($readOnly) -and $PSBoundParameters[$readOnly]) {
                    Write-EbookLog "BookDownloader: -DryRun cannot be combined with -$readOnly (-$readOnly only reads)" -Level ERROR
                    return
                }
            }
        }

        # Handle sub-commands first
        if ($List) {
            $argsList = @('download', '--list')
        }
        elseif ($Resume) {
            $argsList = @('download', '--resume')
            # EB-442: a dry run lists the failed rows a real resume would retry.
            if ($DryRun) { $argsList += '--dry-run' }
        }
        elseif ($Stats) {
            $argsList = @('download', '--stats')
        }
        elseif ($History) {
            $argsList = @('download', '--history', '--limit', $Limit.ToString())
        }
        elseif ($PSCmdlet.ParameterSetName -eq 'ById') {
            $argsList = @('download', '--ids', $Ids, '-f', $Format)
            # EB-357: a dry run lists what a real run would download and writes nothing.
            if ($DryRun) { $argsList += '--dry-run' }
        }
        elseif ($PSCmdlet.ParameterSetName -eq 'FromFile' -and $File) {
            # EB-356: no manual quotes — splatted native args are passed verbatim.
            $argsList = @('download', '--json', $File)
            if ($Format) { $argsList += @('-f', $Format) }
            if ($DryRun) { $argsList += '--dry-run' }
        }
        elseif ($queued.Length -gt 0) {
            # Queue results from pipeline and write to temp JSON file
            $tmpJson = Join-Path $script:TempDir "bf_results_$(Get-Random).json"
            $queued | ConvertTo-Json -Depth 5 | Out-File -FilePath $tmpJson -Encoding utf8
            # EB-356: no manual quotes — book_downloader.py must receive the bare path.
            $argsList = @('download', '--json', $tmpJson)
            if ($Format) { $argsList += @('-f', $Format) }
            if ($DryRun) { $argsList += '--dry-run' }
        } else {
            Write-EbookLog "BookDownloader: provide InputObject (pipeline), -Ids, or -File" -Level ERROR
            return
        }

        $outputDirResolved = Resolve-ProjectPath $outputDir -ErrorAction SilentlyContinue
        if (-not $outputDirResolved -or -not (Test-Path $outputDirResolved)) {
            $outputDirResolved = $outputDir
        }
        if ($outputDirResolved -ne $defaultOutputDir) {
            $argsList += @('-o', $outputDirResolved)
        }
        if ($MaxRetries) {
            $argsList += @('-r', $MaxRetries.ToString())
        }

        Write-EbookLog "BookDownloader: $(if ($DryRun) { 'DRY RUN' } else { 'downloading' }) $($argsList.Length) args..." -Level INFO

        try {
            $env:PYTHONIOENCODING = 'utf-8'
            & $python $dlScript @argsList
            $exitCode = $LASTEXITCODE
            if ($exitCode -ne 0) {
                Write-EbookLog "BookDownloader: exit code $exitCode" -Level ERROR
            }
        } catch {
            Write-EbookLog "BookDownloader failed: $_" -Level ERROR
        }
    }
}

function Invoke-EbookBookDownloadFromList {
    <#
    .SYNOPSIS
        Search for and download books from a file of titles.
    .DESCRIPTION
        Reads book titles from a file (one per line), searches LibGen +
        Anna's Archive for each, queues downloads, and processes the queue.

        This is a convenience wrapper that chains search + download.

    .PARAMETER FilePath
        Path to a text file with one book title per line.
        Lines starting with # are comments.

    .PARAMETER Format
        Preferred format: epub, pdf, mobi, azw3, txt, djvu.

    .PARAMETER OutputDir
        Download root directory. Default: F:\Books\_Inbox\BookFinder.

    .PARAMETER MaxRetries
        Max download retries per book (default: 5).

    .PARAMETER DryRun
        Show what would be downloaded without downloading.

    .PARAMETER SkipFormatCheck
        Skip format verification before processing downloaded books.

    .EXAMPLE
        PS> Invoke-EbookBookDownloadFromList -FilePath ".\wishlist.txt" -Format epub

    .EXAMPLE
        PS> Get-Content ".\wishlist.txt" | Invoke-EbookBookDownloadFromList -Format epub
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory, ValueFromPipeline)][string[]]$FilePath,
        [ValidateSet('epub', 'pdf', 'mobi', 'azw3', 'txt', 'djvu')][string]$Format = 'epub',
        [string]$OutputDir,
        [int]$MaxRetries = 5,
        [switch]$DryRun,
        [switch]$SkipFormatCheck
    )

    begin {
        $cfg          = Get-EbookConfig
        $python       = $cfg.paths.python
        $toolsDir     = Join-Path $script:ModuleRoot 'tools'
        $finderScript = Join-Path $toolsDir 'book_finder.py'
        $dlScript     = Join-Path $toolsDir 'book_downloader.py'
        $bookFinderCfg = if ($cfg.BookFinder) { $cfg.BookFinder } else {}
        $defaultOutputDir = if ($bookFinderCfg.output_root) {
            $bookFinderCfg.output_root
        } else {
            'F:\Books\_Inbox\BookFinder'
        }
        $allTitles = @()
    }

    process {
        foreach ($fp in $FilePath) {
            if (Test-Path $fp) {
                $titles = Get-Content $fp -Encoding utf8 |
                          Where-Object { $_.Trim() -and $_.Trim() -notmatch '^#' } |
                          ForEach-Object { $_.Trim() }
                $allTitles += $titles
            }
        }
    }

    end {
        if (-not $allTitles.Length) {
            Write-EbookLog "BookDownloaderFromList: no titles found" -Level ERROR
            return
        }

        Write-EbookLog "BookDownloaderFromList: searching $($allTitles.Count) title(s)..." -Level INFO

        # Phase 1: Search all titles
        $allResults = @()
        foreach ($title in $allTitles) {
            try {
                # EB-356: single -s with both values (nargs="+"); "-s libgen -s anna" keeps only anna.
                $results = & $python $finderScript search "$title" -n 5 -f $Format -s libgen anna --json 2>&1
                $jsonBlock = $results -join "`n"
                $jsonMatch = [regex]::Match($jsonBlock, '(?s)--- JSON START ---(.*?)(?=--- JSON END ---)')
                if ($jsonMatch.Success) {
                    $jsonStr = $jsonMatch.Groups[1].Value.Trim()
                    if ($jsonStr) {
                        $parsed = $jsonStr | ConvertFrom-Json
                        if ($parsed) { $allResults += $parsed }
                    }
                }
                Start-Sleep -Seconds 2
            } catch {
                Write-EbookLog "BookDownloaderFromList: search failed for '$title': $_" -Level WARN
            }
        }

        if (-not $allResults.Length) {
            Write-EbookLog "BookDownloaderFromList: no results found" -Level WARN
            return
        }

        Write-EbookLog "BookDownloaderFromList: found $($allResults.Length) result(s), queuing downloads..." -Level INFO

        # Phase 2: Queue downloads
        $outputDirResolved = if ($OutputDir) { $OutputDir } else { $defaultOutputDir }

        # Write the collected results to a single temp JSON, then download from it.
        # (EB-356: removed dead scratch code that built an unused $dlArgs and wrote
        # an orphan temp file on every run.)
        $resultFile = Get-EbookTempPath -Prefix 'bf_results_download' -Extension '.json'
        $allResults | ConvertTo-Json -Depth 5 | Out-File -FilePath $resultFile -Encoding utf8

        # EB-356: splatted native args are passed verbatim — no manual quotes.
        $finalArgs = @('download', '--json', $resultFile)
        if ($Format) { $finalArgs += @('-f', $Format) }
        if ($MaxRetries) { $finalArgs += @('-r', $MaxRetries.ToString()) }
        if ($outputDirResolved -ne $defaultOutputDir) {
            $finalArgs += @('-o', $outputDirResolved)
        }
        if ($DryRun) { $finalArgs += '--dry-run' }

        try {
            $env:PYTHONIOENCODING = 'utf-8'
            & $python $dlScript @finalArgs
        } catch {
            Write-EbookLog "BookDownloaderFromList: download failed: $_" -Level ERROR
        } finally {
            Remove-Item $resultFile -Force -ErrorAction SilentlyContinue
        }

        # Phase 3: If not DryRun, offer to run pipeline
        if (-not $DryRun) {
            $downloadedPath = Join-Path (if ($OutputDir) { $OutputDir } else { $defaultOutputDir }) '*'
            $downloadedFiles = Get-ChildItem -Path $downloadedPath -Recurse -Include @('*.epub', '*.pdf', '*.mobi') -File -ErrorAction SilentlyContinue
            if ($downloadedFiles) {
                Write-EbookLog "Downloaded $($downloadedFiles.Count) file(s) to $outputDirResolved" -Level SUCCESS
                Write-EbookLog "To process with pipeline: Get-ChildItem '$outputDirResolved\*' -Recurse -Include *.epub,*.pdf,*.mobi | Invoke-EbookPipeline"
            }
        }
    }
}

#endregion

#region -- User defaults -----------------------------------------------------

function Get-EbookDefaults {
    <#
    .SYNOPSIS
        Read user preference defaults from config\user-defaults.json.
    .DESCRIPTION
        Reads config\user-defaults.json if it exists and returns the parsed
        object.  If the file does not exist, returns a hashtable with the
        built-in defaults (voice, speed, volume, folders, etc.).

        User defaults are separate from settings.json — they store personal
        preferences that may differ across machines or users.
    .EXAMPLE
        PS> Get-EbookDefaults

        voice              : Microsoft Steffan Online
        speed              : 0
        volume             : 100
        input_folder       : inbox
        output_folder_tts  : output\balabolka-txt
        output_folder_kindle : output\kindle
        generate_mp3       : False
    .EXAMPLE
        PS> (Get-EbookDefaults).voice
        Microsoft Steffan Online
    #>
    [CmdletBinding()]
    param()

    $defaultsPath = Join-Path $script:ModuleRoot 'config\user-defaults.json'

    $defaults = @{
        voice              = 'Microsoft Steffan Online'
        speed              = 0
        volume             = 100
        input_folder       = 'inbox'
        output_folder_tts  = 'output\balabolka-txt'
        output_folder_kindle = 'output\kindle'
        generate_mp3       = $false
    }

    if (Test-Path $defaultsPath) {
        try {
            $loaded = Get-Content $defaultsPath -Raw | ConvertFrom-Json
            # Merge loaded values over defaults
            foreach ($prop in $loaded.PSObject.Properties) {
                $defaults[$prop.Name] = $prop.Value
            }
            Write-EbookLog "Loaded user defaults from $defaultsPath"
        } catch {
            Write-EbookLog "Failed to parse user-defaults.json -- using built-in defaults: $_" -Level WARN
        }
    }

    return [PSCustomObject]$defaults
}

function Set-EbookDefaults {
    <#
    .SYNOPSIS
        Save user preference defaults to config\user-defaults.json.
    .DESCRIPTION
        Reads the existing user-defaults.json (or starts from built-in defaults),
        merges any provided parameter values, and writes the result back to
        config\user-defaults.json.  Only the parameters you specify are updated;
        all other values are preserved.
    .PARAMETER Voice
        TTS voice name (e.g. 'Microsoft Steffan Online', 'Microsoft Guy Online').
    .PARAMETER Speed
        Speech speed for Balabolka (-10 to +10).
    .PARAMETER Volume
        Speech volume for Balabolka (0 to 100).
    .PARAMETER InputFolder
        Default inbox folder (relative to project root or absolute).
    .PARAMETER OutputFolderTTS
        Default output folder for TTS text files.
    .PARAMETER OutputFolderKindle
        Default output folder for Kindle conversions.
    .PARAMETER GenerateMP3
        Whether to generate MP3 audio by default during pipeline runs.
    .EXAMPLE
        PS> Set-EbookDefaults -Voice "Microsoft Guy Online" -Speed 2
        Updates the voice and speed defaults, preserving all other values.
    .EXAMPLE
        PS> Set-EbookDefaults -GenerateMP3
        Enables MP3 generation by default.
    .EXAMPLE
        PS> Set-EbookDefaults -Volume 80 -OutputFolderKindle "D:\Kindle"
        Sets volume and a custom Kindle output folder.
    #>
    [CmdletBinding()]
    param(
        [string]$Voice,
        [int]$Speed,
        [int]$Volume,
        [string]$InputFolder,
        [string]$OutputFolderTTS,
        [string]$OutputFolderKindle,
        [switch]$GenerateMP3
    )

    # Load current defaults as baseline
    $current = Get-EbookDefaults

    # Convert to hashtable for easy merging
    $merged = @{}
    foreach ($prop in $current.PSObject.Properties) {
        $merged[$prop.Name] = $prop.Value
    }

    # Merge only the parameters that were explicitly provided
    if ($PSBoundParameters.ContainsKey('Voice'))             { $merged['voice']               = $Voice }
    if ($PSBoundParameters.ContainsKey('Speed'))             { $merged['speed']               = $Speed }
    if ($PSBoundParameters.ContainsKey('Volume'))            { $merged['volume']              = $Volume }
    if ($PSBoundParameters.ContainsKey('InputFolder'))       { $merged['input_folder']        = $InputFolder }
    if ($PSBoundParameters.ContainsKey('OutputFolderTTS'))   { $merged['output_folder_tts']   = $OutputFolderTTS }
    if ($PSBoundParameters.ContainsKey('OutputFolderKindle')){ $merged['output_folder_kindle']= $OutputFolderKindle }
    if ($PSBoundParameters.ContainsKey('GenerateMP3'))       { $merged['generate_mp3']        = [bool]$GenerateMP3 }

    # Write to file
    $defaultsPath = Join-Path $script:ModuleRoot 'config\user-defaults.json'
    $configDir    = Split-Path $defaultsPath -Parent
    if (-not (Test-Path $configDir)) {
        New-Item $configDir -ItemType Directory -Force | Out-Null
    }

    $merged | ConvertTo-Json -Depth 4 | Set-Content $defaultsPath -Encoding UTF8
    Write-EbookLog "User defaults saved to $defaultsPath" -Level SUCCESS
}

#endregion

#region -- EB-401 download completion handoff --------------------------------

function Invoke-EbookStagingSweep {
    <#
    .SYNOPSIS
        Gate completed downloads and stage them into the library inbox.
    .DESCRIPTION
        EB-401 completion handoff.  Wraps tools\book_staging.py, which sweeps the
        configured BookStaging watch directories, drops in-progress torrent
        artefacts (.!qb/.part/.tmp and partial-directory names), confirms each
        file stopped growing across sweeps, verifies the bytes really are an
        ebook (magic bytes, not the file extension), skips bytes already staged,
        and copies the result into the inbox the auto-filer reads.

        Dry run by default: nothing is written until -Apply.  Copy is the default
        so a seeding torrent keeps its seeds; -Move breaks seeding.

        The watch directory must sit OUTSIDE the inbox tree.  The auto-filer walks
        _Inbox recursively and would propose unfinished downloads for shelving
        before this gate ran, so book_staging.py aborts when the paths overlap.

        This is a one-pass sweep, not a daemon.  Schedule it (see
        Install-EbookScheduledTask) and it converges.

    .PARAMETER WatchDir
        One or more directories to sweep.  Overrides BookStaging.watch_dirs.
    .PARAMETER Dest
        Staging destination.  Overrides BookStaging.dest_dir.
    .PARAMETER Settings
        Alternate settings.json.  Defaults to config\settings.json.
    .PARAMETER MinSize
        Minimum bytes to accept; smaller files are quarantined.
    .PARAMETER Sweeps
        Number of sweeps a file must be unchanged before it is staged.
    .PARAMETER Apply
        Actually stage/quarantine.  Without it the sweep only reports.
    .PARAMETER Move
        Move instead of copy.  Breaks torrent seeding of the source.
    .PARAMETER Status
        Report watch directories and staging state instead of sweeping.
    .PARAMETER ResetSeen
        Clear stability baselines so every file is re-measured next sweep.
    .PARAMETER Json
        Return the action list as objects instead of only logging it.

    .EXAMPLE
        PS> Invoke-EbookStagingSweep
        Dry run - reports what would be staged, writes nothing.

    .EXAMPLE
        PS> Invoke-EbookStagingSweep -Apply
        Stages finished books into the inbox.

    .EXAMPLE
        PS> Invoke-EbookStagingSweep -WatchDir 'F:\Media\Downloads\Books' -Apply

    .EXAMPLE
        PS> Invoke-EbookStagingSweep -Json | Where-Object Disposition -eq 'stage'

    .NOTES
        A non-zero Python exit code (overlapping watch/destination paths,
        unreadable settings) is surfaced as a terminating error.
    #>
    # 'Sweep' must be the declared default set. -Settings belongs to no set, so a
    # bare `Invoke-EbookStagingSweep -Settings x` (or no args at all) cannot resolve
    # a set on its own and binding fails without this.
    [CmdletBinding(DefaultParameterSetName = 'Sweep')]
    param(
        [Parameter(ParameterSetName = 'Sweep')][string[]]$WatchDir,
        [Parameter(ParameterSetName = 'Sweep')][string]$Dest,
        [Parameter(ParameterSetName = 'Sweep')][int]$MinSize,
        [Parameter(ParameterSetName = 'Sweep')][int]$Sweeps,
        [Parameter(ParameterSetName = 'Sweep')][switch]$Apply,
        [Parameter(ParameterSetName = 'Sweep')][switch]$Move,
        [Parameter(ParameterSetName = 'Sweep')][switch]$Json,

        [Parameter(ParameterSetName = 'Query')][switch]$Status,
        [Parameter(ParameterSetName = 'Query')][switch]$ResetSeen,

        [string]$Settings
    )

    $stagingScript = Join-Path $script:ModuleRoot 'tools' 'book_staging.py'
    if (-not (Test-Path $stagingScript)) {
        Write-EbookLog "BookStaging: book_staging.py not found at $stagingScript" -Level ERROR
        throw "book_staging.py not found at $stagingScript"
    }

    $cfg    = Get-EbookConfig
    $python = $cfg.paths.python

    $command = if ($Status) { 'status' } elseif ($ResetSeen) { 'reset-seen' } else { 'sweep' }
    $argsList = @($command)
    foreach ($w in $WatchDir) { $argsList += @('--watch-dir', $w) }
    if ($Dest)     { $argsList += @('--dest', $Dest) }
    if ($Settings) { $argsList += @('--settings', $Settings) }
    if ($PSBoundParameters.ContainsKey('MinSize')) { $argsList += @('--min-size', $MinSize.ToString()) }
    if ($PSBoundParameters.ContainsKey('Sweeps'))  { $argsList += @('--sweeps', $Sweeps.ToString()) }
    if ($Apply) { $argsList += '--apply' }
    if ($Move)  { $argsList += '--move' }
    if ($Json)  { $argsList += '--json' }
    if ($VerbosePreference -ne 'SilentlyContinue') { $argsList += '-v' }

    $modeLabel = switch ($command) {
        'status'     { 'status report' }
        'reset-seen' { 'clearing stability baselines' }
        default      { if ($Apply) { 'APPLY' } else { 'dry run' } }
    }
    Write-EbookLog "BookStaging: $modeLabel"

    # book_staging.py logs to stderr and prints --json to stdout.  Redirecting
    # stderr to a file keeps the JSON parseable and stops PowerShell promoting
    # every log line to an ErrorRecord.
    $errFile = Join-Path $script:TempDir ("book_staging_{0}.stderr" -f [guid]::NewGuid().ToString('N'))
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $stdout = & $python $stagingScript @argsList 2>$errFile
        $exitCode = $LASTEXITCODE

        $lastLine = ''
        foreach ($line in @(Get-Content $errFile -ErrorAction SilentlyContinue)) {
            if (-not $line.Trim()) { continue }
            # Python emits "2026-12-09 16:04:19,163 WARNING book_staging: msg".
            # Parse the level out of its own field rather than substring-matching the
            # whole line, so an INFO line that merely mentions "error" stays INFO.
            # Capture into locals before the switch: `switch -Regex` overwrites $Matches.
            if ($line -match '^\d{4}-\d{2}-\d{2}[ T][0-9:.,]+\s+([A-Z]+)\s+[\w.]+:\s+(.*)$') {
                $pythonLevel = $Matches[1]
                $msg         = $Matches[2]
            }
            else {
                # Unprefixed stderr — a SystemExit reason, or a traceback line.
                $pythonLevel = 'ERROR'
                $msg         = $line
            }
            $level = switch -Regex ($pythonLevel) {
                '^(ERROR|CRITICAL|FATAL)$' { 'ERROR' }
                '^(WARNING|WARN)$'         { 'WARN' }
                default                    { 'INFO' }
            }
            $lastLine = $msg
            Write-EbookLog "BookStaging: $msg" -Level $level
        }

        if ($exitCode -ne 0) {
            Write-EbookLog "BookStaging: book_staging.py exited with code $exitCode" -Level ERROR
            # Carry the reason, not just the code — the abort reason is the whole
            # diagnostic for the overlapping-path and bad-settings guards.
            $detail = if ($lastLine) { " - $lastLine" } else { '' }
            throw "book_staging.py exited with code $exitCode$detail"
        }

        if ($Json) {
            $text = ($stdout -join "`n").Trim()
            if ($text) {
                try { return $text | ConvertFrom-Json }
                catch { Write-EbookLog 'BookStaging: could not parse JSON output' -Level ERROR }
            }
        }
    }
    finally {
        $ErrorActionPreference = $prevEAP
        Remove-Item $errFile -Force -ErrorAction SilentlyContinue
    }
}

#endregion

#region -- Module exports ----------------------------------------------------

Export-ModuleMember -Function @(
    'Invoke-EbookPipeline'
    'Convert-ToTTS'
    'Convert-ToKindle'
    'Merge-ToKindle'
    'Send-ToKindle'
    'Convert-BriefToYouTube'
    'Install-EbookScheduledTask'
    'Uninstall-EbookScheduledTask'
    'Get-EbookTaskStatus'
    'Initialize-EbookAutomation'
    'Invoke-Balabolka'
    'Invoke-KokoroTTS'
    'Test-BalabolkaVoices'
    'Send-ToClaudeAPI'
    'Get-ChapterStructure'
    'Invoke-StructureAgent'
    'Test-EbookPipeline'
    'Test-ConversionQuality'
    'Invoke-BatchQA'
    'Invoke-ConvergeLoop'
    'Write-EbookLog'
    'Write-EbookLlmCall'
    'Get-EbookConfig'
    'Get-EbookDefaults'
    'Set-EbookDefaults'
    'Test-EbookFile'
    'Invoke-EbookBookSearch'
    'Invoke-EbookBookDownload'
    'Invoke-EbookBookDownloadFromList'
    'Invoke-EbookStagingSweep'
)

#endregion
