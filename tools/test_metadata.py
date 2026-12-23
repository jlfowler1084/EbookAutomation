# tools/test_metadata.py
"""Unit tests for book metadata capture system."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Add tools/ to path so we can import pattern_db
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pattern_db


class TestBookMetadataSchema(unittest.TestCase):
    """Tests for the book_metadata table creation."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix='.db')

    def tearDown(self):
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_book_metadata_table_exists(self):
        """book_metadata table should be created by get_db()."""
        conn = pattern_db.get_db(self.db_path)
        tables = [
            row[0] for row in
            conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        ]
        conn.close()
        self.assertIn('book_metadata', tables)

    def test_book_metadata_columns(self):
        """book_metadata table should have all expected columns."""
        conn = pattern_db.get_db(self.db_path)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(book_metadata)").fetchall()}
        conn.close()
        expected = {
            'id', 'book_id', 'isbn', 'title_hash', 'title', 'authors',
            'publisher', 'year', 'language', 'subject', 'series',
            'description', 'cover_path', 'extra_json', 'source_filename',
            'source_type', 'created_at', 'updated_at',
        }
        self.assertEqual(expected, cols)

    def test_book_metadata_indexes(self):
        """Indexes on title_hash and isbn should exist."""
        conn = pattern_db.get_db(self.db_path)
        indexes = {
            row[1] for row in
            conn.execute("SELECT * FROM sqlite_master WHERE type='index'").fetchall()
            if row[1]  # skip auto-indexes
        }
        conn.close()
        self.assertIn('idx_book_metadata_title_hash', indexes)
        self.assertIn('idx_book_metadata_isbn', indexes)


class TestMetadataHelpers(unittest.TestCase):
    """Tests for _clean_meta_field and _extract_year."""

    def test_clean_author_removes_software_names(self):
        self.assertIsNone(pattern_db._clean_meta_field('Microsoft Word', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('Adobe InDesign', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('LaTeX', field_type='author'))

    def test_clean_author_keeps_real_names(self):
        self.assertEqual('John Smith', pattern_db._clean_meta_field('John Smith', field_type='author'))

    def test_clean_author_removes_unknown(self):
        self.assertIsNone(pattern_db._clean_meta_field('Unknown', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('unknown', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('', field_type='author'))

    def test_clean_title_removes_untitled(self):
        self.assertIsNone(pattern_db._clean_meta_field('Untitled', field_type='title'))
        self.assertIsNone(pattern_db._clean_meta_field('Document', field_type='title'))

    def test_clean_title_keeps_real_titles(self):
        self.assertEqual('The Book of Ezekiel', pattern_db._clean_meta_field('The Book of Ezekiel', field_type='title'))

    def test_clean_publisher_removes_tools(self):
        self.assertIsNone(pattern_db._clean_meta_field('Adobe InDesign', field_type='publisher'))
        self.assertIsNone(pattern_db._clean_meta_field('Microsoft Word', field_type='publisher'))

    def test_clean_publisher_keeps_real(self):
        self.assertEqual('Oxford University Press', pattern_db._clean_meta_field('Oxford University Press', field_type='publisher'))

    def test_clean_filters_literal_none_placeholder(self):
        """SCRUM-322: literal 'None' / 'null' / 'n/a' placeholders are not real metadata.

        Some PDF authoring tools (Pdf995 in particular) write the literal text
        'None' into metadata fields instead of leaving them empty. Without this
        filter the value flows through to Calibre's --authors arg and produces
        output filenames like '... - None.kfx'.
        """
        # Author field
        self.assertIsNone(pattern_db._clean_meta_field('None', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('NONE', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('none', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('null', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('N/A', field_type='author'))
        self.assertIsNone(pattern_db._clean_meta_field('undefined', field_type='author'))
        # Title field
        self.assertIsNone(pattern_db._clean_meta_field('None', field_type='title'))
        self.assertIsNone(pattern_db._clean_meta_field('null', field_type='title'))
        # Publisher field
        self.assertIsNone(pattern_db._clean_meta_field('None', field_type='publisher'))
        self.assertIsNone(pattern_db._clean_meta_field('n/a', field_type='publisher'))
        # Generic / unspecified field_type
        self.assertIsNone(pattern_db._clean_meta_field('None'))

    def test_clean_keeps_real_value_that_starts_with_none(self):
        """A name like 'None Such Press' or a title 'None of the Above' must NOT be filtered."""
        self.assertEqual('None Such Press', pattern_db._clean_meta_field('None Such Press', field_type='publisher'))
        self.assertEqual('None of the Above', pattern_db._clean_meta_field('None of the Above', field_type='title'))

    def test_clean_filters_template_placeholders_eb376(self):
        """EB-376: a PDF template's literal someAuthor / someTitle counts as missing."""
        for value in ('someAuthor', 'SomeAuthor', 'SOMEAUTHOR', '  someauthor '):
            for ft in ('author', 'generic'):
                self.assertIsNone(pattern_db._clean_meta_field(value, field_type=ft), (value, ft))
        for value in ('someTitle', 'SomeTitle', 'SOMETITLE', ' sometitle '):
            for ft in ('title', 'generic'):
                self.assertIsNone(pattern_db._clean_meta_field(value, field_type=ft), (value, ft))

    def test_clean_keeps_some_title_two_words_and_lowercase_names_eb376(self):
        self.assertEqual('Some Title', pattern_db._clean_meta_field('Some Title', field_type='title'))
        self.assertEqual('bell hooks', pattern_db._clean_meta_field('bell hooks', field_type='author'))
        self.assertEqual('The someTitle Affair', pattern_db._clean_meta_field('The someTitle Affair', field_type='title'))

    # EB-438: one junk-metadata rule (tools/junk_metadata.py), shared with the book filer.

    def test_clean_title_untitled_document_names_eb438(self):
        """A word processor's name for an untitled document counts as missing."""
        for value in ('Untitled', 'unnamed', 'Document', 'Document1', 'document12', 'DOCUMENT3',
                      'Microsoft Word', 'someTitle', '  untitled  '):
            self.assertIsNone(pattern_db._clean_meta_field(value, field_type='title'), value)

    def test_clean_title_office_file_name_prefix_eb438(self):
        """Office writes '<application> - <file name>' as the title: missing."""
        for value in ('Microsoft Word - Document1', 'Microsoft Word - Chapter 3.doc',
                      'microsoft powerpoint - Lecture 4.ppt', 'MICROSOFT EXCEL - Budget.xls',
                      '  Microsoft Word - Notes  '):
            self.assertIsNone(pattern_db._clean_meta_field(value, field_type='title'), value)

    def test_clean_title_keeps_real_titles_eb438(self):
        for value in ('Microsoft Word 2019 Step by Step', 'Document Management Handbook'):
            self.assertEqual(value, pattern_db._clean_meta_field(value, field_type='title'))

    def test_clean_author_account_names_eb438(self):
        """The computer's account name is not an author."""
        for value in ('Administrator', 'admin', 'ADMIN', 'Owner', 'user', 'Windows User',
                      'Microsoft Office User', 'someAuthor', ' administrator '):
            self.assertIsNone(pattern_db._clean_meta_field(value, field_type='author'), value)

    def test_clean_author_filer_handle_list_eb438(self):
        """The book filer's handle list applies here too, punctuation folded as the filer folds it."""
        for value in ('svejk', 'Svejk', 'svejk, josef', 'Svejk Josef'):
            self.assertIsNone(pattern_db._clean_meta_field(value, field_type='author'), value)

    def test_clean_author_one_word_user_handles_eb438(self):
        """One token, all lower case or with a digit or an underscore: a user handle."""
        for value in ('jroe', 'bookworm', 'jdoe42', 'JDoe42', 'j_smith', 'J_Smith', ' jroe '):
            self.assertIsNone(pattern_db._clean_meta_field(value, field_type='author'), value)

    def test_clean_author_keeps_real_names_eb438(self):
        """A capitalized single name, a longer field that starts with 'Admin', and two
        lower-case words stay authors."""
        for value in ('Plato', 'Origen', 'Homer', 'Admin, Jane', 'jane doe', 'bell hooks'):
            self.assertEqual(value, pattern_db._clean_meta_field(value, field_type='author'))

    def test_extract_year_from_pdf_date(self):
        self.assertEqual('2019', pattern_db._extract_year("D:20190415120000+00'00'"))
        self.assertEqual('2005', pattern_db._extract_year('D:20050101'))

    def test_extract_year_from_plain(self):
        self.assertEqual('2021', pattern_db._extract_year('2021'))

    def test_extract_year_none_for_garbage(self):
        self.assertIsNone(pattern_db._extract_year(None))
        self.assertIsNone(pattern_db._extract_year(''))
        self.assertIsNone(pattern_db._extract_year('no year here'))


class TestPdfMetadataExtraction(unittest.TestCase):
    """Tests for extract_pdf_metadata — requires PyMuPDF."""

    def setUp(self):
        """Create a minimal PDF with metadata using PyMuPDF."""
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        self.tmp_dir = tempfile.mkdtemp()
        self.pdf_path = os.path.join(self.tmp_dir, 'test_book.pdf')
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), 'Test content')
        doc.set_metadata({
            'title': 'The Book of Ezekiel',
            'author': 'Daniel I. Block',
            'subject': 'Biblical Commentary',
            'creator': 'Adobe InDesign',
            'producer': 'Adobe PDF Library',
            'creationDate': "D:20190415120000+00'00'",
        })
        doc.save(self.pdf_path)
        doc.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_extracts_title(self):
        result = pattern_db.extract_pdf_metadata(self.pdf_path)
        self.assertEqual(result['title'], 'The Book of Ezekiel')

    def test_extracts_author(self):
        result = pattern_db.extract_pdf_metadata(self.pdf_path)
        self.assertEqual(result['authors'], 'Daniel I. Block')

    def test_extracts_year(self):
        result = pattern_db.extract_pdf_metadata(self.pdf_path)
        self.assertEqual(result['year'], '2019')

    def test_filters_creator_as_publisher(self):
        """Creator='Adobe InDesign' should be filtered out as garbage."""
        result = pattern_db.extract_pdf_metadata(self.pdf_path)
        self.assertNotIn('publisher', result)

    def test_extracts_subject(self):
        result = pattern_db.extract_pdf_metadata(self.pdf_path)
        self.assertEqual(result['subject'], 'Biblical Commentary')

    def test_includes_extra_json(self):
        result = pattern_db.extract_pdf_metadata(self.pdf_path)
        extra = json.loads(result['extra_json'])
        self.assertEqual(extra['producer'], 'Adobe PDF Library')

    def test_empty_metadata_pdf(self):
        """PDF with no metadata should return empty dict (plus extra_json)."""
        import fitz
        empty_path = os.path.join(self.tmp_dir, 'empty_meta.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.save(empty_path)
        doc.close()
        result = pattern_db.extract_pdf_metadata(empty_path)
        # Should have at most extra_json
        self.assertNotIn('title', result)
        self.assertNotIn('authors', result)


class TestEpubMetadataExtraction(unittest.TestCase):
    """Tests for extract_epub_metadata — requires ebooklib."""

    def setUp(self):
        """Create a minimal EPUB with metadata using ebooklib."""
        try:
            from ebooklib import epub
        except ImportError:
            self.skipTest('ebooklib not installed')

        self.tmp_dir = tempfile.mkdtemp()
        self.epub_path = os.path.join(self.tmp_dir, 'test_book.epub')

        book = epub.EpubBook()
        book.set_identifier('isbn:9780802826503')
        book.set_title('Jesus and the Land')
        book.set_language('en')
        book.add_author('Gary M. Burge')
        book.add_metadata('DC', 'publisher', 'Baker Academic')
        book.add_metadata('DC', 'description', 'A study of land theology')
        book.add_metadata('DC', 'subject', 'Theology')

        ch = epub.EpubHtml(title='Chapter 1', file_name='ch1.xhtml', lang='en')
        ch.content = '<html><body><h1>Chapter 1</h1><p>Content.</p></body></html>'
        book.add_item(ch)
        book.spine = ['nav', ch]
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())

        epub.write_epub(self.epub_path, book, {})

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_extracts_title(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['title'], 'Jesus and the Land')

    def test_extracts_author(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['authors'], 'Gary M. Burge')

    def test_extracts_publisher(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['publisher'], 'Baker Academic')

    def test_extracts_language(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['language'], 'en')

    def test_extracts_isbn(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['isbn'], '9780802826503')

    def test_extracts_description(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['description'], 'A study of land theology')

    def test_extracts_subject(self):
        result = pattern_db.extract_epub_metadata(self.epub_path)
        self.assertEqual(result['subject'], 'Theology')


class TestExtractFileMetadata(unittest.TestCase):
    """Tests for the extract_file_metadata router."""

    def test_routes_pdf(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        tmp_dir = tempfile.mkdtemp()
        pdf_path = os.path.join(tmp_dir, 'test.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.set_metadata({'title': 'Router Test'})
        doc.save(pdf_path)
        doc.close()
        result = pattern_db.extract_file_metadata(pdf_path)
        self.assertEqual(result.get('title'), 'Router Test')
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_unknown_format_returns_empty(self):
        result = pattern_db.extract_file_metadata('book.mobi')
        self.assertEqual(result, {})


class TestStoreAndGetBookMetadata(unittest.TestCase):
    """Tests for store_book_metadata and get_book_metadata."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix='.db')

    def tearDown(self):
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_store_and_retrieve_by_title_hash(self):
        title_hash = pattern_db._normalize_title_hash('The Book of Ezekiel', 'Daniel Block')
        pattern_db.store_book_metadata(
            title_hash=title_hash,
            title='The Book of Ezekiel',
            authors='Daniel I. Block',
            publisher='Eerdmans',
            year='1997',
            source_type='pdf_internal',
            db_path=self.db_path,
        )
        result = pattern_db.get_book_metadata(title_hash=title_hash, db_path=self.db_path)
        self.assertIsNotNone(result)
        self.assertEqual(result['title'], 'The Book of Ezekiel')
        self.assertEqual(result['authors'], 'Daniel I. Block')
        self.assertEqual(result['publisher'], 'Eerdmans')

    def test_retrieve_by_isbn(self):
        pattern_db.store_book_metadata(
            title_hash='test_hash',
            isbn='9780802826503',
            title='Jesus and the Land',
            source_type='epub_opf',
            db_path=self.db_path,
        )
        result = pattern_db.get_book_metadata(isbn='9780802826503', db_path=self.db_path)
        self.assertIsNotNone(result)
        self.assertEqual(result['title'], 'Jesus and the Land')

    def test_upsert_updates_existing(self):
        pattern_db.store_book_metadata(
            title_hash='upsert_test',
            title='Original Title',
            source_type='filename_parser',
            db_path=self.db_path,
        )
        pattern_db.store_book_metadata(
            title_hash='upsert_test',
            title='Updated Title',
            authors='New Author',
            source_type='pdf_internal',
            db_path=self.db_path,
        )
        result = pattern_db.get_book_metadata(title_hash='upsert_test', db_path=self.db_path)
        self.assertEqual(result['title'], 'Updated Title')
        self.assertEqual(result['authors'], 'New Author')

    def test_returns_none_when_not_found(self):
        result = pattern_db.get_book_metadata(title_hash='nonexistent', db_path=self.db_path)
        self.assertIsNone(result)


class TestMergeMetadata(unittest.TestCase):
    """Tests for the merge_metadata priority logic."""

    def test_fills_empty_fields(self):
        existing = {'title': 'Book Title', 'source_type': 'filename_parser'}
        new_fields = {'authors': 'John Smith', 'year': '2020'}
        result = pattern_db.merge_metadata(existing, new_fields, 'pdf_internal')
        self.assertEqual(result['title'], 'Book Title')
        self.assertEqual(result['authors'], 'John Smith')
        self.assertEqual(result['year'], '2020')

    def test_higher_priority_wins(self):
        existing = {'title': 'Filename Title', 'authors': 'Filename Author', 'source_type': 'filename_parser'}
        new_fields = {'title': 'PDF Title', 'authors': 'PDF Author'}
        result = pattern_db.merge_metadata(existing, new_fields, 'pdf_internal')
        self.assertEqual(result['title'], 'PDF Title')
        self.assertEqual(result['authors'], 'PDF Author')

    def test_lower_priority_does_not_overwrite(self):
        existing = {'title': 'EPUB Title', 'source_type': 'epub_opf'}
        new_fields = {'title': 'Filename Title'}
        result = pattern_db.merge_metadata(existing, new_fields, 'filename_parser')
        self.assertEqual(result['title'], 'EPUB Title')

    def test_lower_priority_fills_gaps(self):
        existing = {'title': 'EPUB Title', 'source_type': 'epub_opf'}
        new_fields = {'authors': 'Filename Author'}
        result = pattern_db.merge_metadata(existing, new_fields, 'filename_parser')
        self.assertEqual(result['title'], 'EPUB Title')
        self.assertEqual(result['authors'], 'Filename Author')

    def test_merged_source_type(self):
        existing = {'title': 'Book', 'source_type': 'filename_parser'}
        new_fields = {'authors': 'Author'}
        result = pattern_db.merge_metadata(existing, new_fields, 'pdf_internal')
        self.assertEqual(result['source_type'], 'merged')


class TestMetadataCLI(unittest.TestCase):
    """Tests for CLI subcommands: extract-metadata, get-metadata, update-metadata, store-metadata."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, 'test.db')
        self.output_file = os.path.join(self.tmp_dir, 'meta.json')
        self.script = str(Path(__file__).resolve().parent / 'pattern_db.py')

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run_cli(self, args):
        """Run pattern_db.py with args, return (returncode, stdout, stderr)."""
        cmd = [sys.executable, self.script, '--db-path', self.db_path] + args
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout, result.stderr

    def test_extract_metadata_pdf(self):
        """extract-metadata should extract and store PDF metadata.

        EB-351: filename must follow 'Author - Title' convention so the
        suspicious-metadata gate (which compares filename_author against
        pdf_title) does not accidentally reject clean internal metadata.
        Previously the file was named 'Test Book - Author Name.pdf'; after
        the fix the no-parens parser reads left=author, right=title, so the
        name is updated to 'Author Name - Test Book.pdf' to remain consistent.
        """
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        pdf_path = os.path.join(self.tmp_dir, 'Author Name - Test Book.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.set_metadata({'title': 'Test Book', 'author': 'Author Name'})
        doc.save(pdf_path)
        doc.close()

        rc, stdout, stderr = self._run_cli([
            'extract-metadata', '--file', pdf_path,
            '--output-file', self.output_file,
        ])
        self.assertEqual(rc, 0, f'stderr: {stderr}')
        self.assertTrue(os.path.exists(self.output_file))
        with open(self.output_file) as f:
            data = json.load(f)
        self.assertEqual(data['title'], 'Test Book')

    def test_get_metadata(self):
        """get-metadata should retrieve stored metadata."""
        pattern_db.store_book_metadata(
            title_hash='cli_test_hash',
            title='CLI Test Book',
            authors='CLI Author',
            source_type='pdf_internal',
            db_path=self.db_path,
        )
        rc, stdout, stderr = self._run_cli([
            'get-metadata', '--title-hash', 'cli_test_hash',
            '--output-file', self.output_file,
        ])
        self.assertEqual(rc, 0, f'stderr: {stderr}')
        with open(self.output_file) as f:
            data = json.load(f)
        self.assertEqual(data['title'], 'CLI Test Book')

    def test_update_metadata(self):
        """update-metadata should merge in new fields."""
        pattern_db.store_book_metadata(
            title_hash='update_test',
            title='Original',
            source_type='pdf_internal',
            db_path=self.db_path,
        )
        rc, stdout, stderr = self._run_cli([
            'update-metadata', '--title-hash', 'update_test',
            '--authors', 'New Author', '--source-type', 'filename_parser',
            '--output-file', self.output_file,
        ])
        self.assertEqual(rc, 0, f'stderr: {stderr}')
        with open(self.output_file) as f:
            data = json.load(f)
        self.assertEqual(data['title'], 'Original')  # kept from higher-priority source
        self.assertEqual(data['authors'], 'New Author')  # filled from filename_parser

    def test_get_metadata_not_found(self):
        """get-metadata for nonexistent book should exit 0 with empty JSON."""
        rc, stdout, stderr = self._run_cli([
            'get-metadata', '--title-hash', 'nonexistent',
            '--output-file', self.output_file,
        ])
        self.assertEqual(rc, 0)
        with open(self.output_file) as f:
            data = json.load(f)
        self.assertEqual(data, {})

    def test_store_metadata_from_json(self):
        """store-metadata should import metadata from a JSON file."""
        meta_file = os.path.join(self.tmp_dir, 'import.json')
        with open(meta_file, 'w') as f:
            json.dump({
                'title_hash': 'store_test_hash',
                'title': 'Stored Book',
                'authors': 'Stored Author',
                'source_type': 'epub_opf',
            }, f)
        rc, stdout, stderr = self._run_cli([
            'store-metadata', '--metadata-file', meta_file,
        ])
        self.assertEqual(rc, 0, f'stderr: {stderr}')
        result = pattern_db.get_book_metadata(title_hash='store_test_hash', db_path=self.db_path)
        self.assertIsNotNone(result)
        self.assertEqual(result['title'], 'Stored Book')


class TestEmailToKindleMetadata(unittest.TestCase):
    """Tests for metadata injection in email_to_kindle.py."""

    def setUp(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_inject_metadata_adds_to_empty_pdf(self):
        """inject_metadata_if_needed should add metadata to a PDF with empty metadata."""
        import fitz
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import email_to_kindle

        src_dir = os.path.join(self.tmp_dir, 'src')
        os.makedirs(src_dir)
        pdf_path = os.path.join(src_dir, 'empty_meta.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.save(pdf_path)
        doc.close()

        metadata = {'title': 'Injected Title', 'authors': 'Injected Author', 'subject': 'Test'}
        result_path = email_to_kindle.inject_metadata_if_needed(pdf_path, metadata, self.tmp_dir)

        self.assertNotEqual(result_path, pdf_path)
        self.assertIn('_metadata', result_path)
        doc2 = fitz.open(result_path)
        self.assertEqual(doc2.metadata.get('title'), 'Injected Title')
        self.assertEqual(doc2.metadata.get('author'), 'Injected Author')
        doc2.close()

    def test_inject_metadata_skips_good_pdf(self):
        """inject_metadata_if_needed should not modify a PDF with existing good metadata."""
        import fitz
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import email_to_kindle

        pdf_path = os.path.join(self.tmp_dir, 'good_meta.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.set_metadata({'title': 'Existing Title', 'author': 'Existing Author'})
        doc.save(pdf_path)
        doc.close()

        metadata = {'title': 'Should Not Override', 'authors': 'Should Not Override'}
        result_path = email_to_kindle.inject_metadata_if_needed(pdf_path, metadata, self.tmp_dir)

        self.assertEqual(result_path, pdf_path)


class TestParseMetadataFromFilenameSCRUM323(unittest.TestCase):
    """SCRUM-323 Bug 1: Python parser must handle libgen 'Author - Title (Year, Pub)' format.

    Previously `_parse_metadata_from_filename` did `rsplit(' - ', 1)` and assigned
    parts[0]=title, parts[1]=author. That inverts libgen convention (Author - Title)
    and also gets confused by trailing `- libgen.li` noise. The PowerShell
    `Get-EbookMetadataFromFilename` Pattern 2 anchors on the trailing parenthetical
    and treats the LHS of the dash as the author. The Python parser is now expected
    to do the same.
    """

    def test_libgen_format_oil_kings(self):
        title, author = pattern_db._parse_metadata_from_filename(
            'Cooper, Andrew Scott - The Oil Kings_ How the U (2011, Simon & Schuster) - libgen.li.pdf'
        )
        self.assertEqual(author, 'Cooper, Andrew Scott')
        self.assertIn('Oil Kings', title)
        self.assertNotIn('libgen', title.lower())

    def test_libgen_format_with_series_prefix_feuerbach(self):
        """Feuerbach case — leading series parenthetical must not bleed into author,
        and publisher metadata after the dash must not bleed into author either."""
        title, author = pattern_db._parse_metadata_from_filename(
            '(Great Books in Philosophy) Ludwig Feuerbach - The Essence of Christianity (Great Books in Philosophy)-Prometheus Books (1989).pdf'
        )
        self.assertEqual(author, 'Ludwig Feuerbach')
        self.assertIn('Essence of Christianity', title)
        self.assertNotIn('Prometheus', title)
        self.assertNotIn('Great Books in Philosophy', author)

    def test_libgen_format_year_only_no_publisher(self):
        title, author = pattern_db._parse_metadata_from_filename(
            'John Glubb - The Fate of Empires and Search for Survival (1976) - libgen.li.pdf'
        )
        self.assertEqual(author, 'John Glubb')
        self.assertEqual(title, 'The Fate of Empires and Search for Survival')

    def test_libgen_format_publisher_dash_year(self):
        """Publisher-Year-only libgen variant: 'Author - Title-Publisher (Year).pdf'."""
        title, author = pattern_db._parse_metadata_from_filename(
            'Helen Boak - Women in the Weimar Republic-Manchester University Press (2015).pdf'
        )
        self.assertEqual(author, 'Helen Boak')
        self.assertIn('Women in the Weimar Republic', title)

    def test_no_parens_single_dash_title_author_oil_kings(self):
        """EB-351 (heuristic): pipeline-output file named 'Title - Author' is correctly
        detected by the name-detection heuristic.

        'The Oil Kings' starts with a leading article ('The'), which makes it title-like.
        'Andrew Scott Cooper' has no article and no stopwords, making it name-like.
        The heuristic assigns the name-like side as author and the title-like side as title.
        """
        title, author = pattern_db._parse_metadata_from_filename(
            'The Oil Kings - Andrew Scott Cooper.pdf'
        )
        # Heuristic: RHS ('Andrew Scott Cooper') scores higher as a name than
        # LHS ('The Oil Kings', starts with article 'The').
        self.assertEqual(title, 'The Oil Kings')
        self.assertEqual(author, 'Andrew Scott Cooper')

    def test_no_parens_lastname_comma_firstname(self):
        """EB-351 (heuristic): 'Lastname, Firstname - Title' form is detected correctly.

        A 'Lastname, Firstname' LHS pattern scores very high on the name heuristic
        (comma-separated name pattern) and is assigned as author.
        """
        title, author = pattern_db._parse_metadata_from_filename(
            'Cooper, Andrew Scott - The Oil Kings.pdf'
        )
        self.assertEqual(author, 'Cooper, Andrew Scott')
        self.assertEqual(title, 'The Oil Kings')

    def test_no_parens_ambiguous_defaults_author_title(self):
        """EB-351 (heuristic): when both sides look equally name-like (tie), default
        to Author-Title order (libgen majority convention).

        'Jane Smith - John Doe' — both sides are plain two-token capitalized names with
        no stopwords and no leading article. The heuristic scores them equally, so the
        tie-break keeps LHS as author (libgen default).
        """
        title, author = pattern_db._parse_metadata_from_filename(
            'Jane Smith - John Doe.pdf'
        )
        # Tie-break: LHS treated as author (libgen majority default)
        self.assertEqual(author, 'Jane Smith')
        self.assertEqual(title, 'John Doe')

    def test_strips_annas_archive_curly_apostrophe(self):
        """EB-351 (Change 2): 'Anna’s Archive' suffix with a curly apostrophe must
        be stripped just like the straight-apostrophe variant.

        The regex uses a character class ['\\u2019]? to handle both forms.
        """
        title, author = pattern_db._parse_metadata_from_filename(
            'Aleister Crowley - Book Of The Law -- Anna’s Archive.pdf'
        )
        # The Anna's Archive suffix must be stripped before parsing
        self.assertEqual(title, 'Book Of The Law')
        self.assertEqual(author, 'Aleister Crowley')

    def test_eb351_crowley_author_title_no_parens(self):
        """EB-351 regression: libgen file without trailing parenthetical.

        'Aleister Crowley - Book Of The Law.pdf' was misread as
        title='Aleister Crowley', author='Book Of The Law' because the old
        fallback used rsplit(' - ', 1) in Title-Author order.

        With the heuristic: LHS 'Aleister Crowley' scores high (no article, 2 tokens,
        no stopwords); RHS 'Book Of The Law' scores low ('of', 'the' stopwords, 4
        tokens > 3). LHS wins => author='Aleister Crowley', title='Book Of The Law'.
        """
        title, author = pattern_db._parse_metadata_from_filename(
            'Aleister Crowley - Book Of The Law.pdf'
        )
        self.assertEqual(title, 'Book Of The Law')
        self.assertEqual(author, 'Aleister Crowley')

    def test_no_separator(self):
        title, author = pattern_db._parse_metadata_from_filename('SimpleName.pdf')
        self.assertEqual(title, 'SimpleName')
        self.assertIsNone(author)

    def test_strips_visual_qa_suffix(self):
        # EB-351: after suffix strip the no-parens form is 'Some Author - My Book'.
        # Heuristic: both sides are Title-cased 2-token phrases with no articles or
        # stopwords — tie, so LHS wins (libgen default) => author="Some Author".
        title, author = pattern_db._parse_metadata_from_filename(
            'Some Author - My Book_visual_qa_report.pdf'
        )
        self.assertEqual(author, 'Some Author')
        self.assertEqual(title, 'My Book')

    def test_year_in_leading_parenthetical_is_not_series(self):
        """A leading (YYYY) prefix is a year, not a series tag — don't strip it as series.

        EB-351: the year-paren prefix stays attached to the LHS string and is NOT
        stripped as a series tag.  The heuristic will score both sides; regardless of
        outcome, 'Some Book' (RHS) must remain the title.
        """
        title, author = pattern_db._parse_metadata_from_filename(
            '(2011) Some Author - Some Book.pdf'
        )
        # Title must still be 'Some Book' and must not contain the year.
        self.assertIsNotNone(author)
        self.assertEqual(title, 'Some Book')
        self.assertNotIn('2011', title)


class TestPdfInternalSuspiciousSCRUM323(unittest.TestCase):
    """SCRUM-323 Bug 2: detect when pdf_internal metadata is junk and should be rejected
    in favor of filename_parser.

    Trip conditions:
      1. PDF producer or creator matches a known PDF-tool fingerprint (Pdf995, etc.)
      2. PDF title contains the filename-derived author (suggests filename was injected
         as the title field by the PDF authoring tool).
    """

    def test_pdf995_creator_is_suspicious(self):
        """Feuerbach's actual fingerprint: creator='Pdf995'."""
        meta = {
            'extra_json': json.dumps({'creator': 'Pdf995', 'producer': 'GPL Ghostscript 8.15'})
        }
        self.assertTrue(pattern_db._is_pdf_internal_suspicious(meta, 'Ludwig Feuerbach'))

    def test_pdfcreator_producer_is_suspicious(self):
        meta = {'extra_json': json.dumps({'producer': 'PDFCreator 2.5'})}
        self.assertTrue(pattern_db._is_pdf_internal_suspicious(meta, 'Some Author'))

    def test_acrobat_pdfwriter_producer_is_suspicious(self):
        """EB-351: Acrobat PDFWriter injects the filename as the PDF title field.
        Adding it to _KNOWN_BAD_PDF_TOOLS ensures the gate rejects its metadata
        and falls back to filename_parser instead of accepting garbage like 'joel'.
        Note: 'Acrobat Distiller' is a different, legitimate tool and must NOT trip."""
        meta = {'extra_json': json.dumps({'producer': 'Acrobat PDFWriter 5.0'})}
        self.assertTrue(pattern_db._is_pdf_internal_suspicious(meta, 'Aleister Crowley'))

    def test_calibre_is_not_suspicious(self):
        """Calibre re-saves PDFs but preserves real metadata — must NOT trip the gate.
        Oil Kings is the canonical regression anchor here."""
        meta = {
            'title': 'The Oil Kings',
            'authors': 'Cooper, Andrew Scott',
            'extra_json': json.dumps({'creator': 'calibre 1.22.0', 'producer': 'calibre 1.22.0 [http://calibre-ebook.com]'}),
        }
        self.assertFalse(pattern_db._is_pdf_internal_suspicious(meta, 'Cooper, Andrew Scott'))

    def test_adobe_indesign_is_not_suspicious(self):
        """InDesign-produced PDFs from real publishers (Helen Boak / Manchester UP) must NOT trip."""
        meta = {
            'title': 'Women in the Weimar Republic',
            'extra_json': json.dumps({'creator': 'Adobe InDesign CS6 (Macintosh)', 'producer': 'Adobe PDF Library 10.0.1'}),
        }
        self.assertFalse(pattern_db._is_pdf_internal_suspicious(meta, 'Helen Boak'))

    def test_acrobat_distiller_is_not_suspicious(self):
        """Mackinder uses Acrobat Distiller (legitimate prepress tool) — must NOT trip."""
        meta = {'extra_json': json.dumps({'producer': 'Acrobat Distiller 5.0.5 for Macintosh'})}
        self.assertFalse(pattern_db._is_pdf_internal_suspicious(meta, 'Halford John Mackinder'))

    def test_filename_author_appears_in_pdf_title_is_suspicious(self):
        """If the PDF title contains the filename-derived author verbatim, the PDF metadata
        is almost certainly the filename injected as title (Pdf995 pattern)."""
        meta = {
            'title': '(Great Books in Philosophy) Ludwig Feuerbach',
            'extra_json': json.dumps({'producer': 'Some Innocuous Producer'}),
        }
        self.assertTrue(pattern_db._is_pdf_internal_suspicious(meta, 'Ludwig Feuerbach'))

    def test_clean_metadata_is_not_suspicious(self):
        meta = {
            'title': 'Real Book Title',
            'authors': 'Real Author',
            'extra_json': json.dumps({'producer': 'Real Publisher Press'}),
        }
        self.assertFalse(pattern_db._is_pdf_internal_suspicious(meta, 'Real Author'))

    def test_missing_extra_json_handles_gracefully(self):
        """If extra_json is missing or unparseable, the gate must not throw."""
        self.assertFalse(pattern_db._is_pdf_internal_suspicious({'title': 'X'}, 'Y'))
        self.assertFalse(pattern_db._is_pdf_internal_suspicious({'extra_json': 'not-json'}, 'Y'))

    def test_no_filename_author_no_tool_fingerprint(self):
        """When filename author is None and no tool fingerprint, gate is False."""
        meta = {'title': 'X', 'extra_json': json.dumps({'producer': 'Some Press'})}
        self.assertFalse(pattern_db._is_pdf_internal_suspicious(meta, None))


class TestExtractMetadataPdf995EndToEnd(unittest.TestCase):
    """SCRUM-323 end-to-end: a Pdf995-fingerprinted PDF with the Feuerbach-style filename
    must produce the filename-parsed title/author/year, not the PDF's internal junk."""

    def setUp(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, 'test.db')
        self.output_file = os.path.join(self.tmp_dir, 'meta.json')
        self.script = str(Path(__file__).resolve().parent / 'pattern_db.py')

        # Reproduce Feuerbach's actual PDF metadata: empty title, literal 'None' author,
        # creator='Pdf995', producer='GPL Ghostscript 8.15', creationDate in 2006.
        self.pdf_path = os.path.join(
            self.tmp_dir,
            '(Great Books in Philosophy) Ludwig Feuerbach - The Essence of Christianity (Great Books in Philosophy)-Prometheus Books (1989).pdf',
        )
        doc = fitz.open()
        doc.new_page()
        doc.set_metadata({
            'title': '',
            'author': 'None',
            'creator': 'Pdf995',
            'producer': 'GPL Ghostscript 8.15',
            'creationDate': "D:20060420073213",
        })
        doc.save(self.pdf_path)
        doc.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run_cli(self, args):
        cmd = [sys.executable, self.script, '--db-path', self.db_path] + args
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout, result.stderr

    def test_feuerbach_extract_uses_filename_metadata(self):
        rc, stdout, stderr = self._run_cli([
            'extract-metadata', '--file', self.pdf_path,
            '--output-file', self.output_file,
        ])
        self.assertEqual(rc, 0, f'stderr: {stderr}')
        with open(self.output_file) as f:
            data = json.load(f)

        # Title and author must come from the filename, not the empty/junk PDF fields.
        self.assertIn('Essence of Christianity', data.get('title') or '')
        self.assertNotIn('Prometheus', data.get('title') or '')
        self.assertEqual(data.get('authors'), 'Ludwig Feuerbach')

        # Year must be the publication year (1989) from the filename, NOT the PDF
        # creationDate year (2006).
        self.assertEqual(data.get('year'), '1989')


class TestExtractMetadataPlaceholderEndToEnd(unittest.TestCase):
    """EB-376: a PDF whose metadata is the template's someTitle / someAuthor is
    named from its file name by `extract-metadata`."""

    def setUp(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, 'test.db')
        self.output_file = os.path.join(self.tmp_dir, 'meta.json')
        self.script = str(Path(__file__).resolve().parent / 'pattern_db.py')
        self.pdf_path = os.path.join(self.tmp_dir, 'Jane Roe - A Made-Up Book.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.set_metadata({'title': 'someTitle', 'author': 'someAuthor'})
        doc.save(self.pdf_path)
        doc.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_placeholder_metadata_gives_way_to_file_name(self):
        cmd = [sys.executable, self.script, '--db-path', self.db_path,
               'extract-metadata', '--file', self.pdf_path,
               '--output-file', self.output_file]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, f'stderr: {result.stderr}')
        with open(self.output_file, encoding='utf-8') as f:
            data = json.load(f)
        self.assertEqual(data.get('title'), 'A Made-Up Book')
        self.assertEqual(data.get('authors'), 'Jane Roe')


class TestExtractMetadataWordTemplateEndToEnd(unittest.TestCase):
    """EB-438: a PDF whose metadata is Word's 'Microsoft Word - Document1' and the
    account 'Administrator' is named from its file name by `extract-metadata`."""

    def setUp(self):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, 'test.db')
        self.output_file = os.path.join(self.tmp_dir, 'meta.json')
        self.script = str(Path(__file__).resolve().parent / 'pattern_db.py')
        self.pdf_path = os.path.join(self.tmp_dir, 'Jane Roe - A Made-Up Book.pdf')
        doc = fitz.open()
        doc.new_page()
        doc.set_metadata({'title': 'Microsoft Word - Document1', 'author': 'Administrator'})
        doc.save(self.pdf_path)
        doc.close()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_word_template_metadata_gives_way_to_file_name(self):
        cmd = [sys.executable, self.script, '--db-path', self.db_path,
               'extract-metadata', '--file', self.pdf_path,
               '--output-file', self.output_file]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, f'stderr: {result.stderr}')
        with open(self.output_file, encoding='utf-8') as f:
            data = json.load(f)
        self.assertEqual(data.get('title'), 'A Made-Up Book')
        self.assertEqual(data.get('authors'), 'Jane Roe')


class TestTitleAuthorFileNameEB460(unittest.TestCase):
    """EB-460: a "Title - Author" file name is read in that order when the PDF's own title and author confirm it."""

    def _swapped(self, title, author, own_title, own_author):
        return pattern_db._own_details_swap_the_filename(title, author, {'title': own_title, 'authors': own_author})

    def test_own_details_the_other_way_round(self):
        for own_author in ('Doe, Jane Mary, 1896-1987', 'Jane Mary Doe', 'JANE M. DOE'):
            with self.subTest(own_author=own_author):
                self.assertTrue(self._swapped('Jane Mary Doe', 'River People', 'River people', own_author))

    def test_a_subtitle_or_an_accent_makes_no_difference(self):
        self.assertTrue(self._swapped('Jose Nunez', 'River People', 'River people: a history', 'Jos\u00e9 N\u00fa\u00f1ez'))

    def test_the_usual_order_stays(self):
        self.assertFalse(self._swapped('River People', 'Jane Mary Doe', 'River People', 'Doe, Jane Mary'))

    def test_a_book_named_after_its_author_stays(self):
        self.assertFalse(self._swapped('The Letters of Plato', 'Plato', 'The Letters of Plato', 'Plato'))

    def test_both_details_are_needed(self):
        self.assertFalse(self._swapped('Jane Mary Doe', 'River People', 'River people', None))
        self.assertFalse(self._swapped('Jane Mary Doe', 'River People', None, 'Jane Mary Doe'))
        self.assertFalse(self._swapped('Jane Mary Doe', 'River People', 'River people', 'A Library'))
        self.assertFalse(self._swapped('River People', None, 'River People', 'Jane Mary Doe'))

    def test_a_long_title_that_holds_the_authors_name_is_no_author(self):
        self.assertFalse(self._swapped('How To Write Series] A Book For Children by Jane Doe', 'How To Write Series',
                                       'How To Write', 'Jane Doe'))

    def _extract(self, name, **details):
        try:
            import fitz
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        with tempfile.TemporaryDirectory() as folder:
            # Convert-ToKindle asks for the file in processing/, which a fresh checkout does not have: without it every
            # book fell back to its file name
            pdf, out = os.path.join(folder, name), os.path.join(folder, 'processing', 'meta.json')
            doc = fitz.open()
            doc.new_page()
            doc.set_metadata(details)
            doc.save(pdf)
            doc.close()
            script = str(Path(__file__).resolve().parent / 'pattern_db.py')
            result = subprocess.run([sys.executable, script, '--db-path', os.path.join(folder, 'test.db'),
                                     'extract-metadata', '--file', pdf, '--output-file', out],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, f'stderr: {result.stderr}')
            with open(out, encoding='utf-8') as f:
                return json.load(f)

    def test_correct_details_are_kept(self):
        """They were dropped as junk: the misread author, 'River People', stands in the PDF's title."""
        data = self._extract('River People - Jane Mary Doe (1950).pdf', title='River people', author='Doe, Jane Mary, 1896-')
        self.assertEqual((data['title'], data['authors']), ('River people', 'Doe, Jane Mary, 1896-'))
        self.assertEqual(data['source_type'], 'pdf_internal')

    def test_the_file_names_year_stays(self):
        """The PDF only knows when it was made, here the date of a scan."""
        details = {'title': 'River people', 'author': 'Doe, Jane Mary, 1896-', 'creationDate': 'D:20200420073213'}
        self.assertEqual(self._extract('River People - Jane Mary Doe (1950).pdf', **details)['year'], '1950')
        self.assertEqual(self._extract('River People - Jane Mary Doe.pdf', **details)['year'], '2020')

    def test_a_tool_that_writes_junk_still_gives_way_in_the_right_order(self):
        data = self._extract('River People - Jane Mary Doe (1950).pdf', title='River people', author='Jane Mary Doe',
                             creator='Pdf995')
        self.assertEqual((data['title'], data['authors'], data['year']), ('River People', 'Jane Mary Doe', '1950'))

    def test_a_file_name_written_into_the_title_is_still_junk(self):
        data = self._extract('Jane Mary Doe - River People (1950).pdf', title='Jane Mary Doe - River People',
                             author='Some Scanner')
        self.assertEqual((data['title'], data['authors']), ('River People', 'Jane Mary Doe'))


if __name__ == '__main__':
    unittest.main()
