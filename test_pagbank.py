import unittest,sqlite3
from unittest.mock import patch
from pagbank_teste import SCHEMA,reserve,confirm,checkout,snapshot

class Teste(unittest.TestCase):
 def setUp(self):
    c=self.c=sqlite3.connect(':memory:')
    c.row_factory=sqlite3.Row
    c.executescript("""
    CREATE TABLE tabs(id,table_no,closed_at,paid,payment);
    CREATE TABLE payments(tab_id,amount,method,created_at);
    CREATE TABLE orders(id,tab_id,status);
    CREATE TABLE order_items(order_id,qty,unit_price);
    CREATE TABLE audit(actor,action,details,created_at);
    INSERT INTO tabs VALUES(1,2,NULL,0,NULL);
    INSERT INTO orders VALUES(1,1,'Entregue'),(2,1,'Cancelado');
    INSERT INTO order_items VALUES(1,2,1500),(2,1,900);
    INSERT INTO payments VALUES(1,1000,'Dinheiro','hoje');
    """+SCHEMA)
    with c:self.ref,_=reserve(c,1,2000,100)
    self.ch={'status':'PAID','id':'CHAR_1','payment_method':{'type':'PIX'},'amount':{'value':2000,'currency':'BRL'}}
    self.order={'reference_id':self.ref,'charges':[self.ch]}
 def apply(self):
    with self.c:return confirm(self.c,self.ref,self.order,'hoje')
 def test_repeat(self):
    self.assertEqual(self.apply(),'paid')
    self.assertEqual(self.apply(),'duplicate')
    self.assertEqual(self.c.execute('SELECT sum(amount) FROM payments').fetchone()[0],3000)
    self.assertEqual(self.c.execute('SELECT payment FROM tabs').fetchone()[0],'Misto')
 def test_credit(self):
    self.ch['payment_method']['type']='CREDIT_CARD'
    self.assertEqual(self.apply(),'paid')
 def test_wait(self):
    self.ch['status']='IN_ANALYSIS'
    self.assertEqual(self.apply(),'waiting')
 def test_ref(self):
    self.order['reference_id']='other'
    self.assertEqual(self.apply(),'ignored')
 def test_amount(self):
    self.ch['amount']['value']=1999
    self.assertEqual(self.apply(),'review')
    self.assertEqual(snapshot(self.c,1)['amount'],2000)
 def test_changed(self):
    self.c.execute('UPDATE order_items SET qty=3');self.c.commit()
    self.assertEqual(self.apply(),'review')
 def test_repeat_creation(self):
    with self.assertRaises(ValueError),self.c:reserve(self.c,1,2000,101)
    with self.c:self.c.execute("UPDATE pb_test SET state='pending',link='abc'")
    with self.c:self.assertEqual(reserve(self.c,1,2000,102),(self.ref,'abc'))
 def test_delivery(self):
    self.c.execute("UPDATE orders SET status='Novo'");self.c.commit()
    self.assertIsNone(snapshot(self.c,1))
 def test_link(self):
    with patch('pagbank_teste.bank',return_value={'links':[{'rel':'PAY','href':'https://pagamento.pagbank.com.br/teste'}]}) as m:
        checkout(self.ref,2000,'https://example.org',100,2)
        self.assertEqual(m.call_args.args[1]['items'][0]['unit_amount'],2000)
