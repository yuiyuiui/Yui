"""Read-only source transport failures are explicit, not source-verification passes."""
import http.client
import io
import harness_support
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import Mock, patch
import source_access as access
import shutil


def pdf_bytes(sentence):
    """One valid page with ASCII text; no PDF-generation dependency is needed."""
    stream=('BT /F1 12 Tf 20 150 Td ('+sentence+') Tj ET').encode('ascii')
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 900 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    result=b'%PDF-1.4\n';offsets=[]
    for number,value in enumerate(objects,1):
        offsets.append(len(result));result+=str(number).encode()+b' 0 obj\n'+value+b'\nendobj\n'
    start=len(result);result+=b'xref\n0 6\n0000000000 65535 f \n'
    result+=b''.join(('%010d 00000 n \n'%offset).encode() for offset in offsets)
    return result+b'trailer << /Size 6 /Root 1 0 R >>\nstartxref\n'+str(start).encode()+b'\n%%EOF\n'


class SourceAccessTests(unittest.TestCase):
    def test_hostname_fake_ip_is_usable_without_allowing_a_private_literal(self):
        fake=[(access.socket.AF_INET,access.socket.SOCK_STREAM,0,'',('198.18.2.3',443))]
        with patch.object(access.socket,'getaddrinfo',return_value=fake), \
                patch.object(access.socket,'create_connection') as connect:
            self.assertEqual(access.public_url('https://example.org',use_proxy=False),'https://example.org')
            access.public_connection(('example.org',443))
            connect.assert_called_once_with(('198.18.2.3',443),30,None)
            with self.assertRaisesRegex(ValueError,'Private'):
                access.public_url('https://198.18.2.3',use_proxy=False)

    def test_private_addresses_and_embedded_credentials_are_rejected(self):
        for url in ['http://example.org','https://user:pass@example.org','https://example.org:8000']:
            with self.assertRaises(ValueError):access.public_url(url)
        with patch.object(access.socket,'getaddrinfo',return_value=[(0,0,0,'',('127.0.0.1',443))]):
            with self.assertRaisesRegex(ValueError,'Private'):access.public_url('https://example.org')

    def test_http_error_is_recorded_without_claiming_a_readable_source(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            builder.return_value.open.side_effect=urllib.error.HTTPError('https://example.org',403,'Forbidden',{},None)
            result=access.fetch(tmp,'https://example.org')
            self.assertEqual(result['status'],'HTTP_ERROR');self.assertEqual(result['http_status'],403)
            self.assertNotIn('content',result);self.assertTrue(Path(result['record']['path']).is_file())

    def test_mixed_dns_uses_public_addresses_only(self):
        addresses=[(0,0,0,'',('2001::1',443)),(0,0,0,'',('8.8.8.8',443))]
        with patch.object(access.socket,'getaddrinfo',return_value=addresses),patch.object(access.socket,'create_connection') as connect:
            access.public_url('https://example.org')
            access.public_connection(('example.org',443))
            connect.assert_called_once_with(('8.8.8.8',443),30,None)

    def test_human_verification_page_is_not_used_as_primary_text(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            response=builder.return_value.open.return_value.__enter__.return_value
            response.geturl.return_value='https://example.org';response.status=200
            for body,status in [(b'<p>Verify you are human</p>','HUMAN_ACCESS_REQUIRED'),
                                (b'<a href="/httpservice/retry/enablejs">Enable JavaScript</a>','BROWSER_REQUIRED')]:
                response.read.side_effect=io.BytesIO(body).read
                result=access.read(tmp,'https://example.org')
                self.assertEqual(result['status'],status);self.assertNotIn('content',result)

    def test_jstor_and_euclid_challenge_html_is_failed_access(self):
        from controller_common import bind

        # Minimal fragments from the two HTTP 200 challenge pages retained by GRH.
        pages=[('https://www.jstor.org/stable/pdf/1992997.pdf',
                b'<title>Client Challenge</title><span>JavaScript is disabled in your browser.</span>',
                'BROWSER_REQUIRED'),
               ('https://projecteuclid.org/journalArticle/Download',
                b'<iframe marginwidth="0px">Request unsuccessful. Incapsula incident ID: 123-456</iframe>',
                'HUMAN_ACCESS_REQUIRED')]
        for url,raw,status in pages:
            def capture(directory, url, stem):
                document=Path(directory)/(stem+'.browser-document')
                document.write_bytes(raw)
                return {'raw':raw,'document':bind(document),'http_status':200,
                        'status':'READABLE','final_url':url}

            for browser in (False,True):
                with self.subTest(url=url,browser=browser),tempfile.TemporaryDirectory() as tmp, \
                     patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder, \
                     patch('source_browser.capture',side_effect=capture):
                    response=builder.return_value.open.return_value.__enter__.return_value
                    response.geturl.return_value=url;response.status=200
                    response.read.side_effect=io.BytesIO(raw).read
                    result=access.read(tmp,url,browser=browser)
                    self.assertEqual(result['status'],status)
                    self.assertTrue(access.failed_access(result))
                    self.assertNotIn('content',result)
                    self.assertEqual(Path(result['document']['path']).read_bytes(),raw)

    def test_public_url_distinguishes_dns_failure_and_preserves_proxy_fallback(self):
        with patch.object(access.socket,'getaddrinfo',side_effect=access.socket.gaierror('test lookup failed')), \
             patch.object(access.urllib.request,'getproxies',return_value={'https':'http://local-proxy'}), \
             patch.object(access.urllib.request,'proxy_bypass',return_value=False):
            url='https://example.org'
            self.assertEqual(access.public_url(url),url)
            with self.assertRaisesRegex(ValueError,'DNS lookup failed: test lookup failed'):
                access.public_url(url,use_proxy=False,all_addresses=True)

    @unittest.skipUnless(shutil.which('node'),'Node is required for the browser driver control')
    def test_browser_preflight_preserves_the_rejection_and_never_launches(self):
        driver=Path(access.__file__).with_name('source_browser.mjs')
        with tempfile.TemporaryDirectory() as tmp:
            stub=Path(tmp)/'playwright.mjs'
            stub.write_text('export const chromium={launch(){throw Error("unexpected browser launch")}};\n')
            request={'url':'https://127.0.0.1','directory':tmp,'stem':'probe','module':str(stub),
                     'python':sys.executable,'source_access':access.__file__}
            result=subprocess.run([shutil.which('node'),str(driver)],input=json.dumps(request),
                                  capture_output=True,text=True,timeout=10,check=False)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('Private/local source addresses are not allowed',result.stderr)
            self.assertNotIn('unexpected browser launch',result.stderr)

    @unittest.skipUnless(shutil.which('pdftotext') or importlib.util.find_spec('pypdf'),
                         'PDF integration requires pdftotext or pypdf')
    def test_readable_pdf_challenge_phrases_are_scientific_text_in_both_transports(self):
        from controller_common import bind
        for browser in (False,True):
            for phrase in ('unusual traffic','access denied','verify you are human',
                           'complete the captcha','checking your browser'):
                sentence='This paper studies the phrase '+phrase+'.'
                raw=pdf_bytes(sentence);url='https://example.org/paper.pdf'
                def capture(directory,url,stem):
                    document=Path(directory)/(stem+'.browser-document');document.write_bytes(raw)
                    return {'raw':raw,'document':bind(document),'status':'READABLE','final_url':url}
                with self.subTest(browser=browser,phrase=phrase),tempfile.TemporaryDirectory() as tmp,\
                     patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder,\
                     patch('source_browser.capture',side_effect=capture):
                    response=builder.return_value.open.return_value.__enter__.return_value
                    response.read.side_effect=io.BytesIO(raw).read;response.geturl.return_value=url;response.status=200
                    result=access.read(tmp,url,browser=browser)
                    self.assertEqual(result['status'],'READABLE')
                    self.assertEqual(result['document_kind'],'PDF');self.assertIn(sentence,result['content'])
                    self.assertEqual(Path(result['document']['path']).read_bytes(),raw)
                    self.assertEqual(bind(result['text']['path']),result['text'])

    def test_readable_source_reuses_bound_bytes_and_rejects_cache_tampering(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            response=builder.return_value.open.return_value.__enter__.return_value
            response.read.side_effect=io.BytesIO(b'<p>Complete primary text.</p>').read
            response.geturl.return_value='https://example.org';response.status=200
            first=access.read(tmp,'https://example.org',limit=8)
            second=access.read(tmp,'https://example.org',offset=8,limit=8)
            self.assertEqual(first['status'],'READABLE');self.assertEqual(first['record'],second['record'])
            self.assertTrue(first['has_more']);self.assertNotEqual(first['content'],second['content'])
            self.assertEqual(builder.return_value.open.call_count,1)
            Path(first['text']['path']).write_text('tampered')
            with self.assertRaisesRegex(ValueError,'changed'):access.read(tmp,'https://example.org')

    def test_external_source_end_clears_the_cursor_for_exact_and_excess_offsets(self):
        from controller_common import bind, write
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            text=root/'text.txt';text.write_text('abcdef')
            url='https://example.org/source'
            write(root/'access-test.json', {'url':url,'status':'READABLE','text':bind(text)})
            for offset,limit,expected in ((1,5,'bcdef'),(6,5,''),(90,5,'')):
                with self.subTest(offset=offset,limit=limit):
                    result=access.read(root,url,offset=offset,limit=limit)
                    self.assertEqual(result['content'],expected)
                    self.assertFalse(result['has_more'])
                    self.assertIsNone(result['next_offset'])

    def test_search_retains_google_failure_and_other_engine_locators(self):
        with tempfile.TemporaryDirectory() as tmp:
            html=Path(tmp)/'search.html'
            html.write_text('<a href="https://arxiv.org/abs/1234.5678">Paper</a><a href="https:///">Broken</a>')
            def fetch(directory,url):
                return {'status':'BROWSER_REQUIRED' if 'google.com' in url else 'READABLE',
                        'document':{'path':str(html)},'record':{'path':'test-search-record','sha256':'synthetic'}}
            with patch.object(access,'fetch',side_effect=fetch) as getter:
                result=access.search(tmp,'synthetic paper title',engine='all')
            self.assertEqual(result['candidates'],['https://arxiv.org/pdf/1234.5678','https://arxiv.org/abs/1234.5678'])
            self.assertEqual([r['status'] for r in result['attempts']],['READABLE','BROWSER_REQUIRED'])
            self.assertIn('arxiv.org',getter.call_args_list[0].args[1])
            self.assertIn('google.com',getter.call_args_list[1].args[1])

    def test_arxiv_is_default_and_a_versioned_id_retains_its_pdf_locator(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            response=builder.return_value.open.return_value.__enter__.return_value
            response.status=200;response.geturl.return_value='https://arxiv.org/abs/1234.5678v2'
            response.read.side_effect=io.BytesIO(b'<a href="/pdf/1234.5678v2">PDF</a>').read
            result=access.search(tmp,'1234.5678v2')
            self.assertEqual(result['engine'],'arxiv')
            self.assertEqual(result['candidates'],['https://arxiv.org/pdf/1234.5678v2'])
            self.assertEqual(builder.return_value.open.call_args.args[0].full_url,'https://arxiv.org/abs/1234.5678v2')
            self.assertEqual(builder.return_value.open.call_count,1)

    def test_scihub_requires_a_doi_and_google_candidates_are_not_verdicts(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            response=builder.return_value.open.return_value.__enter__.return_value
            response.status=200;response.geturl.return_value='https://sci-hub.box/10.1234/example'
            response.read.side_effect=io.BytesIO(b'<meta name="citation_pdf_url" content="/storage/original.pdf"><p>doi:10.1234/example.</p>').read
            result=access.search(tmp,'https://doi.org/10.1234/example',engine='scihub')
            self.assertEqual(result['candidates'],['https://sci-hub.box/storage/original.pdf'])
            self.assertEqual(result['doi_candidates'],['10.1234/example'])
            self.assertNotIn('verified',result)
            before=builder.return_value.open.call_count
            with self.assertRaisesRegex(ValueError,'actual DOI'):access.search(tmp,'Guessed paper title',engine='scihub')
            self.assertEqual(builder.return_value.open.call_count,before)
        self.assertEqual(access.dois('(10.1234/foo). https://doi.org/10.1234/foo%28bar%29'),
                         ['10.1234/foo','10.1234/foo(bar)'])
        self.assertEqual(access.source_links('https://www.google.com/search?q=paper',
            ['/url?q=https%3A%2F%2Fexample.org%2Fpaper.pdf','https:///']),['https://example.org/paper.pdf'])

    def test_browser_readback_binds_rendered_and_original_bytes_and_caches(self):
        from controller_common import bind
        def capture(directory,url,stem):
            raw=Path(directory)/(stem+'.browser-document');raw.write_bytes(b'<title>Paper</title><object data="/original.pdf"></object>')
            shot=Path(directory)/(stem+'.png');shot.write_bytes(b'synthetic screenshot bytes')
            return {'raw':raw.read_bytes(),'document':bind(raw),'screenshot':bind(shot),'text':'Actual rendered paper page.',
                    'links':['https://example.org/original.pdf'],'status':'READABLE','final_url':url,
                    'normal_verification':True,'browser_runtime':{'test_only':True}}
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch('source_browser.capture',side_effect=capture) as browser:
            first=access.read(tmp,'https://example.org/paper',browser=True)
            self.assertEqual(first['origin'],'controller_browser');self.assertTrue(first['normal_verification'])
            self.assertIn('rendered',first['content'])
            self.assertEqual(first['links'],['https://example.org/original.pdf'])
            second=access.read(tmp,'https://example.org/paper',browser=True)
            self.assertEqual(first['record'],second['record']);browser.assert_called_once()
            Path(first['screenshot']['path']).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):access.read(tmp,'https://example.org/paper',browser=True)

    def test_browser_absence_and_errors_preserve_real_failed_receipts(self):
        for error,status in [(FileNotFoundError('missing runtime'),'BROWSER_UNAVAILABLE'),
                             (ValueError('browser driver error'),'BROWSER_ERROR')]:
            with self.subTest(status=status),tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),\
                 patch('source_browser.capture',side_effect=error):
                result=access.read(tmp,'https://example.org',browser=True)
                self.assertEqual(result['status'],status);self.assertTrue(access.failed_access(result))
                self.assertNotIn('content',result)
                self.assertTrue(Path(result['record']['path']).is_file())

    def test_chinese_challenge_and_google_sorry_are_not_readable_sources(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            response=builder.return_value.open.return_value.__enter__.return_value
            response.status=200;response.geturl.return_value='https://www.google.com/sorry/index'
            response.read.side_effect=io.BytesIO('<p>我们的系统检测到异常流量</p>'.encode()).read
            result=access.read(tmp,'https://www.google.com/search?q=paper')
            self.assertEqual(result['status'],'HUMAN_ACCESS_REQUIRED');self.assertNotIn('content',result)

    def test_browser_installation_never_ignores_invalid_explicit_override(self):
        import source_browser
        with patch.dict(source_browser.os.environ,{'YUI_SOURCE_BROWSER_NODE':'/does/not/exist'}):
            with self.assertRaisesRegex(FileNotFoundError,'YUI_SOURCE_BROWSER_NODE'):source_browser.installation()

    def test_frozen_runtime_includes_actual_browser_driver(self):
        from controller_common import runtime_bindings,bind
        import source_browser
        self.assertIn(bind(Path(source_browser.__file__).with_suffix('.mjs')),runtime_bindings())

    def test_author_read_tool_returns_usable_case_relative_evidence(self):
        from clean_stage import ArtifactStage
        from controller_common import bind
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'problem.txt';source.write_text('Synthetic supplied theorem.')
            manifest=root/'inputs.json';manifest.write_text(json.dumps({'inputs':[
                {'id':'problem.txt','path':'problem.txt','sha256':bind(source)['sha256']}]}))
            stage=ArtifactStage(root/'stage','Synthetic control.',phase='nl0-authoring',kind='nl0',inputs=manifest)
            try:
                with patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
                    url='https://example.org/paper.pdf'
                    body=pdf_bytes('Complete source statement.')
                    header=b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n'
                    responses=[]
                    for data, terminator in ((body[:len(body)//2],b''),(body,b'0\r\n\r\n')):
                        chunk=f'{len(data):x}\r\n'.encode('ascii')+data+b'\r\n'
                        connection=Mock()
                        connection.makefile.return_value=io.BytesIO(header+chunk+terminator)
                        response=http.client.HTTPResponse(connection)
                        response.begin()
                        response.url=url
                        responses.append(response)
                    builder.return_value.open.side_effect=responses

                    failed=stage.dispatch('read_external_source',{'url':url})
                    self.assertEqual(failed['status'],'UNAVAILABLE')
                    self.assertIn('IncompleteRead',failed['reason'])
                    self.assertEqual(failed['primary_evidence_candidates'],[])
                    self.assertNotIn('document',failed)
                    result=stage.dispatch('read_external_source',{'url':url})
                self.assertEqual(result['status'],'READABLE')
                self.assertEqual(Path(result['document']['path']).read_bytes(),body)
                self.assertEqual(len(result['evidence']),3)
                self.assertEqual(len(result['primary_evidence_candidates']),2)
                for row in result['evidence']:
                    self.assertFalse(Path(row['path']).is_absolute())
                    self.assertEqual(bind(stage.validator.directory/row['path'])['sha256'],row['sha256'])
                with patch.object(access,'public_url'),patch('source_browser.capture',side_effect=FileNotFoundError('synthetic missing browser')):
                    search=stage.dispatch('search_external_sources',{'query':'10.1234/example','engine':'scihub','browser':True})
                self.assertEqual(search['engine'],'scihub')
                self.assertEqual(search['attempts'][0]['status'],'BROWSER_UNAVAILABLE')
                reference=search['access_records'][0]
                self.assertFalse(Path(reference['path']).is_absolute())
                self.assertEqual(bind(stage.validator.directory/reference['path'])['sha256'],reference['sha256'])
            finally:shutil.rmtree(stage.work)

    def test_corrupt_pdf_retains_download_and_records_failed_extraction(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(access,'public_url'),patch.object(access.urllib.request,'build_opener') as builder:
            response=builder.return_value.open.return_value.__enter__.return_value
            response.read.side_effect=io.BytesIO(b'%PDF-1.7\ninvalid').read;response.geturl.return_value='https://example.org/paper.pdf';response.status=200
            with patch('target_selection.text',side_effect=ValueError('broken document')):
                result=access.read(tmp,'https://example.org/paper.pdf')
            self.assertEqual(result['status'],'UNAVAILABLE')
            self.assertTrue(Path(result['document']['path']).is_file())
            self.assertIn('broken document',result['reason'])


if __name__=='__main__':unittest.main()
