"""Read-only sanitized classification and single-call guard; only mock HTTP."""
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError
import json, unittest
from pagbank_teste import http_diagnostic

def failure(body,mime):
    h=Message(); h['Content-Type']=mime; h['CF-Ray']='abc12345def67890-IAD'
    h['Authorization']='Bearer MUST_NOT_APPEAR'
    return HTTPError('https://sandbox.api.pagseguro.com/checkouts?secret=DO_NOT_LOG',403,'Forbidden',h,BytesIO(body))

class Classification(unittest.TestCase):
    def test_1010(self):
        result=http_diagnostic(failure(b'<html>Error 1010 browser_signature_banned VERY_PRIVATE</html>','text/html; charset=UTF-8'))
        self.assertEqual(result['indicator'],'bloqueio_seguranca_1010')
        self.assertEqual(result['format'],'html')
        self.assertEqual(result['correlation'],'abc12345def67890-IAD')
        self.assertNotIn('PRIVATE',json.dumps(result))
    def test_allowlist(self):
        body=json.dumps({'error_messages':[{'error':'allowlist_access_required','description':'SECRET'}, {'error':'LEAK_ME'}]}).encode()
        result=http_diagnostic(failure(body,'application/json'))
        self.assertEqual(result['indicator'],'allowlist')
        self.assertEqual(result['codes'],['allowlist_access_required'])
        self.assertNotIn('SECRET',json.dumps(result))
        self.assertNotIn('LEAK',json.dumps(result))
    def test_unknown(self):
        result=http_diagnostic(failure(b'<html>unexpected details SECRET</html>','text/html'))
        self.assertEqual(result['indicator'],'bloqueio_html_403')
        self.assertNotIn('SECRET',json.dumps(result))
        self.assertNotIn('Bearer',json.dumps(result))

if __name__=='__main__':unittest.main()
