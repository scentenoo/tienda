"""Pantallas de inventario, compras, gastos, pérdidas y caja de la página
del celular. Se registran en la misma app de web/app.py (que las importa al
final); guardan con los mismos servicios que el PC."""
import json
import secrets
from datetime import date, datetime, timedelta

from flask import abort, jsonify, redirect, render_template, request, session, url_for

from servicios import catalogo as reglas_catalogo
from servicios.compras import compras_del_lote, editar_lote, eliminar_lote, registrar_lote
from servicios.gastos import (TIPOS_PERDIDA, crear_gasto, editar_gasto, eliminar_gasto,
                              eliminar_perdida, registrar_perdida)
from servicios.inventario import (crear_producto, editar_producto, eliminar_producto,
                                  usos_del_producto)
from utils import reposicion, respaldo_drive
from utils.conciliacion import MESES_ES
from web import fotos_catalogo
from web import aviso_catalogo
from web.aviso_catalogo import avisar as avisar_catalogo
from web.app import (_db_reposicion, _dia_largo, _json_seguro, _leer_decimal, _leer_monto,
                     _revisar_csrf, _usuario_admin, app, db, pesos, requiere_gastos,
                     requiere_ingreso)


def _fecha_form(nombre, por_defecto=None):
    try:
        return date.fromisoformat(request.form.get(nombre, ""))
    except ValueError:
        return por_defecto


def _codigo_unico(clave):
    """Código de un solo uso contra el doble envío de un formulario."""
    session[clave] = secrets.token_urlsafe(16)
    return session[clave]


def _codigo_valido(clave):
    esperado = session.pop(clave, None)
    return bool(esperado) and secrets.compare_digest(esperado, request.form.get("codigo", ""))


def _mes_de(texto):
    """'2026-09' → (date(2026, 9, 1), 'septiembre 2026'); mes actual si no sirve."""
    try:
        inicio = date.fromisoformat((texto or "") + "-01")
    except ValueError:
        inicio = date.today().replace(day=1)
    return inicio, f"{MESES_ES[inicio.month - 1]} {inicio.year}"


def _navegacion_mes(inicio):
    anterior = (inicio - timedelta(days=1)).strftime("%Y-%m")
    siguiente = (inicio + timedelta(days=32)).replace(day=1)
    return anterior, (siguiente.strftime("%Y-%m") if siguiente <= date.today() else None)


# ── Inventario ───────────────────────────────────────────────────────────────
def _campos_catalogo(conn):
    """Las listas para los campos del catálogo en el formulario de producto;
    None si la base todavía no tiene esas columnas (el formulario queda como
    antes)."""
    if not reglas_catalogo.tiene_columnas(conn):
        return None
    return {"categorias": reglas_catalogo.CATEGORIAS, "modos": reglas_catalogo.MODOS,
            "descripcion": reglas_catalogo.tiene_descripcion(conn),
            "largo_descripcion": reglas_catalogo.LARGO_DESCRIPCION}


def _catalogo_del_formulario(conn):
    """La categoría y el modo que llegaron en el formulario. Si no llegaron
    o la base aún no tiene las columnas, no se toca nada."""
    f = request.form
    if f.get("categoria") is None and f.get("catalogo") is None:
        return {}
    if not reglas_catalogo.tiene_columnas(conn):
        return {}
    campos = {"categoria": f.get("categoria", ""), "catalogo": f.get("catalogo", "")}
    if f.get("descripcion") is not None and reglas_catalogo.tiene_descripcion(conn):
        campos["descripcion"] = f.get("descripcion")
    return campos


def _foto_del_producto(product_id):
    """Para la sección de la foto en el formulario; None si no está
    configurada (sin token de GitHub en la página no hay dónde guardarla)."""
    if not fotos_catalogo.configurado():
        return None
    try:
        return {"imagen": fotos_catalogo.consultar(product_id), "error": None}
    except fotos_catalogo.ErrorFoto as e:
        return {"imagen": None, "error": str(e)}


def _guardar_grupo(conn, product_id):
    """De dónde viene y de a cuánto se pide (ver utils/reposicion.py), si
    llegaron en el formulario."""
    if "grupo" in request.form:
        reposicion.poner_grupo(conn, product_id, request.form.get("grupo"), request.form.get("caja"))


@app.route("/producto/nuevo", methods=["GET", "POST"])
@requiere_ingreso
def producto_nuevo():
    conn = _db_reposicion()
    if request.method == "GET":
        return render_template("producto_form.html", p=None, error=None, usos=None,
                               cat=_campos_catalogo(conn))
    _revisar_csrf()
    try:
        nuevo_id = crear_producto(conn, request.form.get("nombre"), _leer_monto(request.form.get("precio")),
                                  _leer_decimal(request.form.get("stock")), **_catalogo_del_formulario(conn))
        _guardar_grupo(conn, nuevo_id)
        conn.commit()
    except ValueError as e:
        conn.rollback()
        return render_template("producto_form.html", p=request.form, error=str(e), usos=None,
                               cat=_campos_catalogo(conn))
    avisar_catalogo()
    return redirect(url_for("inventario", q=request.form.get("nombre", "").strip()))


@app.route("/producto/<int:product_id>", methods=["GET", "POST"])
@requiere_ingreso
def producto_editar(product_id):
    conn = _db_reposicion()
    p = conn.execute("SELECT id, name, price, stock, cost_price FROM products WHERE id = ?",
                     (product_id,)).fetchone()
    if p is None:
        abort(404)
    usos = usos_del_producto(conn, product_id)
    if request.method == "GET":
        datos = {"id": p["id"], "nombre": p["name"], "precio": round(p["price"] or 0),
                 "stock": f"{p['stock']:g}".replace(".", ","), "costo": p["cost_price"],
                 **(reglas_catalogo.opciones_del_producto(conn, product_id) or {}),
                 "descripcion": reglas_catalogo.descripcion_del_producto(conn, product_id) or "",
                 **reposicion.grupo_del_producto(conn, product_id)}
        return render_template("producto_form.html", p=datos, error=None, usos=usos,
                               cat=_campos_catalogo(conn), foto=_foto_del_producto(product_id))
    _revisar_csrf()
    texto_stock = request.form.get("stock", "").strip()
    try:
        editar_producto(conn, product_id, request.form.get("nombre"),
                        _leer_monto(request.form.get("precio")),
                        _leer_decimal(texto_stock) if texto_stock else None,
                        **_catalogo_del_formulario(conn))
        _guardar_grupo(conn, product_id)
        conn.commit()
    except ValueError as e:
        conn.rollback()
        return render_template("producto_form.html", p={**request.form, "id": product_id,
                               "costo": p["cost_price"]}, error=str(e), usos=usos,
                               cat=_campos_catalogo(conn))
    avisar_catalogo()
    return redirect(url_for("inventario", q=request.form.get("nombre", "").strip()))


@app.post("/producto/<int:product_id>/eliminar")
@requiere_ingreso
def producto_eliminar(product_id):
    _revisar_csrf()
    conn = db()
    try:
        eliminar_producto(conn, product_id)
        conn.commit()
        avisar_catalogo()
    except ValueError:
        conn.rollback()
    return redirect(url_for("inventario"))


def _cambiar_foto(product_id, cambio):
    """Sube o quita la foto. Lo llama el formulario por detrás (fetch), así
    que responde en JSON: {"ok": true} o {"error": "..."}."""
    if not fotos_catalogo.configurado():
        abort(404)
    if (request.content_length or 0) > fotos_catalogo.TAMANO_MAXIMO + 100_000:
        return jsonify(error="La foto es demasiado grande."), 413
    _revisar_csrf()
    fila = db().execute("SELECT name FROM products WHERE id = ?", (product_id,)).fetchone()
    if fila is None:
        abort(404)
    try:
        cambio(fila["name"])
    except fotos_catalogo.ErrorFoto as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


@app.post("/producto/<int:product_id>/foto")
@requiere_ingreso
def producto_foto(product_id):
    def subir(nombre):
        archivo = request.files.get("foto")       # se lee después de revisar el tamaño
        fotos_catalogo.subir(product_id, archivo.read() if archivo else b"", nombre)
    return _cambiar_foto(product_id, subir)


@app.post("/producto/<int:product_id>/foto/quitar")
@requiere_ingreso
def producto_foto_quitar(product_id):
    return _cambiar_foto(product_id, lambda nombre: fotos_catalogo.quitar(product_id, nombre))


@app.post("/catalogo/actualizar")
@requiere_ingreso
def catalogo_actualizar():
    """Pide a GitHub que publique el catálogo ya, sin esperar la media hora."""
    if not aviso_catalogo.configurado():
        abort(404)
    _revisar_csrf()
    session["aviso_catalogo"] = "listo" if aviso_catalogo.actualizar_ya() else "fallo"
    return redirect(url_for("mas"))


@app.post("/respaldo")
@requiere_ingreso
@requiere_gastos
def respaldo_pedir():
    """Pide a GitHub el respaldo en Google Drive ya, sin esperar la noche
    (respaldo/respaldar.py). Tarda uno o dos minutos."""
    if not aviso_catalogo.configurado():
        abort(404)
    _revisar_csrf()
    if aviso_catalogo.lanzar_tarea("respaldo.yml", {"origen": "desde la página"}):
        conn = db()
        respaldo_drive.pedir(conn, datetime.now())
        conn.commit()
        session["aviso_respaldo"] = "listo"
    else:
        session["aviso_respaldo"] = "fallo"
    return redirect(url_for("mas") + "#respaldo")


# ── Compras ──────────────────────────────────────────────────────────────────
@app.get("/compras")
@requiere_ingreso
def compras():
    inicio, titulo = _mes_de(request.args.get("mes"))
    fin = (inicio + timedelta(days=32)).replace(day=1)
    conn = db()
    filas = conn.execute("""
        SELECT pu.id, pu.date, pu.total, pu.iva, pu.shipping, pu.invoice_number,
               COALESCE(pu.lote_id, 'c' || pu.id) AS lote,
               pd.quantity, pd.unit_price, COALESCE(p.name, 'Producto') AS producto
          FROM purchases pu
          LEFT JOIN purchase_details pd ON pd.purchase_id = pu.id
          LEFT JOIN products p ON p.id = pd.product_id
         WHERE pu.date >= ? AND pu.date < ?
         ORDER BY pu.date DESC, pu.id""", (inicio.isoformat(), fin.isoformat())).fetchall()
    lotes = []
    for f in filas:
        if not lotes or lotes[-1]["lote"] != f["lote"]:
            lotes.append({"lote": f["lote"], "fecha": f["date"], "factura": f["invoice_number"],
                          "total": 0.0, "flete": 0.0, "iva": 0.0, "items": []})
        lotes[-1]["total"] += f["total"] or 0
        lotes[-1]["flete"] += f["shipping"] or 0
        lotes[-1]["iva"] += f["iva"] or 0
        lotes[-1]["items"].append(f)
    anterior, siguiente = _navegacion_mes(inicio)
    return render_template("compras.html", lotes=lotes, titulo=titulo,
                           total=sum(l["total"] for l in lotes), anterior=anterior,
                           siguiente=siguiente, aviso=session.pop("aviso_compra", None))


@app.route("/compra/nueva", methods=["GET", "POST"])
@requiere_ingreso
def compra_nueva():
    conn = _db_reposicion()     # con la tabla de pedidos, por si la compra viene de uno
    productos = [{"id": f[0], "n": f[1], "c": f[2] or 0, "s": f[3] or 0} for f in conn.execute(
        "SELECT id, name, cost_price, stock FROM products ORDER BY name COLLATE NOCASE")]
    if request.method == "GET":
        # Desde «Llegó» en Qué pedir: la compra viene armada con lo pedido
        borrador, de_pedido = "null", None
        if request.args.get("pedido", "").isdigit():
            de_pedido = reposicion.pedido(conn, int(request.args["pedido"]))
            if de_pedido and de_pedido["estado"] == "en_camino":
                borrador = _json_seguro({
                    "factura": "", "iva": "", "flete": "", "pedido": de_pedido["id"],
                    "lineas": [{"id": i["id"], "nombre": i["nombre"], "q": str(i["cantidad"]),
                                "costo": str(round(i["costo"]))} for i in de_pedido["items"]]})
            else:
                de_pedido = None
        return render_template("compra_nueva.html", productos=_json_seguro(productos),
                               borrador=borrador, error=None, codigo=_codigo_unico("compra_codigo"),
                               de_pedido=de_pedido)
    _revisar_csrf()
    borrador = request.form.get("borrador", "")
    try:
        lote = json.loads(borrador)
    except json.JSONDecodeError:
        abort(400)
    if not _codigo_valido("compra_codigo"):
        return redirect(url_for("compras"))       # doble envío: ya se guardó
    try:
        # Productos nuevos del lote: se crean con su precio de venta
        items = _items_del_borrador(conn, lote)
        lote_id = registrar_lote(conn, items, float(_leer_monto(str(lote.get("iva") or ""))),
                                 float(_leer_monto(str(lote.get("flete") or ""))), lote.get("factura"),
                                 _usuario_admin(conn))
        if str(lote.get("pedido") or "").isdigit():
            reposicion.cerrar_pedido(conn, int(lote["pedido"]), "recibido", lote_id)
        conn.commit()
    except (ValueError, KeyError, TypeError) as e:
        conn.rollback()
        return render_template("compra_nueva.html", productos=_json_seguro(productos),
                               borrador=_json_seguro(lote), error=str(e),
                               codigo=_codigo_unico("compra_codigo"), de_pedido=None)
    session["aviso_compra"] = f"Compra de {len(items)} producto{'s' if len(items) != 1 else ''} guardada."
    if lote.get("pedido"):
        session["aviso_compra"] += " El pedido salió de «En camino»."
    return redirect(url_for("compras"))


def _items_del_borrador(conn, lote):
    """Las líneas del borrador como items del lote; crea los productos nuevos."""
    ids_nuevos = {}
    for l in lote.get("lineas", []):
        if l.get("nuevo") and l["nombre"] not in ids_nuevos:
            ids_nuevos[l["nombre"]] = crear_producto(
                conn, l["nombre"], float(_leer_monto(str(l.get("venta") or ""))), 0)
    return [{"product_id": ids_nuevos[l["nombre"]] if l.get("nuevo") else int(l["id"]),
             "quantity": _leer_decimal(l.get("q")),
             "unit_price": float(_leer_monto(str(l.get("costo") or "")))}
            for l in lote.get("lineas", [])]


@app.route("/compra/<int:purchase_id>", methods=["GET", "POST"])
@requiere_ingreso
def compra(purchase_id):
    """La compra completa (todos los productos de su lote) para editarla."""
    conn = db()
    compras_ids = compras_del_lote(conn, purchase_id)
    if not compras_ids:
        abort(404)
    marcas = ", ".join("?" * len(compras_ids))
    filas = conn.execute(f"""
        SELECT pu.id, pu.date, pu.iva, pu.shipping, pu.invoice_number,
               pd.product_id, pd.quantity, pd.unit_price, COALESCE(p.name, 'Producto eliminado') AS producto
          FROM purchases pu LEFT JOIN purchase_details pd ON pd.purchase_id = pu.id
          LEFT JOIN products p ON p.id = pd.product_id
         WHERE pu.id IN ({marcas}) ORDER BY pu.id, pd.id""", tuple(compras_ids)).fetchall()
    principal = compras_ids[0]
    fecha = filas[0]["date"]
    productos = [{"id": f[0], "n": f[1], "c": f[2] or 0, "s": f[3] or 0} for f in conn.execute(
        "SELECT id, name, cost_price, stock FROM products ORDER BY name COLLATE NOCASE")]
    editar = {"id": principal, "fecha": fecha, "productos": sum(1 for f in filas if f["product_id"])}

    if request.method == "GET":
        borrador = _json_seguro({
            "factura": filas[0]["invoice_number"] or "",
            "iva": str(round(sum(f["iva"] or 0 for f in filas))),
            "flete": str(round(sum(f["shipping"] or 0 for f in filas))),
            "lineas": [{"id": f["product_id"], "nombre": f["producto"], "q": str(f["quantity"]),
                        "costo": str(round(f["unit_price"] or 0))} for f in filas if f["product_id"]]})
        return render_template("compra_nueva.html", productos=_json_seguro(productos), borrador=borrador,
                               error=None, codigo=_codigo_unico("compra_codigo"), de_pedido=None,
                               editar=editar)
    _revisar_csrf()
    try:
        lote = json.loads(request.form.get("borrador", ""))
    except json.JSONDecodeError:
        abort(400)
    if not _codigo_valido("compra_codigo"):
        return redirect(url_for("compras", mes=str(fecha)[:7]))     # doble envío: ya se guardó
    try:
        items = _items_del_borrador(conn, lote)
        editar_lote(conn, principal, items, float(_leer_monto(str(lote.get("iva") or ""))),
                    float(_leer_monto(str(lote.get("flete") or ""))), lote.get("factura"),
                    _usuario_admin(conn))
        conn.commit()
    except (ValueError, KeyError, TypeError) as e:
        conn.rollback()
        return render_template("compra_nueva.html", productos=_json_seguro(productos),
                               borrador=_json_seguro(lote), error=str(e),
                               codigo=_codigo_unico("compra_codigo"), de_pedido=None, editar=editar)
    session["aviso_compra"] = "Compra actualizada; el stock quedó ajustado."
    return redirect(url_for("compras", mes=str(fecha)[:7]))


@app.post("/compra/<int:purchase_id>/eliminar")
@requiere_ingreso
def compra_eliminar(purchase_id):
    _revisar_csrf()
    conn = db()
    fila = conn.execute("SELECT date FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
    try:
        eliminar_lote(conn, purchase_id)
        conn.commit()
        session["aviso_compra"] = "Compra eliminada; sus cantidades se restaron del stock."
    except ValueError:
        conn.rollback()
    return redirect(url_for("compras", mes=str(fila["date"])[:7] if fila else None))


# ── Gastos ───────────────────────────────────────────────────────────────────
@app.get("/gastos")
@requiere_ingreso
@requiere_gastos
def gastos():
    inicio, titulo = _mes_de(request.args.get("mes"))
    fin = (inicio + timedelta(days=32)).replace(day=1)
    filas = db().execute("""
        SELECT id, description, amount, date FROM expenses
         WHERE date >= ? AND date < ? ORDER BY date DESC, id DESC""",
                         (inicio.isoformat(), fin.isoformat())).fetchall()
    anterior, siguiente = _navegacion_mes(inicio)
    return render_template("gastos.html", gastos=filas, titulo=titulo,
                           total=sum(f["amount"] for f in filas), anterior=anterior,
                           siguiente=siguiente, aviso=session.pop("aviso_gasto", None))


@app.route("/gasto/nuevo", methods=["GET", "POST"])
@app.route("/gasto/<int:expense_id>", methods=["GET", "POST"])
@requiere_ingreso
@requiere_gastos
def gasto(expense_id=None):
    conn = db()
    g = None
    if expense_id is not None:
        g = conn.execute("SELECT id, description, amount, date FROM expenses WHERE id = ?",
                         (expense_id,)).fetchone()
        if g is None:
            abort(404)
    if request.method == "GET":
        datos = ({"descripcion": g["description"], "monto": round(g["amount"]),
                  "fecha": str(g["date"])[:10]} if g else {"fecha": date.today().isoformat()})
        return render_template("gasto_form.html", g=g, d=datos, error=None,
                               codigo=_codigo_unico("gasto_codigo"))
    _revisar_csrf()
    if request.form.get("eliminar") and g:
        eliminar_gasto(conn, expense_id)
        conn.commit()
        session["aviso_gasto"] = "Gasto eliminado."
        return redirect(url_for("gastos", mes=str(g["date"])[:7]))
    if not _codigo_valido("gasto_codigo"):
        return redirect(url_for("gastos"))
    fecha = _fecha_form("fecha")
    try:
        if g:
            editar_gasto(conn, expense_id, request.form.get("descripcion"),
                         _leer_monto(request.form.get("monto")), fecha)
        else:
            crear_gasto(conn, request.form.get("descripcion"), _leer_monto(request.form.get("monto")),
                        fecha, _usuario_admin(conn))
        conn.commit()
    except ValueError as e:
        conn.rollback()
        return render_template("gasto_form.html", g=g, d=request.form, error=str(e),
                               codigo=_codigo_unico("gasto_codigo"))
    session["aviso_gasto"] = "Gasto actualizado." if g else "Gasto guardado."
    return redirect(url_for("gastos", mes=fecha.strftime("%Y-%m")))


# ── Pérdidas ─────────────────────────────────────────────────────────────────
@app.get("/perdidas")
@requiere_ingreso
def perdidas():
    inicio, titulo = _mes_de(request.args.get("mes"))
    fin = (inicio + timedelta(days=32)).replace(day=1)
    filas = db().execute("""
        SELECT l.id, l.quantity, l.unit_cost, l.total_cost, l.loss_date, l.reason, l.loss_type,
               l.notes, COALESCE(p.name, 'Producto eliminado') AS producto
          FROM losses l LEFT JOIN products p ON p.id = l.product_id
         WHERE l.loss_date >= ? AND l.loss_date < ? ORDER BY l.loss_date DESC, l.id DESC""",
                         (inicio.isoformat(), fin.isoformat())).fetchall()
    por_tipo = {}
    for f in filas:
        por_tipo[f["loss_type"]] = por_tipo.get(f["loss_type"], 0) + (f["total_cost"] or 0)
    anterior, siguiente = _navegacion_mes(inicio)
    return render_template("perdidas.html", perdidas=filas, titulo=titulo, por_tipo=por_tipo,
                           total=sum(f["total_cost"] or 0 for f in filas), anterior=anterior,
                           siguiente=siguiente, aviso=session.pop("aviso_perdida", None))


@app.route("/perdida/nueva", methods=["GET", "POST"])
@requiere_ingreso
def perdida_nueva():
    conn = db()
    productos = [{"id": f[0], "n": f[1], "c": f[2] or 0, "s": f[3] or 0} for f in conn.execute(
        "SELECT id, name, cost_price, stock FROM products WHERE stock > 0 ORDER BY name COLLATE NOCASE")]
    def formulario(error=None, datos=None):
        return render_template("perdida_form.html", productos=_json_seguro(productos), tipos=TIPOS_PERDIDA,
                               d=datos or {"fecha": date.today().isoformat(), "tipo": "Vencimiento"},
                               error=error, codigo=_codigo_unico("perdida_codigo"))
    if request.method == "GET":
        return formulario()
    _revisar_csrf()
    if not _codigo_valido("perdida_codigo"):
        return redirect(url_for("perdidas"))
    f = request.form
    try:
        registrar_perdida(conn, int(f.get("producto") or 0), _leer_decimal(f.get("cantidad")),
                          float(_leer_monto(f.get("costo"))), _fecha_form("fecha", date.today()),
                          f.get("motivo"), f.get("tipo"), f.get("notas"), _usuario_admin(conn))
        conn.commit()
    except ValueError as e:
        conn.rollback()
        return formulario(str(e), f)
    session["aviso_perdida"] = "Pérdida registrada; se descontó del stock."
    return redirect(url_for("perdidas"))


@app.post("/perdida/<int:loss_id>/eliminar")
@requiere_ingreso
def perdida_eliminar(loss_id):
    _revisar_csrf()
    conn = db()
    try:
        eliminar_perdida(conn, loss_id)
        conn.commit()
        session["aviso_perdida"] = "Pérdida eliminada; la cantidad volvió al stock."
    except ValueError as e:
        conn.rollback()
        session["aviso_perdida"] = str(e)
    return redirect(url_for("perdidas", mes=request.form.get("mes")))


# ── Caja ─────────────────────────────────────────────────────────────────────
@app.get("/caja")
@requiere_ingreso
def caja():
    """Lo mismo que la ventana de caja del PC: ventas de contado pagadas y
    abonos de clientes, por día, y el historial de los últimos 30 días."""
    try:
        dia = date.fromisoformat(request.args.get("dia", ""))
    except ValueError:
        dia = date.today()
    conn = db()
    movimientos = [
        {"tipo": "Venta contado", "texto": f"Venta #{f['id']}", "monto": f["total"],
         "hora": f["created_at"], "venta": f["id"]}
        for f in conn.execute("""
            SELECT id, total, created_at FROM sales
             WHERE DATE(created_at) = ? AND payment_method = 'cash' AND status = 'paid'""",
                              (dia.isoformat(),))]
    movimientos += [
        {"tipo": "Abono cliente", "texto": f"{f['nombre']} — {f['description']}",
         "monto": abs(f["amount"]), "hora": f["created_at"], "cliente": f["client_id"]}
        for f in conn.execute("""
            SELECT ct.amount, ct.description, ct.created_at, ct.client_id, c.name AS nombre
              FROM client_transactions ct LEFT JOIN clients c ON c.id = ct.client_id
             WHERE DATE(ct.created_at) = ? AND ct.transaction_type = 'credit'""", (dia.isoformat(),))]
    movimientos.sort(key=lambda m: m["hora"])
    contado = sum(m["monto"] for m in movimientos if m["tipo"] == "Venta contado")
    abonos = sum(m["monto"] for m in movimientos if m["tipo"] == "Abono cliente")

    desde = (date.today() - timedelta(days=30)).isoformat()
    por_dia = {}
    for fecha, monto in conn.execute("""
            SELECT DATE(created_at), SUM(total) FROM sales
             WHERE payment_method = 'cash' AND status = 'paid' AND DATE(created_at) >= ?
             GROUP BY DATE(created_at)""", (desde,)):
        por_dia.setdefault(fecha, [0.0, 0.0])[0] = monto or 0
    for fecha, monto in conn.execute("""
            SELECT DATE(created_at), SUM(ABS(amount)) FROM client_transactions
             WHERE transaction_type = 'credit' AND DATE(created_at) >= ?
             GROUP BY DATE(created_at)""", (desde,)):
        por_dia.setdefault(fecha, [0.0, 0.0])[1] = monto or 0
    historial = [{"fecha": f, "contado": v[0], "abonos": v[1], "total": v[0] + v[1]}
                 for f, v in sorted(por_dia.items(), reverse=True)]
    return render_template(
        "caja.html", dia=_dia_largo(dia), es_hoy=dia == date.today(), movimientos=movimientos,
        contado=contado, abonos=abonos, anterior=(dia - timedelta(days=1)).isoformat(),
        siguiente=(dia + timedelta(days=1)).isoformat() if dia < date.today() else None,
        historial=historial)
