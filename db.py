import json
import os
import shutil
import sqlite3
from datetime import date, datetime

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_BUNDLED_DB = os.path.join(_BASE_DIR, "sanvi_billing.db")
IS_EPHEMERAL_DB = bool(os.environ.get("VERCEL") or not os.access(_BASE_DIR, os.W_OK))

if IS_EPHEMERAL_DB:
    DB_PATH = "/tmp/sanvi_billing.db"
    if not os.path.exists(DB_PATH) and os.path.exists(_BUNDLED_DB):
        shutil.copy2(_BUNDLED_DB, DB_PATH)
else:
    DB_PATH = _BUNDLED_DB


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS masters_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL
        );

        CREATE TABLE IF NOT EXISTS masters_brands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL
        );

        CREATE TABLE IF NOT EXISTS masters_units (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL
        );

        CREATE TABLE IF NOT EXISTS masters_size_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            sizes_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS masters_colours (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            code TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS gst_price_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hsn_prefix TEXT NOT NULL,
            min_price REAL NOT NULL DEFAULT 0,
            max_price REAL,
            gst_rate REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS styles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            style_code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            tag_description TEXT DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'Garment',
            category TEXT DEFAULT 'Kurti',
            brand TEXT DEFAULT 'General',
            unit TEXT DEFAULT 'Pcs',
            status TEXT NOT NULL DEFAULT 'Active',
            hsn_code TEXT DEFAULT '',
            gst_rate REAL NOT NULL DEFAULT 5.0,
            prices_include_gst INTEGER NOT NULL DEFAULT 1,
            size_set TEXT DEFAULT "Women's tops",
            selected_sizes_json TEXT DEFAULT '[]',
            selected_colours_json TEXT DEFAULT '[]',
            remarks TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS variants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            style_id INTEGER NOT NULL,
            item_code TEXT UNIQUE NOT NULL,
            barcode TEXT UNIQUE NOT NULL,
            size TEXT DEFAULT '',
            colour TEXT DEFAULT '',
            mrp REAL NOT NULL DEFAULT 0,
            retail_price REAL NOT NULL DEFAULT 0,
            cost_price REAL NOT NULL DEFAULT 0,
            opening_stock REAL NOT NULL DEFAULT 0,
            stock_qty REAL NOT NULL DEFAULT 0,
            min_stock REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'Active',
            FOREIGN KEY (style_id) REFERENCES styles(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS stock_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            variant_id INTEGER NOT NULL,
            ref_type TEXT NOT NULL,
            ref_id INTEGER,
            ref_no TEXT DEFAULT '',
            qty_in REAL NOT NULL DEFAULT 0,
            qty_out REAL NOT NULL DEFAULT 0,
            rate REAL NOT NULL DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (variant_id) REFERENCES variants(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            party_type TEXT NOT NULL DEFAULT 'Customer',
            phone TEXT DEFAULT '',
            gstin TEXT DEFAULT '',
            address TEXT DEFAULT '',
            state TEXT DEFAULT 'Maharashtra',
            opening_balance REAL NOT NULL DEFAULT 0,
            balance REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_no TEXT UNIQUE NOT NULL,
            invoice_date TEXT NOT NULL,
            party_id INTEGER,
            party_name TEXT NOT NULL DEFAULT 'Walk-in Customer',
            payment_mode TEXT NOT NULL DEFAULT 'Cash',
            subtotal REAL NOT NULL DEFAULT 0,
            discount_total REAL NOT NULL DEFAULT 0,
            tax_total REAL NOT NULL DEFAULT 0,
            cgst_total REAL NOT NULL DEFAULT 0,
            sgst_total REAL NOT NULL DEFAULT 0,
            igst_total REAL NOT NULL DEFAULT 0,
            grand_total REAL NOT NULL DEFAULT 0,
            paid_amount REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'Paid',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (party_id) REFERENCES parties(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS sales_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            variant_id INTEGER,
            item_code TEXT NOT NULL,
            item_name TEXT NOT NULL,
            hsn_code TEXT DEFAULT '',
            qty REAL NOT NULL DEFAULT 1,
            mrp REAL NOT NULL DEFAULT 0,
            rate REAL NOT NULL DEFAULT 0,
            discount REAL NOT NULL DEFAULT 0,
            taxable_value REAL NOT NULL DEFAULT 0,
            gst_rate REAL NOT NULL DEFAULT 5,
            cgst REAL NOT NULL DEFAULT 0,
            sgst REAL NOT NULL DEFAULT 0,
            total REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (invoice_id) REFERENCES sales_invoices(id) ON DELETE CASCADE,
            FOREIGN KEY (variant_id) REFERENCES variants(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS purchase_bills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bill_no TEXT NOT NULL,
            bill_date TEXT NOT NULL,
            party_id INTEGER,
            party_name TEXT NOT NULL,
            payment_mode TEXT NOT NULL DEFAULT 'Credit',
            subtotal REAL NOT NULL DEFAULT 0,
            tax_total REAL NOT NULL DEFAULT 0,
            grand_total REAL NOT NULL DEFAULT 0,
            paid_amount REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'Unpaid',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (party_id) REFERENCES parties(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS purchase_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bill_id INTEGER NOT NULL,
            variant_id INTEGER,
            item_code TEXT NOT NULL,
            item_name TEXT NOT NULL,
            hsn_code TEXT DEFAULT '',
            qty REAL NOT NULL DEFAULT 1,
            cost_rate REAL NOT NULL DEFAULT 0,
            gst_rate REAL NOT NULL DEFAULT 5,
            tax_amount REAL NOT NULL DEFAULT 0,
            total REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (bill_id) REFERENCES purchase_bills(id) ON DELETE CASCADE,
            FOREIGN KEY (variant_id) REFERENCES variants(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            expense_date TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT DEFAULT '',
            amount REAL NOT NULL DEFAULT 0,
            payment_mode TEXT NOT NULL DEFAULT 'Cash',
            party_name TEXT DEFAULT '',
            gst_amount REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS account_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            txn_date TEXT NOT NULL,
            txn_type TEXT NOT NULL,
            account_name TEXT NOT NULL DEFAULT 'Cash',
            party_id INTEGER,
            party_name TEXT DEFAULT '',
            amount REAL NOT NULL DEFAULT 0,
            reference TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (party_id) REFERENCES parties(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS day_end_closings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            closing_date TEXT UNIQUE NOT NULL,
            opening_cash REAL NOT NULL DEFAULT 0,
            cash_sales REAL NOT NULL DEFAULT 0,
            upi_sales REAL NOT NULL DEFAULT 0,
            card_sales REAL NOT NULL DEFAULT 0,
            credit_sales REAL NOT NULL DEFAULT 0,
            cash_expenses REAL NOT NULL DEFAULT 0,
            expected_cash REAL NOT NULL DEFAULT 0,
            actual_cash REAL NOT NULL DEFAULT 0,
            variance REAL NOT NULL DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tag_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            variant_id INTEGER UNIQUE NOT NULL,
            qty INTEGER NOT NULL DEFAULT 1,
            custom_title TEXT DEFAULT NULL,
            custom_size TEXT DEFAULT NULL,
            custom_colour TEXT DEFAULT NULL,
            custom_mrp REAL DEFAULT NULL,
            custom_barcode TEXT DEFAULT NULL,
            custom_details TEXT DEFAULT NULL,
            show_store INTEGER NOT NULL DEFAULT 1,
            show_details INTEGER NOT NULL DEFAULT 1,
            show_tax_note INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (variant_id) REFERENCES variants(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS phone_scan_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            barcode TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id INTEGER,
            action TEXT NOT NULL,
            summary TEXT NOT NULL,
            details_json TEXT DEFAULT '{}',
            actor TEXT NOT NULL DEFAULT 'Admin',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS scan_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            barcode TEXT NOT NULL,
            variant_id INTEGER,
            matched INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'phone',
            sent_to_billing INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (variant_id) REFERENCES variants(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS tag_print_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            variant_id INTEGER,
            barcode TEXT NOT NULL,
            label_title TEXT NOT NULL,
            label_size TEXT DEFAULT '',
            label_colour TEXT DEFAULT '',
            label_mrp REAL NOT NULL DEFAULT 0,
            label_details TEXT DEFAULT '',
            qty_printed INTEGER NOT NULL DEFAULT 1,
            printer_name TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (variant_id) REFERENCES variants(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS party_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_id INTEGER NOT NULL,
            payment_type TEXT NOT NULL DEFAULT 'Receipt',
            ref_type TEXT NOT NULL DEFAULT 'Sales',
            ref_id INTEGER,
            amount REAL NOT NULL DEFAULT 0,
            payment_mode TEXT NOT NULL DEFAULT 'Cash',
            notes TEXT DEFAULT '',
            payment_date TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (party_id) REFERENCES parties(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_variants_barcode ON variants(barcode);
        CREATE INDEX IF NOT EXISTS idx_variants_item_code ON variants(item_code);
        CREATE INDEX IF NOT EXISTS idx_variants_style_id ON variants(style_id);
        CREATE INDEX IF NOT EXISTS idx_stock_ledger_variant ON stock_ledger(variant_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_sales_invoices_date ON sales_invoices(invoice_date, party_id);
        CREATE INDEX IF NOT EXISTS idx_purchase_bills_date ON purchase_bills(bill_date, party_id);
        CREATE INDEX IF NOT EXISTS idx_activity_logs_entity ON activity_logs(entity_type, created_at);
        CREATE INDEX IF NOT EXISTS idx_scan_logs_created ON scan_logs(created_at);
        CREATE INDEX IF NOT EXISTS idx_party_payments_party ON party_payments(party_id, payment_date);
        """
    )

    # Migrate existing tag_queue tables without losing queued items
    existing_tq_cols = {row["name"] for row in cur.execute("PRAGMA table_info(tag_queue)").fetchall()}
    tq_migrations = [
        ("custom_title", "TEXT DEFAULT NULL"),
        ("custom_size", "TEXT DEFAULT NULL"),
        ("custom_colour", "TEXT DEFAULT NULL"),
        ("custom_mrp", "REAL DEFAULT NULL"),
        ("custom_barcode", "TEXT DEFAULT NULL"),
        ("custom_details", "TEXT DEFAULT NULL"),
        ("show_store", "INTEGER NOT NULL DEFAULT 1"),
        ("show_details", "INTEGER NOT NULL DEFAULT 1"),
        ("show_tax_note", "INTEGER NOT NULL DEFAULT 1"),
    ]
    for col_name, col_def in tq_migrations:
        if col_name not in existing_tq_cols:
            cur.execute(f"ALTER TABLE tag_queue ADD COLUMN {col_name} {col_def}")

    # Ensure default settings exist (without overwriting user customizations)
    default_settings = {
        "store_name": "SANVI COLLECTION",
        "store_subtitle": "Inventory Management",
        "store_address": "Main Market Road, India",
        "store_phone": "+91 98765 43210",
        "store_gstin": "27AABCS1234F1Z5",
        "store_state": "Maharashtra",
        "invoice_prefix": "SC-",
        "next_invoice_num": "1",
        "next_barcode_num": "100006",
        "next_style_num": "10",
        "tag_width_mm": "50",
        "tag_height_mm": "25",
        "tag_gap_mm": "3",
        "tag_page_margin_mm": "4",
        "tag_printer_name": "AnyDesk Printer",
        "print_paper_size": "A4",
        "print_orientation": "portrait",
        "print_margin_mm": "10",
        "print_font_size": "12",
        "print_footer_note": "Thank you for shopping at SANVI COLLECTION!",
        "user_name": "Admin",
        "user_role": "Administrator",
    }
    cur.executemany(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        default_settings.items(),
    )

    if cur.execute("SELECT COUNT(*) FROM masters_categories").fetchone()[0] == 0:
        for cat in ["Kurti", "Saree", "Lehenga", "Tops", "Leggings", "Set", "Dupatta", "General"]:
            cur.execute("INSERT INTO masters_categories (name) VALUES (?)", (cat,))

    if cur.execute("SELECT COUNT(*) FROM masters_brands").fetchone()[0] == 0:
        for br in ["General", "Sanvi Ethnic", "Biba", "Aurelia", "Local"]:
            cur.execute("INSERT INTO masters_brands (name) VALUES (?)", (br,))

    if cur.execute("SELECT COUNT(*) FROM masters_units").fetchone()[0] == 0:
        for u in ["Pcs", "Set", "Pair", "Mtr", "Box"]:
            cur.execute("INSERT INTO masters_units (name) VALUES (?)", (u,))

    if cur.execute("SELECT COUNT(*) FROM masters_size_sets").fetchone()[0] == 0:
        size_sets = [
            ("Women's tops", json.dumps(["XS", "S", "M", "L", "XL", "XXL"])),
            ("Free Size", json.dumps(["Free Size"])),
            ("Numeric", json.dumps(["28", "30", "32", "34", "36", "38", "40", "42"])),
            ("Kids", json.dumps(["20", "22", "24", "26", "28", "30"])),
        ]
        cur.executemany(
            "INSERT INTO masters_size_sets (name, sizes_json) VALUES (?, ?)", size_sets
        )

    if cur.execute("SELECT COUNT(*) FROM masters_colours").fetchone()[0] == 0:
        colours = [
            ("Black", "BLK"),
            ("Green", "GRN"),
            ("Navy", "NVY"),
            ("Red", "RED"),
            ("Maroon", "MRN"),
            ("Pink", "PNK"),
            ("Yellow", "YLW"),
            ("White", "WHT"),
            ("Blue", "BLU"),
            ("Beige", "BGE"),
        ]
        cur.executemany(
            "INSERT INTO masters_colours (name, code) VALUES (?, ?)", colours
        )

    if cur.execute("SELECT COUNT(*) FROM gst_price_rules").fetchone()[0] == 0:
        rules = [
            ("61", 0, 1000, 5.0),
            ("61", 1000.01, None, 12.0),
            ("62", 0, 1000, 5.0),
            ("62", 1000.01, None, 12.0),
            ("63", 0, 1000, 5.0),
            ("63", 1000.01, None, 12.0),
        ]
        cur.executemany(
            "INSERT INTO gst_price_rules (hsn_prefix, min_price, max_price, gst_rate) VALUES (?, ?, ?, ?)",
            rules,
        )

    if cur.execute("SELECT COUNT(*) FROM parties").fetchone()[0] == 0:
        now = datetime.now().isoformat(timespec="seconds")
        parties = [
            ("Walk-in Customer", "Customer", "", "", "", "Maharashtra", 0, 0, now),
            ("Mahalaxmi Textiles", "Supplier", "9820112233", "27AABCM1234A1Z1", "Surat Textile Market", "Gujarat", 0, 0, now),
            ("Shree Ganesh Garments", "Supplier", "9820445566", "27AABCS5678B1Z2", "Dadar West, Mumbai", "Maharashtra", 0, 0, now),
        ]
        cur.executemany(
            """INSERT INTO parties (name, party_type, phone, gstin, address, state, opening_balance, balance, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            parties,
        )

    # Seed sample styles matching the screenshots
    if cur.execute("SELECT COUNT(*) FROM styles").fetchone()[0] == 0:
        now = datetime.now().isoformat(timespec="seconds")
        # Style 1: ST-0001 Cotton Mix Kurti (M, L, XL - 30 pcs each @ cost 130 = 90 pcs, ₹11,700)
        cur.execute(
            """INSERT INTO styles (style_code, name, tag_description, kind, category, brand, unit, status,
               hsn_code, gst_rate, prices_include_gst, size_set, selected_sizes_json, selected_colours_json, remarks, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "ST-0001",
                "Cotton Mix Kurti",
                "Cotton Mix Kurti",
                "Garment",
                "Kurti",
                "General",
                "Pcs",
                "Active",
                "6204",
                5.0,
                1,
                "Women's tops",
                json.dumps(["M", "L", "XL"]),
                json.dumps([]),
                "",
                now,
            ),
        )
        s1_id = cur.lastrowid
        s1_variants = [
            (s1_id, "ST-0001-M", "100001", "M", "", 500, 250, 130, 30, 30, 5, "Active"),
            (s1_id, "ST-0001-L", "100002", "L", "", 500, 250, 130, 30, 30, 5, "Active"),
            (s1_id, "ST-0001-XL", "100003", "XL", "", 500, 250, 130, 30, 30, 5, "Active"),
        ]
        for v in s1_variants:
            cur.execute(
                """INSERT INTO variants (style_id, item_code, barcode, size, colour, mrp, retail_price, cost_price,
                   opening_stock, stock_qty, min_stock, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                v,
            )
            vid = cur.lastrowid
            cur.execute(
                """INSERT INTO stock_ledger (variant_id, ref_type, ref_id, ref_no, qty_in, qty_out, rate, notes, created_at)
                   VALUES (?, 'Opening', NULL, 'OPENING', ?, 0, ?, 'Opening stock', ?)""",
                (vid, v[8], v[7], now),
            )

        # Style 2: ST-0009 pure cotton (Free Size - Black & Green, MRP 689, barcodes 100005 & 100004)
        cur.execute(
            """INSERT INTO styles (style_code, name, tag_description, kind, category, brand, unit, status,
               hsn_code, gst_rate, prices_include_gst, size_set, selected_sizes_json, selected_colours_json, remarks, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "ST-0009",
                "pure cotton",
                "pure cotton",
                "Garment",
                "Kurti",
                "General",
                "Pcs",
                "Active",
                "6204",
                5.0,
                1,
                "Free Size",
                json.dumps(["Free Size"]),
                json.dumps(["Black", "Green"]),
                "",
                now,
            ),
        )
        s2_id = cur.lastrowid
        s2_variants = [
            (s2_id, "ST-0009-FREESIZE-BLK", "100005", "Free Size", "Black", 689, 689, 380, 30, 30, 5, "Active"),
            (s2_id, "ST-0009-FREESIZE-GRN", "100004", "Free Size", "Green", 689, 689, 380, 30, 30, 5, "Active"),
        ]
        s2_vids = []
        for v in s2_variants:
            cur.execute(
                """INSERT INTO variants (style_id, item_code, barcode, size, colour, mrp, retail_price, cost_price,
                   opening_stock, stock_qty, min_stock, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                v,
            )
            vid = cur.lastrowid
            s2_vids.append(vid)
            cur.execute(
                """INSERT INTO stock_ledger (variant_id, ref_type, ref_id, ref_no, qty_in, qty_out, rate, notes, created_at)
                   VALUES (?, 'Opening', NULL, 'OPENING', ?, 0, ?, 'Opening stock', ?)""",
                (vid, v[8], v[7], now),
            )

        # Seed Barcode Tags queue with the two ST-0009 items (30 tags each = 60 tags)
        for vid in s2_vids:
            cur.execute("INSERT INTO tag_queue (variant_id, qty) VALUES (?, 30)", (vid,))

    conn.commit()
    conn.close()


def get_settings(conn=None):
    close_after = conn is None
    if conn is None:
        conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    if close_after:
        conn.close()
    return {r["key"]: r["value"] for r in rows}


def next_barcode(conn):
    row = conn.execute("SELECT value FROM settings WHERE key='next_barcode_num'").fetchone()
    num = int(row["value"]) if row else 100006
    while conn.execute("SELECT 1 FROM variants WHERE barcode=?", (str(num),)).fetchone():
        num += 1
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('next_barcode_num', ?)",
        (str(num + 1),),
    )
    return str(num)


def effective_gst_rate(conn, hsn_code, unit_price, fallback_rate):
    hsn = (hsn_code or "").strip()
    if hsn[:2] in ("61", "62", "63"):
        rules = conn.execute(
            "SELECT * FROM gst_price_rules WHERE hsn_prefix=? ORDER BY min_price ASC",
            (hsn[:2],),
        ).fetchall()
        for r in rules:
            if unit_price >= r["min_price"] and (r["max_price"] is None or unit_price <= r["max_price"]):
                return float(r["gst_rate"])
    return float(fallback_rate or 0)


def log_activity(conn, entity_type, entity_id, action, summary, details=None, actor=None):
    """Append an audit record to activity_logs using the caller's transaction."""
    if not actor:
        row = conn.execute("SELECT value FROM settings WHERE key='user_name'").fetchone()
        actor = row["value"] if row else "Admin"
    conn.execute(
        """INSERT INTO activity_logs (entity_type, entity_id, action, summary, details_json, actor, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            entity_type,
            entity_id,
            action,
            summary,
            json.dumps(details or {}, ensure_ascii=False),
            actor,
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
