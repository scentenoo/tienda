"""Pruebas de las compras por lote. No usan internet ni la base real:

    python -m unittest pruebas.test_compras
"""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from servicios.compras import compras_del_lote, editar_lote, eliminar_lote, registrar_lote  # noqa: E402

ESQUEMA = """
    CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, price REAL,
        stock REAL DEFAULT 0, cost_price REAL DEFAULT 0);
    CREATE TABLE purchases (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, total REAL, iva REAL,
        shipping REAL, date TEXT, invoice_number TEXT, supplier TEXT, lote_id TEXT, shipping_total REAL);
    CREATE TABLE purchase_details (id INTEGER PRIMARY KEY AUTOINCREMENT, purchase_id INTEGER,
        product_id INTEGER, quantity REAL, unit_cost REAL, unit_price REAL, subtotal REAL);
"""


def item(pid, q, costo):
    return {"product_id": pid, "quantity": q, "unit_price": costo}


class CompraCompleta(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(ESQUEMA)
        self.conn.executemany("INSERT INTO products (name, price, stock) VALUES (?, ?, ?)",
                              [("Jamón", 10000, 5), ("Queso", 8000, 5), ("Salami", 9000, 5), ("Mayonesa", 15000, 0)])
        self.lote = registrar_lote(self.conn, [item(1, 2, 5000), item(2, 1, 4000), item(3, 1, 3000)],
                                   300, 15000, "F-1", 1)
        self.primera = self.conn.execute("SELECT MIN(id) FROM purchases").fetchone()[0]
        self.conn.execute("UPDATE purchases SET date = '2026-12-10 17:18:51' WHERE lote_id = ?", (self.lote,))

    def stock(self, pid):
        return self.conn.execute("SELECT stock FROM products WHERE id = ?", (pid,)).fetchone()[0]

    def resumen(self):
        return self.conn.execute(
            "SELECT COUNT(*), SUM(total), SUM(shipping), SUM(iva), MIN(date), MIN(invoice_number) "
            "FROM purchases WHERE lote_id = ?", (self.lote,)).fetchone()

    def test_editar_cambia_cantidades_quita_y_agrega_sin_partir_la_compra(self):
        # Jamón de 2 a 3 con otro costo, se quita el Queso, se agrega Mayonesa
        editar_lote(self.conn, self.primera,
                    [item(1, 3, 5500), item(3, 1, 3000), item(4, 12, 13400)], 300, 41200, "F-2", 1)
        n, total, flete, iva, fecha, factura = self.resumen()
        self.assertEqual(n, 3)
        self.assertEqual(flete, 41200)
        self.assertAlmostEqual(iva, 300)
        self.assertAlmostEqual(total, 3 * 5500 + 3000 + 12 * 13400 + 41200 + 300)
        self.assertEqual((fecha, factura), ("2026-12-10 17:18:51", "F-2"))     # la fecha no cambia
        self.assertEqual((self.stock(1), self.stock(2), self.stock(3), self.stock(4)), (8, 5, 6, 12))
        self.assertEqual(self.conn.execute("SELECT cost_price FROM products WHERE id = 1").fetchone()[0], 5500)
        self.assertEqual(compras_del_lote(self.conn, self.primera)[0], self.primera)   # mismo enlace

    def test_editar_desde_cualquier_producto_edita_la_misma_compra(self):
        ultima = self.conn.execute("SELECT MAX(id) FROM purchases").fetchone()[0]
        editar_lote(self.conn, ultima, [item(1, 2, 5000)], 0, 15000, "F-1", 1)
        self.assertEqual(self.resumen()[:3], (1, 25000, 15000))
        self.assertEqual((self.stock(1), self.stock(2), self.stock(3)), (7, 5, 5))

    def test_compra_vieja_sin_lote_puede_recibir_mas_productos(self):
        self.conn.execute("INSERT INTO purchases (total, iva, shipping, date) VALUES (5000, 0, 0, '2025-01-01')")
        vieja = self.conn.execute("SELECT MAX(id) FROM purchases").fetchone()[0]
        self.conn.execute("INSERT INTO purchase_details (purchase_id, product_id, quantity, unit_price) "
                          "VALUES (?, 2, 1, 5000)", (vieja,))
        editar_lote(self.conn, vieja, [item(2, 1, 5000), item(4, 2, 1000)], 0, 0, "", 1)
        self.assertEqual(len(compras_del_lote(self.conn, vieja)), 2)

    def test_si_falla_no_toca_nada_al_validar(self):
        with self.assertRaises(ValueError):
            editar_lote(self.conn, self.primera, [item(1, 0, 5000)], 0, 0, "", 1)
        with self.assertRaises(ValueError):
            editar_lote(self.conn, self.primera, [item(99, 1, 5000)], 0, 0, "", 1)
        self.assertEqual(self.resumen()[0], 3)
        self.assertEqual(self.stock(1), 7)

    def test_eliminar_borra_la_compra_completa_y_devuelve_el_stock(self):
        eliminar_lote(self.conn, self.primera)
        self.assertEqual(self.resumen()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM purchase_details").fetchone()[0], 0)
        self.assertEqual((self.stock(1), self.stock(2), self.stock(3)), (5, 5, 5))


if __name__ == "__main__":
    unittest.main()
