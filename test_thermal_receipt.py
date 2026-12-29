"""Synthetic-only receipts; real printer testing remains with its operator."""
import base64
from io import BytesIO
import os
import re
import tempfile
import unittest
from pathlib import Path
from PIL import Image

temp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_PATH=str(Path(temp.name)/'thermal.db'),ADMIN_PASSWORD='SyntheticReceipt123',
                  ATRIO_TEST='1',ATRIO_OFFSITE_ENABLED='0',ATRIO_INTELLIGENCE_ENABLED='0',ATRIO_ONLINE='0')
from app import app,db
from balcao import money,timestamp
from thermal_receipt import render, font, WIDTH, MAX_HEIGHT
class ReceiptTest(unittest.TestCase):
    def test_consumption_receipt_and_private_graphic(self):
        guest=app.test_client();admin=app.test_client()
        self.assertEqual(admin.post('/api/login',json={'password':'SyntheticReceipt123'}).status_code,200)
        p=admin.get('/api/admin/state').json['products'][0]
        p.update(name='Café com leite e pão de queijo',price=1200,stock=10,options=[{'name':'Açúcar','price':100,'group':'extra'}])
        self.assertEqual(admin.patch('/api/admin/products/'+str(p['id']),json=p).status_code,200)
        order=guest.post('/api/orders',json={'table':2,'name':'João Gonçalves','items':[{'id':p['id'],'qty':2,'options':['Açúcar']}]})
        self.assertEqual(order.status_code,201)
        with db() as c:tid=c.execute('SELECT tab_id FROM orders WHERE id=?',(order.json['order_id'],)).fetchone()[0]
        path=f'/balcao/comandas/{tid}'
        self.assertEqual(guest.get(path+'/consumacao').status_code,401)
        raw=admin.get(path+'/consumacao?cliente=João%20Gonçalves')
        self.assertEqual(raw.status_code,200)
        self.assertEqual(raw.headers['Cache-Control'],'no-store')
        html=raw.get_data(as_text=True)
        plain=re.search(r'<pre class="plain-document" aria-hidden="true">(.*?)</pre>',html,re.S).group(1)
        self.assertIn("Cafe com leite e pao de",plain)
        self.assertIn("queijo",plain)
        self.assertTrue(all(len(line)<=42 for line in plain.splitlines()))
        self.assertTrue(plain.isascii())
        self.assertIn("Comprovante de consumacao",html)
        for text in ('Átrio Café','Café com leite e pão de queijo','João Gonçalves','Açúcar','R$ 26,00','logo-termica.png','Documento não fiscal','Imprimir térmica'):
            self.assertIn(text,html)
        images=re.findall(r'src="(data:image/png;base64,[A-Za-z0-9+/=]+)"',html)
        self.assertTrue(images)
        for image in images:
            im=Image.open(BytesIO(base64.b64decode(image.split(',')[1])))
            self.assertEqual(im.mode,'1')
            self.assertEqual(im.width,WIDTH)
            self.assertLessEqual(im.height,MAX_HEIGHT)
            self.assertLess(im.convert('L').getextrema()[0],255)
        self.assertEqual(admin.get(path+'/recibo').status_code,409)
        paid=admin.post(f'/api/admin/tabs/{tid}/close',json={'payments':[{'method':'Pix','amount':2600}]})
        self.assertEqual(paid.status_code,200)
        receipt=admin.post(path+'/recibo',data={'payer':'João Gonçalves','payer_id':'Documento fictício','issuer_id':'CNPJ fictício'})
        self.assertEqual(receipt.status_code,200)
        for text in ('Recibo de pagamento','Pix: R$ 26,00','Assinatura do responsável','Documento fictício','CNPJ fictício'):
            self.assertIn(text,receipt.get_data(as_text=True))
        self.assertTrue(re.search(r'data:image/png;base64,',receipt.get_data(as_text=True)))
    def test_long_receipts_wrap_into_sections(self):
        now='2026-12-28T23:00:00-03:00'
        items=[dict(qty=1,product_name='Quiche de queijo com pão e café ' + 'X'*100,customization='Açúcar e opções especiais '+('longa '*70),unit_price=123456) for _ in range(20)]
        pages=render('consumacao',{'id':1,'table_no':1,'opened_at':now},items,[],2469120,0,{},None,now,money,timestamp)
        self.assertGreater(len(pages),1)
        for page in pages:
            im=Image.open(BytesIO(base64.b64decode(page.split(',')[1])))
            self.assertEqual(im.width,WIDTH);self.assertLessEqual(im.height,MAX_HEIGHT)
        self.assertGreater(font(23).getlength('ÁÉçãõ'),0)
if __name__=='__main__':unittest.main()
