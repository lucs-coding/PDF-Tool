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

    def text(self, **body):
        return json.loads(self.post('/text', body))

    def test_header_markers_and_cleanup(self):
        source = contract()
        self.post('/load', source, True)
        result = self.text(name='Mietvertrag.pdf', code='NT2')
        self.assertEqual(len(result['files']), 1)
        self.assertEqual(result['files'][0]['name'], 'Mietvertrag.md')
        text = result['files'][0]['text']
        lines = text.split('\n')
        self.assertEqual(lines[0], '# Mietvertrag')
        self.assertRegex(lines[1], r'^Quelle: Mietvertrag\.pdf · Seiten: 4 · Export: \d\d\.\d\d\.\d{4} · OCR-Seiten: 0$')
        self.assertIn('--- NT2 Seite 4 ---', text)
        self.assertIn('78 m²', text)
        self.assertIn('§ 1 Abschnitt 1', text)
        self.assertNotIn('Hausverwaltung', text)
        self.assertNotIn('von 4', text)
        self.assertNotIn('\r', text)
        self.assertLess(len(text.encode()), len(source) / 5)

    def test_json_export(self):
        self.post('/load', contract(4, scan_last=False), True)
        marks = json.loads(self.post('/search', {'term': 'Alice'}))
        files = self.text(name='Mietvertrag.pdf', code='MV', format='json', marks=marks, reviewed_pages=list(range(4)))['files']
        self.assertEqual([f['name'] for f in files], ['Mietvertrag.json'])
        data = json.loads(files[0]['text'])
        self.assertEqual((data['format'], data['version'], data['titel']), ('pdf-werkzeug/text', 1, 'Mietvertrag'))
        self.assertEqual((data['quelle'], data['seiten_gesamt'], data['ocr_seiten_gesamt']), (['Mietvertrag.pdf'], 4, 0))
        doc = data['dokumente'][0]
        self.assertEqual((doc['kuerzel'], doc['seitenzahl'], doc['fehler'], doc['seiten_ohne_text']), ('MV', 4, None, []))
        page = doc['seiten'][2]
        self.assertEqual((page['seite'], page['marke'], page['ocr']), (3, 'MV Seite 3', False))
        self.assertEqual(page['absaetze'][0], '§ 3 Abschnitt 3')
        self.assertIn('(1) Die Grundmiete beträgt 850,00 EUR.', page['absaetze'])
        text = files[0]['text']
        self.assertNotIn('Alice', text)
        self.assertIn('[geschwärzt]', text)
        self.assertNotIn('Hausverwaltung', text)
        both = self.text(name='Mietvertrag.pdf', format='both', marks=marks, reviewed_pages=list(range(4)))['files']
        self.assertEqual([f['name'] for f in both], ['Mietvertrag.md', 'Mietvertrag.json'])
        with self.assertRaises(urllib.error.HTTPError):
            self.text(name='x.pdf', format='xml')

    def test_json_tenant_zip(self):
        data = json.loads(self.post('/text/file', contract(2), True, {'X-Options': urllib.parse.quote(json.dumps({'dpi': 200}))}))
        zipped = self.post('/text/zip', {'format': 'json', 'groups': [{'name': 'Müller', 'documents': [
            dict(data, name='MV.pdf', code='MV'), dict(data, name='Nachtrag 1.pdf', code='NT1'), {'name': 'Anlage.pdf', 'error': 'PDF ist passwortgeschützt'}]}]})
        with zipfile.ZipFile(io.BytesIO(zipped)) as z:
            self.assertEqual(z.namelist(), ['Müller.json', '_Übersicht.md'])
            mueller = json.loads(z.read('Müller.json'))
        self.assertEqual(mueller['titel'], 'Mieter: Müller')
        self.assertEqual([d['kuerzel'] for d in mueller['dokumente'][:2]], ['MV', 'NT1'])
        self.assertEqual(mueller['dokumente'][1]['seiten'][1]['marke'], 'NT1 Seite 2')
        self.assertEqual(mueller['dokumente'][2]['fehler'], 'PDF ist passwortgeschützt')
        both = self.post('/text/zip', {'format': 'both', 'groups': [{'name': 'Müller', 'documents': [dict(data, name='MV.pdf')]}]})
        with zipfile.ZipFile(io.BytesIO(both)) as z:
            self.assertEqual(z.namelist(), ['Müller.md', 'Müller.json', '_Übersicht.md'])

    def test_title_field(self):
        self.post('/load', contract(1), True)
        text = self.text(name='x.pdf', title='Mieter Müller – Mietvertrag')['files'][0]['text']
        self.assertTrue(text.startswith('# Mieter Müller – Mietvertrag\nQuelle: x.pdf'))

    def test_review_is_required(self):
        self.post('/load', contract(1), True)
        hits = json.loads(self.post('/search', {'term': 'Alice'}))
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post('/text', {'marks': hits, 'require_review': True, 'reviewed_pages': []})
        self.assertIn('freigeben', json.loads(error.exception.read())['error'])

    def test_marks_and_edits_are_respected(self):
        self.post('/load', contract(), True)
        hits = json.loads(self.post('/search', {'term': 'Alice Example'}))
        edits = {'1': [{'rect': hits['1'][0], 'text': 'Bob Ersatz', 'font_size': 11}]}
        marks = {k: v for k, v in hits.items() if k != '1'}
        text = self.text(marks=marks, edits=edits)['files'][0]['text']
        self.assertNotIn('Alice', text)
        self.assertIn('[geschwärzt]', text)
        self.assertIn('Bob Ersatz', text)

    def test_partial_mark_hides_whole_word(self):
        self.post('/load', contract(1), True)
        hit = json.loads(self.post('/search', {'term': 'Example'}))['0'][0]
        partial = [hit[2] - (hit[2]-hit[0])*.2, hit[1], hit[2], hit[3]]
        text = self.text(marks={'0': [partial]})['files'][0]['text']
        self.assertNotIn('Example', text)
        self.assertIn('Alice [geschwärzt]', text)

    def test_marks_apply_to_replacement_text(self):
        self.post('/load', contract(1), True)
        rect = json.loads(self.post('/search', {'term': 'Alice Example'}))['0'][0]
        edits = {'0': [{'rect': rect, 'text': 'Bob', 'font_size': 8}]}
        text = self.text(marks={'0': [rect]}, edits=edits)['files'][0]['text']
        self.assertNotIn('Bob', text)
        self.assertIn('[geschwärzt]', text)

    def test_scanned_page_uses_ocr(self):
        self.post('/load', contract(1, scan_last=True), True)
        result = self.text(dpi=200)
        self.assertEqual(result['ocr_pages'], [2])
        text = result['files'][0]['text']
        self.assertIn('OCR-Seiten: 1', text)
        self.assertGreaterEqual(text.count('Musterstra'), 2)

    def test_page_plan_order_is_used(self):
        self.post('/load', contract(3), True)
        plan = [{'page': 2, 'rotation': 0}, {'page': 0, 'rotation': 0}]
        self.post('/pages', {'plan': plan, 'marks': {}, 'edits': {}})
        text = self.text()['files'][0]['text']
        self.assertLess(text.index('--- MV Seite 1 ---'), text.index('§ 3 Abschnitt 3'))
        self.assertLess(text.index('§ 3 Abschnitt 3'), text.index('--- MV Seite 2 ---'))
        self.assertLess(text.index('--- MV Seite 2 ---'), text.index('§ 1 Abschnitt 1'))
        self.assertNotIn('Seite 3 ---', text)

    def test_stateless_file_build_and_tenant_zip(self):
        data = json.loads(self.post('/text/file', contract(2), True, {'X-Options': urllib.parse.quote(json.dumps({'dpi': 200}))}))
        self.assertEqual(len(data['pages']), 2)
        files = json.loads(self.post('/text/build', {'title': 'Akte', 'stem': 'Akte', 'documents': [
            dict(data, name='Vertrag.pdf', title='Mietvertrag', code='MV'), dict(data, name='N1.pdf', title='Nachtrag 1', code='NT1')]}))['files']
        self.assertEqual([f['name'] for f in files], ['Akte.md'])
        text = files[0]['text']
        self.assertIn('## Mietvertrag', text)
        self.assertIn('--- NT1 Seite 2 ---', text)
        zipped = self.post('/text/zip', {'groups': [{'name': 'Müller', 'documents': [dict(data, name='MV.pdf'), {'name': 'Nachtrag 1.pdf', 'error': 'PDF ist passwortgeschützt'}]}]})
        with zipfile.ZipFile(io.BytesIO(zipped)) as z:
            self.assertEqual(z.namelist(), ['Müller.md', '_Übersicht.md'])
            mueller = z.read('Müller.md').decode()
            overview = z.read('_Übersicht.md').decode()
        self.assertTrue(mueller.startswith('# Mieter: Müller'))
        self.assertIn('--- MV Seite 1 ---', mueller)
        self.assertIn('[FEHLER: Datei konnte nicht gelesen werden', mueller)
        self.assertIn('- Nachtrag 1.pdf: FEHLER', overview)

    def test_invalid_code(self):
        self.post('/load', contract(1), True)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post('/text', {'code': 'x' * 30})
        self.assertEqual(error.exception.code, 400)

    def test_placeholder_for_already_removed_content(self):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((60, 100), 'Miete' + ' ' * 30 + 'EUR monatlich', fontsize=12)
            mark = [100/page.rect.width, 88/page.rect.height, 150/page.rect.width, 104/page.rect.height]
            blocks = textexport.page_blocks(page, page.get_text('words'), [mark])
        self.assertEqual([l for b in blocks for l in b['lines']], ['Miete [geschwärzt] EUR monatlich'])

    def test_dehyphenation_and_reflow(self):
        blocks = [{'box': (.1, .2, .9, .3), 'lines': ['Ein Satz mit Instand-', 'haltung und', 'Umbruch']}, {'box': (.1, .3, .9, .4), 'lines': ['(1) Liste']}]
        self.assertEqual(textexport.paragraphs(blocks), ['Ein Satz mit Instandhaltung und Umbruch', '(1) Liste'])
        self.assertEqual(textexport.clean('Unterschrift ________ und ......'), 'Unterschrift ___ und …')
        self.assertEqual(textexport.compact_ranges([1, 2, 3, 5]), '1–3, 5')


if __name__ == '__main__':
    unittest.main()
