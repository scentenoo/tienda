"""Pruebas de las compras por lote. No usan internet ni la base real:

    python -m unittest pruebas.test_compras
"""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from servicios.compras import eliminar_compra, registrar_lote  # noqa: E402

ESQUEMA = """
    CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, price REAL,
        stock REAL DEFAULT 0, cost_price REAL DEFAULT 0);
    CREATE TABLE purchases (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, total REAL, iva REAL,
        shipping REAL, date TEXT, invoice_number TEXT, supplier TEXT, lote_id TEXT, shipping_total REAL);
    CREATE TABLE purchase_details (id INTEGER PRIMARY KEY AUTOINCREMENT, purchase_id INTEGER,
        product_id INTEGER, quantity REAL, unit_cost REAL, unit_price REAL, subtotal REAL);
"""


class EliminarDeUnLote(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(ESQUEMA)
        self.conn.executemany("INSERT INTO products (name, price) VALUES (?, ?)",
                              [("Jamón", 10000), ("Queso", 8000), ("Salami", 9000)])
        self.lote = registrar_lote(self.conn, [
            {"product_id": 1, "quantity": 2, "unit_price": 5000},
            {"product_id": 2, "quantity": 1, "unit_price": 4000},
            {"product_id": 3, "quantity": 1, "unit_price": 3000},
        ], 0, 15000, "F-1", 1)

    def _lote(self):
        return self.conn.execute("SELECT COALESCE(SUM(shipping), 0), COALESCE(SUM(total), 0) "
                                 "FROM purchases WHERE lote_id = ?", (self.lote,)).fetchone()

    def test_borrar_el_producto_con_el_flete_no_pierde_el_flete(self):
        primera = self.conn.execute("SELECT id FROM purchases WHERE lote_id = ? ORDER BY id",
                                    (self.lote,)).fetchone()[0]
        eliminar_compra(self.conn, primera)
        flete, total = self._lote()
        self.assertEqual(flete, 15000)
        self.assertEqual(total, 4000 + 3000 + 15000)

    def test_borrar_otro_producto_deja_el_flete_igual(self):
        ultima = self.conn.execute("SELECT MAX(id) FROM purchases").fetchone()[0]
        eliminar_compra(self.conn, ultima)
        flete, total = self._lote()
        self.assertEqual(flete, 15000)
        self.assertEqual(total, 10000 + 4000 + 15000)


if __name__ == "__main__":
    unittest.main()
