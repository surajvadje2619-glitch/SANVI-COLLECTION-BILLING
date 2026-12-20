import csv
import io
import json
import os
import socket
import sqlite3
import tempfile
from datetime import date, datetime, timedelta
from flask import Flask, Response, jsonify, redirect, render_template, request, send_file, url_for

import db

app = Flask(__name__)
app.secret_key = "sanvi-collection-secret-key"

# Ensure database is initialized on startup
db.init_db()


@app.context_processor
def inject_globals():
    conn = db.get_conn()
    settings = db.get_settings(conn)
    low_stock_count = conn.execute(
        "SELECT COUNT(*) FROM variants WHERE status='Active' AND min_stock > 0 AND stock_qty <= min_stock"
    ).fetchone()[0]
    conn.close()
    return {
        "settings": settings,
        "low_stock_count": low_stock_count,
        "today_str": date.today().isoformat(),
        "endpoint": request.endpoint or "",
    }


def parse_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def parse_int(val, default=0):
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Global Search API (Ctrl+K)
# ---------------------------------------------------------------------------
@app.route("/api/search")
def api_search():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"products": [], "parties": [], "invoices": []})
    like = f"%{q}%"
    conn = db.get_conn()
    products = [
        dict(r)
        for r in conn.execute(
            """SELECT v.id, v.style_id, v.item_code, v.barcode, v.size, v.colour,
                      v.mrp, v.retail_price, v.stock_qty, s.name AS style_name, s.hsn_code, s.gst_rate
               FROM variants v
               JOIN styles s ON s.id = v.style_id
               WHERE v.item_code LIKE ? OR v.barcode LIKE ? OR s.name LIKE ? OR s.style_code LIKE ?
               LIMIT 10""",
            (like, like, like, like),
        ).fetchall()
    ]
    parties = [
        dict(r)
        for r in conn.execute(
            "SELECT id, name, party_type, phone, balance FROM parties WHERE name LIKE ? OR phone LIKE ? LIMIT 6",
            (like, like),
        ).fetchall()
    ]
    invoices = [
        dict(r)
        for r in conn.execute(
            "SELECT id, invoice_no, invoice_date, party_name, grand_total FROM sales_invoices WHERE invoice_no LIKE ? OR party_name LIKE ? LIMIT 6",
            (like, like),
        ).fetchall()
    ]
    conn.close()
    return jsonify({"products": products, "parties": parties, "invoices": invoices})


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@app.route("/")
def dashboard():
    conn = db.get_conn()
    today = date.today().isoformat()
    month_start = date.today().replace(day=1).isoformat()

    total_products = conn.execute("SELECT COUNT(*) FROM variants").fetchone()[0]
    active_products = conn.execute("SELECT COUNT(*) FROM variants WHERE status='Active'").fetchone()[0]
    total_stock_qty = conn.execute("SELECT COALESCE(SUM(stock_qty), 0) FROM variants").fetchone()[0]
    total_stock_val = conn.execute(
        "SELECT COALESCE(SUM(stock_qty * cost_price), 0) FROM variants"
    ).fetchone()[0]

    today_sales_row = conn.execute(
        "SELECT COALESCE(SUM(grand_total), 0) AS total, COUNT(*) AS cnt FROM sales_invoices WHERE invoice_date=?",
        (today,),
    ).fetchone()
    today_purch_row = conn.execute(
        "SELECT COALESCE(SUM(grand_total), 0) AS total, COUNT(*) AS cnt FROM purchase_bills WHERE bill_date=?",
        (today,),
    ).fetchone()

    receivables = conn.execute(
        "SELECT COALESCE(SUM(balance), 0) FROM parties WHERE balance > 0"
    ).fetchone()[0]
    payables = conn.execute(
        "SELECT COALESCE(SUM(ABS(balance)), 0) FROM parties WHERE balance < 0"
    ).fetchone()[0]

    # Monthly financials
    month_sales = conn.execute(
        "SELECT COALESCE(SUM(grand_total), 0) AS grand, COALESCE(SUM(subtotal), 0) AS net, COALESCE(SUM(tax_total), 0) AS tax FROM sales_invoices WHERE invoice_date >= ?",
        (month_start,),
    ).fetchone()
    month_cogs = conn.execute(
        """SELECT COALESCE(SUM(si.qty * COALESCE(v.cost_price, 0)), 0)
           FROM sales_items si
           JOIN sales_invoices inv ON inv.id = si.invoice_id
           LEFT JOIN variants v ON v.id = si.variant_id
           WHERE inv.invoice_date >= ?""",
        (month_start,),
    ).fetchone()[0]
    month_expenses = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE expense_date >= ?",
        (month_start,),
    ).fetchone()[0]
    month_itc = conn.execute(
        "SELECT COALESCE(SUM(tax_total), 0) FROM purchase_bills WHERE bill_date >= ?",
        (month_start,),
    ).fetchone()[0]

    gross_profit = month_sales["net"] - month_cogs
    net_profit = gross_profit - month_expenses
    output_gst = month_sales["tax"]
    net_gst = output_gst - month_itc

    # Last 30 days chart data
    start_30 = (date.today() - timedelta(days=29)).isoformat()
    sales_by_day = {
        r["d"]: r["t"]
        for r in conn.execute(
            "SELECT invoice_date AS d, COALESCE(SUM(grand_total), 0) AS t FROM sales_invoices WHERE invoice_date >= ? GROUP BY invoice_date",
            (start_30,),
        ).fetchall()
    }
    purch_by_day = {
        r["d"]: r["t"]
        for r in conn.execute(
            "SELECT bill_date AS d, COALESCE(SUM(grand_total), 0) AS t FROM purchase_bills WHERE bill_date >= ? GROUP BY bill_date",
            (start_30,),
        ).fetchall()
    }
    chart_labels, chart_sales, chart_purch = [], [], []
    for i in range(29, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        chart_labels.append(d[5:])
        chart_sales.append(round(sales_by_day.get(d, 0), 2))
        chart_purch.append(round(purch_by_day.get(d, 0), 2))

    top_selling = conn.execute(
        """SELECT si.item_name, si.item_code, COALESCE(SUM(si.qty), 0) AS qty, COALESCE(SUM(si.total), 0) AS amt
           FROM sales_items si
           JOIN sales_invoices inv ON inv.id = si.invoice_id
           WHERE inv.invoice_date >= ?
           GROUP BY si.item_code, si.item_name
           ORDER BY amt DESC LIMIT 5""",
        (start_30,),
    ).fetchall()

    conn.close()
    return render_template(
        "dashboard.html",
        total_products=total_products,
        active_products=active_products,
        total_stock_qty=total_stock_qty,
        total_stock_val=total_stock_val,
        today_sales=today_sales_row["total"],
        today_sales_cnt=today_sales_row["cnt"],
        today_purch=today_purch_row["total"],
        today_purch_cnt=today_purch_row["cnt"],
        receivables=receivables,
        payables=payables,
        gross_profit=gross_profit,
        month_net_rev=month_sales["net"],
        net_profit=net_profit,
        month_expenses=month_expenses,
        output_gst=output_gst,
        month_itc=month_itc,
        net_gst=net_gst,
        chart_labels=chart_labels,
        chart_sales=chart_sales,
        chart_purch=chart_purch,
        top_selling=top_selling,
    )


# ---------------------------------------------------------------------------
# Billing Counter (POS)
# ---------------------------------------------------------------------------
@app.route("/billing")
def billing():
    conn = db.get_conn()
    variants = [
        dict(r)
        for r in conn.execute(
            """SELECT v.id, v.item_code, v.barcode, v.size, v.colour, v.mrp, v.retail_price,
                      v.stock_qty, s.name AS style_name, s.hsn_code, s.gst_rate, s.prices_include_gst
               FROM variants v
               JOIN styles s ON s.id = v.style_id
               WHERE v.status='Active' AND s.status='Active'
               ORDER BY s.name, v.id"""
        ).fetchall()
    ]
    for v in variants:
        v["effective_gst"] = db.effective_gst_rate(
            conn, v["hsn_code"], v["retail_price"] or v["mrp"], v["gst_rate"]
        )
    parties = [
        dict(r)
        for r in conn.execute(
            "SELECT id, name, phone, gstin, state FROM parties WHERE party_type IN ('Customer', 'Both') ORDER BY id"
        ).fetchall()
    ]
    settings = db.get_settings(conn)
    next_inv = f"{settings.get('invoice_prefix', 'SC-')}{int(settings.get('next_invoice_num', '1')):04d}"
    conn.close()
    scan_url = get_scan_url()
    return render_template("billing.html", variants=variants, parties=parties, next_inv=next_inv, scan_url=scan_url)


@app.route("/api/billing/checkout", methods=["POST"])
def api_billing_checkout():
    data = request.get_json(force=True)
    items = data.get("items") or []
    if not items:
        return jsonify({"ok": False, "error": "Cart is empty"}), 400

    conn = db.get_conn()
    settings = db.get_settings(conn)
    inv_num = int(settings.get("next_invoice_num", "1"))
    invoice_no = f"{settings.get('invoice_prefix', 'SC-')}{inv_num:04d}"
    invoice_date = data.get("invoice_date") or date.today().isoformat()
    party_id = data.get("party_id") or None
    party_name = "Walk-in Customer"
    if party_id:
        p = conn.execute("SELECT name FROM parties WHERE id=?", (party_id,)).fetchone()
        if p:
            party_name = p["name"]

    payment_mode = data.get("payment_mode") or "Cash"
    notes = data.get("notes") or ""
    now = datetime.now().isoformat(timespec="seconds")

    subtotal = 0.0
    discount_total = 0.0
    tax_total = 0.0
    grand_total = 0.0
    line_rows = []

    for item in items:
        vid = item.get("variant_id")
        qty = parse_float(item.get("qty"), 1)
        rate = parse_float(item.get("rate"), 0)
        disc = parse_float(item.get("discount"), 0)
        v = conn.execute(
            """SELECT v.*, s.name AS style_name, s.hsn_code, s.gst_rate, s.prices_include_gst
               FROM variants v JOIN styles s ON s.id = v.style_id WHERE v.id=?""",
            (vid,),
        ).fetchone()
        if not v:
            continue
        gst_rate = db.effective_gst_rate(conn, v["hsn_code"], rate, v["gst_rate"])
        line_gross = max(0.0, qty * rate - disc)
        if v["prices_include_gst"]:
            taxable = line_gross / (1 + gst_rate / 100.0) if gst_rate > 0 else line_gross
            tax = line_gross - taxable
            total = line_gross
        else:
            taxable = line_gross
            tax = taxable * (gst_rate / 100.0)
            total = taxable + tax

        cgst = round(tax / 2.0, 2)
        sgst = round(tax / 2.0, 2)
        taxable = round(taxable, 2)
        total = round(total, 2)

        subtotal += taxable
        discount_total += disc
        tax_total += cgst + sgst
        grand_total += total

        desc = v["style_name"]
        if v["size"] or v["colour"]:
            desc += f" ({' / '.join(x for x in [v['size'], v['colour']] if x)})"

        line_rows.append(
            (vid, v["item_code"], desc, v["hsn_code"], qty, v["mrp"], rate, disc, taxable, gst_rate, cgst, sgst, total)
        )

    subtotal = round(subtotal, 2)
    tax_total = round(tax_total, 2)
    cgst_total = round(tax_total / 2.0, 2)
    sgst_total = round(tax_total - cgst_total, 2)
    grand_total = round(grand_total, 2)
    paid_amount = 0.0 if payment_mode == "Credit" else grand_total
    status = "Unpaid" if payment_mode == "Credit" else "Paid"

    cur = conn.cursor()
    cur.execute(
        """INSERT INTO sales_invoices
           (invoice_no, invoice_date, party_id, party_name, payment_mode, subtotal, discount_total,
            tax_total, cgst_total, sgst_total, igst_total, grand_total, paid_amount, status, notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
        (
            invoice_no,
            invoice_date,
            party_id,
            party_name,
            payment_mode,
            subtotal,
            round(discount_total, 2),
            tax_total,
            cgst_total,
            sgst_total,
            grand_total,
            paid_amount,
            status,
            notes,
            now,
        ),
    )
    inv_id = cur.lastrowid

    for row in line_rows:
        vid, item_code, desc, hsn_code, qty, mrp, rate, disc, taxable, gst_rate, cgst, sgst, total = row
        cur.execute(
            """INSERT INTO sales_items
               (invoice_id, variant_id, item_code, item_name, hsn_code, qty, mrp, rate, discount,
                taxable_value, gst_rate, cgst, sgst, total)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (inv_id, vid, item_code, desc, hsn_code, qty, mrp, rate, disc, taxable, gst_rate, cgst, sgst, total),
        )
        cur.execute("UPDATE variants SET stock_qty = stock_qty - ? WHERE id=?", (qty, vid))
        cur.execute(
            """INSERT INTO stock_ledger (variant_id, ref_type, ref_id, ref_no, qty_in, qty_out, rate, notes, created_at)
               VALUES (?, 'Sale', ?, ?, 0, ?, ?, ?, ?)""",
            (vid, inv_id, invoice_no, qty, rate, f"Sold to {party_name}", now),
        )

    if payment_mode == "Credit" and party_id:
        cur.execute("UPDATE parties SET balance = balance + ? WHERE id=?", (grand_total, party_id))
    elif paid_amount > 0:
        acc = "Cash" if payment_mode == "Cash" else "Bank / UPI"
        cur.execute(
            """INSERT INTO account_transactions (txn_date, txn_type, account_name, party_id, party_name, amount, reference, notes, created_at)
               VALUES (?, 'Receipt', ?, ?, ?, ?, ?, 'POS Sale', ?)""",
            (invoice_date, acc, party_id, party_name, paid_amount, invoice_no, now),
        )

    cur.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('next_invoice_num', ?)",
        (str(inv_num + 1),),
    )
    db.log_activity(
        conn,
        "invoice",
        inv_id,
        "create",
        f"Created invoice {invoice_no} for {party_name} (₹{grand_total:.2f})",
        {"invoice_no": invoice_no, "party": party_name, "mode": payment_mode, "grand_total": grand_total},
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "invoice_id": inv_id, "invoice_no": invoice_no})


# ---------------------------------------------------------------------------
# Day-end Closing
# ---------------------------------------------------------------------------
@app.route("/day-end", methods=["GET", "POST"])
def day_end():
    conn = db.get_conn()
    target_date = request.args.get("date") or date.today().isoformat()
    if request.method == "POST":
        closing_date = request.form.get("closing_date") or date.today().isoformat()
        opening_cash = parse_float(request.form.get("opening_cash"))
        actual_cash = parse_float(request.form.get("actual_cash"))
        notes = request.form.get("notes") or ""

        sales_by_mode = dict(
            conn.execute(
                "SELECT payment_mode, COALESCE(SUM(grand_total), 0) FROM sales_invoices WHERE invoice_date=? GROUP BY payment_mode",
                (closing_date,),
            ).fetchall()
        )
        cash_sales = sales_by_mode.get("Cash", 0.0)
        upi_sales = sales_by_mode.get("UPI", 0.0)
        card_sales = sales_by_mode.get("Card", 0.0)
        credit_sales = sales_by_mode.get("Credit", 0.0)
        cash_expenses = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE expense_date=? AND payment_mode='Cash'",
            (closing_date,),
        ).fetchone()[0]
        expected_cash = opening_cash + cash_sales - cash_expenses
        variance = actual_cash - expected_cash
        now = datetime.now().isoformat(timespec="seconds")

        conn.execute(
            """INSERT OR REPLACE INTO day_end_closings
               (closing_date, opening_cash, cash_sales, upi_sales, card_sales, credit_sales,
                cash_expenses, expected_cash, actual_cash, variance, notes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                closing_date,
                opening_cash,
                cash_sales,
                upi_sales,
                card_sales,
                credit_sales,
                cash_expenses,
                expected_cash,
                actual_cash,
                variance,
                notes,
                now,
            ),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("day_end", date=closing_date))

    sales_by_mode = dict(
        conn.execute(
            "SELECT payment_mode, COALESCE(SUM(grand_total), 0) FROM sales_invoices WHERE invoice_date=? GROUP BY payment_mode",
            (target_date,),
        ).fetchall()
    )
    cash_expenses = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE expense_date=? AND payment_mode='Cash'",
        (target_date,),
    ).fetchone()[0]
    existing = conn.execute(
        "SELECT * FROM day_end_closings WHERE closing_date=?", (target_date,)
    ).fetchone()
    history = conn.execute(
        "SELECT * FROM day_end_closings ORDER BY closing_date DESC LIMIT 15"
    ).fetchall()
    conn.close()
    return render_template(
        "day_end.html",
        target_date=target_date,
        cash_sales=sales_by_mode.get("Cash", 0.0),
        upi_sales=sales_by_mode.get("UPI", 0.0),
        card_sales=sales_by_mode.get("Card", 0.0),
        credit_sales=sales_by_mode.get("Credit", 0.0),
        cash_expenses=cash_expenses,
        existing=existing,
        history=history,
    )


# ---------------------------------------------------------------------------
# Products & Styles
# ---------------------------------------------------------------------------
@app.route("/products")
def products():
    q = (request.args.get("q") or "").strip()
    conn = db.get_conn()
    sql = """SELECT v.*, s.style_code, s.name AS style_name, s.category, s.brand, s.unit, s.hsn_code, s.gst_rate
             FROM variants v JOIN styles s ON s.id = v.style_id"""
    params = []
    if q:
        sql += " WHERE v.item_code LIKE ? OR v.barcode LIKE ? OR s.name LIKE ? OR s.category LIKE ?"
        like = f"%{q}%"
        params = [like, like, like, like]
    sql += " ORDER BY s.id DESC, v.id ASC"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return render_template("products.html", products=rows, q=q)


@app.route("/styles")
def styles():
    conn = db.get_conn()
    rows = conn.execute(
        """SELECT s.*, COUNT(v.id) AS variant_count, COALESCE(SUM(v.stock_qty), 0) AS total_stock
           FROM styles s LEFT JOIN variants v ON v.style_id = s.id
           GROUP BY s.id ORDER BY s.id DESC"""
    ).fetchall()
    conn.close()
    return render_template("styles.html", styles=rows)


@app.route("/styles/new", methods=["GET", "POST"])
@app.route("/styles/<int:style_id>", methods=["GET", "POST"])
def style_edit(style_id=None):
    conn = db.get_conn()
    if request.method == "POST":
        data = request.get_json(force=True)
        now = datetime.now().isoformat(timespec="seconds")
        style_code = (data.get("style_code") or "").strip()
        name = (data.get("name") or "").strip()
        if not name:
            conn.close()
            return jsonify({"ok": False, "error": "Style Name is required"}), 400

        if not style_code:
            num = int(db.get_settings(conn).get("next_style_num", "10"))
            style_code = f"ST-{num:04d}"
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('next_style_num', ?)",
                (str(num + 1),),
            )

        selected_sizes = data.get("selected_sizes") or []
        selected_colours = data.get("selected_colours") or []

        if style_id is None:
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO styles
                   (style_code, name, tag_description, kind, category, brand, unit, status,
                    hsn_code, gst_rate, prices_include_gst, size_set, selected_sizes_json,
                    selected_colours_json, remarks, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    style_code,
                    name,
                    (data.get("tag_description") or "")[:24],
                    data.get("kind") or "Garment",
                    data.get("category") or "Kurti",
                    data.get("brand") or "General",
                    data.get("unit") or "Pcs",
                    data.get("status") or "Active",
                    data.get("hsn_code") or "",
                    parse_float(data.get("gst_rate"), 5.0),
                    1 if data.get("prices_include_gst") else 0,
                    data.get("size_set") or "Women's tops",
                    json.dumps(selected_sizes),
                    json.dumps(selected_colours),
                    data.get("remarks") or "",
                    now,
                ),
            )
            style_id = cur.lastrowid
        else:
            conn.execute(
                """UPDATE styles SET style_code=?, name=?, tag_description=?, kind=?, category=?,
                   brand=?, unit=?, status=?, hsn_code=?, gst_rate=?, prices_include_gst=?,
                   size_set=?, selected_sizes_json=?, selected_colours_json=?, remarks=?
                   WHERE id=?""",
                (
                    style_code,
                    name,
                    (data.get("tag_description") or "")[:24],
                    data.get("kind") or "Garment",
                    data.get("category") or "Kurti",
                    data.get("brand") or "General",
                    data.get("unit") or "Pcs",
                    data.get("status") or "Active",
                    data.get("hsn_code") or "",
                    parse_float(data.get("gst_rate"), 5.0),
                    1 if data.get("prices_include_gst") else 0,
                    data.get("size_set") or "Women's tops",
                    json.dumps(selected_sizes),
                    json.dumps(selected_colours),
                    data.get("remarks") or "",
                    style_id,
                ),
            )

        # Upsert variants
        variants_in = data.get("variants") or []
        keep_ids = []
        for v in variants_in:
            vid = v.get("id")
            item_code = (v.get("item_code") or "").strip()
            barcode = (v.get("barcode") or "").strip() or db.next_barcode(conn)
            size = v.get("size") or ""
            colour = v.get("colour") or ""
            mrp = parse_float(v.get("mrp"))
            retail_price = parse_float(v.get("retail_price"), mrp)
            cost_price = parse_float(v.get("cost_price"))
            opening_stock = parse_float(v.get("opening_stock"))
            stock_qty = parse_float(v.get("stock_qty"), opening_stock)
            min_stock = parse_float(v.get("min_stock"))
            v_status = v.get("status") or "Active"

            if vid:
                conn.execute(
                    """UPDATE variants SET item_code=?, barcode=?, size=?, colour=?, mrp=?,
                       retail_price=?, cost_price=?, opening_stock=?, stock_qty=?, min_stock=?, status=?
                       WHERE id=? AND style_id=?""",
                    (
                        item_code,
                        barcode,
                        size,
                        colour,
                        mrp,
                        retail_price,
                        cost_price,
                        opening_stock,
                        stock_qty,
                        min_stock,
                        v_status,
                        vid,
                        style_id,
                    ),
                )
                keep_ids.append(int(vid))
            else:
                cur = conn.cursor()
                cur.execute(
                    """INSERT INTO variants
                       (style_id, item_code, barcode, size, colour, mrp, retail_price, cost_price,
                        opening_stock, stock_qty, min_stock, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        style_id,
                        item_code,
                        barcode,
                        size,
                        colour,
                        mrp,
                        retail_price,
                        cost_price,
                        opening_stock,
                        stock_qty,
                        min_stock,
                        v_status,
                    ),
                )
                new_vid = cur.lastrowid
                keep_ids.append(new_vid)
                if opening_stock > 0:
                    cur.execute(
                        """INSERT INTO stock_ledger (variant_id, ref_type, ref_id, ref_no, qty_in, qty_out, rate, notes, created_at)
                           VALUES (?, 'Opening', NULL, 'OPENING', ?, 0, ?, 'Opening stock', ?)""",
                        (new_vid, opening_stock, cost_price, now),
                    )

        if keep_ids:
            placeholders = ",".join("?" for _ in keep_ids)
            conn.execute(
                f"DELETE FROM variants WHERE style_id=? AND id NOT IN ({placeholders})",
                [style_id, *keep_ids],
            )
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "style_id": style_id})

    style = None
    variants = []
    if style_id is not None:
        style_row = conn.execute("SELECT * FROM styles WHERE id=?", (style_id,)).fetchone()
        if not style_row:
            conn.close()
            return redirect(url_for("styles"))
        style = dict(style_row)
        style["selected_sizes"] = json.loads(style["selected_sizes_json"] or "[]")
        style["selected_colours"] = json.loads(style["selected_colours_json"] or "[]")
        variants = [
            dict(r)
            for r in conn.execute("SELECT * FROM variants WHERE style_id=? ORDER BY id", (style_id,)).fetchall()
        ]
    else:
        num = int(db.get_settings(conn).get("next_style_num", "10"))
        style = {
            "id": None,
            "style_code": f"ST-{num:04d}",
            "name": "",
            "tag_description": "",
            "kind": "Garment",
            "category": "Kurti",
            "brand": "General",
            "unit": "Pcs",
            "status": "Active",
            "hsn_code": "6204",
            "gst_rate": 5.0,
            "prices_include_gst": 1,
            "size_set": "Women's tops",
            "selected_sizes": ["M", "L", "XL"],
            "selected_colours": [],
            "remarks": "",
        }

    categories = [r["name"] for r in conn.execute("SELECT name FROM masters_categories ORDER BY name").fetchall()]
    brands = [r["name"] for r in conn.execute("SELECT name FROM masters_brands ORDER BY name").fetchall()]
    units = [r["name"] for r in conn.execute("SELECT name FROM masters_units ORDER BY name").fetchall()]
    size_sets = {
        r["name"]: json.loads(r["sizes_json"])
        for r in conn.execute("SELECT name, sizes_json FROM masters_size_sets ORDER BY id").fetchall()
    }
    colours = [dict(r) for r in conn.execute("SELECT name, code FROM masters_colours ORDER BY name").fetchall()]
    conn.close()
    return render_template(
        "style_edit.html",
        style=style,
        variants=variants,
        categories=categories,
        brands=brands,
        units=units,
        size_sets=size_sets,
        colours=colours,
    )


@app.route("/styles/<int:style_id>/delete", methods=["POST"])
def style_delete(style_id):
    conn = db.get_conn()
    s = conn.execute("SELECT style_code, name FROM styles WHERE id=?", (style_id,)).fetchone()
    conn.execute("DELETE FROM styles WHERE id=?", (style_id,))
    if s:
        db.log_activity(conn, "style", style_id, "delete", f"Deleted style {s['style_code']} ({s['name']})")
    conn.commit()
    conn.close()
    return redirect(url_for("styles"))


@app.route("/styles/<int:style_id>/queue-tags", methods=["POST"])
def style_queue_tags(style_id):
    conn = db.get_conn()
    variants = conn.execute("SELECT id, stock_qty FROM variants WHERE style_id=?", (style_id,)).fetchall()
    for v in variants:
        qty = max(1, int(v["stock_qty"]))
        conn.execute(
            "INSERT INTO tag_queue (variant_id, qty) VALUES (?, ?) ON CONFLICT(variant_id) DO UPDATE SET qty=?",
            (v["id"], qty, qty),
        )
    conn.commit()
    conn.close()
    return redirect(url_for("barcode_tags"))


# ---------------------------------------------------------------------------
# Barcode Tags
# ---------------------------------------------------------------------------
@app.route("/barcode-tags")
def barcode_tags():
    conn = db.get_conn()
    rows = conn.execute(
        """SELECT tq.id AS queue_id, tq.qty,
                  tq.custom_title, tq.custom_size, tq.custom_colour,
                  tq.custom_mrp, tq.custom_barcode, tq.custom_details,
                  tq.show_store, tq.show_details, tq.show_tax_note,
                  v.id AS variant_id, v.item_code, v.barcode,
                  v.size, v.colour, v.mrp, v.retail_price, v.stock_qty,
                  s.name AS style_name, s.style_code, s.tag_description,
                  s.category, s.brand, s.unit, s.hsn_code, s.remarks
           FROM tag_queue tq
           JOIN variants v ON v.id = tq.variant_id
           JOIN styles s ON s.id = v.style_id
           ORDER BY tq.id ASC"""
    ).fetchall()
    queue = []
    for row in rows:
        q = dict(row)
        default_title = q["tag_description"] or q["style_name"]
        detail_parts = []
        if q.get("brand") and q["brand"].lower() != "general":
            detail_parts.append(q["brand"])
        if q.get("category"):
            detail_parts.append(q["category"])
        if q.get("item_code"):
            detail_parts.append(q["item_code"])
        default_details = " · ".join(detail_parts)

        q["default_title"] = default_title
        q["default_details"] = default_details
        q["label_title"] = q["custom_title"] if q["custom_title"] is not None else default_title
        q["label_size"] = q["custom_size"] if q["custom_size"] is not None else (q["size"] or "")
        q["label_colour"] = q["custom_colour"] if q["custom_colour"] is not None else (q["colour"] or "")
        q["label_mrp"] = q["custom_mrp"] if q["custom_mrp"] is not None else (q["mrp"] or 0)
        q["label_barcode"] = q["custom_barcode"] if q["custom_barcode"] is not None else (q["barcode"] or "")
        q["label_details"] = q["custom_details"] if q["custom_details"] is not None else default_details
        q["is_edited"] = any(
            q[k] is not None
            for k in ("custom_title", "custom_size", "custom_colour", "custom_mrp", "custom_barcode", "custom_details")
        ) or not (q["show_store"] and q["show_details"] and q["show_tax_note"])
        queue.append(q)

    all_variants = [
        dict(r)
        for r in conn.execute(
            """SELECT v.id, v.item_code, v.barcode, v.size, v.colour, v.mrp, v.stock_qty, s.name AS style_name
               FROM variants v JOIN styles s ON s.id = v.style_id ORDER BY s.name, v.id"""
        ).fetchall()
    ]
    conn.close()
    return render_template("barcode_tags.html", queue=queue, all_variants=all_variants)


@app.route("/api/barcode-tags/action", methods=["POST"])
def api_barcode_tags_action():
    data = request.get_json(force=True)
    action = data.get("action")
    conn = db.get_conn()
    if action == "add":
        vid = data.get("variant_id")
        v = conn.execute("SELECT stock_qty FROM variants WHERE id=?", (vid,)).fetchone()
        if v:
            qty = max(1, int(v["stock_qty"] or 1))
            conn.execute(
                "INSERT INTO tag_queue (variant_id, qty) VALUES (?, ?) ON CONFLICT(variant_id) DO UPDATE SET qty=?",
                (vid, qty, qty),
            )
    elif action == "update_qty":
        qid = data.get("queue_id")
        qty = max(1, parse_int(data.get("qty"), 1))
        conn.execute("UPDATE tag_queue SET qty=? WHERE id=?", (qty, qid))
    elif action == "update_label":
        qid = data.get("queue_id")
        custom_mrp = data.get("custom_mrp")
        mrp_val = parse_float(custom_mrp) if custom_mrp not in (None, "") else None
        conn.execute(
            """UPDATE tag_queue
               SET custom_title=?, custom_size=?, custom_colour=?,
                   custom_mrp=?, custom_barcode=?, custom_details=?,
                   show_store=?, show_details=?, show_tax_note=?
               WHERE id=?""",
            (
                (data.get("custom_title") or "").strip(),
                (data.get("custom_size") or "").strip(),
                (data.get("custom_colour") or "").strip(),
                mrp_val,
                (data.get("custom_barcode") or "").strip(),
                (data.get("custom_details") or "").strip(),
                1 if data.get("show_store", True) else 0,
                1 if data.get("show_details", True) else 0,
                1 if data.get("show_tax_note", True) else 0,
                qid,
            ),
        )
    elif action == "reset_label":
        qid = data.get("queue_id")
        conn.execute(
            """UPDATE tag_queue
               SET custom_title=NULL, custom_size=NULL, custom_colour=NULL,
                   custom_mrp=NULL, custom_barcode=NULL, custom_details=NULL,
                   show_store=1, show_details=1, show_tax_note=1
               WHERE id=?""",
            (qid,),
        )
    elif action == "log_print":
        settings_map = db.get_settings(conn)
        printer_name = settings_map.get("tag_printer_name", "")
        now = datetime.now().isoformat(timespec="seconds")
        rows = conn.execute(
            """SELECT tq.*, v.barcode, v.size, v.colour, v.mrp,
                      s.name AS style_name, s.tag_description, s.brand, s.category, v.item_code
               FROM tag_queue tq
               JOIN variants v ON v.id = tq.variant_id
               JOIN styles s ON s.id = v.style_id"""
        ).fetchall()
        total_tags = 0
        for r in rows:
            title = r["custom_title"] if r["custom_title"] is not None else (r["tag_description"] or r["style_name"])
            size = r["custom_size"] if r["custom_size"] is not None else (r["size"] or "")
            colour = r["custom_colour"] if r["custom_colour"] is not None else (r["colour"] or "")
            mrp = r["custom_mrp"] if r["custom_mrp"] is not None else (r["mrp"] or 0)
            barcode = r["custom_barcode"] if r["custom_barcode"] is not None else (r["barcode"] or "")
            details = r["custom_details"] if r["custom_details"] is not None else " · ".join(
                p for p in [r["brand"] if (r["brand"] or "").lower() != "general" else "", r["category"], r["item_code"]] if p
            )
            qty = max(1, int(r["qty"] or 1))
            total_tags += qty
            conn.execute(
                """INSERT INTO tag_print_logs
                   (variant_id, barcode, label_title, label_size, label_colour, label_mrp, label_details, qty_printed, printer_name, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (r["variant_id"], barcode, title, size, colour, mrp, details, qty, printer_name, now),
            )
        if total_tags > 0:
            db.log_activity(conn, "label", None, "print", f"Printed {total_tags} barcode tag(s) across {len(rows)} item(s)")
    elif action == "remove":
        conn.execute("DELETE FROM tag_queue WHERE id=?", (data.get("queue_id"),))
    elif action == "one_per_stock":
        rows = conn.execute(
            "SELECT tq.id, v.stock_qty FROM tag_queue tq JOIN variants v ON v.id = tq.variant_id"
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE tag_queue SET qty=? WHERE id=?", (max(1, int(r["stock_qty"])), r["id"]))
    elif action == "one_each":
        conn.execute("UPDATE tag_queue SET qty=1")
    elif action == "clear":
        conn.execute("DELETE FROM tag_queue")
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Stock
# ---------------------------------------------------------------------------
@app.route("/stock", methods=["GET", "POST"])
def stock():
    conn = db.get_conn()
    if request.method == "POST":
        vid = parse_int(request.form.get("variant_id"))
        adj_type = request.form.get("adj_type") or "Add"
        qty = parse_float(request.form.get("qty"))
        notes = request.form.get("notes") or "Manual adjustment"
        now = datetime.now().isoformat(timespec="seconds")
        if vid and qty > 0:
            v = conn.execute("SELECT cost_price FROM variants WHERE id=?", (vid,)).fetchone()
            rate = v["cost_price"] if v else 0
            if adj_type == "Add":
                conn.execute("UPDATE variants SET stock_qty = stock_qty + ? WHERE id=?", (qty, vid))
                conn.execute(
                    "INSERT INTO stock_ledger (variant_id, ref_type, ref_no, qty_in, qty_out, rate, notes, created_at) VALUES (?, 'Adjustment', 'ADJ', ?, 0, ?, ?, ?)",
                    (vid, qty, rate, notes, now),
                )
            else:
                conn.execute("UPDATE variants SET stock_qty = stock_qty - ? WHERE id=?", (qty, vid))
                conn.execute(
                    "INSERT INTO stock_ledger (variant_id, ref_type, ref_no, qty_in, qty_out, rate, notes, created_at) VALUES (?, 'Adjustment', 'ADJ', 0, ?, ?, ?, ?)",
                    (vid, qty, rate, notes, now),
                )
            conn.commit()
        conn.close()
        return redirect(url_for("stock"))

    tab = request.args.get("tab") or "register"
    variants = conn.execute(
        """SELECT v.*, s.name AS style_name, s.category, s.unit
           FROM variants v JOIN styles s ON s.id = v.style_id
           ORDER BY s.name, v.id"""
    ).fetchall()
    ledger = conn.execute(
        """SELECT sl.*, v.item_code, v.size, v.colour, s.name AS style_name
           FROM stock_ledger sl
           JOIN variants v ON v.id = sl.variant_id
           JOIN styles s ON s.id = v.style_id
           ORDER BY sl.id DESC LIMIT 100"""
    ).fetchall()
    low_stock = [v for v in variants if v["min_stock"] > 0 and v["stock_qty"] <= v["min_stock"]]
    conn.close()
    return render_template("stock.html", tab=tab, variants=variants, ledger=ledger, low_stock=low_stock)


# ---------------------------------------------------------------------------
# Sales & Billing
# ---------------------------------------------------------------------------
@app.route("/sales")
def sales():
    conn = db.get_conn()
    invoices = conn.execute("SELECT * FROM sales_invoices ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("sales.html", invoices=invoices)


@app.route("/sales/<int:inv_id>/print")
def invoice_print(inv_id):
    conn = db.get_conn()
    inv = conn.execute("SELECT * FROM sales_invoices WHERE id=?", (inv_id,)).fetchone()
    if not inv:
        conn.close()
        return redirect(url_for("sales"))
    items = conn.execute("SELECT * FROM sales_items WHERE invoice_id=?", (inv_id,)).fetchall()
    party = (
        conn.execute("SELECT * FROM parties WHERE id=?", (inv["party_id"],)).fetchone()
        if inv["party_id"]
        else None
    )
    conn.close()
    return render_template("invoice_print.html", inv=inv, items=items, party=party)


# ---------------------------------------------------------------------------
# Purchases & Expenses
# ---------------------------------------------------------------------------
@app.route("/purchases", methods=["GET", "POST"])
def purchases():
    conn = db.get_conn()
    if request.method == "POST":
        form_type = request.form.get("form_type")
        now = datetime.now().isoformat(timespec="seconds")
        if form_type == "expense":
            exp_date = request.form.get("expense_date") or date.today().isoformat()
            cat = request.form.get("category") or "General"
            desc = request.form.get("description") or ""
            amount = parse_float(request.form.get("amount"))
            mode = request.form.get("payment_mode") or "Cash"
            party_name = request.form.get("party_name") or ""
            gst_amt = parse_float(request.form.get("gst_amount"))
            conn.execute(
                """INSERT INTO expenses (expense_date, category, description, amount, payment_mode, party_name, gst_amount, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (exp_date, cat, desc, amount, mode, party_name, gst_amt, now),
            )
            acc = "Cash" if mode == "Cash" else "Bank / UPI"
            conn.execute(
                """INSERT INTO account_transactions (txn_date, txn_type, account_name, party_name, amount, reference, notes, created_at)
                   VALUES (?, 'Payment', ?, ?, ?, 'EXP', ?, ?)""",
                (exp_date, acc, party_name or cat, amount, desc, now),
            )
            conn.commit()
        conn.close()
        return redirect(url_for("purchases", tab="expenses" if form_type == "expense" else "bills"))

    tab = request.args.get("tab") or "bills"
    bills = conn.execute("SELECT * FROM purchase_bills ORDER BY id DESC").fetchall()
    expenses = conn.execute("SELECT * FROM expenses ORDER BY id DESC").fetchall()
    suppliers = conn.execute(
        "SELECT id, name FROM parties WHERE party_type IN ('Supplier', 'Both') ORDER BY name"
    ).fetchall()
    variants = [
        dict(r)
        for r in conn.execute(
            """SELECT v.id, v.item_code, v.barcode, v.size, v.colour, v.cost_price,
                      s.name AS style_name, s.hsn_code, s.gst_rate
               FROM variants v JOIN styles s ON s.id = v.style_id ORDER BY s.name, v.id"""
        ).fetchall()
    ]
    conn.close()
    return render_template(
        "purchases.html", tab=tab, bills=bills, expenses=expenses, suppliers=suppliers, variants=variants
    )


@app.route("/api/purchases/save", methods=["POST"])
def api_purchase_save():
    data = request.get_json(force=True)
    items = data.get("items") or []
    if not items:
        return jsonify({"ok": False, "error": "No items in purchase bill"}), 400
    conn = db.get_conn()
    now = datetime.now().isoformat(timespec="seconds")
    bill_no = (data.get("bill_no") or "").strip() or f"PB-{int(datetime.now().timestamp()) % 100000}"
    bill_date = data.get("bill_date") or date.today().isoformat()
    party_id = data.get("party_id") or None
    party_name = "Cash Supplier"
    if party_id:
        p = conn.execute("SELECT name FROM parties WHERE id=?", (party_id,)).fetchone()
        if p:
            party_name = p["name"]
    payment_mode = data.get("payment_mode") or "Credit"

    subtotal = 0.0
    tax_total = 0.0
    rows = []
    for it in items:
        vid = it.get("variant_id")
        qty = parse_float(it.get("qty"), 1)
        rate = parse_float(it.get("cost_rate"), 0)
        gst_rate = parse_float(it.get("gst_rate"), 5)
        v = conn.execute(
            "SELECT v.item_code, v.size, v.colour, s.name AS style_name, s.hsn_code FROM variants v JOIN styles s ON s.id=v.style_id WHERE v.id=?",
            (vid,),
        ).fetchone()
        if not v:
            continue
        line_sub = round(qty * rate, 2)
        line_tax = round(line_sub * gst_rate / 100.0, 2)
        line_tot = round(line_sub + line_tax, 2)
        subtotal += line_sub
        tax_total += line_tax
        desc = v["style_name"]
        if v["size"] or v["colour"]:
            desc += f" ({' / '.join(x for x in [v['size'], v['colour']] if x)})"
        rows.append((vid, v["item_code"], desc, v["hsn_code"], qty, rate, gst_rate, line_tax, line_tot))

    grand_total = round(subtotal + tax_total, 2)
    paid_amount = 0.0 if payment_mode == "Credit" else grand_total
    status = "Unpaid" if payment_mode == "Credit" else "Paid"

    cur = conn.cursor()
    cur.execute(
        """INSERT INTO purchase_bills
           (bill_no, bill_date, party_id, party_name, payment_mode, subtotal, tax_total, grand_total, paid_amount, status, notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (bill_no, bill_date, party_id, party_name, payment_mode, round(subtotal, 2), round(tax_total, 2), grand_total, paid_amount, status, data.get("notes") or "", now),
    )
    bid = cur.lastrowid
    for r in rows:
        vid, ic, desc, hsn, qty, rate, gst_r, tax_a, tot = r
        cur.execute(
            """INSERT INTO purchase_items (bill_id, variant_id, item_code, item_name, hsn_code, qty, cost_rate, gst_rate, tax_amount, total)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (bid, vid, ic, desc, hsn, qty, rate, gst_r, tax_a, tot),
        )
        cur.execute("UPDATE variants SET stock_qty = stock_qty + ?, cost_price=? WHERE id=?", (qty, rate, vid))
        cur.execute(
            """INSERT INTO stock_ledger (variant_id, ref_type, ref_id, ref_no, qty_in, qty_out, rate, notes, created_at)
               VALUES (?, 'Purchase', ?, ?, ?, 0, ?, ?, ?)""",
            (vid, bid, bill_no, qty, rate, f"Purchased from {party_name}", now),
        )

    if payment_mode == "Credit" and party_id:
        cur.execute("UPDATE parties SET balance = balance - ? WHERE id=?", (grand_total, party_id))
    elif paid_amount > 0:
        acc = "Cash" if payment_mode == "Cash" else "Bank / UPI"
        cur.execute(
            """INSERT INTO account_transactions (txn_date, txn_type, account_name, party_id, party_name, amount, reference, notes, created_at)
               VALUES (?, 'Payment', ?, ?, ?, ?, ?, 'Purchase Bill', ?)""",
            (bill_date, acc, party_id, party_name, paid_amount, bill_no, now),
        )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "bill_id": bid})


# ---------------------------------------------------------------------------
# Parties & Accounts
# ---------------------------------------------------------------------------
@app.route("/parties", methods=["GET", "POST"])
def parties():
    conn = db.get_conn()
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if name:
            op = parse_float(request.form.get("opening_balance"))
            now = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """INSERT INTO parties (name, party_type, phone, gstin, address, state, opening_balance, balance, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    name,
                    request.form.get("party_type") or "Customer",
                    request.form.get("phone") or "",
                    request.form.get("gstin") or "",
                    request.form.get("address") or "",
                    request.form.get("state") or "Maharashtra",
                    op,
                    op,
                    now,
                ),
            )
            conn.commit()
        conn.close()
        return redirect(url_for("parties"))

    rows = conn.execute("SELECT * FROM parties ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("parties.html", parties=rows)


@app.route("/accounts", methods=["GET", "POST"])
def accounts():
    conn = db.get_conn()
    if request.method == "POST":
        txn_date = request.form.get("txn_date") or date.today().isoformat()
        txn_type = request.form.get("txn_type") or "Receipt"
        acc = request.form.get("account_name") or "Cash"
        party_id = request.form.get("party_id") or None
        party_name = ""
        if party_id:
            p = conn.execute("SELECT name FROM parties WHERE id=?", (party_id,)).fetchone()
            if p:
                party_name = p["name"]
        amount = parse_float(request.form.get("amount"))
        now = datetime.now().isoformat(timespec="seconds")
        if amount > 0:
            conn.execute(
                """INSERT INTO account_transactions (txn_date, txn_type, account_name, party_id, party_name, amount, reference, notes, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    txn_date,
                    txn_type,
                    acc,
                    party_id,
                    party_name,
                    amount,
                    request.form.get("reference") or "",
                    request.form.get("notes") or "",
                    now,
                ),
            )
            if party_id:
                delta = -amount if txn_type == "Receipt" else amount
                conn.execute("UPDATE parties SET balance = balance + ? WHERE id=?", (delta, party_id))
            conn.commit()
        conn.close()
        return redirect(url_for("accounts"))

    txns = conn.execute("SELECT * FROM account_transactions ORDER BY id DESC LIMIT 100").fetchall()
    cash_in = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM account_transactions WHERE account_name='Cash' AND txn_type='Receipt'").fetchone()[0]
    cash_out = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM account_transactions WHERE account_name='Cash' AND txn_type='Payment'").fetchone()[0]
    bank_in = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM account_transactions WHERE account_name!='Cash' AND txn_type='Receipt'").fetchone()[0]
    bank_out = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM account_transactions WHERE account_name!='Cash' AND txn_type='Payment'").fetchone()[0]
    party_list = conn.execute("SELECT id, name, party_type FROM parties ORDER BY name").fetchall()
    conn.close()
    return render_template(
        "accounts.html",
        txns=txns,
        cash_balance=cash_in - cash_out,
        bank_balance=bank_in - bank_out,
        parties=party_list,
    )


# ---------------------------------------------------------------------------
# GST
# ---------------------------------------------------------------------------
@app.route("/gst")
def gst():
    tab = request.args.get("tab") or "transactions"
    conn = db.get_conn()
    sales_gst = conn.execute(
        """SELECT si.*, inv.invoice_no, inv.invoice_date, inv.party_name
           FROM sales_items si JOIN sales_invoices inv ON inv.id = si.invoice_id
           ORDER BY inv.id DESC"""
    ).fetchall()
    purch_gst = conn.execute(
        """SELECT pi.*, pb.bill_no, pb.bill_date, pb.party_name
           FROM purchase_items pi JOIN purchase_bills pb ON pb.id = pi.bill_id
           ORDER BY pb.id DESC"""
    ).fetchall()
    out_summary = conn.execute(
        "SELECT COALESCE(SUM(subtotal), 0) AS taxable, COALESCE(SUM(cgst_total), 0) AS cgst, COALESCE(SUM(sgst_total), 0) AS sgst, COALESCE(SUM(tax_total), 0) AS tax FROM sales_invoices"
    ).fetchone()
    in_summary = conn.execute(
        "SELECT COALESCE(SUM(subtotal), 0) AS taxable, COALESCE(SUM(tax_total), 0) AS tax FROM purchase_bills"
    ).fetchone()
    conn.close()
    return render_template(
        "gst.html",
        tab=tab,
        sales_gst=sales_gst,
        purch_gst=purch_gst,
        out_summary=out_summary,
        in_summary=in_summary,
    )


# ---------------------------------------------------------------------------
# Masters
# ---------------------------------------------------------------------------
@app.route("/masters", methods=["GET", "POST"])
def masters():
    conn = db.get_conn()
    if request.method == "POST":
        mtype = request.form.get("mtype")
        if mtype == "category":
            conn.execute("INSERT OR IGNORE INTO masters_categories (name) VALUES (?)", (request.form.get("name").strip(),))
        elif mtype == "brand":
            conn.execute("INSERT OR IGNORE INTO masters_brands (name) VALUES (?)", (request.form.get("name").strip(),))
        elif mtype == "unit":
            conn.execute("INSERT OR IGNORE INTO masters_units (name) VALUES (?)", (request.form.get("name").strip(),))
        elif mtype == "colour":
            conn.execute(
                "INSERT OR IGNORE INTO masters_colours (name, code) VALUES (?, ?)",
                (request.form.get("name").strip(), request.form.get("code").strip().upper()[:4]),
            )
        elif mtype == "size_set":
            sizes = [s.strip() for s in (request.form.get("sizes") or "").split(",") if s.strip()]
            conn.execute(
                "INSERT OR REPLACE INTO masters_size_sets (name, sizes_json) VALUES (?, ?)",
                (request.form.get("name").strip(), json.dumps(sizes)),
            )
        elif mtype == "gst_rule":
            max_p = request.form.get("max_price")
            conn.execute(
                "INSERT INTO gst_price_rules (hsn_prefix, min_price, max_price, gst_rate) VALUES (?, ?, ?, ?)",
                (
                    request.form.get("hsn_prefix").strip(),
                    parse_float(request.form.get("min_price")),
                    parse_float(max_p) if max_p else None,
                    parse_float(request.form.get("gst_rate")),
                ),
            )
        conn.commit()
        conn.close()
        return redirect(url_for("masters"))

    categories = conn.execute("SELECT * FROM masters_categories ORDER BY name").fetchall()
    brands = conn.execute("SELECT * FROM masters_brands ORDER BY name").fetchall()
    units = conn.execute("SELECT * FROM masters_units ORDER BY name").fetchall()
    size_sets = [
        {"id": r["id"], "name": r["name"], "sizes": ", ".join(json.loads(r["sizes_json"]))}
        for r in conn.execute("SELECT * FROM masters_size_sets ORDER BY id").fetchall()
    ]
    colours = conn.execute("SELECT * FROM masters_colours ORDER BY name").fetchall()
    gst_rules = conn.execute("SELECT * FROM gst_price_rules ORDER BY hsn_prefix, min_price").fetchall()
    conn.close()
    return render_template(
        "masters.html",
        categories=categories,
        brands=brands,
        units=units,
        size_sets=size_sets,
        colours=colours,
        gst_rules=gst_rules,
    )


# ---------------------------------------------------------------------------
# Reports & Settings
# ---------------------------------------------------------------------------
def _build_report_filter(date_col="invoice_date"):
    today = date.today()
    period = (request.args.get("period") or "monthly").strip()
    sel_date = (request.args.get("date") or today.isoformat()).strip()
    sel_month = (request.args.get("month") or today.strftime("%Y-%m")).strip()
    from_date = (request.args.get("from_date") or today.replace(day=1).isoformat()).strip()
    to_date = (request.args.get("to_date") or today.isoformat()).strip()

    where_sql = "1=1"
    params = []
    label = "All Time"
    file_suffix = "all"

    if period == "daily":
        where_sql = f"{date_col} = ?"
        params = [sel_date]
        label = f"Daily ({sel_date})"
        file_suffix = f"daily_{sel_date}"
    elif period == "monthly":
        where_sql = f"substr({date_col}, 1, 7) = ?"
        params = [sel_month]
        label = f"Monthly ({sel_month})"
        file_suffix = f"monthly_{sel_month}"
    elif period == "custom":
        where_sql = f"{date_col} BETWEEN ? AND ?"
        params = [from_date, to_date]
        label = f"{from_date} to {to_date}"
        file_suffix = f"{from_date}_to_{to_date}"

    return {
        "period": period,
        "date": sel_date,
        "month": sel_month,
        "from_date": from_date,
        "to_date": to_date,
        "where_sql": where_sql,
        "params": params,
        "label": label,
        "file_suffix": file_suffix,
    }


@app.route("/reports")
def reports():
    conn = db.get_conn()
    flt = _build_report_filter("si.invoice_date")

    sales_total = conn.execute("SELECT COALESCE(SUM(grand_total), 0) FROM sales_invoices").fetchone()[0]
    purch_total = conn.execute("SELECT COALESCE(SUM(grand_total), 0) FROM purchase_bills").fetchone()[0]
    exp_total = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses").fetchone()[0]
    stock_val = conn.execute("SELECT COALESCE(SUM(stock_qty * cost_price), 0) FROM variants").fetchone()[0]
    stock_mrp_val = conn.execute("SELECT COALESCE(SUM(stock_qty * mrp), 0) FROM variants").fetchone()[0]

    invoices = [
        dict(r)
        for r in conn.execute(
            f"""SELECT si.*,
                       (SELECT COUNT(*) FROM sales_items it WHERE it.invoice_id = si.id) AS item_count
                FROM sales_invoices si
                WHERE {flt['where_sql']}
                ORDER BY si.invoice_date DESC, si.id DESC""",
            flt["params"],
        ).fetchall()
    ]

    period_taxable = sum(i["subtotal"] or 0 for i in invoices)
    period_gst = sum(i["tax_total"] or 0 for i in invoices)
    period_grand = sum(i["grand_total"] or 0 for i in invoices)
    mode_totals = {"Cash": 0.0, "UPI": 0.0, "Card": 0.0, "Credit": 0.0}
    for inv in invoices:
        m = inv.get("payment_mode") or "Cash"
        mode_totals[m] = mode_totals.get(m, 0.0) + (inv.get("grand_total") or 0.0)

    daily_summary = [
        dict(r)
        for r in conn.execute(
            f"""SELECT si.invoice_date AS day,
                       COUNT(*) AS inv_count,
                       COALESCE(SUM(CASE WHEN si.payment_mode='Cash' THEN si.grand_total ELSE 0 END), 0) AS cash_total,
                       COALESCE(SUM(CASE WHEN si.payment_mode='UPI' THEN si.grand_total ELSE 0 END), 0) AS upi_total,
                       COALESCE(SUM(CASE WHEN si.payment_mode='Card' THEN si.grand_total ELSE 0 END), 0) AS card_total,
                       COALESCE(SUM(CASE WHEN si.payment_mode='Credit' THEN si.grand_total ELSE 0 END), 0) AS credit_total,
                       COALESCE(SUM(si.subtotal), 0) AS taxable,
                       COALESCE(SUM(si.tax_total), 0) AS gst,
                       COALESCE(SUM(si.grand_total), 0) AS grand_total
                FROM sales_invoices si
                WHERE {flt['where_sql']}
                GROUP BY si.invoice_date
                ORDER BY si.invoice_date DESC""",
            flt["params"],
        ).fetchall()
    ]

    monthly_summary = [
        dict(r)
        for r in conn.execute(
            """SELECT substr(invoice_date, 1, 7) AS month,
                      COUNT(*) AS inv_count,
                      COALESCE(SUM(subtotal), 0) AS taxable,
                      COALESCE(SUM(tax_total), 0) AS gst,
                      COALESCE(SUM(grand_total), 0) AS grand_total
               FROM sales_invoices
               GROUP BY substr(invoice_date, 1, 7)
               ORDER BY month DESC"""
        ).fetchall()
    ]

    activity_logs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM activity_logs ORDER BY id DESC LIMIT 40"
        ).fetchall()
    ]
    scan_logs = [
        dict(r)
        for r in conn.execute(
            """SELECT sl.*, s.name AS style_name, v.item_code
               FROM scan_logs sl
               LEFT JOIN variants v ON v.id = sl.variant_id
               LEFT JOIN styles s ON s.id = v.style_id
               ORDER BY sl.id DESC LIMIT 40"""
        ).fetchall()
    ]
    tag_print_logs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM tag_print_logs ORDER BY id DESC LIMIT 40"
        ).fetchall()
    ]

    conn.close()
    return render_template(
        "reports.html",
        sales_total=sales_total,
        purch_total=purch_total,
        exp_total=exp_total,
        stock_val=stock_val,
        stock_mrp_val=stock_mrp_val,
        flt=flt,
        invoices=invoices,
        period_taxable=period_taxable,
        period_gst=period_gst,
        period_grand=period_grand,
        mode_totals=mode_totals,
        daily_summary=daily_summary,
        monthly_summary=monthly_summary,
        activity_logs=activity_logs,
        scan_logs=scan_logs,
        tag_print_logs=tag_print_logs,
    )


@app.route("/reports/export/<kind>")
def export_csv(kind):
    conn = db.get_conn()
    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for clean Excel compatibility
    w = csv.writer(buf)
    filename = f"sanvi_{kind}.csv"

    if kind == "stock":
        w.writerow(["Item Code", "Style", "Size", "Colour", "Barcode", "MRP", "Retail", "Cost", "Stock", "Stock Value"])
        for r in conn.execute(
            "SELECT v.item_code, s.name, v.size, v.colour, v.barcode, v.mrp, v.retail_price, v.cost_price, v.stock_qty FROM variants v JOIN styles s ON s.id=v.style_id"
        ):
            w.writerow([*r, round(r["stock_qty"] * r["cost_price"], 2)])

    elif kind in ("sales", "invoices"):
        flt = _build_report_filter("invoice_date")
        filename = f"sanvi_invoices_{flt['file_suffix']}.csv"
        w.writerow(["Invoice No", "Date", "Customer", "Payment Mode", "Taxable", "CGST", "SGST", "Total GST", "Grand Total", "Status"])
        for r in conn.execute(
            f"""SELECT invoice_no, invoice_date, party_name, payment_mode,
                       subtotal, cgst_total, sgst_total, tax_total, grand_total, status
                FROM sales_invoices
                WHERE {flt['where_sql']}
                ORDER BY invoice_date DESC, id DESC""",
            flt["params"],
        ):
            w.writerow(list(r))

    elif kind == "invoices_detailed":
        flt = _build_report_filter("si.invoice_date")
        filename = f"sanvi_invoices_detailed_{flt['file_suffix']}.csv"
        w.writerow([
            "Invoice No", "Date", "Customer", "Payment Mode", "Item Code",
            "Product", "Size", "Colour", "Qty", "Rate", "Discount", "GST %",
            "Taxable", "GST", "Line Total"
        ])
        for r in conn.execute(
            f"""SELECT si.invoice_no, si.invoice_date, si.party_name, si.payment_mode,
                       it.item_code, it.item_name, COALESCE(v.size, ''), COALESCE(v.colour, ''),
                       it.qty, it.rate, it.discount, it.gst_rate,
                       it.taxable_value, (it.cgst + it.sgst), it.total
                FROM sales_items it
                JOIN sales_invoices si ON si.id = it.invoice_id
                LEFT JOIN variants v ON v.id = it.variant_id
                WHERE {flt['where_sql']}
                ORDER BY si.invoice_date DESC, si.id DESC, it.id ASC""",
            flt["params"],
        ):
            w.writerow(list(r))

    elif kind == "daily_summary":
        flt = _build_report_filter("invoice_date")
        filename = f"sanvi_daily_sales_{flt['file_suffix']}.csv"
        w.writerow(["Date", "Invoices", "Cash", "UPI", "Card", "Credit", "Taxable", "GST", "Grand Total"])
        for r in conn.execute(
            f"""SELECT invoice_date, COUNT(*),
                       COALESCE(SUM(CASE WHEN payment_mode='Cash' THEN grand_total ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN payment_mode='UPI' THEN grand_total ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN payment_mode='Card' THEN grand_total ELSE 0 END), 0),
                       COALESCE(SUM(CASE WHEN payment_mode='Credit' THEN grand_total ELSE 0 END), 0),
                       COALESCE(SUM(subtotal), 0),
                       COALESCE(SUM(tax_total), 0),
                       COALESCE(SUM(grand_total), 0)
                FROM sales_invoices
                WHERE {flt['where_sql']}
                GROUP BY invoice_date
                ORDER BY invoice_date DESC""",
            flt["params"],
        ):
            w.writerow(list(r))

    elif kind == "monthly_summary":
        filename = "sanvi_monthly_sales.csv"
        w.writerow(["Month", "Invoices", "Cash", "UPI", "Card", "Credit", "Taxable", "GST", "Grand Total"])
        for r in conn.execute(
            """SELECT substr(invoice_date, 1, 7) AS m, COUNT(*),
                      COALESCE(SUM(CASE WHEN payment_mode='Cash' THEN grand_total ELSE 0 END), 0),
                      COALESCE(SUM(CASE WHEN payment_mode='UPI' THEN grand_total ELSE 0 END), 0),
                      COALESCE(SUM(CASE WHEN payment_mode='Card' THEN grand_total ELSE 0 END), 0),
                      COALESCE(SUM(CASE WHEN payment_mode='Credit' THEN grand_total ELSE 0 END), 0),
                      COALESCE(SUM(subtotal), 0),
                      COALESCE(SUM(tax_total), 0),
                      COALESCE(SUM(grand_total), 0)
               FROM sales_invoices
               GROUP BY m
               ORDER BY m DESC"""
        ):
            w.writerow(list(r))

    elif kind == "purchases":
        flt = _build_report_filter("bill_date")
        filename = f"sanvi_purchases_{flt['file_suffix']}.csv"
        w.writerow(["Bill No", "Date", "Supplier", "Payment Mode", "Taxable", "GST", "Grand Total", "Status"])
        for r in conn.execute(
            f"""SELECT bill_no, bill_date, party_name, payment_mode, subtotal, tax_total, grand_total, status
                FROM purchase_bills
                WHERE {flt['where_sql']}
                ORDER BY bill_date DESC, id DESC""",
            flt["params"],
        ):
            w.writerow(list(r))

    elif kind == "expenses":
        flt = _build_report_filter("expense_date")
        filename = f"sanvi_expenses_{flt['file_suffix']}.csv"
        w.writerow(["Date", "Category", "Description", "Payment Mode", "Amount"])
        for r in conn.execute(
            f"""SELECT expense_date, category, description, payment_mode, amount
                FROM expenses
                WHERE {flt['where_sql']}
                ORDER BY expense_date DESC, id DESC""",
            flt["params"],
        ):
            w.writerow(list(r))

    conn.close()
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/settings", methods=["GET", "POST"])
def settings():
    conn = db.get_conn()
    if request.method == "POST":
        for k in [
            "store_name",
            "store_subtitle",
            "store_address",
            "store_phone",
            "store_gstin",
            "store_state",
            "invoice_prefix",
            "next_invoice_num",
            "next_barcode_num",
            "tag_width_mm",
            "tag_height_mm",
            "tag_gap_mm",
            "tag_page_margin_mm",
            "tag_printer_name",
            "print_paper_size",
            "print_orientation",
            "print_margin_mm",
            "print_font_size",
            "print_footer_note",
            "user_name",
            "user_role",
        ]:
            if k in request.form:
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (k, request.form.get(k, "").strip()),
                )
        db.log_activity(conn, "settings", None, "update", "Updated store & tag settings")
        conn.commit()
        conn.close()
        return redirect(url_for("settings", saved=1))

    table_names = [
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    table_counts = [
        {"name": t, "count": conn.execute(f"SELECT COUNT(*) FROM [{t}]").fetchone()[0]}
        for t in table_names
    ]
    db_size_kb = round(os.path.getsize(db.DB_PATH) / 1024, 1) if os.path.exists(db.DB_PATH) else 0
    conn.close()
    return render_template(
        "settings.html",
        saved=request.args.get("saved"),
        db_path=db.DB_PATH,
        db_size_kb=db_size_kb,
        table_counts=table_counts,
    )


@app.route("/api/db/backup")
def api_db_backup():
    conn = db.get_conn()
    db.log_activity(conn, "database", None, "backup", "Downloaded SQLite database backup")
    conn.commit()

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
    tmp_path = tmp.name
    tmp.close()
    backup_conn = sqlite3.connect(tmp_path)
    conn.backup(backup_conn)
    backup_conn.close()
    conn.close()

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(
        tmp_path,
        as_attachment=True,
        download_name=f"sanvi_billing_backup_{stamp}.db",
        mimetype="application/x-sqlite3",
    )


def get_lan_ip():
    """Return the local Wi-Fi/LAN IPv4 address so phones on the same network can connect."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except OSError:
        return "127.0.0.1"


def get_scan_url():
    """Use the public HTTPS domain on Vercel/cloud, or the local Wi-Fi IP when running on PC."""
    host = request.headers.get("X-Forwarded-Host") or request.host or ""
    hostname = host.split(":")[0].lower()
    if hostname and hostname not in ("127.0.0.1", "localhost"):
        proto = request.headers.get("X-Forwarded-Proto") or request.scheme or "https"
        return f"{proto}://{host}/scan"
    return f"http://{get_lan_ip()}:3000/scan"


@app.route("/scan")
def phone_scanner():
    return render_template("phone_scanner.html", scan_url=get_scan_url())


@app.route("/api/scan-lookup")
def api_scan_lookup():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"ok": False, "error": "Empty barcode"}), 400
    conn = db.get_conn()
    row = conn.execute(
        """SELECT v.id, v.item_code, v.barcode, v.size, v.colour, v.mrp, v.retail_price,
                  v.stock_qty, s.name AS style_name, s.style_code, s.category, s.brand, s.unit
           FROM variants v
           JOIN styles s ON s.id = v.style_id
           WHERE LOWER(v.barcode)=LOWER(?) OR LOWER(v.item_code)=LOWER(?)
           LIMIT 1""",
        (q, q),
    ).fetchone()
    conn.execute(
        "INSERT INTO scan_logs (barcode, variant_id, matched, source, sent_to_billing, created_at) VALUES (?, ?, ?, 'phone', 0, ?)",
        (q, row["id"] if row else None, 1 if row else 0, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()
    if not row:
        return jsonify({"ok": False, "error": f"No product found for '{q}'"}), 404
    return jsonify({"ok": True, "item": dict(row)})


@app.route("/api/scan-queue", methods=["POST"])
def api_scan_queue_push():
    data = request.get_json(force=True)
    barcode = (data.get("barcode") or "").strip()
    if not barcode:
        return jsonify({"ok": False, "error": "Barcode required"}), 400
    conn = db.get_conn()
    now = datetime.now().isoformat(timespec="seconds")
    v = conn.execute("SELECT id FROM variants WHERE LOWER(barcode)=LOWER(?) OR LOWER(item_code)=LOWER(?) LIMIT 1", (barcode, barcode)).fetchone()
    conn.execute(
        "INSERT INTO phone_scan_queue (barcode, created_at) VALUES (?, ?)",
        (barcode, now),
    )
    conn.execute(
        "INSERT INTO scan_logs (barcode, variant_id, matched, source, sent_to_billing, created_at) VALUES (?, ?, ?, 'phone', 1, ?)",
        (barcode, v["id"] if v else None, 1 if v else 0, now),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/scan-queue/pull")
def api_scan_queue_pull():
    conn = db.get_conn()
    rows = conn.execute("SELECT id, barcode FROM phone_scan_queue ORDER BY id ASC").fetchall()
    if rows:
        ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM phone_scan_queue WHERE id IN ({placeholders})", ids)
        conn.commit()
    conn.close()
    return jsonify({"ok": True, "barcodes": [r["barcode"] for r in rows]})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3000, debug=True)
