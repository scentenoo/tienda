"""Compras por lote, con las reglas de la pantalla de compras del PC.
Ninguna función hace commit.

Cada producto del lote queda como una compra propia (una fila en purchases
con su detalle), todas con el mismo lote_id. El IVA total se reparte por
igual entre los productos; el flete total va completo en el primero.
Editar una compra es editar su lote completo.
"""
from datetime import datetime


def _validar(conn, items, iva_total, flete_total):
    if not items:
        raise ValueError("No hay artículos en el lote")
    for i in items:
        if i["quantity"] <= 0:
            raise ValueError("La cantidad debe ser mayor a 0")
        if i["unit_price"] <= 0:
            raise ValueError("El precio debe ser mayor a 0")
    if iva_total < 0 or flete_total < 0:
        raise ValueError("El IVA y el flete no pueden ser negativos")
    ids = sorted({i["product_id"] for i in items})
    existentes = {f[0] for f in conn.execute(
        f"SELECT id FROM products WHERE id IN ({', '.join('?' * len(ids))})", tuple(ids))}
    if set(ids) - existentes:
        raise ValueError("Uno de los productos del lote ya no existe")


def _guardar_filas(conn, items, iva_total, flete_total, factura, user_id, lote_id, fecha, reusar=None):
    """Escribe las compras del lote y su detalle, y suma al producto el
    stock y el último costo. Con `reusar`, la primera compra conserva ese id."""
    iva_por_item = iva_total / len(items)
    factura = (factura or "").strip()
    cursor = conn.cursor()
    filas = []
    for n, i in enumerate(items):
        subtotal = i["quantity"] * i["unit_price"]
        flete = flete_total if n == 0 else 0.0
        filas.append((user_id, subtotal + flete + iva_por_item, iva_por_item, flete, fecha,
                      factura, "Sin proveedor", lote_id, flete_total))
    compras = []
    if reusar is not None:
        cursor.execute("UPDATE purchases SET user_id = ?, total = ?, iva = ?, shipping = ?, date = ?, "
                       "invoice_number = ?, supplier = ?, lote_id = ?, shipping_total = ? WHERE id = ?",
                       filas[0] + (reusar,))
        compras, filas = [reusar], filas[1:]
    if filas:
        # Todas las compras del lote en una instrucción; sus id salen en orden
        cursor.execute(
            "INSERT INTO purchases (user_id, total, iva, shipping, date, invoice_number, supplier, "
            "lote_id, shipping_total) VALUES " + ", ".join(["(?, ?, ?, ?, ?, ?, ?, ?, ?)"] * len(filas)),
            tuple(v for f in filas for v in f))
        compras += [f[0] for f in conn.execute(
            "SELECT id FROM purchases WHERE lote_id = ? AND id != ? ORDER BY id",
            (lote_id, reusar or 0)).fetchall()][-len(filas):]

    cursor.execute(
        "INSERT INTO purchase_details (purchase_id, product_id, quantity, unit_cost, unit_price, subtotal) "
        "VALUES " + ", ".join(["(?, ?, ?, ?, ?, ?)"] * len(items)),
        tuple(v for pid, i in zip(compras, items) for v in (
            pid, i["product_id"], i["quantity"], i["unit_price"], i["unit_price"],
            i["quantity"] * i["unit_price"])))

    costo, suma = {}, {}
    for i in items:                 # si un producto se repite, gana el último costo
        costo[i["product_id"]] = i["unit_price"]
        suma[i["product_id"]] = suma.get(i["product_id"], 0) + i["quantity"]
    for valores, sql in ((costo, "cost_price = CASE id {c} END"),
                         (suma, "stock = stock + CASE id {c} END")):
        casos = " ".join("WHEN ? THEN ?" for _ in valores)
        cursor.execute(f"UPDATE products SET {sql.format(c=casos)} "
                       f"WHERE id IN ({', '.join('?' * len(valores))})",
                       tuple(v for par in valores.items() for v in par) + tuple(valores))


def _restar_stock(conn, compras):
    """Quita del stock lo que esas compras habían sumado."""
    restar = {}
    for pid, q in conn.execute(f"""
            SELECT pd.product_id, pd.quantity FROM purchase_details pd
              JOIN products p ON p.id = pd.product_id
             WHERE pd.purchase_id IN ({', '.join('?' * len(compras))})""", tuple(compras)):
        restar[pid] = restar.get(pid, 0) + q
    if restar:
        casos = " ".join("WHEN ? THEN ?" for _ in restar)
        conn.execute(f"UPDATE products SET stock = stock - CASE id {casos} END "
                     f"WHERE id IN ({', '.join('?' * len(restar))})",
                     tuple(v for par in restar.items() for v in par) + tuple(restar))


def registrar_lote(conn, items, iva_total, flete_total, factura, user_id):
    """items: dicts con product_id, quantity y unit_price (costo). Devuelve
    el lote_id. Actualiza el costo del producto y suma el stock."""
    _validar(conn, items, iva_total, flete_total)
    ahora = datetime.now()
    lote_id, fecha = ahora.strftime("%Y%m%d%H%M%S"), ahora.strftime("%Y-%m-%d %H:%M:%S")
    _guardar_filas(conn, items, iva_total, flete_total, factura, user_id, lote_id, fecha)
    return lote_id


def compras_del_lote(conn, purchase_id):
    """Los id de todas las compras del mismo lote que purchase_id (en orden),
    o [] si no existe. Una compra vieja sin lote es un lote de una sola."""
    fila = conn.execute("SELECT lote_id FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
    if fila is None:
        return []
    if not fila[0]:
        return [purchase_id]
    return [f[0] for f in conn.execute("SELECT id FROM purchases WHERE lote_id = ? ORDER BY id", (fila[0],))]


def editar_lote(conn, purchase_id, items, iva_total, flete_total, factura, user_id):
    """Rehace la compra completa (todos los productos de su lote) con lo
    nuevo: devuelve el stock de lo anterior y suma lo nuevo. Conserva la
    fecha, el lote y el id de la primera compra. Devuelve ese id."""
    compras = compras_del_lote(conn, purchase_id)
    if not compras:
        raise ValueError("La compra no existe")
    _validar(conn, items, iva_total, flete_total)
    lote_id, fecha = conn.execute("SELECT lote_id, date FROM purchases WHERE id = ?",
                                  (compras[0],)).fetchone()
    lote_id = lote_id or f"c{compras[0]}"
    marcas = ", ".join("?" * len(compras))
    _restar_stock(conn, compras)
    conn.execute(f"DELETE FROM purchase_details WHERE purchase_id IN ({marcas})", tuple(compras))
    if len(compras) > 1:
        conn.execute(f"DELETE FROM purchases WHERE id IN ({', '.join('?' * (len(compras) - 1))})",
                     tuple(compras[1:]))
    _guardar_filas(conn, items, iva_total, flete_total, factura, user_id, lote_id, fecha,
                   reusar=compras[0])
    return compras[0]


def eliminar_lote(conn, purchase_id):
    """Borra la compra completa (todos los productos del lote) y resta del
    stock lo que había sumado."""
    compras = compras_del_lote(conn, purchase_id)
    if not compras:
        raise ValueError("La compra no existe")
    marcas = ", ".join("?" * len(compras))
    _restar_stock(conn, compras)
    conn.execute(f"DELETE FROM purchase_details WHERE purchase_id IN ({marcas})", tuple(compras))
    conn.execute(f"DELETE FROM purchases WHERE id IN ({marcas})", tuple(compras))
