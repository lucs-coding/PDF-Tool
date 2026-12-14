import io
import json
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import HTTPServer
import pymupdf as fitz
import app
import textexport


def contract(pages=4, scan_last=False):
    doc = fitz.open()
    for n in range(1, pages+1):
        page = doc.new_page()
        page.insert_text((60, 40), 'Hausverwaltung Muster GmbH · Mietvertrag', fontsize=9)
        page.insert_textbox(fitz.Rect(60, 90, 520, 120), f'§ {n} Abschnitt {n}', fontsize=12)
        page.insert_textbox(fitz.Rect(60, 130, 520, 230), f'Der Vermieter vermietet die Wohnung Nr. {n} in der Musterstraße 5. Die Wohnfläche beträgt ca. 78 m². Mieter ist Alice Example.', fontsize=11)
        page.insert_textbox(fitz.Rect(60, 240, 520, 280), '(1) Die Grundmiete beträgt 850,00 EUR.', fontsize=11)
        page.insert_text((280, 800), f'Seite {n} von {pages}', fontsize=9)
    if scan_last:
        png = doc[0].get_pixmap(dpi=200).tobytes('png')
        scan = doc.new_page()
        scan.insert_image(scan.rect, stream=png)
    data = doc.tobytes()
    doc.close()
    return data


class TextExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(('127.0.0.1', 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        if app.DOCUMENT:
            app.DOCUMENT.close()
            app.DOCUMENT = None

    def post(self, path, body, raw=False, headers=None):
        data = body if raw else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, headers={'X-Token': app.TOKEN, **(headers or {})})
        with urllib.request.urlopen(req) as response:
            return response.read()

    def test_markdown_is_compact_and_clean(self):
        source = contract()
        self.post('/load', source, True)
        result = json.loads(self.post('/text', {'name': 'Mietvertrag.pdf', 'format': 'md'}))
        text = result['text']
        self.assertTrue(text.startswith('# Mietvertrag\n'))
        self.assertIn('## § 1 Abschnitt 1', text)
        self.assertIn('[Seite 4]', text)
        self.assertIn('78 m²', text)
        self.assertNotIn('Hausverwaltung', text)
        self.assertNotIn('von 4', text)
        self.assertEqual(result['ocr_pages'], [])
        self.assertLess(len(text.encode()), len(source) / 5)

    def test_plain_text_without_markers(self):
        self.post('/load', contract(), True)
        text = json.loads(self.post('/text', {'format': 'txt', 'page_markers': False}))['text']
        self.assertNotIn('#', text)
        self.assertNotIn('[Seite', text)
        self.assertIn('§ 2 Abschnitt 2', text)

    def test_marks_and_edits_are_respected(self):
        self.post('/load', contract(), True)
        hits = json.loads(self.post('/search', {'term': 'Alice Example'}))
        edits = {'1': [{'rect': hits['1'][0], 'text': 'Bob Ersatz', 'font_size': 11}]}
        marks = {k: v for k, v in hits.items() if k != '1'}
        text = json.loads(self.post('/text', {'marks': marks, 'edits': edits}))['text']
        self.assertNotIn('Alice', text)
        self.assertIn('[geschwärzt]', text)
        self.assertIn('Bob Ersatz', text)

    def test_partial_mark_hides_whole_word(self):
        self.post('/load', contract(1), True)
        hit = json.loads(self.post('/search', {'term': 'Example'}))['0'][0]
        # Cover only the last few letters of "Example".
        partial = [hit[2] - (hit[2]-hit[0])*.2, hit[1], hit[2], hit[3]]
        text = json.loads(self.post('/text', {'marks': {'0': [partial]}}))['text']
        self.assertNotIn('Example', text)
        self.assertIn('Alice [geschwärzt]', text)
        self.assertIn('Die Grundmiete', text)

    def test_marks_apply_to_replacement_text(self):
        self.post('/load', contract(1), True)
        rect = json.loads(self.post('/search', {'term': 'Alice Example'}))['0'][0]
        edits = {'0': [{'rect': rect, 'text': 'Bob', 'font_size': 8}]}
        text = json.loads(self.post('/text', {'marks': {'0': [rect]}, 'edits': edits}))['text']
        self.assertNotIn('Bob', text)
        self.assertNotIn('Alice', text)
        self.assertIn('[geschwärzt]', text)

    def test_scanned_page_uses_ocr(self):
        self.post('/load', contract(1, scan_last=True), True)
        result = json.loads(self.post('/text', {'dpi': 200}))
        self.assertEqual(result['ocr_pages'], [2])
        self.assertIn('OCR', result['text'])
        self.assertGreaterEqual(result['text'].count('Musterstra'), 2)

    def test_stateless_file_and_zip(self):
        options = urllib.parse.quote(json.dumps({'name': 'Müller Vertrag.pdf', 'format': 'txt'}))
        result = json.loads(self.post('/text/file', contract(), True, {'X-Options': options}))
        self.assertTrue(result['text'].startswith('Müller Vertrag\n'))
        data = self.post('/text/zip', {'files': [{'name': 'a.txt', 'text': result['text']}, {'name': 'a.txt', 'text': 'x'}, {'name': '../böse.exe', 'text': 'y'}]})
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.namelist(), ['a.txt', 'a-2.txt', 'böse.exe.md'])

    def test_groups_per_tenant(self):
        options = urllib.parse.quote(json.dumps({'name': 'MV.pdf'}))
        mv = json.loads(self.post('/text/file', contract(2), True, {'X-Options': options}))
        docs = [dict(mv, name='MV.pdf'), {'name': 'Nachtrag 1.pdf', 'error': 'PDF ist passwortgeschützt'}]
        data = self.post('/text/zip', {'format': 'md', 'groups': [{'name': 'Müller', 'documents': docs}, {'name': 'Schmidt', 'documents': [dict(mv, name='MV.pdf')]}]})
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.namelist(), ['Müller.md', 'Schmidt.md', '_Übersicht.md'])
            mueller = z.read('Müller.md').decode()
            overview = z.read('_Übersicht.md').decode()
        self.assertTrue(mueller.startswith('# Mieter / Gruppe: Müller'))
        self.assertIn('MV.pdf → Nachtrag 1.pdf', mueller)
        self.assertIn('## Dokument 1 von 2: MV.pdf', mueller)
        self.assertIn('### § 1 Abschnitt 1', mueller)
        self.assertIn('ACHTUNG: Nicht gelesen', mueller)
        self.assertLess(mueller.index('Dokument 1 von 2'), mueller.index('Dokument 2 von 2'))
        self.assertIn('- Nachtrag 1.pdf: FEHLER', overview)
        self.assertIn('2 Mieter / Gruppen · 3 Dokumente', overview)

    def test_invalid_format(self):
        self.post('/load', contract(1), True)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post('/text', {'format': 'docx'})
        self.assertEqual(error.exception.code, 400)

    def test_render_rules(self):
        pages = [[['Kopf'], ['Ein Satz mit Tren-', 'nung und', 'Umbruch'], ['850'], ['- 1 -']] for _ in range(3)]
        text = textexport.render(pages, 'txt', 'T', False)
        self.assertEqual(text.count('Ein Satz mit Trennung und Umbruch'), 3)
        self.assertNotIn('Kopf', text)
        self.assertNotIn('- 1 -', text)
        self.assertEqual(text.count('\n850\n'), 3)
        self.assertEqual(textexport.clean('Unterschrift ________ und ......'), 'Unterschrift ___ und …')
        self.assertEqual(textexport.compact_ranges([1, 2, 3, 5]), '1–3, 5')


if __name__ == '__main__':
    unittest.main()
