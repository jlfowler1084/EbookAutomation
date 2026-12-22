# EbookAutomation.psd1 — Module Manifest
@{
    ModuleVersion     = '1.1.0'
    GUID              = 'a3f2c1d4-8e7b-4a9f-b2c3-1d4e5f6a7b8c'
    Author            = 'Joe'
    Description       = 'Automated PDF/EPUB to TTS text and Kindle conversion pipeline'
    # 7.0: the module uses ?? and the three-argument Join-Path; Windows PowerShell 5.1 cannot parse it (EB-459).
    PowerShellVersion = '7.0'
    RootModule        = 'EbookAutomation.psm1'
    FunctionsToExport = @(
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
    PrivateData = @{
        PSData = @{
            Tags         = @('ebook', 'tts', 'kindle', 'calibre', 'automation')
            ProjectUri   = ''
            ReleaseNotes = 'v1.1.0 — Directory reorganization; default output paths; Convert-BriefToYouTube export'
        }
    }
}
