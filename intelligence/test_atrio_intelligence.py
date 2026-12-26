import hashlib
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from atrio_intelligence import snapshot, connect_readonly, batch_requests, publish, HEADERS, SCHEMA

NOW = datetime.fromisoformat("2026-12-25T21:30:00-03:00")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "fictional.db"
        with sqlite3.connect(self.db) as c:
            c.executescript("""
            CREATE TABLE products(id INTEGER PRIMARY KEY,name TEXT,available INTEGER,stock INTEGER);
            CREATE TABLE tabs(id INTEGER PRIMARY KEY,closed_at TEXT,paid INTEGER);
            CREATE TABLE orders(id INTEGER PRIMARY KEY,tab_id INTEGER,customer TEXT,note TEXT,status TEXT,created_at TEXT);
            CREATE TABLE order_items(id INTEGER PRIMARY KEY,order_id INTEGER,product_name TEXT,qty INTEGER,unit_price INTEGER,unit_cost INTEGER);
            CREATE TABLE payments(id INTEGER PRIMARY KEY,tab_id INTEGER,method TEXT,amount INTEGER,created_at TEXT,customer TEXT);
            INSERT INTO products VALUES(1,'Cafe',1,5),(2,'Sem estoque definido',1,NULL),(3,'Quiche',1,0);
            INSERT INTO tabs VALUES(1,'2026-12-25T02:30:00Z',1),(2,NULL,0),(3,'2026-12-26T00:00:00Z',1);
            INSERT INTO orders VALUES
              (1,1,'CLIENTE_PRIVADO','NOTA_PRIVADA','Entregue','2026-12-24T22:00:00-03:00'),
              (2,1,'CLIENTE_PRIVADO','NOTA_PRIVADA','Entregue','2026-12-25T00:10:00Z'),
              (3,2,'CLIENTE_PRIVADO','NOTA_PRIVADA','Novo','2026-12-25T12:00:00-03:00'),
              (4,2,'CLIENTE_PRIVADO','NOTA_PRIVADA','Cancelado','2026-12-25T13:00:00-03:00'),
              (5,3,'CLIENTE_PRIVADO','NOTA_PRIVADA','Entregue','2026-12-25T14:00:00-03:00'),
              (6,2,'CLIENTE_PRIVADO','NOTA_PRIVADA','Novo','2026-12-26T03:00:00Z');
            INSERT INTO order_items VALUES
              (1,1,'Cafe',2,600,200),(2,2,'Quiche',1,1400,500),
              (3,3,'=NA()',1,1000,0),(4,4,'Cancelado',9,1000,50),
              (5,5,'Cafe',1,600,200),(6,6,'Futuro',1,1000,50);
            INSERT INTO payments VALUES
              (1,1,'Pix',1000,'2026-12-24T22:30:00-03:00','CLIENTE_PRIVADO'),
              (2,1,'Crédito',1600,'2026-12-25T02:30:00Z','CLIENTE_PRIVADO'),
              (3,2,'Dinheiro',300,'2026-12-25T13:30:00-03:00','CLIENTE_PRIVADO'),
              (4,3,'Pix',600,'2026-12-26T00:00:00Z','CLIENTE_PRIVADO');
            """)
        self.tables = snapshot(self.db, days=2, now=NOW)

    def test_exact_daily_sales_and_payment_totals(self):
        self.assertEqual(self.tables["Diario"][1], ["2026-12-24",2600,2600,2,0,1,2600,2600,900,0,1700])
        self.assertEqual(self.tables["Diario"][2], ["2026-12-25",1600,900,2,1,1,600,600,200,1,None])

    def test_readonly_and_no_personal_data(self):
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        with connect_readonly(self.db) as c:
            with self.assertRaises(sqlite3.OperationalError):
                c.execute("DELETE FROM orders")
        tables = snapshot(self.db, days=2, now=NOW)
        self.assertEqual(before, hashlib.sha256(self.db.read_bytes()).hexdigest())
        self.assertNotIn("CLIENTE_PRIVADO", str(tables))
        self.assertNotIn("NOTA_PRIVADA", str(tables))
        self.assertNotIn("Futuro", str(tables))

    def test_stock_and_hour(self):
        self.assertIn(["Sem estoque definido", True, None, "Nao controlado"], self.tables["Estoque"])
        self.assertIn(["Quiche", True, 0, "Esgotado"], self.tables["Estoque"])
        self.assertIn(["2026-12-24",21,1,1400], self.tables["Horarios"])

    def test_product_unknown_cost_and_cancelled(self):
        self.assertIn(["2026-12-25","=NA()",1,1000,0,1,None], self.tables["Produtos"])
        self.assertNotIn("Cancelado", str(self.tables["Produtos"]))

    def test_bad_timestamps_fail_closed(self):
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE payments SET created_at='bad' WHERE id=1")
        with self.assertRaises(ValueError):
            snapshot(self.db, days=2, now=NOW)

    def test_invalid_range(self):
        for n in (0,91):
            with self.assertRaises(ValueError):
                snapshot(self.db, days=n, now=NOW)

    def test_missing_database(self):
        path = self.db.with_name("missing.db")
        with self.assertRaises(FileNotFoundError):
            snapshot(path, now=NOW)
        self.assertFalse(path.exists())

    def test_atomic_batch_literal_values(self):
        meta = metadata()
        requests = batch_requests(meta, self.tables)
        self.assertEqual(len(requests), 6)
        self.assertIn("'stringValue': '=NA()'", str(requests))
        self.assertNotIn("formulaValue", str(requests))
        self.assertEqual(requests[0]["updateCells"]["range"]["endRowIndex"], 1000)
        with self.assertRaises(ValueError):
            batch_requests({"sheets":[]}, self.tables)

    def test_publisher_dest_marker_and_environment(self):
        s = FakeSession()
        publish(self.tables, "fictional_sheet_123", s)
        self.assertEqual(len(s.posts), 1)
        self.assertEqual(len(s.posts[0]["requests"]), 6)
        s = FakeSession("producao")
        with self.assertRaises(ValueError):
            publish(self.tables, "fictional_sheet_123", s)
        self.assertFalse(s.posts)

    def test_repeated_runs_do_not_append(self):
        s = FakeSession()
        publish(self.tables, "fictional_sheet_123", s)
        publish(self.tables, "fictional_sheet_123", s)
        self.assertEqual(s.posts[0], s.posts[1])


def metadata():
    return {"sheets":[{"properties":{"title":name,"sheetId":i,
              "gridProperties":{"rowCount":1000,"columnCount":26}}} for i,name in enumerate(HEADERS)]}


class Response:
    def __init__(self, data): self.data = data
    def json(self): return self.data
    def raise_for_status(self): pass


class FakeSession:
    def __init__(self, env="teste"):
        self.env = env
        self.posts = []
    def get(self, url, **kwargs):
        if "/values/" in url:
            return Response({"values":[["campo","valor"],["schema",SCHEMA],["ambiente",self.env]]})
        return Response(metadata())
    def post(self, url, **kwargs):
        self.posts.append(kwargs["json"])
        return Response({})


if __name__ == "__main__":
    unittest.main()
